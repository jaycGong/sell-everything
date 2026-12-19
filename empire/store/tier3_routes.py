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

import asyncio
import io
import json
import logging
import re
import time
import uuid
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse, Response

from empire.common import llm

log = logging.getLogger("empire.tier3")
router = APIRouter(tags=["saig-tier3"])

# ---------------------------------------------------------------------------
# 实时指标埋点：LLM 真实调用计数 / 延迟 / 分端点统计（内存态，进程生命周期）
# ---------------------------------------------------------------------------
_METRICS: dict = {
    "llm_calls": 0, "llm_fail": 0, "llm_ms_total": 0.0, "llm_ms_last": 0.0,
    "by_endpoint": {}, "started_at": time.time(),
}


def _track(endpoint: str, ms: float, ok: bool) -> None:
    m = _METRICS
    m["llm_calls"] += 1
    if not ok:
        m["llm_fail"] += 1
    m["llm_ms_total"] += ms
    m["llm_ms_last"] = round(ms)
    e = m["by_endpoint"].setdefault(endpoint, {"calls": 0, "ms_total": 0.0})
    e["calls"] += 1
    e["ms_total"] += ms


async def _llm(endpoint: str, msgs: list[dict], **kw) -> Any:
    """带指标埋点的真实 LLM 调用（底座 empire.common.llm）。"""
    t0 = time.perf_counter()
    try:
        data = await llm.chat_json(msgs, **kw)
        _track(endpoint, (time.perf_counter() - t0) * 1000, True)
        return data
    except Exception:
        _track(endpoint, (time.perf_counter() - t0) * 1000, False)
        raise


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
    probe = await _llm("engine/probe",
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
    data = await _llm("review/classify", _msg(system, numbered), temperature=0.1, max_tokens=600)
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
    data = await _llm("review/reply", _msg(system, payload), temperature=0.6, max_tokens=1800)
    replies = data.get("replies") if isinstance(data, dict) else None
    if not isinstance(replies, list):
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 返回格式不符，前端降级本地规则"}
    return {"ok": True, "source": "llm", "engine": engine, "replies": replies}


# ===========================================================================
# #32 巴公房子中英住客助手：真实 LLM 双语问答（史实带出处）
# ===========================================================================
_KB_DEBUG = {"last_error": "", "bridge": "127.0.0.1:17188", "calls": 0, "ms": 0}


def _ensure_bridge():
    """模块加载时确保 RAG 检索桥(17188)存活：端口空闲则 spawn node 桥（随 empire 生命周期）。
    必须在主线程 import 阶段 Popen（empire 是控制台进程）——实测在 uvicorn 事件循环内
    spawn node 会挂死，完全脱离的 pythonw 守护 spawn 也挂死，主线程 console spawn 0.5s 成功。"""
    import socket, subprocess, os
    try:
        with socket.create_connection(("127.0.0.1", 17188), timeout=1.0):
            return  # 桥已存活
    except OSError:
        pass
    node = os.environ.get("NODE_EXE") or "D:/Program Files/nodejs/node.exe"
    bridge_cwd = "D:/work/ai/ai城市接待员/wuhan-ai-concierge"
    try:
        subprocess.Popen(
            [node, "--env-file=.env.local", "scripts/rag_bridge.mjs"],
            cwd=bridge_cwd, creationflags=0x08000000,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        log.info("RAG bridge spawning (port 17188 was free)")
    except Exception as e:
        log.warning("RAG bridge spawn failed (KB 检索将降级): %s", e)


_ensure_bridge()


async def _kb_search(q: str, k: int = 6, categories: list | None = None) -> list[dict]:
    """调共享 RAG 知识库常驻检索桥（wuhan-ai-concierge scripts/rag_bridge.mjs，端口 17188，
    Xenova/bge-small-zh-v1.5 512 维，模型常驻内存单次检索 <100ms；守护 rag_bridge_guard.pyw 自动拉起）。
    手册 3.4：Python 侧 q8 差异未实测，稳妥走 Node 管线。
    categories 缺省 [赛项]hotel（#32）；城市接待员传 city/community/competition 原生分类。
    实测注记：服务进程内直接 spawn node CLI（async/subprocess.run 均试过）会卡死超时，
    常驻 HTTP 桥是唯一稳定通道。桥未启动/失败一律返回 [] 自动降级裸 LLM。"""
    import time
    import httpx
    if not categories:
        categories = ["[赛项]hotel"]
    _KB_DEBUG["calls"] += 1
    t0 = time.time()
    try:
        async with httpx.AsyncClient(timeout=6.0) as c:
            r = await c.post("http://127.0.0.1:17188/search",
                             json={"q": q, "k": k, "categories": categories})
        d = r.json()
        if not d.get("ok"):
            _KB_DEBUG["last_error"] = f"bridge ok=false: {str(d.get('error',''))[:150]}"
            _KB_DEBUG["ms"] = int((time.time() - t0) * 1000)
            return []
        _KB_DEBUG["last_error"] = ""
        _KB_DEBUG["ms"] = int((time.time() - t0) * 1000)
        return d.get("hits", [])
    except Exception as e:
        _KB_DEBUG["last_error"] = f"{type(e).__name__}: {e}"
        _KB_DEBUG["ms"] = int((time.time() - t0) * 1000)
        log.warning("KB search failed (fallback to raw LLM): %s", e)
        return []


@router.post("/api/tier3/guest/ask")
async def guest_ask(body: dict):
    q = str(body.get("q", "")).strip()
    lang = str(body.get("lang", "zh"))
    if not q:
        raise HTTPException(400, "q 不能为空")
    engine = _engine()
    # RAG：先查共享知识库（[赛项]hotel 分类，含巴公房子史实+酒店服务口径）
    hits = await _kb_search(q)
    if hits:
        blocks = []
        for i, h in enumerate(hits, 1):
            blocks.append(f"[资料{i}]（出处：{h.get('title','')}·{h.get('category','')}，相似度 {h.get('similarity',0):.2f}）\n{str(h.get('content',''))[:500]}")
        system = (
            "你是武汉黎黄陂路『巴公房子』的住客助手，精通中英双语。"
            "回答入住、设施、周边、交通、历史五类问题。用提问的语言回答；"
            "英文必须是母语者自然表达(非逐字翻译)。\n"
            "诚实性三条铁律：①只依据下方检索资料回答；②资料之间冲突取更新时间新的；"
            "③资料不足以回答的部分必须明说，禁止编造。\n"
            "回答需在句末以〔资料N〕标注所引用的资料编号；src 字段填实际引用的资料出处。\n"
            "不收集证件信息；知识外的问题明确说不知道并引导咨询前台。"
            "严格 JSON：{\"answer\":\"...\",\"cat\":\"入住|设施|周边|交通|历史\",\"src\":\"出处或空\"}。"
        )
        user = f"[{lang}] {q}\n\n—— 检索资料 ——\n" + "\n\n".join(blocks)
        kb_used = True
    else:
        system = (
            "你是武汉黎黄陂路『巴公房子』的住客助手，精通中英双语。"
            "回答入住、设施、周边、交通、历史五类问题。用提问的语言回答；"
            "英文必须是母语者自然表达(非逐字翻译)；涉及史实必须标注出处；"
            "不收集证件信息；知识外的问题明确说不知道并引导咨询前台。"
            "严格 JSON：{\"answer\":\"...\",\"cat\":\"入住|设施|周边|交通|历史\",\"src\":\"出处或空\"}。"
        )
        user = f"[{lang}] {q}"
        kb_used = False
    data = await _llm("guest/ask", _msg(system, user), temperature=0.4, max_tokens=400)
    if not isinstance(data, dict) or not data.get("answer"):
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 返回格式不符，前端降级本地知识库"}
    sources = [{"title": h.get("title", ""), "category": h.get("category", ""),
                "updated_at": str(h.get("updated_at", ""))[:10]} for h in hits] if hits else []
    return {"ok": True, "source": "llm", "engine": engine,
            "answer": data["answer"], "cat": data.get("cat", ""), "src": data.get("src", ""),
            "kb_used": kb_used, "sources": sources, "kb_debug": dict(_KB_DEBUG)}


# ===========================================================================
# 🎬 城市AI接待员（线上赛核心交付）：RAG 知识库 + 底座 LLM
#   甲方四项功能：①介绍武汉 ②介绍数命SPU社区 ③武汉旅游规划 ④介绍SPU与SAIG比赛
#   知识来源 = 江小蓝 RAG 共享库原生分类 city(武汉概览+旅游手册) / community(SPU+社区) / competition(大赛)
# ===========================================================================
_RC_INTENT = {"city": "介绍武汉", "community": "介绍数命SPU社区",
              "tour": "武汉旅游规划", "competition": "介绍SPU与SAIG比赛"}


@router.post("/api/tier3/receptionist/ask")
async def receptionist_ask(body: dict):
    q = str(body.get("q", "")).strip()
    lang = str(body.get("lang", "zh"))
    mode = str(body.get("mode", "")).strip()  # city/community/tour/competition，可为空
    if not q:
        raise HTTPException(400, "q 不能为空")
    engine = _engine()
    # ① RAG 检索甲方知识库（原生三大分类，覆盖甲方全部背景资料）
    hits = await _kb_search(q, k=8, categories=["city", "community", "competition"])
    intent = _RC_INTENT.get(mode, "")
    if hits:
        blocks = []
        for i, h in enumerate(hits, 1):
            blocks.append(f"[资料{i}]（出处：{h.get('title','')}·{h.get('category','')}，相似度 {h.get('similarity',0):.2f}）\n{str(h.get('content',''))[:500]}")
        system = (
            "你是『武汉数命SPU城市AI接待员』，名字叫小蓝，接待来武汉的全球来宾。"
            "你的四大职责：①介绍武汉（城市/文化/美食/景点）②介绍数命SPU社区（江岸智民里/光谷创新天地/AI工坊）"
            "③给出可执行的武汉旅游规划（按天数给行程，含时段/地点/交通/餐饮）④介绍SPU理念与SAIG大赛（五项核心能力/P·S·U公式/赛程/市场验证）。\n"
            "诚实性三条铁律：①只依据下方检索资料回答，资料没有的常识可补充但不得编造具体数字、名称、价格；"
            "②资料之间冲突取更新时间新的；③资料与常识都不足以回答时明确说明，并引导来宾换一个问题或到访数命SPU社区。\n"
            "旅游规划类回答必须结构化：按天/时段给出『上午/下午/晚上』行程，标注地点与交通衔接，最后附 1-2 条贴士。\n"
            "用提问的语言回答；英文必须母语者自然表达。回答句末以〔资料N〕标注引用；src 填主要出处。\n"
            "语气：热情、专业、简洁，像一位真正的城市接待员。\n"
            "严格 JSON：{\"answer\":\"...\",\"intent\":\"城市|社区|旅游|比赛|其他\",\"src\":\"出处或空\"}。"
        )
        user = f"[{lang}]{'[功能:' + intent + ']' if intent else ''} {q}\n\n—— 检索资料 ——\n" + "\n\n".join(blocks)
        kb_used = True
    else:
        system = (
            "你是『武汉数命SPU城市AI接待员』，名字叫小蓝。"
            "你的四大职责：①介绍武汉 ②介绍数命SPU社区 ③武汉旅游规划 ④介绍SPU理念与SAIG大赛。\n"
            "当前知识库检索不可用（降级模式）：仅凭通识回答城市与旅游类问题，"
            "涉及数命SPU社区、SAIG大赛的具体信息（地址/赛程/奖金/组织方）必须说明『建议到访数命SPU社区或访问 www.dlife.love 确认』，禁止编造。\n"
            "用提问的语言回答；旅游规划按天/时段结构化。"
            "严格 JSON：{\"answer\":\"...\",\"intent\":\"城市|社区|旅游|比赛|其他\",\"src\":\"\"}。"
        )
        user = f"[{lang}]{'[功能:' + intent + ']' if intent else ''} {q}"
        kb_used = False
    data = await _llm("receptionist/ask", _msg(system, user), temperature=0.5, max_tokens=900)
    if not isinstance(data, dict) or not data.get("answer"):
        return {"ok": False, "source": "rule", "engine": engine,
                "note": "LLM 返回格式不符，前端降级本地接待词"}
    sources = [{"title": h.get("title", ""), "category": h.get("category", ""),
                "similarity": round(float(h.get("similarity", 0)), 2)} for h in hits] if hits else []
    result = {"ok": True, "source": "llm", "engine": engine,
              "answer": data["answer"], "intent": data.get("intent", ""),
              "src": data.get("src", ""), "kb_used": kb_used,
              "sources": sources, "kb_debug": dict(_KB_DEBUG)}
    # 审计落 EventLog（甲方需求问答全留痕）
    try:
        await audit_log({"order": "#RB", "action": "城市接待员问答",
                         "detail": f"{q[:120]} → intent={result['intent']} kb={kb_used} {len(sources)}条引用",
                         "operator": "来宾（城市AI接待员）"})
    except Exception:
        pass
    return result


# ===========================================================================
# #18 语音记账：真实 LLM 解析口语化中文账目
# ===========================================================================
@router.post("/api/tier3/guest/transfer")
async def guest_transfer(body: dict):
    """#32 转人工工单：真实落底座 EventLog（前台可在审计 CSV 中复核），非前端假动作。"""
    from empire.common.db import SessionLocal, EventLog
    reason = str(body.get("reason", "用户主动点击"))[:100]
    lang = str(body.get("lang", "zh"))
    ticket = "T-" + datetime.now().strftime("%H%M%S") + "-" + uuid.uuid4().hex[:4].upper()
    rec = {
        "ts": datetime.utcnow().isoformat(),
        "order": "#32",
        "ticket": ticket,
        "action": "转人工工单",
        "reason": reason,
        "operator": "住客（巴公房子助手）",
        "note": "不记录证件信息；前台在审计CSV按 ticket 查询",
    }
    persisted = False
    try:
        async with SessionLocal() as s:
            s.add(EventLog(
                event_id=uuid.uuid4().hex[:64],
                event_type="com.saig.tier3.decision",
                short_type="tier3.decision",
                source="tier3_real_base",
                subject="#32",
                severity="success",
                module="store",
                label=f"转人工 {ticket}",
                data_json=json.dumps(rec, ensure_ascii=False),
                raw_json=json.dumps(rec, ensure_ascii=False),
            ))
            await s.commit()
            persisted = True
    except Exception as e:
        log.warning("transfer ticket persist failed: %s", e)
    return {"ok": True, "ticket": ticket, "persisted": persisted,
            "ts": rec["ts"], "engine": _engine()}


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
    data = await _llm("ledger/parse", _msg(system, text), temperature=0.1, max_tokens=200)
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
    data = await _llm("capsule/compose", _msg(system, "\n".join(f"{i+1}. {a}" for i, a in enumerate(answers))),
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
    data = await _llm("aigc/advise",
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
    # 🎬 城市AI接待员（线上赛核心交付：RAG知识库 + LLM）
    rc = await receptionist_ask({"q": "武汉有哪些必吃的美食？", "lang": "zh", "mode": "city"})
    checks.append({"name": "🎬 城市AI接待员(RAG+LLM)", "pass": bool(rc.get("ok")),
                   "detail": f"kb={rc.get('kb_used')} 引用{len(rc.get('sources', []))}条 " + str(rc.get("answer", ""))[:60]})
    passed = sum(1 for c in checks if c["pass"])
    return {"ok": True, "passed": passed, "total": len(checks),
            "pct": round(passed / len(checks) * 100), "checks": checks,
            "engine": _engine()}


# ===========================================================================
# 实时指标大屏：LLM 真实调用计数/延迟 + DB 审计条数 + 最近决策事件
# ===========================================================================
@router.get("/api/tier3/metrics")
async def tier3_metrics():
    from empire.common.db import SessionLocal, EventLog
    from sqlalchemy import select, func
    audit_total = 0
    recent: list[dict] = []
    try:
        async with SessionLocal() as s:
            r = await s.execute(
                select(func.count()).select_from(EventLog)
                .where(EventLog.event_type == "com.saig.tier3.decision"))
            audit_total = int(r.scalar() or 0)
            r2 = await s.execute(
                select(EventLog).where(EventLog.event_type == "com.saig.tier3.decision")
                .order_by(EventLog.id.desc()).limit(8))
            for row in r2.scalars():
                try:
                    d = json.loads(row.data_json or "{}")
                except Exception:
                    d = {}
                recent.append({
                    "ts": str(d.get("ts", ""))[:19].replace("T", " "),
                    "order": str(d.get("order", row.subject or ""))[:12],
                    "action": str(d.get("action", row.label or ""))[:24],
                    "detail": str(d.get("detail", ""))[:60],
                    "persisted": True,
                })
    except Exception as e:
        log.warning("metrics DB query failed: %s", e)
    m = _METRICS
    calls = m["llm_calls"]
    return {
        "ok": True,
        "engine": _engine(),
        "llm_calls": calls,
        "llm_fail": m["llm_fail"],
        "llm_avg_ms": round(m["llm_ms_total"] / calls) if calls else 0,
        "llm_last_ms": m["llm_ms_last"],
        "by_endpoint": {k: {"calls": v["calls"], "avg_ms": round(v["ms_total"] / v["calls"])}
                        for k, v in m["by_endpoint"].items()},
        "audit_total": audit_total,
        "recent": recent,
        "uptime_s": int(time.time() - m["started_at"]),
        "server_time": datetime.now().isoformat(timespec="seconds"),
    }


# ===========================================================================
# 真实世界对接：#18 备料建议的实时天气（Open-Meteo 免费API，服务端代理）
# ===========================================================================
_WMO = {0: "晴", 1: "晴", 2: "多云", 3: "阴", 45: "雾", 48: "雾"}


def _wmo_text(code: int) -> str:
    if code in _WMO:
        return _WMO[code]
    if 51 <= code <= 67 or 80 <= code <= 82:
        return "雨"
    if 71 <= code <= 77 or 85 <= code <= 86:
        return "雪"
    if code >= 95:
        return "雷雨"
    return "多云"


@router.get("/api/tier3/weather")
async def tier3_weather():
    """武汉·硚口 实时天气（真实 API）。失败时返回 ok=false，前端降级本地模拟。"""
    import httpx
    url = ("https://api.open-meteo.com/v1/forecast"
           "?latitude=30.583&longitude=114.264"   # 武汉·硚口
           "&daily=weather_code,temperature_2m_max,temperature_2m_min"
           "&timezone=Asia%2FShanghai&forecast_days=2")
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            resp = await c.get(url)
        d = resp.json().get("daily", {})
        codes = d.get("weather_code") or []
        tmax = d.get("temperature_2m_max") or []
        tmin = d.get("temperature_2m_min") or []
        if not codes:
            raise ValueError("empty daily")
        return {
            "ok": True, "source": "real_api", "provider": "Open-Meteo",
            "city": "武汉·硚口",
            "today": {"text": _wmo_text(int(codes[0])),
                      "tmax": tmax[0] if tmax else None,
                      "tmin": tmin[0] if tmin else None},
            "tomorrow": {"text": _wmo_text(int(codes[1])) if len(codes) > 1 else ""},
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
        }
    except Exception as e:
        return {"ok": False, "source": "sim", "provider": "",
                "note": f"真实天气获取失败({type(e).__name__})，前端降级本地模拟"}


# ===========================================================================
# #19 超预期升级：社区小店口碑运营智能中枢
# 多渠道评价接入（商家后台粘贴导入 / 模拟通道演示）→ 语义分类 → 三风格回复 →
# 店主确认闸口 → 差评闭环（即时提醒·补偿建议·复盘）→ 同步 #18 经营中枢 → 口碑看板
# SPU 分工：AI 输出全部标注「AI生成建议，最终回复以店主为准」；不生成假评价、不刷好评
# ===========================================================================
_REV19: dict = {"reviews": [], "seq": 0}


def _now19() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

_REVIEW_RULES = {                       # 配置化规则引擎（LLM 失败时的确定性兜底，阈值/词表可调）
    "bad": ("难吃", "失望", "差评", "太咸", "太淡", "坨", "洒了", "漏", "态度差", "凉了", "硬",
            "腥", "等了", "送错", "异物", "头发", "恶心", "少给", "不新鲜", "差了点", "有点特别"),
    "mid": ("一般", "还行", "凑合", "普通", "还可以", "勉强", "比上次", "希望下次", ".environment"),
}
_REVIEW_CATS = (
    ("口味", ("咸", "淡", "坨", "味", "难吃", "口感", "腥", "臭", "酸", "特别")),
    ("配送", ("慢", "等了", "半小时", "送错", "超时")),
    ("包装", ("包装", "洒了", "漏", "散", "汤洒")),
    ("分量", ("少", "分量", "不够", "差了点")),
    ("服务", ("态度", "服务", "漏送", "少给", "骑手")),
)
_COMPENSATE = {                         # 差评补偿档位（确定性规则，店主确认后才发）
    "口味": ("重做一份免单券", "下次到店免费重做一份同款"),
    "配送": ("3元无门槛券", "配送超时致歉，发放 3 元无门槛券"),
    "包装": ("5元无门槛券", "包装问题致歉，发放 5 元无门槛券并更换打包盒"),
    "分量": ("加量券", "下次下单免费加一份小菜"),
    "服务": ("5元无门槛券", "服务问题致歉，发放 5 元无门槛券"),
    "综合": ("5元无门槛券", "发放 5 元无门槛券致歉"),
}
_PII_RE = __import__("re").compile(r"(1[3-9]\d)\d{4}(\d{4})")


def _mask_pii(t: str) -> str:
    """红线：回复不泄露顾客信息 —— 手机号打码。"""
    return _PII_RE.sub(r"\1****\2", t or "")


def _rule_classify(text: str) -> dict:
    t = text or ""
    sent = "bad" if any(w in t for w in _REVIEW_RULES["bad"]) else (
        "mid" if any(w in t for w in _REVIEW_RULES["mid"]) else "good")
    cat = next((c for c, kws in _REVIEW_CATS if any(k in t for k in kws)), "综合")
    return {"sentiment": sent, "category": cat}


_SIM_REVIEWS = [
    ("味道好极了，鱼籽很香，服务也热情，五星好评！", "good", "2026-12-19 11:20"),
    ("面的分量很足，酱料调得刚好，会再来的", "good", "2026-12-19 12:05"),
    ("热干面很正宗，芝麻酱香浓，老板人很好", "good", "2026-12-19 12:30"),
    ("配送很快，面到手还是热的，包装也严实", "good", "2026-12-19 12:48"),
    ("今天口感有点特别，和平时不一样，希望注意一下", "bad", "2026-12-19 12:52"),
    ("等了40分钟才送到，面都有点坨了，有点失望", "bad", "2026-12-19 13:10"),
    ("味道还可以，就是分量比上次差了点", "mid", "2026-12-19 13:15"),
    ("汤洒了一半，包装还得加强啊", "bad", "2026-12-18 19:02"),
    ("经典味道，街坊都爱，哈哈", "good", "2026-12-18 18:40"),
    ("一般般，没什么惊喜，凑合吃", "mid", "2026-12-18 18:12"),
    ("太咸了，喝了好几口水，希望改进", "bad", "2026-12-18 12:30"),
    ("酸梅汤好喝，解腻！面略软，总体不错", "good", "2026-12-18 12:10"),
    ("骑手态度很好，虽然迟了几分钟但是提前打了电话", "good", "2026-12-17 19:20"),
    ("面难吃，失望，不会再点了", "bad", "2026-12-17 18:55"),
    ("牛肉给得挺多，就是汤有点凉了", "mid", "2026-12-17 18:30"),
    ("包装完整，面量足，性价比高", "good", "2026-12-17 12:22"),
    ("味道还行，环境一般，外卖无服务体验可言", "mid", "2026-12-16 19:05"),
    ("鱼籽面一绝！每周必点两次", "good", "2026-12-16 18:44"),
    ("送的卤蛋碎了，看着不太新鲜，体验差", "bad", "2026-12-16 12:31"),
    ("服务态度很好，还送了小菜，下次还来", "good", "2026-12-15 19:15"),
    ("份量少，两个人不够吃，价格偏贵", "mid", "2026-12-15 18:50"),
    ("老顾客了，口味稳定，信任这家店", "good", "2026-12-15 12:20"),
    ("等了一个小时，送错了两次，体验很差", "bad", "2026-12-14 19:33"),
    ("面的火候刚好，黄瓜丝爽口，好评", "good", "2026-12-14 18:20"),
    ("普通的一碗面，没什么记忆点", "mid", "2026-12-14 12:15"),
    ("冰镇酸梅汤是这个店的隐藏王牌，强烈推荐", "good", "2026-12-13 19:00"),
    ("面里有头发，恶心，要求退款", "bad", "2026-12-13 18:30"),
    ("挺满意的，就是希望能多给点酱", "good", "2026-12-13 12:40"),
    ("味道在线，速度在线，包装在线", "good", "2026-12-12 18:35"),
    ("凑合，比隔壁家的差点意思", "mid", "2026-12-12 12:25"),
]


def _sim_seed():
    """内置模拟评价（演示/测试用，来源标注「模拟通道」，不冒充真实数据）。"""
    if _REV19["reviews"]:
        return 0
    import random as _r
    rnd = _r.Random(1919)
    today = datetime.now()
    for text, sent, ts in _SIM_REVIEWS:
        _REV19["seq"] += 1
        d = today - timedelta(days=rnd.randint(0, 2), hours=rnd.randint(0, 5))
        _REV19["reviews"].append({
            "id": f"R{_REV19['seq']:03d}", "text": _mask_pii(text), "source": "模拟通道",
            "ts": d.strftime("%Y-%m-%d %H:%M"), "sentiment": sent, "truth": sent,
            "category": _rule_classify(text)["category"],
            "status": "待处理", "reply": "", "reply_style": "", "reply_ts": "", "suggestion": "", "compensate": "",
        })
    return len(_REV19["reviews"])


def _rev19_stats():
    rs = _REV19["reviews"]
    total = len(rs)
    good = sum(1 for r in rs if r["sentiment"] == "good")
    bad = sum(1 for r in rs if r["sentiment"] == "bad")
    pending = sum(1 for r in rs if r["status"] == "待处理")
    bad_pending = [r for r in rs if r["sentiment"] == "bad" and r["status"] == "待处理"]
    return {"total": total, "good": good, "mid": total - good - bad, "bad": bad,
            "pending": pending, "replied": total - pending,
            "good_rate": round(good / total * 100) if total else 0,
            "reply_rate": round((total - pending) / total * 100) if total else 0,
            "bad_pending": bad_pending}


@router.get("/api/tier3/review19/hub")
async def review19_hub():
    rs = sorted(_REV19["reviews"], key=lambda r: r["ts"], reverse=True)
    # 近 7 天趋势（好评率+条数）
    days = []
    for i in range(6, -1, -1):
        d = (datetime.now() - timedelta(days=i)).strftime("%m-%d")
        dr = [r for r in _REV19["reviews"] if r["ts"][5:10] == d]
        g = sum(1 for r in dr if r["sentiment"] == "good")
        days.append({"date": d, "count": len(dr), "good_rate": round(g / len(dr) * 100) if dr else None})
    cat_dist = {}
    for r in _REV19["reviews"]:
        if r["sentiment"] == "bad":
            cat_dist[r["category"]] = cat_dist.get(r["category"], 0) + 1
    return {"ok": True, **_rev19_stats(), "reviews": rs, "trend": days, "cat_dist": cat_dist,
            "engine": _engine(), "disclaimer": "AI生成建议，最终回复以店主为准"}


@router.post("/api/tier3/review19/collect")
async def review19_collect(body: dict):
    """评价接入管道：simulated=内置模拟通道（演示采集→清洗→入库全流程）；paste=店主从美团/点评
    商家后台复制粘贴导入（一行一条）。入库即清洗（PII 打码）→ 差评即时预警。"""
    source = str(body.get("source", "simulated"))
    texts = body.get("texts") or []
    added, new_bad = 0, []
    if source == "simulated":
        n = _sim_seed()
        added += n
    else:
        seen = {r["text"] for r in _REV19["reviews"]}
        for t in texts[:60]:
            t = _mask_pii(str(t).strip())[:100]
            if not t or t in seen:
                continue
            seen.add(t)
            c = _rule_classify(t)
            _REV19["seq"] += 1
            rec = {"id": f"R{_REV19['seq']:03d}", "text": t, "source": "商家后台导入",
                   "ts": _now19()[:16], "sentiment": c["sentiment"], "category": c["category"],
                   "status": "待处理", "reply": "", "reply_style": "", "reply_ts": "",
                   "suggestion": "", "compensate": ""}
            _REV19["reviews"].append(rec)
            added += 1
            if rec["sentiment"] == "bad":
                new_bad.append(rec)
    st = _rev19_stats()
    return {"ok": True, "added": added, "new_bad": new_bad, **st,
            "channels": {"sound": True, "tts": True, "notify": True, "sms": "模拟短信预览（演示不实发）"},
            "note": "差评已触发多通道提醒（提示音/语音播报/浏览器通知/短信预览）" if new_bad else ""}


@router.post("/api/tier3/review19/analyze")
async def review19_analyze():
    """待处理评价批量语义分析：qwen4-max 上下文理解（委婉差评也识别），失败降级规则引擎。"""
    pending = [r for r in _REV19["reviews"] if r["status"] == "待处理"]
    if not pending:
        return {"ok": True, "analyzed": 0, "source": "none", "engine": _engine()}
    labels, source = None, "rule"
    texts = [r["text"] for r in pending]
    system = ("你是餐饮评价分析助手。对每条中文评价输出情感 good(好评)/mid(中评)/bad(差评) 与原因类别"
              "(口味/分量/配送/包装/服务/综合)。注意委婉差评（如「口感有点特别」「分量比上次差了点」）应判 bad/mid。"
              '严格JSON：{"results":[{"i":序号,"sentiment":"good|mid|bad","category":"类别"}]}，数量与输入一致。')
    for attempt in range(2):
        try:
            raw = await asyncio.wait_for(
                llm.chat(_msg(system, "\n".join(f"{i}. {t}" for i, t in enumerate(texts)) +
                              ("（直接给JSON结果）" if attempt else "")),
                         temperature=0.1, max_tokens=1800), timeout=50)
            m = re.search(r"\{[\s\S]*\}", raw or "")
            if m:
                d = json.loads(m.group(0))
                res = d.get("results") if isinstance(d, dict) else None
                if isinstance(res, list) and len(res) == len(texts):
                    labels, source = res, "llm"
                    break
        except Exception as e:
            log.warning("review19 analyze failed: %s", e)
    n = 0
    for i, r in enumerate(pending):
        if labels:
            lab = labels[i] if i < len(labels) else {}
            r["sentiment"] = lab.get("sentiment") if lab.get("sentiment") in ("good", "mid", "bad") else _rule_classify(r["text"])["sentiment"]
            r["category"] = str(lab.get("category") or _rule_classify(r["text"])["category"])[:4]
        else:
            c = _rule_classify(r["text"])
            r["sentiment"], r["category"] = c["sentiment"], c["category"]
        n += 1
    st = _rev19_stats()
    return {"ok": True, "analyzed": n, "source": source, "new_bad": st["bad_pending"], **st,
            "engine": _engine(),
            "note": f"语义分析完成（{source}）：" + (f"新增 {len(st['bad_pending'])} 条差评待处理" if st["bad_pending"] else "暂无差评")}


@router.post("/api/tier3/review19/draft")
async def review19_draft(body: dict):
    """单条评价三风格回复（热情街坊/正式标准/简洁短句）+ 差评处理建议 + 补偿方案。"""
    rid = str(body.get("id", ""))
    r = next((x for x in _REV19["reviews"] if x["id"] == rid), None)
    if not r:
        raise HTTPException(404, f"评价不存在: {rid}")
    system = (
        "你是武汉陶仙居鱼籽炸酱面店的店主（50岁街坊店主，说话接地气有温度）。为顾客评价生成三种风格回复，"
        "差评先真诚道歉再给解决方案；好评真诚感谢不吹嘘。禁止极限词（最正宗/第一/最好吃）与功效说法，"
        "不承诺无法兑现的事，不泄露顾客信息。"
        '严格JSON：{"warm":"热情街坊版(50-80字，带武汉口语感)","formal":"正式标准版(40-60字)","brief":"简洁短句版(20-35字)",'
        '"suggestion":"店主处理建议(仅差评给，30字内，好评给空)"，"compensate":"补偿方案(仅差评给，如 5元无门槛券；好评给空)"}'
    )
    user = f"评价（{r['sentiment']}，{r['category']}）：{r['text']}"
    data, source = None, "rule"
    for attempt in range(2):
        try:
            raw = await asyncio.wait_for(
                llm.chat(_msg(system, user + ("（直接给JSON结果）" if attempt else "")),
                         temperature=0.65 if attempt == 0 else 0.45, max_tokens=900), timeout=45)
            m = re.search(r"\{[\s\S]*\}", raw or "")
            if m:
                d = json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0).strip().strip("`")))
                if isinstance(d, dict) and d.get("warm"):
                    data, source = d, "llm"
                    break
        except Exception as e:
            log.warning("review19 draft failed: %s", e)
    if data is None:
        if r["sentiment"] == "bad":
            data = {"warm": "哎呀真不好意思！您说的问题我们记下了，马上让后厨注意改进，下次您来一定给您做好！多谢您提醒~",
                    "formal": "您好，非常抱歉给您带来不好的体验，我们已将问题反馈给后厨与相关环节，会尽快改进，期待您再次光临。",
                    "brief": "抱歉给您添堵了，已整改，欢迎再来监督。",
                    "suggestion": "建议电话致歉并按店规发放补偿券，优先处理避免差评发酵。",
                    "compensate": _COMPENSATE.get(r["category"], _COMPENSATE["综合"])[1]}
        elif r["sentiment"] == "mid":
            data = {"warm": "多谢您的中肯建议！我们会一点点改进，下次来尝尝新调的味道哈~",
                    "formal": "感谢您的反馈，我们已记录相关建议并持续改进，期待下次为您带来更好的体验。",
                    "brief": "谢谢建议，我们在改进，欢迎再来。",
                    "suggestion": "", "compensate": ""}
        else:
            data = {"warm": "哈哈哈多谢老街坊捧场！您的话就是我们的动力，下次来给您多把葱~",
                    "formal": "感谢您的认可与支持，我们会继续保持品质，期待您再次光临。",
                    "brief": "谢谢好评，欢迎常来！",
                    "suggestion": "", "compensate": ""}
        source = "rule"
    # 确定性补偿档位兜底 + 禁词闸口（复用 #20 的 _ad_scan，双保险）
    try:
        from .tier2_routes import _ad_scan
        hits = []
        for k in ("warm", "formal", "brief"):
            data[k], h = _ad_scan(data.get(k, ""))
            hits.extend(h)
    except Exception:
        hits = []
    if r["sentiment"] == "bad" and not data.get("compensate"):
        data["compensate"] = _COMPENSATE.get(r["category"], _COMPENSATE["综合"])[1]
    if r["sentiment"] == "bad":
        data.setdefault("suggestion", "")
        if not data.get("suggestion"):
            data["suggestion"] = _COMPENSATE.get(r["category"], _COMPENSATE["综合"])[1] + "，并电话致歉"
    r["drafts"] = data
    r["draft_hits"] = hits
    return {"ok": True, "id": rid, "drafts": data, "banned_hits": hits, "source": source,
            "engine": _engine(), "note": "AI生成建议，最终回复以店主为准"}


@router.post("/api/tier3/review19/send")
async def review19_send(body: dict):
    """店主确认发送（人闸口）：差评回复同步进 #18 经营中枢（口碑→经营联动）。"""
    rid, reply = str(body.get("id", "")), str(body.get("reply", "")).strip()[:200]
    r = next((x for x in _REV19["reviews"] if x["id"] == rid), None)
    if not r:
        raise HTTPException(404, f"评价不存在: {rid}")
    if not reply:
        raise HTTPException(400, "回复内容不能为空")
    try:
        from .tier2_routes import _ad_scan
        reply, hits = _ad_scan(reply)
        if hits:
            return {"ok": False, "note": f"回复含违规词已自动清理并拦截：{hits}，请修改后再发", "banned_hits": hits}
    except Exception:
        pass
    r["reply"], r["reply_ts"], r["status"] = reply, _now19()[:16], "已回复"
    synced = False
    if r["sentiment"] == "bad":
        try:
            from .tier2_routes import _LEDGER_REVIEWS
            _LEDGER_REVIEWS.append({"date": _now()[:10], "text": r["text"], "tags": [r["category"]], "rating": 2})
            synced = True
        except Exception:
            pass
    return {"ok": True, "id": rid, "reply_ts": r["reply_ts"], "synced_18": synced,
            "undo_until": "发送后 2 小时内可撤回", "engine": _engine(),
            "note": "已发送并留痕" + ("；差评已同步 #18 经营中枢" if synced else "")}


@router.post("/api/tier3/review19/undo")
async def review19_undo(body: dict):
    """误发撤回：发送后 2 小时内可撤回（回到待处理，留撤回痕迹）。"""
    rid = str(body.get("id", ""))
    r = next((x for x in _REV19["reviews"] if x["id"] == rid), None)
    if not r or r["status"] != "已回复":
        raise HTTPException(400, "仅已回复的评价可撤回")
    sent = datetime.strptime(r["reply_ts"], "%Y-%m-%d %H:%M")
    if datetime.now() - sent > timedelta(hours=2):
        return {"ok": False, "note": "已超过 2 小时撤回窗口"}
    r["status"], r["reply_ts"] = "待处理", r["reply_ts"] + "（已撤回）"
    r["reply"] = ""
    return {"ok": True, "note": "已撤回，回到待处理", "engine": _engine()}


@router.get("/api/tier3/review19/alerts")
async def review19_alerts():
    """差评预警：未处理差评列表 + 提醒通道状态（前端据此触发声音/TTS/浏览器通知/短信预览）。"""
    st = _rev19_stats()
    return {"ok": True, "bad_pending": st["bad_pending"], "pending": st["pending"],
            "channels": {"sound": True, "tts": True,
                         "notify": True, "sms": "模拟短信预览（比赛环境不实发短信）"}}


@router.get("/api/tier3/review19/weekly")
async def review19_weekly():
    """口碑周报复盘：LLM 汇总差评原因 + 改进建议（同步给 #18 经营分析用）。"""
    bad = [r for r in _REV19["reviews"] if r["sentiment"] == "bad"]
    st = _rev19_stats()
    cat_summary = {}
    for r in bad:
        cat_summary[r["category"]] = cat_summary.get(r["category"], 0) + 1
    facts = f"差评共{st['bad']}条：{'; '.join(f'{k}{v}条' for k, v in sorted(cat_summary.items(), key=lambda kv: -kv[1]))}；样本：{' / '.join(r['text'][:20] for r in bad[:6])}"
    system = ("你是面馆店主的口碑参谋。根据差评汇总给出复盘：主要问题、最该先改的一件事、一句给店主的话。"
              "禁止极限词。严格JSON：{\"top_issue\":\"...\",\"first_action\":\"...\",\"note_to_owner\":\"...\"}。")
    data, source = None, "rule"
    try:
        raw = await asyncio.wait_for(llm.chat(_msg(system, facts), temperature=0.4, max_tokens=400), timeout=45)
        m = re.search(r"\{[\s\S]*\}", raw or "")
        if m:
            d = json.loads(m.group(0))
            if isinstance(d, dict) and d.get("top_issue"):
                data, source = d, "llm"
    except Exception as e:
        log.warning("review19 weekly failed: %s", e)
    if data is None:
        top = max(cat_summary.items(), key=lambda kv: kv[1]) if cat_summary else ("综合", 0)
        data = {"top_issue": f"{top[0]}类差评最多（{top[1]} 条）",
                "first_action": "优先整改" + top[0] + "环节，本周复查出品标准",
                "note_to_owner": "差评要当天回复当天处理，别让问题过夜。"}
        source = "rule"
    return {"ok": True, "source": source, "bad_total": st["bad"], "cat_summary": cat_summary, **data,
            "engine": _engine(), "disclaimer": "AI生成建议，仅供参考"}
