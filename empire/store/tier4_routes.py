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

import csv
import io
import json
import logging
import os
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, Response, StreamingResponse

from empire.common import llm

log = logging.getLogger("empire.tier4")
router = APIRouter(tags=["saig-tier4"])

EVENT_TYPE = "com.saig.tier4.decision"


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
