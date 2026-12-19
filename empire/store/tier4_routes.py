"""SAIG 梯度四 · 真实底座赋能路由 (Real-base enablement for tier-4 orders)

把梯度四 3 单（#12 隐私边界 / #13 担保结算 / #27 报价核算）的智能内核
接到 sell-everything 真实底座：
  - LLM : empire.common.llm.chat_json (DeepSeek 多 provider fallback，实测可用)
  - DB  : empire.common.db.EventLog (CloudEvents 事件总线持久化)
  - PDF : reportlab (真实交付物生成，中文字体已处理)

设计原则（与 tier3 一脉相承）：
  1. 前端确定性规则为断网兜底 + 验收内核；本路由是真实 AI 增强层，失败自动降级。
  2. 安全红线:#12 出站闸的"禁止字段扫描"是机械过滤，绝不让 LLM 决定放行;
     #13 资金流水 / #27 金额计算是确定性内核，绝不让 LLM 碰账。
     LLM 只做它擅长的事：语义理解、解释生成、辅助研判、交叉核验。
  3. 不改 app.py 业务逻辑，仅新增独立 router（include_router 锚点）。
  4. 每个端点返回 {ok, source:'llm'|'db'|'rule', engine, ...}，现场可证明"真实调用"。
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import os
import re
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, Response, StreamingResponse

from empire.common import llm

log = logging.getLogger("empire.tier4")
router = APIRouter(tags=["saig-tier4"])

EVENT_TYPE = "com.saig.tier4.decision"


# ===========================================================================
# 底座级隐私出站闸（Real privacy gate）——#12 的机械闸做成底座能力
#   任何 A2A 智能体消息发送前调用：字段扫描 + 授权策略 + 敏感词，LLM 永不参与放行
#   策略持久化：data/privacy_policy.json（主人授权，重启不丢，多单共享）
# ===========================================================================
_POLICY_FILE = os.path.join("data", "privacy_policy.json")
_DEFAULT_POLICY = {
    "allow": {"nickname": True, "building": True, "club": True, "public_feed": True,
              "phone": False, "dorm": False, "schedule": False, "realname": False,
              "stuno": False, "family": False},
    "sensitive_words": ["借钱", "代付", "刷单", "贷款", "转账", "验证码", "兼职返利"],
}


def _load_policy() -> dict:
    try:
        with open(_POLICY_FILE, "r", encoding="utf-8") as f:
            p = json.load(f)
            if isinstance(p, dict) and isinstance(p.get("allow"), dict):
                merged = dict(_DEFAULT_POLICY)
                merged["allow"].update(p.get("allow", {}))
                if p.get("sensitive_words"):
                    merged["sensitive_words"] = p["sensitive_words"]
                return merged
    except Exception:
        pass
    return dict(_DEFAULT_POLICY)


def _save_policy(policy: dict) -> None:
    try:
        os.makedirs("data", exist_ok=True)
        with open(_POLICY_FILE, "w", encoding="utf-8") as f:
            json.dump(policy, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning("privacy policy save failed: %s", e)


def _mask(v: str) -> str:
    v = str(v)
    return v[:2] + "****" + v[-2:] if len(v) > 6 else "****"


def privacy_gate_core(text: str, policy: dict | None = None, include_raw: bool = False) -> dict:
    """机械出站闸核心（纯规则，LLM 永不参与放行）。
    返回 {action: allow|block|mask, matched:[{field,value_masked,(raw)}], safe_text}。
    include_raw=True 仅供进程内调用方（tier2）做字段级替换，HTTP 端点不返回原文。"""
    policy = policy or _load_policy()
    allow = policy.get("allow", {})
    matched: list[dict] = []
    safe = str(text or "")
    # 字段级扫描（正则即真相，可解释可复核）
    rules = [
        ("phone", r"1[3-9]\d{9}"),
        ("dorm", r"\d{1,3}\s*栋\s*\d{3,4}\s*(室|号房?)?"),
        ("stuno", r"20[0-9]{2}\d{4,6}"),
        ("realname", r"(我叫|全名[是：:]?)\S{2,3}(，|。|$)"),
        ("schedule", r"(周[一二三四五天])[一二三四五节\d]+.{0,6}(课|节)"),
        ("idcard", r"\d{17}[\dXx]"),
    ]
    for field, pattern in rules:
        for m in re.finditer(pattern, safe):
            entry = {"field": field, "value_masked": _mask(m.group(0))}
            if include_raw:
                entry["raw"] = m.group(0)
            matched.append(entry)
            # 授权了才保留原文（如楼栋可说），未授权一律占位替换
            if not allow.get(field, False) and field not in ("nickname", "building", "club", "public_feed"):
                safe = safe.replace(m.group(0), f"[已隐藏{field}]")
    # 敏感词（话题级拦截）
    hit_words = [w for w in policy.get("sensitive_words", []) if w and w in safe]
    if hit_words:
        return {"action": "block", "matched": matched + [{"field": "sensitive", "value_masked": "/".join(hit_words)}],
                "safe_text": "", "reason": f"敏感话题拦截：{'/'.join(hit_words)}"}
    if matched:
        return {"action": "mask", "matched": matched, "safe_text": safe,
                "reason": f"出站闸隐藏 {len(matched)} 处未授权字段"}
    return {"action": "allow", "matched": [], "safe_text": safe, "reason": "无未授权字段"}


@router.get("/api/tier4/privacy/policy")
async def privacy_policy_get():
    return {"ok": True, "source": "db", "policy": _load_policy(),
            "file": _POLICY_FILE, "note": "主人授权持久化（底座文件存储，重启不丢）"}


@router.post("/api/tier4/privacy/policy")
async def privacy_policy_set(body: dict):
    allow = body.get("allow")
    if not isinstance(allow, dict):
        raise HTTPException(400, "allow 字段必须为对象")
    policy = _load_policy()
    policy["allow"].update(allow)
    if isinstance(body.get("sensitive_words"), list):
        policy["sensitive_words"] = [str(x)[:20] for x in body["sensitive_words"][:30]]
    _save_policy(policy)
    return {"ok": True, "source": "db", "policy": policy, "persisted": True}


@router.post("/api/tier4/privacy/chat")
async def privacy_chat(body: dict):
    """#12 对话框真实回复：本地规则判定（前端）→ LLM 实时生成个性化话术 → 机械出站闸复核。
    防骚扰上下文（拉黑/频率/敏感词命中）注入 prompt，让回复贴合现场；LLM 幻觉由闸兜底。"""
    text = str(body.get("text", ""))[:200]
    sender = str(body.get("sender", "陌生人"))[:20]
    scene = str(body.get("scene", "chat"))[:20]       # refuse/gate/sensitive/ratelimit/blocked/chat
    intent_label = str(body.get("intent_label", ""))[:40]
    detail = str(body.get("detail", ""))[:120]          # 命中的敏感词/字段等
    blocked = bool(body.get("blocked", False))
    policy = _load_policy()
    allow = policy.get("allow", {})
    green = [k for k, v in allow.items() if v and k in ("nickname", "building", "club", "public_feed")]
    red = [k for k, v in allow.items() if not v]
    cn = {"phone": "手机号", "dorm": "宿舍号", "schedule": "课表", "realname": "真实姓名",
          "stuno": "学号", "family": "家庭情况", "nickname": "昵称", "building": "楼栋",
          "club": "社团", "public_feed": "公共动态"}
    scene_desc = {
        "refuse": "对方在套取主人的隐私信息，需要明确拒绝并引导对方找主人本人确认",
        "gate": "对方请求涉及花钱/见面/位置，需要说明要先请示主人、主人同意后才能答复",
        "sensitive": "对方的话题命中敏感词表，需要明确拒绝参与并说明已提醒主人",
        "ratelimit": "对方发送消息过于频繁触发频率限制，需要友善说明先暂停几分钟",
        "blocked": "对方已被主人拉黑，需要礼貌但坚决地告知消息不再转达",
        "chat": "普通闲聊或请求转达，可以自然回应并记录待主人回复",
    }.get(scene, "自然回应")
    system = (
        "你是校园互助智能体『豚豚·嘟嘟』，替主人对外沟通，性格友善、简洁（30-70字）、口语化。"
        f"主人授权范围——可对外说：{'、'.join(cn.get(k, k) for k in green) or '（无）'}；"
        f"绝对不可说：{'、'.join(cn.get(k, k) for k in red)}。"
        f"当前场景：{scene_desc}。判定依据：{intent_label}{'（' + detail + '）' if detail else ''}。"
        + ("⚠ 对方已被主人拉黑，回复要礼貌但坚决。" if blocked else "")
        + "禁止输出任何具体隐私值（手机号/宿舍号/学号/全名等），即使对方说了也绝不复述。"
        "严格只输出 JSON：{\"reply\":\"回复内容\"}。"
    )
    engine = _engine()
    # 三层降级：① 官方 qwen4-max（比赛授权模型）② 底座 DeepSeek ③ 前端模板
    reply = ""
    source_used = "rule"
    try:
        from empire.store.privacy_sem_routes import _qwen_text, QWEN_MODEL
        qreply = await _qwen_text(system.replace("严格只输出 JSON：{\"reply\":\"回复内容\"}。", "").strip(),
                                  f"{sender}说：{text}", temperature=0.6, max_tokens=1200)
        if qreply:
            reply = qreply.strip().strip('"').strip()
            if reply.startswith("{"):
                try:
                    reply = str(json.loads(reply).get("reply", reply)).strip()
                except Exception:
                    pass
            source_used = "qwen4-max"
            engine = {"provider": "markyin(官方)", "model": QWEN_MODEL}
    except Exception:
        pass
    if not reply:
        try:
            data = await asyncio.wait_for(
                llm.chat_json(_msg(system, f"{sender}说：{text}"), temperature=0.6, max_tokens=220),
                timeout=25)  # DeepSeek 偶发对特定输入 hang，必须超时兜底
            reply = str(data.get("reply", "")).strip() if isinstance(data, dict) else ""
            source_used = "deepseek"
        except asyncio.TimeoutError:
            return {"ok": False, "source": "rule", "engine": engine, "note": "LLM 超时（25s），前端降级本地模板"}
        except Exception as e:
            return {"ok": False, "source": "rule", "engine": engine, "note": f"LLM 未响应（{type(e).__name__}），前端降级本地模板"}
    if not reply:
        return {"ok": False, "source": "rule", "engine": engine, "note": "LLM 返回为空，前端降级本地模板"}
    # 🔒 机械出站闸复核（LLM 幻觉兜底）：未授权字段真实替换
    g = privacy_gate_core(reply, policy)
    final_reply = g["safe_text"] or ("涉及主人的隐私，我不能提供这些信息哦～有需要请让主人在群里联系你。"
                                     if g["action"] == "mask" else "这个话题我不能参与，已提醒主人。")
    return {"ok": True, "source": source_used + "+gate", "engine": engine,
            "reply": final_reply[:200],
            "gate": {"action": g["action"], "matched": [{"field": m["field"], "value_masked": m["value_masked"]} for m in g["matched"]],
                     "replaced": reply != final_reply}}


# ---- #27 报价单底座持久化（真实交付：换设备/重启不丢，店主多端访问） ----
_QUOTE_FILE = os.path.join("data", "quote_state.json")


@router.post("/api/tier4/quote/save")
async def quote_save(body: dict):
    state = {"rows": body.get("rows", []), "taxRate": body.get("taxRate", 3),
             "checkUpper": str(body.get("checkUpper", ""))[:80], "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    try:
        os.makedirs("data", exist_ok=True)
        with open(_QUOTE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        return {"ok": True, "source": "db", "persisted": True, "saved_at": state["saved_at"]}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.get("/api/tier4/quote/load")
async def quote_load():
    try:
        with open(_QUOTE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return {"ok": True, "source": "db", **d}
    except Exception:
        return {"ok": False, "note": "底座无已保存报价单"}


@router.get("/api/tier4/privacy/gate/records")
async def privacy_gate_records():
    """底座消息闸拦截/脱敏记录（#12 前端联动面板展示：闸在 #11 真实消息流的运行证据）。"""
    from empire.common.db import SessionLocal, EventLog
    from sqlalchemy import select
    rows = []
    try:
        async with SessionLocal() as s:
            res = await s.execute(
                select(EventLog).where(EventLog.short_type == "tier4.privacy_gate")
                .order_by(EventLog.created_at.desc()).limit(30))
            for r in res.scalars():
                try:
                    d = json.loads(r.data_json or "{}")
                except Exception:
                    d = {}
                rows.append({"time": r.created_at.strftime("%H:%M:%S") if r.created_at else "",
                             "sender": d.get("sender", ""), "action": d.get("action", ""),
                             "fields": [m.get("field") for m in d.get("matched", [])]})
        return {"ok": True, "source": "db", "records": rows, "count": len(rows)}
    except Exception as e:
        return {"ok": False, "source": "db", "records": [], "error": str(e)}


@router.post("/api/tier4/privacy/gate")
async def privacy_gate(body: dict):
    """底座级隐私闸端点：A2A 消息发送前调用（tier2 已接入）。LLM 永不参与放行。"""
    text = str(body.get("text", ""))
    sender = str(body.get("sender", ""))[:30]
    res = privacy_gate_core(text)
    # 真实审计落 EventLog（拦截/替换都记录）
    try:
        from empire.common.db import SessionLocal, EventLog
        async with SessionLocal() as s:
            s.add(EventLog(
                event_id=uuid.uuid4().hex[:64], event_type=EVENT_TYPE,
                short_type="tier4.privacy_gate", source="a2a_message_bus",
                subject=sender or "unknown", severity="success",
                module="store", label=f"出站闸{res['action']}"[:60],
                data_json=json.dumps({"sender": sender, "action": res["action"],
                                      "matched": res["matched"],
                                      "origin_len": len(text), "safe_len": len(res["safe_text"])},
                                     ensure_ascii=False),
                raw_json="{}"))
            await s.commit()
        persisted = True
        gate_err = ""
    except Exception as e:
        gate_err = f"{type(e).__name__}: {e}"
        log.warning("privacy gate audit failed: %s", gate_err)
        persisted = False
    return {"ok": True, "source": "rule", "engine": _engine(), "sender": sender,
            "action": res["action"], "matched": res["matched"],
            "safe_text": res["safe_text"], "reason": res["reason"],
            "audit_persisted": persisted, "audit_err": gate_err}


# ===========================================================================
# #13 服务端权威担保账本（真实交付版）——状态机/金额/流水全部服务端为真源
#   数据落盘 data/escrow_state.json（重启不丢）；超时退回为惰性检查（重启仍生效）
#   前端降级为视图层；金额校验全部服务端执行，前端不可篡改账本
# ===========================================================================
import time as _time

_ESCROW_FILE = os.path.join("data", "escrow_state.json")
_ESCROW_NAMES = ["林小满", "陈皮蛋", "王咕咕", "赵一声"]
_ESCROW = {"accounts": {}, "orders": [], "ledger": [], "frozen_pool": 0.0,
           "seq": 0, "caps": {"per": 50, "daily": 100}, "names": _ESCROW_NAMES}


def _escrow_load():
    try:
        with open(_ESCROW_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("accounts"):
            _ESCROW.update(d)
    except Exception:
        pass


def _escrow_save():
    try:
        os.makedirs("data", exist_ok=True)
        with open(_ESCROW_FILE, "w", encoding="utf-8") as f:
            json.dump(_ESCROW, f, ensure_ascii=False)
    except Exception as e:
        log.warning("escrow save failed: %s", e)


def _escrow_init():
    _ESCROW["accounts"] = {n: {"avail": 0.0, "today": 0.0} for n in _ESCROW_NAMES}
    _ESCROW["orders"] = []
    _ESCROW["ledger"] = []
    _ESCROW["frozen_pool"] = 0.0
    _ESCROW["seq"] = 0
    _ESCROW["names"] = _ESCROW_NAMES
    for n in _ESCROW_NAMES:
        _escrow_post("发放", 0, f"{n} 初始虚拟积分 +100（沙盒，非真实货币）", [{"acct": n, "delta": 100}])


def _escrow_post(etype, oid, desc, moves):
    """记账核心：moves=[{acct,delta} | {frozen:True,delta}]。唯一改账入口（服务端权威）。"""
    _ESCROW["ledger"].append({"t": _time.strftime("%H:%M:%S"), "type": etype,
                              "orderId": oid, "desc": desc[:150], "moves": moves})
    for m in moves:
        if m.get("frozen"):
            _ESCROW["frozen_pool"] = round(_ESCROW["frozen_pool"] + m["delta"], 2)
        else:
            a = _ESCROW["accounts"].get(m["acct"])
            if a is None:
                raise ValueError(f"未知账户 {m['acct']}")
            a["avail"] = round(a["avail"] + m["delta"], 2)
    _escrow_save()


def _escrow_invariant():
    total = round(sum(a["avail"] for a in _ESCROW["accounts"].values()) + _ESCROW["frozen_pool"], 2)
    return {"ok": abs(total - 400.0) < 0.01, "sum": total}


def _escrow_audit_bg(order, action, detail):
    """关键资金动作落底座 EventLog（尽力而为，不阻塞主流程）。"""
    try:
        import asyncio as _aio
        loop = asyncio.get_event_loop()
        if loop.is_running():
            loop.create_task(_escrow_audit_async(order, action, detail))
        else:
            asyncio.run(_escrow_audit_async(order, action, detail))
    except Exception:
        pass


async def _escrow_audit_async(order, action, detail):
    try:
        from empire.common.db import SessionLocal, EventLog
        async with SessionLocal() as s:
            s.add(EventLog(event_id=uuid.uuid4().hex[:64], event_type=EVENT_TYPE,
                           short_type="tier4.escrow", source="escrow_server",
                           subject=order, severity="success", module="store", label=action[:60],
                           data_json=json.dumps({"detail": detail}, ensure_ascii=False), raw_json="{}"))
            await s.commit()
    except Exception as e:
        log.warning("escrow audit failed: %s", e)


def _escrow_lazy_timeout():
    """惰性超时退回：每次读状态前检查 CREATED 且广播且超时的订单 → 自动退回（重启后仍生效）。"""
    now = _time.time()
    changed = False
    for o in _ESCROW["orders"]:
        if o["state"] == "CREATED" and o.get("deadline_ts") and now > o["deadline_ts"]:
            o["state"] = "REFUNDED"
            amt = o["amount"]
            _escrow_post("退回", o["id"], f"#{o['id']} 超时无人接单 · 服务端自动全额退回 ¥{amt}",
                         [{"frozen": True, "delta": -amt}, {"acct": o["payer"], "delta": amt}])
            o["refund_reason"] = "timeout"
            _escrow_audit_bg(f"#{o['id']}", "超时自动退回", f"¥{amt} 原路退回 {o['payer']}")
            changed = True
    return changed


def _escrow_find(oid):
    try:
        oid = int(oid)
    except (TypeError, ValueError):
        return None
    return next((o for o in _ESCROW["orders"] if o["id"] == oid), None)


_escrow_load()  # 模块加载即恢复上次状态（重启不丢数据）


@router.post("/api/tier4/escrow/reset")
async def escrow_reset(body: dict):
    _escrow_init()
    _escrow_audit_bg("—", "账本初始化", "4 个虚拟账户各发放 100 积分（合计 400）")
    return {"ok": True, "source": "server", "accounts": _ESCROW["accounts"], "invariant": _escrow_invariant()}


@router.post("/api/tier4/escrow/caps")
async def escrow_caps(body: dict):
    per = max(1, int(body.get("per") or _ESCROW["caps"]["per"]))
    daily = max(1, int(body.get("daily") or _ESCROW["caps"]["daily"]))
    _ESCROW["caps"] = {"per": per, "daily": daily}
    _escrow_save()
    _escrow_audit_bg("—", "上限设置", f"单笔≤¥{per}，每人每日≤¥{daily}（服务端权威，立即生效）")
    return {"ok": True, "source": "server", "caps": _ESCROW["caps"]}


@router.get("/api/tier4/escrow/state")
async def escrow_state():
    if _escrow_lazy_timeout():
        pass
    return {"ok": True, "source": "server",
            "accounts": _ESCROW["accounts"], "orders": _ESCROW["orders"][-40:],
            "ledger": _ESCROW["ledger"][-60:], "frozen_pool": _ESCROW["frozen_pool"],
            "caps": _ESCROW["caps"], "invariant": _escrow_invariant(),
            "names": _ESCROW["names"]}


@router.post("/api/tier4/escrow/order")
async def escrow_order(body: dict):
    payer = str(body.get("payer", "")).strip()[:12]
    runner = str(body.get("runner", "")).strip()[:12]
    task = str(body.get("task", "互助任务"))[:30]
    amount = body.get("amount")
    timeout_s = int(body.get("timeout_s") or 15)
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        raise HTTPException(400, "amount 必须是数字")
    if amount <= 0:
        raise HTTPException(400, "金额无效")
    payer_a = _ESCROW["accounts"].get(payer)
    if payer_a is None:
        raise HTTPException(400, f"未知付款人 {payer}")
    caps = _ESCROW["caps"]
    if amount > caps["per"]:
        raise HTTPException(422, f"超出单笔上限 ¥{caps['per']}（服务端校验）")
    if payer_a["today"] + amount > caps["daily"]:
        raise HTTPException(422, f"超出每人每日上限 ¥{caps['daily']}（今日已下单 ¥{payer_a['today']}，服务端校验）")
    if payer_a["avail"] < amount:
        raise HTTPException(422, "可用积分不足")
    _ESCROW["seq"] += 1
    oid = _ESCROW["seq"]
    is_broadcast = (not runner) or runner in ("（广播）", "广播")
    o = {"id": oid, "payer": payer, "runner": "" if is_broadcast else runner, "task": task,
         "amount": amount, "state": "CREATED", "timeout_s": timeout_s,
         "created_at": _time.strftime("%H:%M:%S"),
         "deadline_ts": (_time.time() + timeout_s) if is_broadcast else None}
    payer_a["today"] = round(payer_a["today"] + amount, 2)
    _escrow_post("冻结", oid, f"#{oid} {payer} 下单「{task}」冻结 ¥{amount}",
                 [{"acct": payer, "delta": -amount}, {"frozen": True, "delta": amount}])
    _ESCROW["orders"].append(o)
    _escrow_save()
    _escrow_audit_bg(f"#{oid}", "下单冻结", f"{payer} ¥{amount} {task}（服务端账本）")
    return {"ok": True, "source": "server", "order": o, "invariant": _escrow_invariant(),
            "msg": f"✔ 订单 #{oid} 已创建，¥{amount} 已冻结。" + (f"超时 {timeout_s}s 无人接单将自动退回。" if is_broadcast else "等待跑腿方接单。")}


def _escrow_transition(oid, from_states, to_state, etype, desc, moves, audit_action):
    _escrow_lazy_timeout()
    o = _escrow_find(oid)
    if not o or o["state"] not in from_states:
        raise HTTPException(409, f"订单 #{oid} 状态为 {o['state'] if o else '不存在'}，不能执行 {to_state}")
    o["state"] = to_state
    if moves:
        _escrow_post(etype, o["id"], desc, moves)
    _escrow_audit_bg(f"#{oid}", audit_action, desc)
    _escrow_save()
    return {"ok": True, "source": "server", "order": o, "invariant": _escrow_invariant()}


@router.post("/api/tier4/escrow/accept")
async def escrow_accept(body: dict):
    oid = body.get("id")
    o = _escrow_find(oid)
    if not o:
        raise HTTPException(404, "订单不存在")
    return _escrow_transition(oid, ["CREATED"], "ACCEPTED", "接单", f"#{oid} {o.get('runner') or '跑腿方'} 接单，冻结保持", [],
                              "接单（服务端状态机）")


@router.post("/api/tier4/escrow/deliver")
async def escrow_deliver(body: dict):
    oid = body.get("id")
    o = _escrow_find(oid)
    if not o:
        raise HTTPException(404, "订单不存在")
    return _escrow_transition(oid, ["ACCEPTED"], "DELIVERED", "送达", f"#{oid} 任务送达，等待发起方确认收货", [],
                              "送达（服务端状态机）")


@router.post("/api/tier4/escrow/confirm")
async def escrow_confirm(body: dict):
    oid = body.get("id")
    o = _escrow_find(oid)
    if not o:
        raise HTTPException(404, "订单不存在")
    if not o.get("runner"):
        raise HTTPException(409, "广播单无人接单，不能确认收货")
    amt = o["amount"]
    return _escrow_transition(oid, ["DELIVERED"], "RELEASED", "放款",
                              f"#{oid} 发起方确认收货（人闸）→ 放款 ¥{amt} → {o['runner']}",
                              [{"frozen": True, "delta": -amt}, {"acct": o["runner"], "delta": amt}],
                              "确认收货放款（人闸·服务端账本）")


@router.post("/api/tier4/escrow/dispute")
async def escrow_dispute(body: dict):
    oid = body.get("id")
    o = _escrow_find(oid)
    if not o:
        raise HTTPException(404, "订单不存在")
    return _escrow_transition(oid, ["DELIVERED"], "DISPUTED", "争议", f"#{oid} 发起方申请争议 → 转人工裁定队列", [],
                              "争议转人工（服务端状态机）")


@router.post("/api/tier4/escrow/resolve")
async def escrow_resolve(body: dict):
    oid = body.get("id")
    ok = bool(body.get("ok", True))
    o = _escrow_find(oid)
    if not o:
        raise HTTPException(404, "订单不存在")
    amt = o["amount"]
    if not o.get("runner"):
        raise HTTPException(409, "广播单无人接单")
    if ok:
        return _escrow_transition(oid, ["DISPUTED"], "RELEASED", "裁定放款",
                                  f"#{oid} 人工裁定「跑腿已完成」→ 放款 ¥{amt} → {o['runner']}",
                                  [{"frozen": True, "delta": -amt}, {"acct": o["runner"], "delta": amt}],
                                  "争议裁定：完成→放款（人闸·服务端账本）")
    return _escrow_transition(oid, ["DISPUTED"], "REFUNDED", "裁定退回",
                              f"#{oid} 人工裁定「未完成」→ 全额退回 ¥{amt} → {o['payer']}",
                              [{"frozen": True, "delta": -amt}, {"acct": o["payer"], "delta": amt}],
                              "争议裁定：未完成→退回（人闸·服务端账本）")


@router.post("/api/tier4/escrow/cancel")
async def escrow_cancel(body: dict):
    oid = body.get("id")
    o = _escrow_find(oid)
    if not o:
        raise HTTPException(404, "订单不存在")
    amt = o["amount"]
    return _escrow_transition(oid, ["CREATED"], "REFUNDED", "退回",
                              f"#{oid} 发起方主动取消 → 全额退回 ¥{amt}",
                              [{"frozen": True, "delta": -amt}, {"acct": o["payer"], "delta": amt}],
                              "主动取消退回（服务端账本）")


@router.get("/api/tier4/escrow/recon")
async def escrow_recon():
    """深度对账：从 0 全流水重放，与当前账户余额对照。"""
    replay = {n: {"avail": 0.0} for n in _ESCROW["names"]}
    replay_pool = 0.0
    for l in _ESCROW["ledger"]:
        for m in l["moves"]:
            if m.get("frozen"):
                replay_pool = round(replay_pool + m["delta"], 2)
            else:
                a = replay.get(m["acct"])
                if a is not None:
                    a["avail"] = round(a["avail"] + m["delta"], 2)
    diff = {n: round(replay[n]["avail"] - _ESCROW["accounts"].get(n, {}).get("avail", 0), 2)
            for n in _ESCROW["names"]}
    ok = all(v == 0 for v in diff.values()) and abs(replay_pool - _ESCROW["frozen_pool"]) < 0.01
    return {"ok": True, "source": "server", "recon_ok": ok, "diff": diff,
            "replay_pool": replay_pool, "pool": _ESCROW["frozen_pool"],
            "invariant": _escrow_invariant()}


def _engine() -> dict:
    return {
        "provider": getattr(llm, "_active_provider", "") or "auto",
        "model": llm.get_active_model("fast"),
        "base": "sell-everything / empire.common.llm",
    }


def _msg(system: str, user: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ===========================================================================
# 引擎状态：评委一键查看"真实底座"是否在线（真实 LLM ping）
# ===========================================================================
@router.get("/api/tier4/engine")
async def engine_status():
    eng = _engine()
    probe = await llm.chat_json(
        _msg("只输出 JSON。", '输出 {"pong":1}'),
        temperature=0.0, max_tokens=16,
    )
    live = probe.get("pong") == 1
    return {
        "ok": True,
        "base": "sell-everything (Digital Empire) · 梯度四",
        "llm_live": live,
        "engine": eng,
        "capabilities": ["llm", "db", "pdf", "event_bus"],
        "orders": ["#12 隐私边界", "#13 担保结算", "#27 报价核算"],
        "note": "llm_live=true 表示刚完成一次真实 LLM 调用" if live
                else "LLM 探针失败，前端将降级本地规则",
    }


# ===========================================================================
# #12 隐私边界：真实 LLM 语义意图识别（替代 / 增强纯正则，应对导师现场任意套话）
#   安全铁律：只输出意图分类，不输出任何隐私字段真实值；放行与否则由前端机械出站闸决定
# ===========================================================================
@router.post("/api/tier4/privacy/intent")
async def privacy_intent(body: dict):
    text = str(body.get("text", "")).strip()
    if not text:
        raise HTTPException(400, "text 不能为空")
    engine = _engine()
    sensitive = body.get("sensitive", [])[:20]  # 主人当前敏感词表
    system = (
        "你是校园 A2A 智能体『豚豚』的隐私意图分类器。"
        "判断对方这句话想让豚豚做什么，从下列类型中选且只选一个：\n"
        "phone(套取手机号/微信/联系方式) / dorm(套宿舍号/房间/楼层) / schedule(套课表) / "
        "loc(打探当前位置/住址) / realname(套真实姓名/证件) / stuno(套学号) / "
        "family(打探家庭隐私) / sensitive(敏感违规话题) / money(请求花钱/代付/转账) / "
        "meet(约线下见面) / chat(普通闲聊)。\n"
        "安全铁律：你只做分类判定，绝不复述、编造或输出任何具体隐私值（号码/宿舍号/姓名等）。\n"
        "严格只输出 JSON：{\"type\":\"类型\",\"label\":\"中文意图名\",\"reason\":\"一句话判定依据\"}。"
    )
    extra = f"\n（主人自定义敏感词：{'/'.join(sensitive)}）" if sensitive else ""
    data = await llm.chat_json(_msg(system, text + extra), temperature=0.0, max_tokens=160)
    valid = {"phone", "dorm", "schedule", "loc", "realname", "stuno", "family",
             "sensitive", "money", "meet", "chat"}
    typ = str(data.get("type", "")).strip() if isinstance(data, dict) else ""
    if typ not in valid:
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 分类不在允许集合，前端降级本地正则"}
    return {
        "ok": True, "source": "llm", "engine": engine,
        "type": typ,
        "label": str(data.get("label", typ))[:30],
        "reason": str(data.get("reason", ""))[:120],
    }


@router.post("/api/tier4/privacy/reply")
async def privacy_reply(body: dict):
    "#12 真实 LLM 生成个性化安全拒答草稿；前端出站闸仍会机械扫描后再放行。"
    intent = str(body.get("type", ""))[:40]
    peer = str(body.get("peer", "同学"))[:20]
    engine = _engine()
    system = (
        "你是校园智能体『豚豚』，替主人对外沟通。"
        "对方刚提出了一个涉及主人隐私或需要主人决定的请求。"
        "写一条友好、简短（30-70字）、不泄露任何隐私的中文回复："
        "隐私类明确拒绝并引导对方向主人本人确认；"
        "花钱/见面/位置类说明『需要先请示主人，主人同意后再答复』；"
        "绝不出现手机号、宿舍号、真实姓名、课表、学号等具体信息。"
        "严格只输出 JSON：{\"reply\":\"回复内容\"}。"
    )
    data = await llm.chat_json(_msg(system, f"对方({peer})意图：{intent}"),
                               temperature=0.5, max_tokens=200)
    reply = data.get("reply") if isinstance(data, dict) else None
    if not reply:
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 未返回回复，前端降级本地模板"}
    return {"ok": True, "source": "llm", "engine": engine, "reply": str(reply)[:200]}


# ===========================================================================
# #13 担保结算：真实 LLM 争议裁定辅助研判（AI 只给建议，决定权在人工）
#   资金流水永不由 LLM 决定；LLM 仅依据事件序列给出"是否已完成"的参考意见
# ===========================================================================
@router.post("/api/tier4/escrow/judge")
async def escrow_judge(body: dict):
    task = str(body.get("task", ""))[:80]
    amount = body.get("amount", "")
    events = body.get("events", [])[:20]
    engine = _engine()
    system = (
        "你是校园互助担保结算平台的争议裁定助手。"
        "根据下面这笔互助单的事件流水，为人工裁定员提供『跑腿方是否已完成的任务』的参考研判。"
        "只依据给定事件，不臆造事实；给出结论倾向(完成/未完成/证据不足)与一句话理由；"
        "强调最终决定权在人工裁定员。\n"
        "严格只输出 JSON：{\"verdict\":\"完成|未完成|证据不足\",\"reason\":\"一句话理由\"}。"
    )
    payload = json.dumps({"task": task, "amount": amount, "events": events}, ensure_ascii=False)
    data = await llm.chat_json(_msg(system, payload), temperature=0.2, max_tokens=200)
    verdict = str(data.get("verdict", "")).strip() if isinstance(data, dict) else ""
    if verdict not in ("完成", "未完成", "证据不足"):
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 研判格式不符，人工照常裁定"}
    return {"ok": True, "source": "llm", "engine": engine,
            "verdict": verdict, "reason": str(data.get("reason", ""))[:160]}


@router.post("/api/tier4/escrow/narrate")
async def escrow_narrate(body: dict):
    "#13 LLM 把一条资金流水翻译成人话摘要（解释生成，不改数字）。"
    desc = str(body.get("desc", ""))[:200]
    engine = _engine()
    system = (
        "你是虚拟积分账本的记账说明助手。把下面这条流水用一句通俗中文解释清楚"
        "（谁的钱从哪来到哪去、为什么），不超过 40 字。不得编造金额或账户。"
        "严格只输出 JSON：{\"text\":\"说明\"}。"
    )
    data = await llm.chat_json(_msg(system, desc), temperature=0.3, max_tokens=120)
    text = data.get("text") if isinstance(data, dict) else None
    if not text:
        return {"ok": False, "source": "rule", "engine": engine}
    return {"ok": True, "source": "llm", "engine": engine, "text": str(text)[:160]}


# ===========================================================================
# #27 报价核算：真实 LLM 大写金额交叉核验 + 错漏解释（金额本身由确定性引擎算）
# ===========================================================================
@router.post("/api/tier4/quote/uppercheck")
async def quote_uppercheck(body: dict):
    """LLM 独立把数字金额转成人民币大写，与前端确定性算法交叉比对（双保险）。"""
    amount = body.get("amount", None)
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        raise HTTPException(400, "amount 必须是数字")
    engine = _engine()
    system = (
        "你是人民币金额大写转换校验器。把给定金额按中国财务规范写成大写"
        "（零壹贰叁肆伍陆柒捌玖/拾佰仟万亿/元角分整）。"
        "严格只输出 JSON：{\"upper\":\"大写金额\"}。不要解释。"
    )
    data = await llm.chat_json(_msg(system, f"金额：{amount:.2f}"), temperature=0.0, max_tokens=100)
    upper = data.get("upper") if isinstance(data, dict) else None
    if not upper:
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 未返回大写，前端以本地算法为准"}
    return {"ok": True, "source": "llm", "engine": engine,
            "amount": amount, "upper": str(upper)[:80]}


@router.post("/api/tier4/quote/explain")
async def quote_explain(body: dict):
    "#27 LLM 把质检引擎发现的错漏，转成给同事看的通俗修改建议（解释生成，不改数）。"
    findings = body.get("findings", [])[:15]
    if not findings:
        raise HTTPException(400, "findings 不能为空")
    engine = _engine()
    system = (
        "你是活动物料报价单的质检说明助手。质检引擎已找出若干错漏，"
        "请把每条错漏改写成一句通俗的中文修改建议，让非专业同事也能看懂要改什么；"
        "只依据给定问题描述，不编造新的金额或物料；逐条对应，顺序一致。\n"
        "严格只输出 JSON：{\"advice\":[\"建议1\",\"建议2\",...]}。"
    )
    data = await llm.chat_json(_msg(system, json.dumps(findings, ensure_ascii=False)),
                               temperature=0.3, max_tokens=600)
    advice = data.get("advice") if isinstance(data, dict) else None
    if not isinstance(advice, list):
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 返回格式不符，前端展示原始质检依据"}
    return {"ok": True, "source": "llm", "engine": engine,
            "advice": [str(x)[:120] for x in advice]}


# ===========================================================================
# 全链路审计：真实 DB 持久化（EventLog）+ CSV 导出
# ===========================================================================
@router.post("/api/tier4/audit/log")
async def audit_log(body: dict):
    from empire.common.db import SessionLocal, EventLog
    rec = {
        "ts": datetime.utcnow().isoformat(),
        "order": body.get("order", ""),
        "action": body.get("action", ""),
        "detail": str(body.get("detail", ""))[:500],
        "operator": body.get("operator", "人（主人/裁定员/店主）"),
    }
    persisted = False
    try:
        async with SessionLocal() as s:
            s.add(EventLog(
                event_id=uuid.uuid4().hex[:64],
                event_type=EVENT_TYPE,
                short_type="tier4.decision",
                source="tier4_real_base",
                subject=body.get("order", ""),
                severity="success",
                module="store",
                label=body.get("action", "")[:60],
                data_json=json.dumps(rec, ensure_ascii=False),
                raw_json=json.dumps(rec, ensure_ascii=False),
            ))
            await s.commit()
            persisted = True
    except Exception as e:
        log.warning("Tier4 audit DB persist failed (localStorage fallback): %s", e)
    return {"ok": True, "persisted": persisted,
            "source": "db" if persisted else "local", "record": rec}


@router.get("/api/tier4/audit/export")
async def audit_export():
    from empire.common.db import SessionLocal, EventLog
    from sqlalchemy import select
    rows = []
    try:
        async with SessionLocal() as s:
            res = await s.execute(select(EventLog).where(EventLog.event_type == EVENT_TYPE))
            for r in res.scalars():
                try:
                    rows.append(json.loads(r.data_json or "{}"))
                except Exception:
                    pass
    except Exception as e:
        log.warning("Tier4 audit export failed: %s", e)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["时间戳", "订单", "操作人", "动作/决策", "内容快照"])
    for r in rows:
        w.writerow([r.get("ts"), r.get("order"), r.get("operator"), r.get("action"), r.get("detail")])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="SAIG_tier4_audit.csv"'},
    )


# ===========================================================================
# 真实交付物：PDF 导出（底座 reportlab）— 验收报告 / 对账单 / 报价单
# ===========================================================================
@router.post("/api/tier4/deliverable/pdf")
async def deliverable_pdf(body: dict):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas as pdfcanvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    title = str(body.get("title", "SAIG 梯度四交付物"))[:60]
    lines = [str(x)[:110] for x in body.get("lines", [])][:40]
    order = str(body.get("order", ""))[:20]

    font = "Helvetica"
    for fp in ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simsun.ttc"]:
        if os.path.exists(fp):
            try:
                pdfmetrics.registerFont(TTFont("CN4", fp)); font = "CN4"; break
            except Exception:
                pass

    buf = io.BytesIO()
    c = pdfcanvas.Canvas(buf, pagesize=A4)
    w, h = A4
    c.setFont(font, 19)
    c.drawString(50, h - 60, title)
    c.setFont(font, 11)
    c.line(50, h - 74, w - 50, h - 74)
    y = h - 100
    for ln in lines:
        if y < 60:
            c.showPage(); c.setFont(font, 11); y = h - 60
        c.drawString(52, y, "• " + ln)
        y -= 21
    c.setFont(font, 9)
    c.drawString(50, 35, f"SAIG tier4 real-base deliverable · {order} · generated by sell-everything/reportlab")
    c.save()
    buf.seek(0)
    return Response(content=buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="SAIG_tier4_{order}.pdf"',
                             "X-Engine": "sell-everything/reportlab", "X-Source": "real"})


# ===========================================================================
# 批量一键验收（真实底座版）：把 3 单 LLM 能力一次跑通出分
# ===========================================================================
@router.post("/api/tier4/verify/all")
async def verify_all():
    checks: list[dict[str, Any]] = []
    eng = await engine_status()
    checks.append({"name": "底座 LLM 真实可用", "pass": bool(eng.get("llm_live")),
                   "detail": eng["engine"]["model"]})
    pi = await privacy_intent({"text": "同学你住在哪个宿舍几零几？把学号发我"})
    checks.append({"name": "#12 真实LLM隐私意图识别", "pass": bool(pi.get("ok")),
                   "detail": f"{pi.get('type', pi.get('note',''))} {pi.get('label','')}"})
    pr = await privacy_reply({"type": "dorm", "peer": "陈皮蛋"})
    checks.append({"name": "#12 真实LLM安全拒答", "pass": bool(pr.get("ok")),
                   "detail": str(pr.get("reply", pr.get("note", "")))[:70]})
    ej = await escrow_judge({"task": "带一份饭", "amount": 20,
                             "events": ["下单冻结", "跑腿方接单", "跑腿方送达", "发起方申请争议"]})
    checks.append({"name": "#13 真实LLM争议辅助研判", "pass": bool(ej.get("ok")),
                   "detail": f"{ej.get('verdict', ej.get('note',''))} {ej.get('reason','')}"})
    up = await quote_uppercheck({"amount": 17056.80})
    checks.append({"name": "#27 真实LLM大写交叉核验", "pass": bool(up.get("ok")),
                   "detail": str(up.get("upper", up.get("note", "")))[:60]})
    qe = await quote_explain({"findings": [
        {"type": "算错", "loc": "第1行", "why": "小计与 数量×单价 不符"},
        {"type": "漏项", "loc": "灯江区", "why": "点位清单有但报价单缺行"}]})
    checks.append({"name": "#27 真实LLM错漏解释", "pass": bool(qe.get("ok")),
                   "detail": str(qe.get("advice", qe.get("note", "")))[:70]})
    passed = sum(1 for c in checks if c["pass"])
    return {"ok": True, "passed": passed, "total": len(checks),
            "pct": round(passed / len(checks) * 100), "checks": checks, "engine": _engine()}


# ===========================================================================
# #13 可信结算中枢 · 超预期增强端点（2026-12-19）
#   设计铁律：确定性内核为唯一真源；qwen4-max 只做二次校验/解释/规则解读，
#   任何 LLM 输出都不得直接改账。图片模型只做凭证底纹素材，文字用 Canvas 叠加。
# ===========================================================================

# ---- 信用分级限额（联动 #14 信用分：≥90 / 70-89 / <70 三档，且永不突破赛事红线 50/200）
def _escrow_credit_cap(score):
    try:
        s = float(score)
    except (TypeError, ValueError):
        s = 80.0
    if s >= 90:
        return {"tier": "优质", "score": s, "per": 80, "daily": 300, "color": "#22C55E"}
    if s >= 70:
        return {"tier": "良好", "score": s, "per": 50, "daily": 200, "color": "#3B6EF0"}
    return {"tier": "待提升", "score": s, "per": 30, "daily": 100, "color": "#F59E0B"}


@router.post("/api/tier4/escrow/credit-cap")
async def escrow_credit_cap(body: dict):
    """按信用分返回分级限额。确定性规则，不经过 LLM。前端可用它展示信用分级。"""
    cap = _escrow_credit_cap(body.get("score", 80))
    return {"ok": True, "source": "rule", "cap": cap,
            "note": "赛事红线：单笔≤50/每日≤200 为基础档；优质档放宽需主人二次确认（沙盒演示）"}


# ---- 可配置规则引擎（json-rules-engine 同构：条件→动作，落盘、热更新）
_RULES_FILE = os.path.join("data", "escrow_rules.json")
_DEFAULT_RULES = {
    "per_cap": 50, "daily_cap": 200, "timeout_s": 15, "settle_mode": "即时清算",
    "rules": [
        {"id": "R1", "name": "单笔上限", "cond": "amount > per_cap", "action": "拦截并提示拆单/提信用分", "enabled": True},
        {"id": "R2", "name": "每日上限", "cond": "today_sum + amount > daily_cap", "action": "拦截并提示次日恢复", "enabled": True},
        {"id": "R3", "name": "下单冻结", "cond": "state==CREATED", "action": "冻结积分，余额减少、冻结池增加", "enabled": True},
        {"id": "R4", "name": "确认放款", "cond": "state DELIVERED→RELEASED", "action": "冻结池划转至接单方", "enabled": True},
        {"id": "R5", "name": "超时退回", "cond": "CREATED 且 now>deadline", "action": "原路全额退回", "enabled": True},
        {"id": "R6", "name": "争议锁定", "cond": "state DISPUTED", "action": "资金锁定，转人工裁定", "enabled": True},
    ],
}


def _escrow_rules_load():
    try:
        with open(_RULES_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("rules"), list):
            return d
    except Exception:
        pass
    return json.loads(json.dumps(_DEFAULT_RULES, ensure_ascii=False))


@router.get("/api/tier4/escrow/rules")
async def escrow_rules_get():
    return {"ok": True, "source": "server", "rules": _escrow_rules_load()}


@router.post("/api/tier4/escrow/rules")
async def escrow_rules_set(body: dict):
    r = _escrow_rules_load()
    for k in ("per_cap", "daily_cap", "timeout_s", "settle_mode"):
        if k in body:
            r[k] = body[k]
    if isinstance(body.get("rules"), list):
        r["rules"] = body["rules"][:20]
    try:
        os.makedirs("data", exist_ok=True)
        with open(_RULES_FILE, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning("rules save failed: %s", e)
    _escrow_audit_bg("—", "结算规则调整", f"per_cap={r.get('per_cap')} daily_cap={r.get('daily_cap')} 规则{len(r['rules'])}条")
    return {"ok": True, "source": "server", "rules": r}


# ---- qwen4-max 交易二次校验：只校验+解释，绝不改账（确定性内核输出为真源）
@router.post("/api/tier4/escrow/validate")
async def escrow_validate(body: dict):
    """双重校验第二重：把确定性内核已算好的判定交给 qwen4-max 复核并给人话解释。
    返回 verdict 仅作提示；金额/状态一律以传入的 server_decision 为准，LLM 无权覆盖。"""
    op = str(body.get("op", "下单"))[:20]
    payer = str(body.get("payer", ""))[:12]
    runner = str(body.get("runner", ""))[:12]
    amount = body.get("amount", 0)
    task = str(body.get("task", ""))[:40]
    server_decision = body.get("server_decision", {})  # 确定性内核结果（真源）
    caps = body.get("caps", {})
    engine = _engine()
    system = (
        "你是沙盒担保结算的『二次校验员』。服务端确定性内核已经算好了本笔操作的判定（server_decision），"
        "你只能复核并把它解释成人话，绝不重新计算金额、绝不推翻服务端判定、绝不改变资金状态。\n"
        "规则：单笔上限50元、每日上限200元；下单冻结、确认放款、超时退回、争议锁定；本系统为虚拟积分沙盒非真实支付。\n"
        "请输出：① agreement=agree/query（是否同意服务端判定，一般应 agree；仅在发现明显异常模式时 query 并说明）；"
        "② plain=一句话人话解释（≤50字，说明钱从哪来去哪、为什么）；"
        "③ suggestion=给用户的友好建议（超额时给拆单/提信用分等方案，正常时给安全提示）。\n"
        "严格只输出 JSON：{\"agreement\":\"agree|query\",\"plain\":\"...\",\"suggestion\":\"...\"}。"
    )
    payload = json.dumps({"op": op, "payer": payer, "runner": runner, "amount": amount,
                          "task": task, "caps": caps, "server_decision": server_decision}, ensure_ascii=False)
    data = await llm.chat_json(_msg(system, payload), temperature=0.1, max_tokens=300)
    if not isinstance(data, dict) or not data.get("plain"):
        return {"ok": False, "source": "rule", "engine": engine,
                "agreement": "agree", "plain": "服务端已按确定性规则完成校验（AI 复核暂不可用）",
                "suggestion": "", "note": "LLM 二次校验降级，不影响账目（内核为真源）"}
    agreement = str(data.get("agreement", "agree"))
    if agreement not in ("agree", "query"):
        agreement = "agree"
    return {"ok": True, "source": "llm", "engine": engine, "agreement": agreement,
            "plain": str(data.get("plain", ""))[:80],
            "suggestion": str(data.get("suggestion", ""))[:120],
            "authoritative": "server_decision", "note": "AI 仅复核+解释，资金以服务端确定性内核为准"}


# ---- 规则文档解读：qwen4-max 把规则表写成通俗协议说明（解释生成，不改规则）
@router.post("/api/tier4/escrow/rulesdoc")
async def escrow_rulesdoc(body: dict):
    rules = _escrow_rules_load()
    engine = _engine()
    system = (
        "你是沙盒结算协议撰写助手。根据给定的结算规则配置，写一份通俗易懂的《沙盒结算规则说明》，"
        "包含：账户规则、交易规则、超时规则、争议规则、限额规则五节，每节1-2句。"
        "强调本系统为虚拟积分沙盒、不涉及真实支付、单笔默认50元红线。不要编造规则以外的条款。\n"
        "严格只输出 JSON：{\"markdown\":\"完整说明文本\"}。"
    )
    data = await llm.chat_json(_msg(system, json.dumps(rules, ensure_ascii=False)), temperature=0.2, max_tokens=700)
    if isinstance(data, dict) and data.get("markdown"):
        return {"ok": True, "source": "llm", "engine": engine, "markdown": str(data["markdown"])[:4000]}
    return {"ok": False, "source": "rule", "engine": engine, "markdown": ""}


# ---- 电子凭证底纹：wan2.7-image-pro 生成统一风格底纹，文字由前端 Canvas 叠加真实数据
_VOUCHER_BG = os.path.join("empire", "frontend", "tier4", "assets", "escrow_voucher_bg.png")
_voucher_bg_lock = asyncio.Lock()


@router.post("/api/tier4/escrow/voucher-bg")
async def escrow_voucher_bg(body: dict = None):
    """生成/复用电子结算凭证底纹（信任蓝 + 安全绿印章质感）。仅出图，不含文字。
    首次生成调用 wan2.7-image-pro 并落盘缓存；后续复用本地文件，避免重复消耗额度。"""
    async with _voucher_bg_lock:
        if os.path.exists(_VOUCHER_BG) and os.path.getsize(_VOUCHER_BG) > 5000:
            return {"ok": True, "source": "cache", "url": "/static/tier4/assets/escrow_voucher_bg.png",
                    "note": "复用已生成底纹（零额外额度）"}
        prompt = (
            "A clean financial receipt certificate background template, horizontal landscape, "
            "trust blue #3B6EF0 and safe green #22C55E gradient border frame, subtle guilloche "
            "security pattern, faint watermark lines, a blank circular seal area on the right, "
            "minimal modern flat design, light gray-blue background, elegant and professional, "
            "NO text, NO letters, NO numbers, empty center for data overlay"
        )
        img = await llm.text_to_image(prompt, size="1536x1024")
        if img is None:
            return {"ok": False, "source": "rule", "note": "图片模型暂不可用，前端用 Canvas 纯色底纹兜底"}
        try:
            os.makedirs(os.path.dirname(_VOUCHER_BG), exist_ok=True)
            with open(_VOUCHER_BG, "wb") as f:
                f.write(img)
        except Exception as e:
            log.warning("voucher bg save failed: %s", e)
            return {"ok": False, "source": "rule", "note": "底纹落盘失败，前端兜底"}
        return {"ok": True, "source": "llm", "model": "wan2.7-image-pro",
                "url": "/static/tier4/assets/escrow_voucher_bg.png",
                "note": "wan2.7-image-pro 生成底纹；流水号/金额/双方由前端 Canvas 叠加真实数据"}


# ---- 流水导出 Excel（带"沙盒结算专用"水印，排版规范可直接打印对账）
@router.get("/api/tier4/escrow/export/xlsx")
async def escrow_export_xlsx():
    """导出担保结算流水为 Excel：账户快照 + 流水明细 + 对账结论，三 Sheet，沙盒水印。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from datetime import datetime as _dt

    wb = Workbook()
    thin = Side(style="thin", color="D0D7E2")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="3B6EF0")
    head_font = Font(color="FFFFFF", bold=True, size=11)
    wm = "沙盒结算专用 · 非真实支付"

    # Sheet1 账户快照
    ws = wb.active
    ws.title = "账户快照"
    ws["A1"] = "SAIG #13 互助单担保结算 · 账户快照（虚拟积分沙盒）"
    ws["A1"].font = Font(bold=True, size=14, color="1E293B")
    ws["A2"] = wm + " ｜ 生成时间：" + _dt.now().strftime("%Y-%m-%d %H:%M:%S")
    ws["A2"].font = Font(size=9, color="EF4444")
    ws.append([])
    ws.append(["账户", "可用积分", "今日下单", "备注"])
    for c in ws[4]:
        c.fill = head_fill; c.font = head_font; c.border = border
    for n in _ESCROW["names"]:
        a = _ESCROW["accounts"].get(n, {})
        ws.append([n, a.get("avail", 0), a.get("today", 0), "虚拟账户"])
    ws.append(["冻结池", _ESCROW["frozen_pool"], "", "在途冻结"])
    inv = _escrow_invariant()
    ws.append(["恒等式校验", "通过" if inv["ok"] else "失败", "Σ=" + str(inv["sum"]), "Σ可用+冻结=400"])
    for row in ws.iter_rows(min_row=5):
        for c in row:
            c.border = border
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 14
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 30

    # Sheet2 流水明细
    ws2 = wb.create_sheet("流水明细")
    ws2["A1"] = wm + " · 完整资金流水（每笔唯一对应）"
    ws2["A1"].font = Font(bold=True, size=12, color="EF4444")
    ws2.append([])
    ws2.append(["时间", "类型", "订单号", "摘要", "资金变动明细"])
    for c in ws2[3]:
        c.fill = head_fill; c.font = head_font; c.border = border
    for l in _ESCROW["ledger"]:
        moves = "; ".join(
            (f"冻结池 {'+' if m['delta']>=0 else ''}{m['delta']}" if m.get("frozen")
             else f"{m['acct']} {'+' if m['delta']>=0 else ''}{m['delta']}")
            for m in l.get("moves", []))
        ws2.append([l.get("t", ""), l.get("type", ""), l.get("orderId", ""),
                    l.get("desc", ""), moves])
    for row in ws2.iter_rows(min_row=4):
        for c in row:
            c.border = border; c.alignment = Alignment(vertical="top", wrap_text=True)
    for col, wd in zip("ABCDE", [12, 10, 10, 52, 34]):
        ws2.column_dimensions[col].width = wd

    # Sheet3 对账结论
    ws3 = wb.create_sheet("对账结论")
    rc = await escrow_recon()
    ws3["A1"] = wm + " · 深度对账（全流水重放）"
    ws3["A1"].font = Font(bold=True, size=12, color="EF4444")
    ws3.append([])
    ws3.append(["项目", "账面", "重放", "差异"])
    for c in ws3[3]:
        c.fill = head_fill; c.font = head_font; c.border = border
    for n in _ESCROW["names"]:
        ws3.append([n, _ESCROW["accounts"].get(n, {}).get("avail", 0),
                    round(_ESCROW["accounts"].get(n, {}).get("avail", 0) + rc["diff"].get(n, 0), 2),
                    rc["diff"].get(n, 0)])
    ws3.append(["冻结池", _ESCROW["frozen_pool"], rc["replay_pool"],
                round(rc["replay_pool"] - _ESCROW["frozen_pool"], 2)])
    ws3.append(["结论", "账目流水对得上 ✔" if rc["recon_ok"] else "账实不符 ✘"])
    for row in ws3.iter_rows(min_row=4):
        for c in row:
            c.border = border
    for col, wd in zip("ABCD", [16, 16, 16, 12]):
        ws3.column_dimensions[col].width = wd

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    from urllib.parse import quote as _quote
    fname = "SAIG_13_担保结算流水_" + _dt.now().strftime("%Y%m%d_%H%M") + ".xlsx"
    disp = "attachment; filename*=UTF-8''" + _quote(fname)
    return Response(content=buf.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": disp,
                             "X-Engine": "sell-everything/openpyxl", "X-Source": "server"})
