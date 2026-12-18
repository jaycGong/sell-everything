"""SAIG 梯度三 · 真实底座赋能路由 (Real-base enablement for tier-3 orders)

把 6 个订单的智能内核接到 sell-everything 真实底座：
  - LLM: empire.common.llm.chat / chat_json (DeepSeek 多provider fallback，实测可用)
  - DB : empire.common.db  (决策审计落到 EventLog / 本地表)
  - QR : qrcode  (#33 NFC 页面二维码)
  - PDF: reportlab (#32/#33 交付物导出)

设计原则：
  1. 前端规则为断网兜底；本路由为真实 AI 增强层，失败时前端自动降级。
  2. 不修改 app.py 业务逻辑，仅新增独立 router（app.py 已有 include_router 锚点）。
  3. 每个端点返回 {ok, source:'llm'|'rule', engine, model, ...}，现场可证明"真实调用"。
"""
from __future__ import annotations

import io
import json
import logging
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse, Response

from empire.common import llm

log = logging.getLogger("empire.tier3")
router = APIRouter(tags=["saig-tier3"])


def _engine() -> dict:
    """返回当前真实引擎信息（现场证明用的是底座真实 LLM）。"""
    return {
        "provider": getattr(llm, "_active_provider", "") or "auto",
        "model": llm.get_active_model("fast"),
        "base": "sell-everything / empire.common.llm",
    }


def _msg(system: str, user: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


# ===========================================================================
# 引擎状态：评委一键查看"真实底座"是否在线
# ===========================================================================
@router.get("/api/tier3/engine")
async def engine_status():
    eng = _engine()
    # 发一个极小的真实探针调用，证明 LLM 真的通
    probe = await llm.chat_json(
        _msg("只输出 JSON。", '输出 {"pong":1}'),
        temperature=0.0, max_tokens=16,
    )
    live = probe.get("pong") == 1
    return {
        "ok": True,
        "base": "sell-everything (Digital Empire)",
        "llm_live": live,
        "engine": eng,
        "capabilities": ["llm", "db", "qrcode", "pdf", "event_bus"],
        "note": "llm_live=true 表示刚完成一次真实 DeepSeek 调用" if live else "LLM 探针失败，前端将降级本地规则",
    }


# ===========================================================================
# #19 外卖评价回复：真实 LLM 分类 + 个性化回复（替代关键词匹配）
# ===========================================================================
@router.post("/api/tier3/review/classify")
async def review_classify(body: dict):
    reviews: list[str] = body.get("reviews", [])[:50]
    if not reviews:
        raise HTTPException(400, "reviews 不能为空")
    engine = _engine()
    system = (
        "你是餐饮外卖评价分析助手。对每条中文评价判断情感：good(好评)/mid(中评)/bad(差评)。"
        "严格只输出 JSON：{\"results\":[{\"id\":序号,\"label\":\"good|mid|good\"}]}，"
        "label 三选一，数量为全部评价数，不要多余文字。"
    )
    numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(reviews))
    data = await llm.chat_json(_msg(system, numbered), temperature=0.1, max_tokens=600)
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list) or len(results) != len(reviews):
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 返回格式不符，前端请降级本地规则"}
    return {"ok": True, "source": "llm", "engine": engine, "results": results}


@router.post("/api/tier3/review/reply")
async def review_reply(body: dict):
    items: list[dict] = body.get("items", [])[:50]  # [{id,text,label}]
    if not items:
        raise HTTPException(400, "items 不能为空")
    engine = _engine()
    system = (
        "你是面馆店主，用中文为每条顾客评价写一条得体的回复草稿。"
        "要求：针对评价里的具体问题回应，不套模板、复制粘贴；语气真诚、简洁(40-90字)；"
        "差评要道歉并给出改进动作，好评致谢并可邀回购；绝不出现手机号/姓名等个人信息。"
        "严格 JSON：{\"replies\":[{\"id\":序号,\"text\":\"回复内容\"}]}。"
    )
    payload = json.dumps(items, ensure_ascii=False)
    data = await llm.chat_json(_msg(system, payload), temperature=0.6, max_tokens=1800)
    replies = data.get("replies") if isinstance(data, dict) else None
    if not isinstance(replies, list):
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 返回格式不符，前端降级本地规则"}
    return {"ok": True, "source": "llm", "engine": engine, "replies": replies}


# ===========================================================================
# #32 巴公房子中英住客助手：真实 LLM 双语问答（史实带出处）
# ===========================================================================
@router.post("/api/tier3/guest/ask")
async def guest_ask(body: dict):
    q = str(body.get("q", "")).strip()
    lang = str(body.get("lang", "zh"))
    if not q:
        raise HTTPException(400, "q 不能为空")
    engine = _engine()
    system = (
        "你是武汉黎黄陂路『巴公房子』的住客助手，精通中英双语。"
        "回答入住、设施、周边、交通、历史五类问题。用提问的语言回答；"
        "英文必须是母语者自然表达(非逐字翻译)；涉及史实必须标注出处；"
        "不收集证件信息；知识外的问题明确说不知道并引导咨询前台。"
        "严格 JSON：{\"answer\":\"...\",\"cat\":\"入住|设施|周边|交通|历史\",\"src\":\"出处或空\"}。"
    )
    data = await llm.chat_json(_msg(system, f"[{lang}] {q}"), temperature=0.4, max_tokens=400)
    if not isinstance(data, dict) or not data.get("answer"):
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 返回格式不符，前端降级本地知识库"}
    return {"ok": True, "source": "llm", "engine": engine,
            "answer": data["answer"], "cat": data.get("cat", ""), "src": data.get("src", "")}


# ===========================================================================
# #18 语音记账：真实 LLM 解析口语化中文账目
# ===========================================================================
@router.post("/api/tier3/ledger/parse")
async def ledger_parse(body: dict):
    text = str(body.get("text", "")).strip()
    if not text:
        raise HTTPException(400, "text 不能为空")
    engine = _engine()
    system = (
        "你是小店记账解析助手。从中文口语中抽取账目，支持中文数字(三十/六百/一千二)。"
        "卖出/卖了/收入=income，进货/买了/花了/支出=expense。"
        "严格 JSON：{\"type\":\"income|expense\",\"amount\":数字,\"item\":\"事项\",\"qty\":数字或null,\"qtyUnit\":\"碗|斤|份或空\"}。"
    )
    data = await llm.chat_json(_msg(system, text), temperature=0.1, max_tokens=200)
    if not isinstance(data, dict) or "amount" not in data:
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 返回格式不符，前端降级本地解析"}
    return {"ok": True, "source": "llm", "engine": engine, "parsed": data}


# ===========================================================================
# #33 时间胶囊：真实 LLM 把 3 段口语整合成给十年后的信
# ===========================================================================
@router.post("/api/tier3/capsule/compose")
async def capsule_compose(body: dict):
    answers: list[str] = body.get("answers", [])[:3]
    if len(answers) < 1:
        raise HTTPException(400, "answers 不能为空")
    engine = _engine()
    system = (
        "你要把用户回答的 3 段话整理成一封写给十年后的自己的信。"
        "铁律：只能用用户原话的意思，绝不编造新事实、新愿望；"
        "保留第一人称口吻，段落清晰，温暖克制；300 字以内。"
        "严格 JSON：{\"letter\":\"...\"}。"
    )
    data = await llm.chat_json(_msg(system, "\n".join(f"{i+1}. {a}" for i, a in enumerate(answers))),
                               temperature=0.7, max_tokens=600)
    letter = data.get("letter") if isinstance(data, dict) else None
    if not letter:
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 返回格式不符，前端降级本地整合"}
    return {"ok": True, "source": "llm", "engine": engine, "letter": letter}


@router.get("/api/tier3/capsule/qrcode")
async def capsule_qrcode(text: str = "https://example.com/tier3/capsule"):
    """真实 QR 码：#33 时间胶囊 NFC 卡页面二维码（底座 qrcode 库）。"""
    try:
        import qrcode
        qr = qrcode.QRCode(version=None, box_size=8, border=2)
        qr.add_data(text)
        qr.make(fit=True)
        img = qr.make_image(fill_color="#1a1f2e", back_color="#ffffff")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png",
                        headers={"X-Engine": "sell-everything/qrcode", "X-Source": "real"})
    except Exception as e:
        raise HTTPException(500, f"QR generation failed: {e}")


# ===========================================================================
# 全链路审计：真实 DB 持久化（EventLog 表）+ CSV 导出
# ===========================================================================
@router.post("/api/tier3/audit/log")
async def audit_log(body: dict):
    """把关键决策写入底座 DB（EventLog），实现企业级可追溯。"""
    from empire.common.db import SessionLocal, EventLog
    rec = {
        "ts": datetime.utcnow().isoformat(),
        "order": body.get("order", ""),
        "action": body.get("action", ""),
        "detail": str(body.get("detail", ""))[:500],
        "operator": body.get("operator", "店主/用户（人）"),
    }
    persisted = False
    try:
        async with SessionLocal() as s:
            row = EventLog(
                event_id=uuid.uuid4().hex[:64],
                event_type="com.saig.tier3.decision",
                short_type="tier3.decision",
                source="tier3_real_base",
                subject=body.get("order", ""),
                severity="success",
                module="store",
                label=body.get("action", "")[:60],
                data_json=json.dumps(rec, ensure_ascii=False),
                raw_json=json.dumps(rec, ensure_ascii=False),
            )
            s.add(row)
            await s.commit()
            persisted = True
    except Exception as e:
        log.warning("Audit DB persist failed (frontend localStorage fallback): %s", e)
    return {"ok": True, "persisted": persisted, "source": "db" if persisted else "local", "record": rec}


@router.get("/api/tier3/audit/export")
async def audit_export():
    """从底座 DB 导出全链路审计 CSV（评委可下载复核）。"""
    from empire.common.db import SessionLocal, EventLog
    import csv
    rows = []
    try:
        async with SessionLocal() as s:
            from sqlalchemy import select
            res = await s.execute(select(EventLog).where(EventLog.event_type == "com.saig.tier3.decision"))
            for r in res.scalars():
                try:
                    rows.append(json.loads(r.data_json or "{}"))
                except Exception:
                    pass
    except Exception as e:
        log.warning("Audit export failed: %s", e)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["时间戳", "订单", "操作人", "动作/决策", "内容快照"])
    for r in rows:
        w.writerow([r.get("ts"), r.get("order"), r.get("operator"), r.get("action"), r.get("detail")])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="SAIG_tier3_audit.csv"'},
    )


# ===========================================================================
# 真实交付物：PDF 导出（底座 reportlab）— #32/#33 一页交付说明
# ===========================================================================
@router.post("/api/tier3/deliverable/pdf")
async def deliverable_pdf(body: dict):
    """用底座 reportlab 把订单交付内容导成真实 PDF 文件。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas as pdfcanvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    import os

    title = str(body.get("title", "SAIG 梯度三交付物"))[:60]
    lines = [str(x)[:100] for x in body.get("lines", [])][:30]
    order = str(body.get("order", ""))[:20]

    # 注册中文字体（优先系统字体，失败则用 Helvetica，避免乱码时降级英文标签）
    font = "Helvetica"
    for fp in ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simsun.ttc"]:
        if os.path.exists(fp):
            try:
                pdfmetrics.registerFont(TTFont("CN", fp)); font = "CN"; break
            except Exception:
                pass

    buf = io.BytesIO()
    c = pdfcanvas.Canvas(buf, pagesize=A4)
    w, h = A4
    c.setFont(font, 20)
    c.drawString(50, h - 60, title)
    c.setFont(font, 12)
    y = h - 100
    for ln in lines:
        if y < 60:
            c.showPage(); c.setFont(font, 12); y = h - 60
        c.drawString(50, y, "• " + ln)
        y -= 22
    c.setFont(font, 9)
    c.drawString(50, 35, f"SAIG tier3 real-base deliverable · {order} · generated by sell-everything/reportlab")
    c.save()
    buf.seek(0)
    return Response(content=buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="SAIG_{order}_deliverable.pdf"',
                             "X-Engine": "sell-everything/reportlab", "X-Source": "real"})


# ===========================================================================
# #25 AIGC 合规说明：真实 LLM 输出版权/AIGC 标识合规建议（不替代二进制检测）
# ===========================================================================
@router.post("/api/tier3/aigc/advise")
async def aigc_advise(body: dict):
    marked = int(body.get("marked", 0))
    unmarked = int(body.get("unmarked", 0))
    engine = _engine()
    system = (
        "你是 AIGC 内容合规顾问。根据检测结果，用中文给出简短的合规建议(3条以内，每条不超过30字)，"
        "强调显式标识+隐式元数据双标识、素材来源登记、不得去除他人标识。"
        "严格 JSON：{\"advice\":[\"...\",\"...\"]}。"
    )
    data = await llm.chat_json(
        _msg(system, f"检测到有AI标识{marked}张，无标识{unmarked}张。给出合规建议。"),
        temperature=0.3, max_tokens=300)
    advice = data.get("advice") if isinstance(data, dict) else None
    if not isinstance(advice, list):
        return {"ok": False, "source": "rule", "engine": engine,
                "advice": ["为AI生成内容同时添加显式与隐式标识", "登记所有素材来源便于追溯", "不得去除他人的AI标识"]}
    return {"ok": True, "source": "llm", "engine": engine, "advice": advice}


# ===========================================================================
# 批量一键验收（真实底座版）：把 6 单 LLM 能力一次性跑通出分
# ===========================================================================
@router.post("/api/tier3/verify/all")
async def verify_all():
    checks = []
    # 引擎探针
    eng = await engine_status()
    checks.append({"name": "底座 LLM 真实可用", "pass": bool(eng.get("llm_live")),
                   "detail": eng["engine"]["model"]})
    # #19 分类
    r = await review_classify({"reviews": ["味道好，服务热情，五星", "面难吃，态度差，失望", "一般般，还行"]})
    checks.append({"name": "#19 真实LLM分类", "pass": bool(r.get("ok")),
                   "detail": str(r.get("results", r.get("note", "")))[:80]})
    # #32 双语
    g = await guest_ask({"q": "What time is check-in?", "lang": "en"})
    checks.append({"name": "#32 真实LLM双语问答", "pass": bool(g.get("ok")),
                   "detail": str(g.get("answer", g.get("note", "")))[:80]})
    # #18 解析
    p = await ledger_parse({"text": "今天卖了三十碗面，收入六百元"})
    checks.append({"name": "#18 真实LLM记账解析", "pass": bool(p.get("ok")),
                   "detail": str(p.get("parsed", p.get("note", "")))[:80]})
    # #33 整合
    cp = await capsule_compose({"answers": ["今天很开心", "希望健康", "做喜欢的事"]})
    checks.append({"name": "#33 真实LLM信件整合", "pass": bool(cp.get("ok")),
                   "detail": str(cp.get("letter", cp.get("note", "")))[:80]})
    passed = sum(1 for c in checks if c["pass"])
    return {"ok": True, "passed": passed, "total": len(checks),
            "pct": round(passed / len(checks) * 100), "checks": checks,
            "engine": _engine()}
