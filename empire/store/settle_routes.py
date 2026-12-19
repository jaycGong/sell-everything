"""#13 互助单担保结算（沙盒）· LLM 驱动的可信结算中枢。

四大 LLM 亮点：
  1. 交易智能风险校验（动态分级，非一刀切）
  2. 智能交易备注生成（上下文自动填充）
  3. 智能争议前置调解（AI 中立第三方）
  4. 账单智能解读与分析（收支概览+优化建议）

承接 #11 豚豚 A2A 互助的 escrow 状态机，独立对外提供专业级结算 API。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from empire.common import llm
from empire.store.tier2_routes import _A2A, _agent, _now, audit

log = logging.getLogger("empire.settle")
router = APIRouter()

# ──────────────────────────────────────────────────────────────────
# 沙盒内存态（比赛期间无 DB，走内存；EventLog 审计贯穿）
# ──────────────────────────────────────────────────────────────────
SETTLE_CONFIG: dict[str, Any] = {
    "single_limit": 50,      # 单笔上限（元）
    "daily_limit": 200,      # 每日上限（元）
    "risk_enabled": True,    # LLM 风险校验开关
    "note_auto": True,       # 智能备注自动填充
    "mediation_enabled": True,  # AI 争议调解开关
}

# 担保交易池：task_id -> escrow_state
_ESCROWS: dict[str, dict] = {}
# 账单流水：list（含 #11 已有的 escrow 事件 + #13 新增事件）
_BILLS: list[dict] = []
# 争议池：dispute_id -> dispute_state
_DISPUTES: dict[str, dict] = {}

STATES = ("frozen", "released", "refunded", "disputed", "mediating")


# ──────────────────────────────────────────────────────────────────
# 内部工具
# ──────────────────────────────────────────────────────────────────
def _bill(account: str, direction: str, amount: Decimal, note: str,
          escrow_id: str = "", task_id: str = "", **extra) -> dict:
    bill = {
        "bill_id": f"bill-{uuid.uuid4().hex[:10]}",
        "ts": _now(),
        "account": account,              # 账户标识（owner/worker）
        "direction": direction,           # income/expense/freeze/unfreeze
        "amount": float(amount),
        "note": note,
        "escrow_id": escrow_id,
        "task_id": task_id,
        **extra,
    }
    _BILLS.append(bill)
    return bill


def _today_sum(account: str) -> float:
    today = datetime.now().strftime("%Y-%m-%d")
    return sum(
        float(b["amount"]) for b in _BILLS
        if b["account"] == account
        and b["direction"] in ("freeze", "expense")
        and b["ts"].startswith(today)
    )


# ════════════════════════════════════════════════════════════════
# 亮点 1：交易智能风险校验 —— qwen4-max 动态分级
# ════════════════════════════════════════════════════════════════
RISK_PROMPT = """你是互助交易风控引擎。基于交易上下文评估风险等级。
返回严格 JSON：{"level":"low|medium|high","score":0-100,"reason":"一句话原因","hint":"给用户的温和提示（如果有）"}

交易上下文：
- 金额：{amount} 元
- 交易对手：{counterparty}
- 交易类型：{trade_type}
- 时段：{hour}:00 左右
- 账户日累计冻结：{today_sum} 元（上限 {daily}）
- 该账户历史交易数：{hist_count} 笔
- 与对手历史交易：{cp_hist} 笔

评分参考（供你综合判断，不是硬规则）：
- 金额在 5-30 元 + 历史常来往 → 低风险
- 陌生对手 + 接近上限 + 非高峰 → 中风险，温和提醒
- 金额骤增 / 高频连续 / 深夜（23-7点）/ 超上限 → 高风险，强制拦截
"""


async def risk_check(amount: float, counterparty: str, trade_type: str,
                     account: str = "owner") -> dict:
    """LLM 动态风险校验。失败走规则兜底。"""
    if not SETTLE_CONFIG["risk_enabled"]:
        return {"level": "low", "score": 5, "reason": "风控关闭", "hint": ""}

    hour = datetime.now().hour
    hist_count = sum(1 for b in _BILLS if b["account"] == account and b["direction"] == "freeze")
    cp_hist = sum(1 for b in _BILLS if b.get("counterparty") == counterparty)

    # 规则先行硬拦截：超限 = 高风险
    if amount > SETTLE_CONFIG["single_limit"]:
        return {"level": "high", "score": 95,
                "reason": f"单笔超过上限 {SETTLE_CONFIG['single_limit']} 元",
                "hint": f"单笔最多 {SETTLE_CONFIG['single_limit']} 元哦，可以拆成几单"}
    if _today_sum(account) + amount > SETTLE_CONFIG["daily_limit"]:
        return {"level": "high", "score": 90,
                "reason": f"日累计接近上限 {SETTLE_CONFIG['daily_limit']} 元",
                "hint": f"今日冻结已 ¥{_today_sum(account):.0f}，再冻结就超上限啦"}

    # 夜间强制提醒
    if 23 <= hour or hour < 7:
        return {"level": "medium", "score": 60,
                "reason": "深夜时段交易",
                "hint": "深夜交易，建议核实对方身份后再支付"}

    # LLM 评估（带超时）
    try:
        msgs = [{"role": "user", "content": RISK_PROMPT.format(
            amount=amount, counterparty=counterparty or "新对手",
            trade_type=trade_type or "未知",
            hour=hour, today_sum=_today_sum(account),
            daily=SETTLE_CONFIG["daily_limit"],
            hist_count=hist_count, cp_hist=cp_hist,
        )}]
        res = await asyncio.wait_for(llm.chat_json(msgs, max_tokens=400), timeout=12)
        if res and res.get("level") in ("low", "medium", "high"):
            return {
                "level": res["level"],
                "score": int(res.get("score", 30)),
                "reason": str(res.get("reason", ""))[:80],
                "hint": str(res.get("hint", ""))[:100],
            }
    except Exception as e:
        log.warning("LLM risk check 失败: %s", str(e)[:80])

    # LLM 失败规则兜底
    if cp_hist >= 3 and amount <= 20:
        return {"level": "low", "score": 15, "reason": "老对手小额交易", "hint": ""}
    if hist_count < 3:
        return {"level": "medium", "score": 55, "reason": "新账户首次交易",
                "hint": "首次交易，请确认对方身份"}
    return {"level": "low", "score": 30, "reason": "常规交易", "hint": ""}


# ════════════════════════════════════════════════════════════════
# 亮点 2：智能交易备注生成
# ════════════════════════════════════════════════════════════════
NOTE_PROMPT = """基于互助单信息，生成简洁的交易备注（≤25字），让对账一眼看清来龙去脉。
返回 JSON：{"note":"...","trade_type":"代买|代取|帮忙|其他"}

信息：
{context}
"""


async def smart_note(item: str = "", deliver_to: str = "", fee: float = 0,
                     owner: str = "", worker: str = "", extra: str = "") -> dict:
    if not SETTLE_CONFIG["note_auto"] and not item:
        return {"note": "", "trade_type": "其他"}
    ctx_lines = []
    if item:
        ctx_lines.append(f"内容：{item}")
    if deliver_to:
        ctx_lines.append(f"地点：{deliver_to}")
    if fee:
        ctx_lines.append(f"金额：¥{fee}")
    if owner:
        ctx_lines.append(f"求助方：{owner}")
    if worker:
        ctx_lines.append(f"接单方：{worker}")
    if extra:
        ctx_lines.append(f"补充：{extra}")

    # 规则先兜底（快，不依赖 LLM）
    rule_note = ""
    if item:
        rule_note = f"代买{item}"
        if deliver_to:
            rule_note += f"→{deliver_to}"

    try:
        msgs = [{"role": "user", "content": NOTE_PROMPT.format(context="\n".join(ctx_lines) or "无")}]
        res = await asyncio.wait_for(llm.chat_json(msgs, max_tokens=300), timeout=8)
        if res and res.get("note"):
            note = str(res["note"])[:25]
            trade_type = str(res.get("trade_type", "其他"))[:10]
            if note and note != rule_note:
                return {"note": note, "trade_type": trade_type, "source": "llm"}
    except Exception as e:
        log.warning("LLM smart note 失败: %s", str(e)[:60])

    return {"note": rule_note or "互助交易", "trade_type": "代买" if "买" in (item or "") else "其他", "source": "rule"}


# ════════════════════════════════════════════════════════════════
# 亮点 3：智能争议调解
# ════════════════════════════════════════════════════════════════
MEDIATION_PROMPT = """你是中立的互助交易调解员。基于以下事实生成调解方案。

严格 JSON 返回：
{"recommended_amount": 数字, "reasoning": "事实梳理+权责判定（≤150字）", 
 "party_A_rights": "求助方权责", "party_B_rights": "接单方权责", 
 "suggestion": "引导协商话术", "confidence": 0-100}

事实：
{facts}

调解原则：
- 轻微延迟/瑕疵：建议扣减部分金额（80-90%）
- 严重问题/未完成：建议全额或部分退款
- 双方都有责任：按比例分担
- 金额小（≤10元）：建议友好协商，各退一步
"""


async def mediate_dispute(dispute_facts: dict) -> dict:
    facts_lines = []
    for k, v in dispute_facts.items():
        if v:
            facts_lines.append(f"- {k}: {v}")

    try:
        msgs = [{"role": "user", "content": MEDIATION_PROMPT.format(facts="\n".join(facts_lines) or "无具体事实")}]
        res = await asyncio.wait_for(llm.chat_json(msgs, max_tokens=800), timeout=15)
        if res:
            return {
                "recommended_amount": float(res.get("recommended_amount", 0)),
                "reasoning": str(res.get("reasoning", ""))[:200],
                "party_A_rights": str(res.get("party_A_rights", ""))[:100],
                "party_B_rights": str(res.get("party_B_rights", ""))[:100],
                "suggestion": str(res.get("suggestion", ""))[:150],
                "confidence": int(res.get("confidence", 50)),
                "source": "llm",
            }
    except Exception as e:
        log.warning("LLM mediate 失败: %s", str(e)[:60])

    # 规则兜底
    amount = float(dispute_facts.get("fee") or 0)
    return {
        "recommended_amount": round(amount * 0.8, 2),
        "reasoning": "按惯例：未严重违约时建议支付80%金额",
        "party_A_rights": "求助方有权要求按时按质交付",
        "party_B_rights": "接单方有权获得合理劳动报酬",
        "suggestion": "双方各退一步，友好协商解决",
        "confidence": 30,
        "source": "rule_fallback",
    }


# ════════════════════════════════════════════════════════════════
# 亮点 4：账单智能解读
# ════════════════════════════════════════════════════════════════
BILL_ANALYSIS_PROMPT = """你是互助经营小助手。基于账单数据，生成简短经营小结（≤200字）。

严格 JSON：{"summary":"一句话概览","highlights":["要点1","要点2"],"optimizations":["建议1","建议2"]}

账单数据：
{data}
"""


async def analyze_bills(bills: list[dict], account: str = "", period: str = "今日") -> dict:
    if not bills:
        return {"summary": f"{period}暂无交易", "highlights": [], "optimizations": [], "source": "empty"}

    # 统计摘要（确定性，给 LLM 也给前端兜底）
    income = sum(b["amount"] for b in bills if b["direction"] == "income")
    expense = sum(b["amount"] for b in bills if b["direction"] == "expense")
    freeze = sum(b["amount"] for b in bills if b["direction"] == "freeze")
    unfreeze = sum(b["amount"] for b in bills if b["direction"] == "unfreeze")
    net = income - expense
    total_txn = len(bills)

    # 交易类型分布
    type_count: dict[str, int] = defaultdict(int)
    for b in bills:
        tt = b.get("trade_type", "其他")
        type_count[tt] += 1

    summary_data = {
        "period": period,
        "total_txn": total_txn,
        "income": round(income, 2),
        "expense": round(expense, 2),
        "net": round(net, 2),
        "frozen": round(freeze, 2),
        "released": round(unfreeze, 2),
        "type_dist": dict(type_count),
    }

    # 规则兜底
    rule_summary = f"{period}互助收入¥{income:.0f}，支出¥{expense:.0f}，净结余¥{net:.0f}。共{total_txn}笔，主要是{max(type_count, key=type_count.get) if type_count else '互助'}类。"
    rule_highlights = [f"收入¥{income:.0f}", f"支出¥{expense:.0f}", f"净结余¥{net:.0f}"]
    rule_opts = []
    if expense > income and total_txn > 3:
        rule_opts.append("支出较多，可考虑和附近小伙伴拼单更划算")
    if freeze > 0:
        rule_opts.append(f"当前冻结¥{freeze:.0f}，完成交易后记得确认收货")

    try:
        msgs = [{"role": "user", "content": BILL_ANALYSIS_PROMPT.format(
            data=json.dumps(summary_data, ensure_ascii=False)
        )}]
        res = await asyncio.wait_for(llm.chat_json(msgs, max_tokens=500), timeout=10)
        if res and res.get("summary"):
            return {
                **summary_data,
                "summary": str(res["summary"])[:120],
                "highlights": [str(h)[:60] for h in res.get("highlights", [])[:3]],
                "optimizations": [str(o)[:80] for o in res.get("optimizations", [])[:3]],
                "source": "llm",
            }
    except Exception as e:
        log.warning("LLM bill analysis 失败: %s", str(e)[:60])

    return {
        **summary_data,
        "summary": rule_summary,
        "highlights": rule_highlights,
        "optimizations": rule_opts,
        "source": "rule",
    }


# ════════════════════════════════════════════════════════════════
# 核心结算 API
# ════════════════════════════════════════════════════════════════
@router.post("/api/settle/freeze")
async def settle_freeze(body: dict):
    """冻结资金（从 #11 confirm 增强：风险校验 + 智能备注）。

    body: task_id, fee, owner, worker, item, deliver_to
    """
    task_id = str(body.get("task_id", "")).strip()
    fee = float(body.get("fee", 0))
    owner = str(body.get("owner", "")).strip()[:12] or "求助方"
    worker_name = str(body.get("worker", "")).strip()[:12] or "接单方"
    item = str(body.get("item", "")).strip()[:40]
    deliver_to = str(body.get("deliver_to", "")).strip()[:20]

    if not task_id:
        raise HTTPException(400, "task_id 不能为空")
    if fee <= 0:
        raise HTTPException(400, "金额必须大于0")

    # 1. 风险校验（非阻断，高风险拦截/中风险二次确认）
    risk = await risk_check(fee, worker_name, "代买" if "买" in item else "互助", owner)
    if risk["level"] == "high":
        await audit("#13", "冻结拦截（风险）",
                    f"{task_id} ¥{fee} 被拦截：{risk['reason']}", "LLM风控")
        raise HTTPException(422, detail={
            "ok": False, "error": "risk_blocked", "risk": risk,
            "hint": risk["hint"], "solutions": [
                f"拆分支付：把 ¥{fee:.0f} 拆成两笔",
                f"等明天再付（今日累计高）",
            ],
        })

    # 已冻结则跳过
    if task_id in _ESCROWS and _ESCROWS[task_id]["status"] == "frozen":
        return {"ok": True, "escrow": _ESCROWS[task_id], "note": "已在冻结态", "risk": risk}

    # 2. 智能备注
    note_res = await smart_note(item=item, deliver_to=deliver_to, fee=fee,
                                 owner=owner, worker=worker_name)

    escrow = {
        "escrow_id": f"escrow-{uuid.uuid4().hex[:10]}",
        "task_id": task_id,
        "owner": owner,
        "worker": worker_name,
        "fee": fee,
        "status": "frozen",
        "frozen_at": _now(),
        "released_at": "",
        "refunded_at": "",
        "risk": risk,
        "note": note_res,
        "trade_type": note_res.get("trade_type", "其他"),
        "item": item,
        "deliver_to": deliver_to,
        "timeline": [{"node": "frozen", "ts": _now(), "detail": f"冻结¥{fee} 风控{risk['level']} 备注:{note_res['note']}"}],
    }
    _ESCROWS[task_id] = escrow

    # 3. 记流水（冻结 = 求助方 expense）
    _bill(owner, "freeze", Decimal(str(fee)), f"【冻结】{note_res['note']}",
          escrow_id=escrow["escrow_id"], task_id=task_id,
          counterparty=worker_name, trade_type=escrow["trade_type"],
          risk_level=risk["level"])

    await audit("#13", "资金冻结",
                f"{task_id} ¥{fee} 风控{risk['level']} 备注[{note_res['note']}]",
                f"LLM风控·{owner}")

    resp = {"ok": True, "escrow": escrow, "risk": risk, "note": note_res}
    if risk["level"] == "medium":
        resp["confirm_required"] = True
        resp["hint"] = risk["hint"]
    return resp


@router.post("/api/settle/release")
async def settle_release(body: dict):
    """放款（确认收货）。body: task_id, rating_worker?, rating_owner?"""
    task_id = str(body.get("task_id", "")).strip()
    escrow = _ESCROWS.get(task_id)
    if not escrow:
        raise HTTPException(404, "担保记录不存在")
    if escrow["status"] != "frozen":
        raise HTTPException(400, f"当前状态 {escrow['status']}，不可放款")

    escrow["status"] = "released"
    escrow["released_at"] = _now()
    escrow.setdefault("timeline", []).append(
        {"node": "released", "ts": _now(), "detail": f"放款¥{escrow['fee']} 确认收货"})

    _bill(escrow["owner"], "unfreeze", Decimal(str(escrow["fee"])),
          f"【放款】{escrow['note'].get('note', '')}",
          escrow_id=escrow["escrow_id"], task_id=task_id,
          counterparty=escrow["worker"], trade_type=escrow.get("trade_type", "其他"))
    _bill(escrow["worker"], "income", Decimal(str(escrow["fee"])),
          f"【入账】来自{escrow['owner']}的互助报酬",
          escrow_id=escrow["escrow_id"], task_id=task_id,
          counterparty=escrow["owner"], trade_type=escrow.get("trade_type", "其他"))

    # 同步 #11 状态
    for t in _A2A["tasks"]:
        if t["task_id"] == task_id:
            t["escrow"] = {"status": "released", "fee": escrow["fee"], "released_at": _now()}
            break

    await audit("#13", "资金放款",
                f"{task_id} ¥{escrow['fee']} → {escrow['worker']}",
                f"{escrow['owner']} 确认收货")
    return {"ok": True, "escrow": escrow}


@router.post("/api/settle/refund")
async def settle_refund(body: dict):
    """退款。body: task_id, reason, amount?"""
    task_id = str(body.get("task_id", "")).strip()
    reason = str(body.get("reason", "")).strip()[:80]
    escrow = _ESCROWS.get(task_id)
    if not escrow:
        raise HTTPException(404, "担保记录不存在")
    if escrow["status"] not in ("frozen", "mediating"):
        raise HTTPException(400, f"当前状态 {escrow['status']}，不可退款")

    refund_amt = float(body.get("amount") or escrow["fee"])
    refund_amt = min(refund_amt, escrow["fee"])
    escrow["status"] = "refunded"
    escrow["refunded_at"] = _now()
    escrow.setdefault("timeline", []).append(
        {"node": "refunded", "ts": _now(), "detail": f"退款¥{refund_amt} 原因:{reason or '协商退款'}"})

    _bill(escrow["owner"], "unfreeze", Decimal(str(refund_amt)),
          f"【退款】{reason or '协商退款'}",
          escrow_id=escrow["escrow_id"], task_id=task_id,
          counterparty=escrow["worker"])

    await audit("#13", "退款",
                f"{task_id} 退款¥{refund_amt} 原因:{reason}", escrow["owner"])
    return {"ok": True, "escrow": escrow, "refunded": refund_amt}


@router.post("/api/settle/dispute")
async def settle_dispute(body: dict):
    """发起争议 + AI 调解。
    body: task_id, initiator, dispute_type(延迟/质量/未完成/其他), description
    """
    task_id = str(body.get("task_id", "")).strip()
    initiator = str(body.get("initiator", "")).strip()[:12] or "发起方"
    dispute_type = str(body.get("dispute_type", "其他")).strip()[:10]
    description = str(body.get("description", "")).strip()[:300]

    escrow = _ESCROWS.get(task_id)
    if not escrow:
        raise HTTPException(404, "担保记录不存在")

    escrow["status"] = "mediating"
    escrow.setdefault("timeline", []).append(
        {"node": "disputed", "ts": _now(), "detail": f"发起争议：{dispute_type}"})

    # AI 调解
    facts = {
        "fee": escrow["fee"],
        "owner": escrow["owner"],
        "worker": escrow["worker"],
        "trade_type": escrow.get("trade_type", ""),
        "item": escrow.get("item", ""),
        "dispute_type": dispute_type,
        "description": description,
        "initiator": initiator,
        "frozen_at": escrow["frozen_at"],
    }
    mediation = await mediate_dispute(facts)

    dispute = {
        "dispute_id": f"disp-{uuid.uuid4().hex[:10]}",
        "task_id": task_id,
        "escrow_id": escrow["escrow_id"],
        "initiator": initiator,
        "dispute_type": dispute_type,
        "description": description,
        "status": "mediating",
        "mediation": mediation,
        "created_at": _now(),
        "resolved_at": "",
    }
    _DISPUTES[dispute["dispute_id"]] = dispute
    escrow["dispute"] = dispute

    await audit("#13", "争议发起+AI调解",
                f"{task_id} {dispute_type} 建议¥{mediation['recommended_amount']} ({mediation['source']})",
                initiator)

    return {"ok": True, "dispute": dispute, "escrow": escrow}


@router.post("/api/settle/dispute/accept")
async def dispute_accept(body: dict):
    """接受 AI 调解方案 → 自动结算。body: dispute_id"""
    dispute_id = str(body.get("dispute_id", "")).strip()
    dispute = _DISPUTES.get(dispute_id)
    if not dispute:
        raise HTTPException(404, "争议不存在")
    escrow = _ESCROWS.get(dispute["task_id"])
    if not escrow:
        raise HTTPException(404, "担保不存在")

    recommended = float(dispute["mediation"]["recommended_amount"])
    escrow["fee"] = recommended
    if recommended >= escrow.get("original_fee", recommended):
        # 全或近乎全 → 放款
        escrow["status"] = "released"
        escrow["released_at"] = _now()
        _bill(escrow["owner"], "unfreeze", Decimal(str(recommended)),
              f"【调解放款】{dispute['dispute_type']} 接受AI方案",
              escrow_id=escrow["escrow_id"], task_id=escrow["task_id"],
              counterparty=escrow["worker"])
        _bill(escrow["worker"], "income", Decimal(str(recommended)),
              f"【调解入账】AI调解方案",
              escrow_id=escrow["escrow_id"], task_id=escrow["task_id"],
              counterparty=escrow["owner"])
    else:
        # 部分 → 放款差额+退款差额
        refund = escrow["original_fee"] - recommended
        escrow["status"] = "released"
        escrow["released_at"] = _now()
        _bill(escrow["owner"], "unfreeze", Decimal(str(refund)),
              f"【调解退款】差额¥{refund}",
              escrow_id=escrow["escrow_id"], task_id=escrow["task_id"])
        _bill(escrow["owner"], "unfreeze", Decimal(str(recommended)),
              f"【调解放款】{dispute['dispute_type']} AI方案¥{recommended}",
              escrow_id=escrow["escrow_id"], task_id=escrow["task_id"],
              counterparty=escrow["worker"])
        _bill(escrow["worker"], "income", Decimal(str(recommended)),
              f"【调解入账】{dispute['dispute_type']} AI方案",
              escrow_id=escrow["escrow_id"], task_id=escrow["task_id"],
              counterparty=escrow["owner"])

    dispute["status"] = "resolved"
    dispute["resolved_at"] = _now()
    escrow.setdefault("timeline", []).append(
        {"node": "mediation_accepted", "ts": _now(),
         "detail": f"接受AI调解 建议¥{recommended:.1f} ({dispute['mediation']['source']})"})

    await audit("#13", "AI调解接受",
                f"{dispute['task_id']} 接受AI方案¥{recommended}",
                "双方主人（人）")
    return {"ok": True, "escrow": escrow, "dispute": dispute}


@router.post("/api/settle/dispute/escalate")
async def dispute_escalate(body: dict):
    """协商不成 → 转人工仲裁。body: dispute_id"""
    dispute_id = str(body.get("dispute_id", "")).strip()
    dispute = _DISPUTES.get(dispute_id)
    if not dispute:
        raise HTTPException(404, "争议不存在")
    dispute["status"] = "escalated"
    dispute["escalated_at"] = _now()
    await audit("#13", "争议转人工", dispute["task_id"], "楼长/平台（人）")
    return {"ok": True, "dispute": dispute, "action": "转人工仲裁，楼长介入"}


@router.get("/api/settle/bills")
async def settle_bills(account: str = "", days: int = 7):
    """账单列表 + LLM 智能解读。"""
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    filtered = [
        b for b in _BILLS
        if b["ts"] >= cutoff and (not account or b["account"] == account)
    ]
    analysis = await analyze_bills(filtered, account=account or "全部",
                                    period=f"最近{days}天")
    return {"ok": True, "bills": filtered, "analysis": analysis,
            "count": len(filtered), "days": days}


@router.post("/api/settle/bills/analyze")
async def settle_bills_analyze(body: dict):
    """手动触发 LLM 账单解读。body: account?, days?"""
    account = str(body.get("account", ""))
    days = int(body.get("days", 7))
    res = await settle_bills(account=account, days=days)
    return {"ok": True, **res}


@router.get("/api/settle/escrow/{task_id}")
async def settle_escrow(task_id: str):
    escrow = _ESCROWS.get(task_id)
    if not escrow:
        raise HTTPException(404, "担保记录不存在")
    return {"ok": True, "escrow": escrow}


@router.get("/api/settle/config")
async def settle_config():
    return {"ok": True, "config": SETTLE_CONFIG,
            "stats": {
                "escrows": len(_ESCROWS),
                "active_disputes": sum(1 for d in _DISPUTES.values() if d["status"] == "mediating"),
                "bill_count": len(_BILLS),
                "frozen_total": sum(e["fee"] for e in _ESCROWS.values() if e["status"] == "frozen"),
            }}


@router.post("/api/settle/config")
async def settle_config_update(body: dict):
    """更新限额。body: single_limit?, daily_limit?, risk_enabled? 等"""
    for k in ("single_limit", "daily_limit"):
        if k in body:
            v = int(body[k])
            if v <= 0 or v > 10000:
                raise HTTPException(400, f"{k} 范围 1-10000")
            SETTLE_CONFIG[k] = v
    for k in ("risk_enabled", "note_auto", "mediation_enabled"):
        if k in body:
            SETTLE_CONFIG[k] = bool(body[k])
    await audit("#13", "结算配置更新",
                f"限额 ¥{SETTLE_CONFIG['single_limit']}/笔 ¥{SETTLE_CONFIG['daily_limit']}/天", "平台管理员（人）")
    return {"ok": True, "config": SETTLE_CONFIG}


# ──────────────────────────────────────────────────────────────────
# 一键验收
# ──────────────────────────────────────────────────────────────────
@router.post("/api/settle/validate")
async def settle_validate():
    """官方验收标准逐条跑：冻结/放款/退回/争议 + 账目对得上 + 限额可设。"""
    results = []

    # 清理遗留数据（仅验收用）
    test_task_ids = [t for t in _ESCROWS if t.startswith("VALIDATE-")]
    for tid in test_task_ids:
        del _ESCROWS[tid]

    def record(name: str, ok: bool, detail: str = ""):
        results.append({"test": name, "pass": ok, "detail": detail})

    # ① 冻结
    try:
        freeze = await settle_freeze({
            "task_id": "VALIDATE-T1", "fee": 8, "owner": "验收A",
            "worker": "验收B", "item": "热干面1碗", "deliver_to": "3栋",
        })
        record("冻结", freeze.get("ok", False),
               f"¥{freeze.get('escrow', {}).get('fee', 0)} 状态{freeze.get('escrow', {}).get('status', '')} 风控{freeze.get('risk', {}).get('level', '')}")
    except Exception as e:
        record("冻结", False, str(e)[:80])

    # ② 放款
    try:
        rel = await settle_release({"task_id": "VALIDATE-T1"})
        record("放款", rel.get("ok", False),
               f"状态{rel.get('escrow', {}).get('status', '')}")
    except Exception as e:
        record("放款", False, str(e)[:80])

    # ③ 冻结 → 退款
    try:
        await settle_freeze({
            "task_id": "VALIDATE-T2", "fee": 5, "owner": "验收A",
            "worker": "验收B", "item": "取快递", "deliver_to": "2栋",
        })
        ref = await settle_refund({"task_id": "VALIDATE-T2", "reason": "协商取消"})
        record("退款", ref.get("ok", False),
               f"退款¥{ref.get('refunded', 0)} 状态{ref.get('escrow', {}).get('status', '')}")
    except Exception as e:
        record("退款", False, str(e)[:80])

    # ④ 争议 + AI 调解
    try:
        await settle_freeze({
            "task_id": "VALIDATE-T3", "fee": 10, "owner": "验收A",
            "worker": "验收B", "item": "代买饮料", "deliver_to": "1栋",
        })
        disp = await settle_dispute({
            "task_id": "VALIDATE-T3", "initiator": "验收A",
            "dispute_type": "延迟", "description": "约定12点送达，12:40才到",
        })
        med = disp.get("dispute", {}).get("mediation", {})
        record("争议+AI调解", disp.get("ok", False),
               f"建议¥{med.get('recommended_amount', 0)} 来源{med.get('source', '')} 置信度{med.get('confidence', '')}")
    except Exception as e:
        record("争议+AI调解", False, str(e)[:80])

    # ⑤ 账目对得上（流水 = 冻结+放款+退款 一一对应）
    try:
        # 冻结 N 笔 + 放款 M 笔 + 退款 R 笔，流水方向要匹配
        bills_ok = True
        for tid in ("VALIDATE-T1", "VALIDATE-T2", "VALIDATE-T3"):
            esc = _ESCROWS.get(tid)
            if not esc:
                continue
            # 查流水
            related = [b for b in _BILLS if b.get("task_id") == tid]
            # 至少有一条冻结流水
            has_freeze = any(b["direction"] == "freeze" for b in related)
            has_unfreeze = any(b["direction"] == "unfreeze" for b in related)
            has_income = any(b["direction"] == "income" for b in related)
            if esc["status"] == "released":
                if not has_freeze or not has_unfreeze or not has_income:
                    bills_ok = False
            elif esc["status"] == "refunded":
                if not has_freeze or not has_unfreeze:
                    bills_ok = False
        record("账目流水对得上", bills_ok,
               f"3条担保状态={[e['status'] for e in _ESCROWS.values() if e['task_id'].startswith('VALIDATE')]}")
    except Exception as e:
        record("账目流水对得上", False, str(e)[:80])

    # ⑥ 限额可设
    try:
        old = SETTLE_CONFIG["single_limit"]
        res = await settle_config_update({"single_limit": 88, "daily_limit": 333})
        record("限额可设", SETTLE_CONFIG["single_limit"] == 88 and SETTLE_CONFIG["daily_limit"] == 333,
               f"single={SETTLE_CONFIG['single_limit']} daily={SETTLE_CONFIG['daily_limit']}")
        # 还原
        await settle_config_update({"single_limit": old, "daily_limit": 200})
    except Exception as e:
        record("限额可设", False, str(e)[:80])

    # ⑦ 风控超限拦截
    try:
        blocked = False
        try:
            await settle_freeze({
                "task_id": "VALIDATE-T4", "fee": SETTLE_CONFIG["single_limit"] + 999,
                "owner": "验收A", "worker": "验收B", "item": "超限测试",
            })
        except HTTPException as e:
            if e.status_code == 422:
                blocked = True
        record("超限自动拦截", blocked, f"限额={SETTLE_CONFIG['single_limit']}")
    except Exception as e:
        record("超限自动拦截", False, str(e)[:80])

    # ⑧ 智能备注生成
    try:
        note = await smart_note(item="热干面1碗", deliver_to="3栋", fee=8,
                                 owner="验收A", worker="验收B")
        record("智能备注", bool(note.get("note")),
               f"备注[{note.get('note', '')}] 类型[{note.get('trade_type', '')}] 来源[{note.get('source', '')}]")
    except Exception as e:
        record("智能备注", False, str(e)[:80])

    # ⑨ LLM 账单解读
    try:
        res = await settle_bills(account="验收A", days=30)
        anl = res.get("analysis", {})
        record("账单智能解读", bool(anl.get("summary")),
               f"来源[{anl.get('source', '')}] 总结[{str(anl.get('summary', ''))[:40]}]")
    except Exception as e:
        record("账单智能解读", False, str(e)[:80])

    pass_count = sum(1 for r in results if r["pass"])
    total = len(results)

    # 清理验收遗留
    for tid in list(_ESCROWS.keys()):
        if tid.startswith("VALIDATE-"):
            del _ESCROWS[tid]

    await audit("#13", "一键验收", f"{pass_count}/{total} 通过", "平台验收（人）")
    return {
        "ok": True, "pass": pass_count == total,
        "pass_count": pass_count, "total": total,
        "results": results,
        "summary": f"{pass_count}/{total} 通过",
    }


# ──────────────────────────────────────────────────────────────────
# 前端工作台入口
# ──────────────────────────────────────────────────────────────────
_ROOT = Path(__file__).resolve().parent.parent.parent
_SETTLE_FRONTEND = _ROOT / "empire" / "frontend" / "settle" / "index.html"


@router.get("/settle", response_class=HTMLResponse)
async def settle_page():
    if not _SETTLE_FRONTEND.exists():
        raise HTTPException(503, "前端页面未部署")
    return FileResponse(str(_SETTLE_FRONTEND), media_type="text/html; charset=utf-8")
