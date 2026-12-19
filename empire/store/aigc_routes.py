# -*- coding: utf-8 -*-
"""SAIG #25 AIGC 作品标识和版权自查工具 · 专业级合规管理中枢

全链路：显性标识智能识别(qwen4-max 看图) → 隐式元数据读写(前端本地二进制)
→ 素材版权溯源登记 → 合规风险分级(qwen4-max) → 完整 PDF 报告导出(reportlab)。

SPU 分工：人定合规规则/审核结论；AI 执行检测/评估/报告。所有输出标注
「AI 辅助检测，最终合规结论以人工审核为准」。红线：不提供任何去除标识功能。

官方 API（key 只从 .env 读，不写入代码/页面）：
- 文本+看图 qwen4-max        → {base}/chat/completions（base64 图片输入，实测可用）
- 图片      wan2.7-image-pro → {base}/images/generations（临时 URL 立即落盘）
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response

from config.settings import settings

router = APIRouter(tags=["saig-aigc25"])
log = logging.getLogger("empire.aigc25")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
ASSET_DIR = os.path.join(ROOT, "empire", "frontend", "tier3", "assets", "aigc25")
TESTS_DIR = os.path.join(ASSET_DIR, "tests")

QWEN_BASE = settings.markyin_base_url
QWEN_KEY = settings.markyin_api_key
QWEN_MODEL = settings.markyin_fast_model          # qwen4-max
IMG_MODEL = settings.markyin_image_model          # wan2.7-image-pro

_DEBUG = {"vision_calls": 0, "risk_calls": 0, "last_error": "", "last_ms": 0,
          "avg_ms": 0.0, "_ms_total": 0.0}
# 官方限制同选手同类请求并发；文本/看图信号量限 3，图片限 2
_SEM_CHAT = asyncio.Semaphore(3)
_SEM_IMG = asyncio.Semaphore(2)


def _client(timeout_s: float):
    import httpx
    from openai import AsyncOpenAI
    # trust_env=False：防止进程继承的代理环境变量劫持官方 API
    return AsyncOpenAI(base_url=QWEN_BASE, api_key=QWEN_KEY, timeout=timeout_s, max_retries=0,
                       http_client=httpx.AsyncClient(trust_env=False, timeout=timeout_s))


def _extract_json(content: str) -> dict | None:
    content = re.sub(r"^```(json)?|```$", "", content.strip(), flags=re.M).strip()
    m = re.search(r"\{[\s\S]*\}", content)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


async def _qwen_vision(image_bytes: bytes, mime: str = "image/png",
                       timeout_s: float = 60.0) -> dict | None:
    """qwen4-max 看图识标：语义级识别显式 AI 标识/水印/文字标注。

    注意 qwen4-max 为 reasoning 模型，max_tokens 必须给足（≥4000），
    否则思考耗尽 token 后 content 为空。
    """
    if not QWEN_KEY:
        _DEBUG["last_error"] = "MARKYIN_API_KEY 未配置(.env)"
        return None
    # 缩到 ≤1024 控制传输体积（识别角标足够），保持比例
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(image_bytes))
        img = img.convert("RGB")
        if max(img.size) > 1024:
            img.thumbnail((1024, 1024))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=90)
        image_bytes, mime = buf.getvalue(), "image/jpeg"
    except Exception:
        pass
    b64 = base64.b64encode(image_bytes).decode()
    system = (
        "你是AIGC内容合规检测助手。仔细检查图片全部区域（尤其四角、边缘、半透明叠加层），"
        "判断是否包含AI生成相关标识：如「AI生成」「人工智能生成」「AIGC」「AI Generated」"
        "「即梦AI」「文心一格」等平台水印、模型名水印(Stable Diffusion/Midjourney/DALL-E等)。"
        "标识可能很小、半透明、与背景颜色接近，请放大注意力检查角落。"
        "画面中的普通业务文字（如标题、价格）不算AI标识。"
        '只返回JSON：{"has_ai_mark":true/false,"mark_position":"位置描述或空",'
        '"confidence":0到1,"mark_type":"显式水印/文字标注/平台角标/无","mark_text":"标识原文或空"}'
    )
    t0 = time.time()
    async with _SEM_CHAT:
        _DEBUG["vision_calls"] += 1
        try:
            client = _client(timeout_s)
            resp = await asyncio.wait_for(
                client.chat.completions.create(
                    model=QWEN_MODEL, temperature=0.1, max_tokens=4000,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": [
                            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                            {"type": "text", "text": "检测这张图片是否含AI生成标识，按JSON返回。"},
                        ]},
                    ]), timeout=timeout_s)
            content = (resp.choices[0].message.content or "").strip()
            data = _extract_json(content)
            ms = (time.time() - t0) * 1000
            _DEBUG["last_ms"] = int(ms)
            _DEBUG["_ms_total"] += ms
            n = _DEBUG["vision_calls"] + _DEBUG["risk_calls"]
            _DEBUG["avg_ms"] = round(_DEBUG["_ms_total"] / max(n, 1))
            if data is None:
                _DEBUG["last_error"] = "vision 非JSON: " + content[:80]
                return None
            _DEBUG["last_error"] = ""
            return data
        except Exception as e:
            _DEBUG["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
            return None


async def _qwen_json(system: str, user: str, *, temperature: float = 0.2,
                     max_tokens: int = 8000, timeout_s: float = 60.0) -> dict | None:
    if not QWEN_KEY:
        return None
    t0 = time.time()
    async with _SEM_CHAT:
        _DEBUG["risk_calls"] += 1
        try:
            client = _client(timeout_s)
            resp = await asyncio.wait_for(
                client.chat.completions.create(
                    model=QWEN_MODEL, temperature=temperature, max_tokens=max_tokens,
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}]), timeout=timeout_s)
            data = _extract_json(resp.choices[0].message.content or "")
            ms = (time.time() - t0) * 1000
            _DEBUG["last_ms"] = int(ms)
            _DEBUG["_ms_total"] += ms
            n = _DEBUG["vision_calls"] + _DEBUG["risk_calls"]
            _DEBUG["avg_ms"] = round(_DEBUG["_ms_total"] / max(n, 1))
            if data is None:
                _DEBUG["last_error"] = "risk 非JSON"
            else:
                _DEBUG["last_error"] = ""
            return data
        except Exception as e:
            _DEBUG["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
            return None


# ===========================================================================
# 审计：EventLog 落库（人决策·AI执行·可追溯）
# ===========================================================================
async def _audit(action: str, detail: str, operator: str = "用户（SPU决策人）",
                 severity: str = "success") -> bool:
    try:
        from empire.common.db import SessionLocal, EventLog
        rec = {"ts": datetime.now().isoformat(timespec="seconds"), "order": "#25",
               "action": action, "detail": detail[:500], "operator": operator}
        async with SessionLocal() as s:
            s.add(EventLog(
                event_id=uuid.uuid4().hex[:64], event_type="com.saig.aigc25",
                short_type="aigc25.decision", source="aigc_compliance_hub",
                subject="#25", severity=severity, module="store", label=action[:60],
                data_json=json.dumps(rec, ensure_ascii=False), raw_json="{}"))
            await s.commit()
        return True
    except Exception as e:
        log.warning("aigc25 audit failed: %s", e)
        return False


# ===========================================================================
# 引擎状态
# ===========================================================================
@router.get("/api/aigc/engine")
async def engine():
    return {"ok": True, "configured": bool(QWEN_KEY),
            "engine": {"model": QWEN_MODEL, "img_model": IMG_MODEL, "base": QWEN_BASE},
            "capabilities": ["vision_detect", "risk_grading", "pdf_report", "image_gen", "audit_db"],
            "debug": {k: v for k, v in _DEBUG.items() if not k.startswith("_")},
            "note": "qwen4-max 语义识标 + wan2.7-image-pro 视觉素材；key 仅存 .env 本地"}


# ===========================================================================
# 20 张标准测试集
# ===========================================================================
@router.get("/api/aigc/testset")
async def testset():
    mf = os.path.join(TESTS_DIR, "manifest.json")
    if not os.path.exists(mf):
        from empire.store.aigc_testset_gen import build
        await asyncio.to_thread(build)
    with open(mf, "r", encoding="utf-8") as f:
        return {"ok": True, **json.load(f)}


# ===========================================================================
# 显式标识检测：单图（前端上传 base64 或指定测试图 url）
# ===========================================================================
async def _load_image(body: dict) -> tuple[bytes, str]:
    if body.get("image_b64"):
        raw = str(body["image_b64"])
        if "," in raw[:80]:
            raw = raw.split(",", 1)[1]
        return base64.b64decode(raw), str(body.get("mime", "image/png"))
    url = str(body.get("url", ""))
    # 只允许站内测试集路径，防 SSRF
    m = re.fullmatch(r"/static/tier3/assets/aigc25/tests/([\w.\-]+)", url)
    if not m:
        raise HTTPException(400, "需提供 image_b64 或站内测试图 url")
    path = os.path.join(TESTS_DIR, m.group(1))
    if not os.path.exists(path):
        raise HTTPException(404, "测试图不存在")
    with open(path, "rb") as f:
        return f.read(), ("image/jpeg" if path.endswith(".jpg") else "image/png")


@router.post("/api/aigc/detect")
async def detect(body: dict):
    raw, mime = await _load_image(body)
    t0 = time.time()
    sem = await _qwen_vision(raw, mime)
    ms = int((time.time() - t0) * 1000)
    if sem is None:
        return {"ok": False, "source": "rule", "note": "qwen4-max 未响应，前端降级本地规则",
                "debug": {k: v for k, v in _DEBUG.items() if not k.startswith("_")}}
    return {"ok": True, "source": "llm", "engine": {"model": QWEN_MODEL}, "ms": ms,
            "has_ai_mark": bool(sem.get("has_ai_mark")),
            "mark_position": str(sem.get("mark_position", "")),
            "confidence": float(sem.get("confidence", 0) or 0),
            "mark_type": str(sem.get("mark_type", "")),
            "mark_text": str(sem.get("mark_text", ""))}


@router.post("/api/aigc/detect/batch")
async def detect_batch(body: dict):
    """批量检测（≤20 张，服务端并发 3）。items: [{key, url|image_b64}]"""
    items = (body.get("items") or [])[:20]
    if not items:
        raise HTTPException(400, "items 不能为空")

    async def one(it: dict) -> dict:
        key = str(it.get("key", ""))
        try:
            raw, mime = await _load_image(it)
        except HTTPException as e:
            return {"key": key, "ok": False, "note": str(e.detail)}
        sem = await _qwen_vision(raw, mime)
        if sem is None:
            return {"key": key, "ok": False, "note": _DEBUG["last_error"] or "LLM未响应"}
        return {"key": key, "ok": True, "has_ai_mark": bool(sem.get("has_ai_mark")),
                "mark_position": str(sem.get("mark_position", "")),
                "confidence": float(sem.get("confidence", 0) or 0),
                "mark_type": str(sem.get("mark_type", "")),
                "mark_text": str(sem.get("mark_text", ""))}

    t0 = time.time()
    results = await asyncio.gather(*(one(it) for it in items))
    ok_n = sum(1 for r in results if r["ok"])
    await _audit("批量显式标识检测", f"{len(items)}张，成功{ok_n}张，耗时{int(time.time()-t0)}s",
                 operator="AI执行层(qwen4-max)")
    return {"ok": True, "source": "llm", "engine": {"model": QWEN_MODEL},
            "total": len(items), "succeeded": ok_n,
            "elapsed_s": round(time.time() - t0, 1), "results": results}


# ===========================================================================
# 版权风险分级（qwen4-max + 法规知识库）
# ===========================================================================
_LAWS = [
    {"name": "《人工智能生成合成内容标识办法》", "effective": "2025-09-01",
     "clauses": [
         {"id": "第四条", "text": "服务提供者提供的生成合成内容属于《互联网信息服务深度合成管理规定》第十七条第一款情形的，应当按照要求对生成合成内容添加显式标识。"},
         {"id": "第五条", "text": "服务提供者应当在生成合成内容的文件元数据中添加隐式标识，隐式标识包含生成合成内容属性信息、服务提供者名称或者编码、内容编号等制作要素信息。"},
         {"id": "第十条", "text": "任何组织和个人不得恶意删除、篡改、伪造、隐匿本办法规定的生成合成内容标识，不得为他人实施上述恶意行为提供工具或者服务。"}]},
    {"name": "《生成式人工智能服务管理暂行办法》", "effective": "2023-08-15",
     "clauses": [
         {"id": "第七条", "text": "生成式人工智能服务提供者应当依法开展预训练、优化训练等训练数据处理活动，使用具有合法来源的数据和基础模型；涉及知识产权的，不得侵害他人依法享有的知识产权。"},
         {"id": "第十二条", "text": "提供者应当按照《互联网信息服务深度合成管理规定》对图片、视频等生成内容进行标识。"},
         {"id": "第十四条", "text": "提供者发现违法内容的，应当及时采取停止生成、停止传输、消除等处置措施。"}]},
]


@router.get("/api/aigc/laws")
async def laws():
    return {"ok": True, "laws": _LAWS}


_RISK_SYSTEM = (
    "你是AIGC作品版权合规评估专家。根据作品信息评估版权与标识合规风险，分三级：\n"
    "低=AI原创生成+公有领域/已获商用授权素材且标识齐全；\n"
    "中=素材来源不明、非商用授权用于商用、缺显式或隐式标识之一；\n"
    "高=明确侵权素材、未授权肖像/商标、去除他人AI标识。\n"
    "法规依据只能引用：《人工智能生成合成内容标识办法》(2025-09-01施行)第四/五/十条、"
    "《生成式人工智能服务管理暂行办法》(2023-08-15施行)第七/十二/十四条。\n"
    '只返回JSON：{"risk":"低/中/高","score":0到100(合规分,越高越合规),'
    '"reasons":["风险点，每条40字内"],"suggestions":["整改建议，每条40字内"],'
    '"law_refs":["法规名+条款号"],"summary":"综合结论60字内"}'
)


@router.post("/api/aigc/risk")
async def risk(body: dict):
    info = {
        "作品名称": str(body.get("title", ""))[:60],
        "素材来源": str(body.get("source", ""))[:120],
        "授权类型": str(body.get("license", ""))[:40],
        "使用场景": str(body.get("usage", ""))[:60],
        "使用模型": str(body.get("model", ""))[:40],
        "显式标识": "有" if body.get("explicit") else "无",
        "隐式元数据标识": "有" if body.get("implicit") else "无",
    }
    data = await _qwen_json(_RISK_SYSTEM, json.dumps(info, ensure_ascii=False),
                            temperature=0.2, max_tokens=8000)
    if not data or data.get("risk") not in ("低", "中", "高"):
        # 本地规则降级（确定性）
        if not body.get("explicit") and not body.get("implicit"):
            r, score = "中", 55
            reasons = ["显式与隐式标识均缺失"]
            sugg = ["一键添加双标识后复检"]
            refs = ["《人工智能生成合成内容标识办法》第四条、第五条"]
        elif not body.get("explicit") or not body.get("implicit"):
            r, score = "中", 72
            reasons = ["双标识不齐（缺" + ("显式" if not body.get("explicit") else "隐式") + "）"]
            sugg = ["补齐缺失标识"]
            refs = ["《人工智能生成合成内容标识办法》第四条、第五条"]
        else:
            r, score = "低", 92
            reasons, sugg = [], ["保持双标识与来源登记"]
            refs = ["《人工智能生成合成内容标识办法》第四条、第五条"]
        await _audit("版权风险分级(降级)", f"{info['作品名称']} → {r}风险", operator="本地规则(降级)", severity="warning")
        return {"ok": True, "source": "rule", "risk": r, "score": score, "reasons": reasons,
                "suggestions": sugg, "law_refs": refs,
                "summary": "LLM未响应，按标识完整性规则降级评估；最终以人工审核为准。"}
    await _audit("版权风险分级", f"{info['作品名称']} → {data.get('risk')}风险 score={data.get('score')}",
                 operator="AI执行层(qwen4-max)",
                 severity={"低": "success", "中": "warning", "高": "error"}.get(data.get("risk"), "info"))
    return {"ok": True, "source": "llm", "engine": {"model": QWEN_MODEL}, **data}


# ===========================================================================
# 合规报告 PDF（reportlab，中文 STSong-Light，专业排版）
# ===========================================================================
@router.post("/api/aigc/report")
async def report(body: dict):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas as pdfcanvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont

    try:
        pdfmetrics.getFont("STSong-Light")
    except KeyError:
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    F = "STSong-Light"

    title = str(body.get("title", "AIGC作品合规自查报告"))[:60]
    works = body.get("works") or []          # [{name,source,license,model,time,explicit,implicit,risk,score}]
    stats = body.get("stats") or {}          # {total,marked,unmarked,accuracy}
    risks = body.get("risks") or []          # [{name,risk,reasons,suggestions,law_refs}]
    operator = str(body.get("operator", "SPU决策人"))[:30]

    buf = io.BytesIO()
    c = pdfcanvas.Canvas(buf, pagesize=A4)
    Wp, Hp = A4
    BLUE = (0.231, 0.431, 0.941)
    INK = (0.118, 0.161, 0.231)
    GREY = (0.392, 0.455, 0.545)

    def header(pg_title: str):
        c.setFillColorRGB(*BLUE)
        c.rect(0, Hp - 14 * mm, Wp, 14 * mm, fill=1, stroke=0)
        c.setFillColorRGB(1, 1, 1)
        c.setFont(F, 11)
        c.drawString(18 * mm, Hp - 9.2 * mm, "SAIG #25 · AIGC 内容合规中枢")
        c.drawRightString(Wp - 18 * mm, Hp - 9.2 * mm, pg_title)
        c.setFillColorRGB(*INK)

    def footer():
        c.setFont(F, 7.5)
        c.setFillColorRGB(*GREY)
        c.drawString(18 * mm, 10 * mm, "AI 辅助检测，最终合规结论以人工审核为准 · 生成引擎 qwen4-max / reportlab · 不提供任何去除标识功能")
        c.drawRightString(Wp - 18 * mm, 10 * mm, datetime.now().strftime("%Y-%m-%d %H:%M"))
        c.setFillColorRGB(*INK)

    y = Hp - 30 * mm

    def ensure(space: float, pg: str = "合规自查报告（续）"):
        nonlocal y
        if y - space < 22 * mm:
            footer(); c.showPage(); header(pg)
            y = Hp - 26 * mm

    def line(txt: str, size=10.5, indent=0, color=INK, lead=None):
        nonlocal y
        lead = lead or size * 1.65
        ensure(lead)
        c.setFont(F, size)
        c.setFillColorRGB(*color)
        # 简单按宽度折行
        maxw = Wp - 36 * mm - indent
        cur = ""
        for ch in txt:
            if pdfmetrics.stringWidth(cur + ch, F, size) > maxw:
                c.drawString(18 * mm + indent, y, cur); y -= lead; ensure(lead)
                c.setFont(F, size); c.setFillColorRGB(*color)
                cur = ch
            else:
                cur += ch
        if cur:
            c.drawString(18 * mm + indent, y, cur); y -= lead
        c.setFillColorRGB(*INK)

    header("合规自查报告")
    c.setFont(F, 21)
    c.setFillColorRGB(*INK)
    c.drawString(18 * mm, y, title)
    y -= 12 * mm
    line(f"报告编号：AIGC25-{datetime.now().strftime('%Y%m%d%H%M%S')}    审核责任人（人）：{operator}", 10, color=GREY)
    line("依据：《人工智能生成合成内容标识办法》（2025-09-01施行）、《生成式人工智能服务管理暂行办法》（2023-08-15施行）", 10, color=GREY)
    y -= 4 * mm

    c.setFont(F, 14); c.setFillColorRGB(*BLUE)
    ensure(12 * mm); c.drawString(18 * mm, y, "一、标识检测总览"); y -= 8 * mm
    c.setFillColorRGB(*INK)
    total = stats.get("total", len(works))
    line(f"检测图片总数：{total}    判定有 AI 标识：{stats.get('marked', '—')}    无标识：{stats.get('unmarked', '—')}")
    if stats.get("accuracy") is not None:
        line(f"标准测试集判定准确率：{stats.get('correct', '—')}/{stats.get('total', 20)}（{stats['accuracy']}%），验收线 ≥18/20")
    line("检测方法：显式标识由 qwen4-max 语义级看图识别（不依赖固定像素匹配）；隐式标识解析 PNG tEXt/iTXt 与 JPEG EXIF/COM 二进制字段。", 10, color=GREY)
    y -= 3 * mm

    c.setFont(F, 14); c.setFillColorRGB(*BLUE)
    ensure(12 * mm); c.drawString(18 * mm, y, "二、素材来源登记清单"); y -= 8 * mm
    c.setFillColorRGB(*INK)
    if works:
        for i, w in enumerate(works[:40], 1):
            mark = ("显式" if w.get("explicit") else "") + ("+" if w.get("explicit") and w.get("implicit") else "") + ("隐式" if w.get("implicit") else "")
            line(f"{i}. {w.get('name', '')} ｜ 来源：{w.get('source', '未登记')} ｜ 授权：{w.get('license', '未登记')} ｜ 模型：{w.get('model', '—')} ｜ 标识：{mark or '无'}", 10)
    else:
        line("（暂无登记作品）", 10, color=GREY)
    y -= 3 * mm

    c.setFont(F, 14); c.setFillColorRGB(*BLUE)
    ensure(12 * mm); c.drawString(18 * mm, y, "三、版权风险评估与整改建议"); y -= 8 * mm
    c.setFillColorRGB(*INK)
    if risks:
        for r in risks[:20]:
            lv = r.get("risk", "中")
            col = {"低": (0.13, 0.77, 0.37), "中": (0.96, 0.62, 0.04), "高": (0.94, 0.27, 0.27)}.get(lv, GREY)
            ensure(10 * mm)
            c.setFont(F, 11.5); c.setFillColorRGB(*col)
            c.drawString(18 * mm, y, f"● {r.get('name', '')} —— {lv}风险")
            y -= 7 * mm
            c.setFillColorRGB(*INK)
            for x in r.get("reasons", []):
                line("风险：" + str(x), 10, indent=6 * mm)
            for x in r.get("suggestions", []):
                line("整改：" + str(x), 10, indent=6 * mm)
            if r.get("law_refs"):
                line("依据：" + "；".join(str(t) for t in r["law_refs"]), 9.5, indent=6 * mm, color=GREY)
            y -= 2 * mm
    else:
        line("（暂无风险评估记录，可在工具中对登记作品逐件评估）", 10, color=GREY)
    y -= 3 * mm

    c.setFont(F, 14); c.setFillColorRGB(*BLUE)
    ensure(12 * mm); c.drawString(18 * mm, y, "四、法规依据与合规声明"); y -= 8 * mm
    c.setFillColorRGB(*INK)
    for law in _LAWS:
        line(f"{law['name']}（{law['effective']} 施行）", 10.5)
        for cl in law["clauses"]:
            line(f"{cl['id']}：{cl['text']}", 9.5, indent=5 * mm, color=GREY)
    y -= 2 * mm
    line("声明：本报告由 AI 辅助生成（检测/评估/排版），最终合规结论以人工审核为准（SPU：人做决策，AI 做执行）。"
         "本工具不提供任何删除、篡改、伪造、隐匿 AI 标识的功能。素材来源登记由创作者如实申报，不伪造版权归属。", 10)
    footer()
    c.save()
    buf.seek(0)
    await _audit("导出合规报告PDF", f"{title} · 作品{len(works)}件 · 风险{len(risks)}条", operator=operator)
    fname = f"AIGC25_compliance_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    return Response(content=buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"',
                             "X-Engine": "qwen4-max+reportlab", "X-Source": "real"})


# ===========================================================================
# 视觉素材生成（wan2.7-image-pro，报告封面/空状态插画，落盘持久化）
# ===========================================================================
@router.post("/api/aigc/visual")
async def visual(body: dict):
    prompt = str(body.get("prompt", "")).strip()
    filename = str(body.get("filename", "")).strip()
    if not prompt or not re.fullmatch(r"[\w\-]+", filename):
        raise HTTPException(400, "prompt 与 filename(仅字母数字-_) 必填")
    path = os.path.join(ASSET_DIR, filename + ".png")
    if os.path.exists(path) and not body.get("force"):
        return {"ok": True, "url": "/static/tier3/assets/aigc25/" + filename + ".png",
                "cached": True, "model": IMG_MODEL}
    if not QWEN_KEY:
        return {"ok": False, "note": "未配置官方Key"}
    async with _SEM_IMG:
        for attempt in range(3):
            try:
                import httpx
                async with httpx.AsyncClient(trust_env=False, timeout=150, follow_redirects=True) as hc:
                    r = await hc.post(f"{QWEN_BASE}/images/generations",
                                      headers={"Authorization": f"Bearer {QWEN_KEY}"},
                                      json={"model": IMG_MODEL, "prompt": prompt, "n": 1,
                                            "size": str(body.get("size", "1024x1024")), "stream": False})
                    if r.status_code == 429:
                        await asyncio.sleep(4 * (attempt + 1))
                        continue
                    if r.status_code != 200:
                        return {"ok": False, "note": f"HTTP {r.status_code}: {r.text[:120]}"}
                    data = r.json().get("data", [])
                    if not data:
                        return {"ok": False, "note": "空data"}
                    item = data[0]
                    if item.get("url"):
                        img = await hc.get(item["url"])
                        raw = img.content if img.status_code == 200 else None
                    elif item.get("b64_json"):
                        raw = base64.b64decode(item["b64_json"])
                    else:
                        raw = None
                    if not raw or len(raw) < 1000:
                        return {"ok": False, "note": "图片下载失败"}
                    os.makedirs(ASSET_DIR, exist_ok=True)
                    with open(path, "wb") as f:
                        f.write(raw)
                    await _audit("生成视觉素材", f"{filename} ({len(raw)}B)", operator="AI执行层(wan2.7-image-pro)")
                    return {"ok": True, "url": "/static/tier3/assets/aigc25/" + filename + ".png",
                            "bytes": len(raw), "model": IMG_MODEL}
            except Exception as e:
                if attempt == 2:
                    return {"ok": False, "note": f"{type(e).__name__}: {str(e)[:120]}"}
                await asyncio.sleep(3)
    return {"ok": False, "note": "429 限流重试耗尽"}


# ===========================================================================
# 审计查询 / CSV 导出（评委可复核）
# ===========================================================================
@router.get("/api/aigc/audit")
async def audit_list(limit: int = 20):
    rows = []
    try:
        from empire.common.db import SessionLocal, EventLog
        from sqlalchemy import select, desc
        async with SessionLocal() as s:
            res = await s.execute(select(EventLog)
                                  .where(EventLog.event_type == "com.saig.aigc25")
                                  .order_by(desc(EventLog.id)).limit(min(limit, 100)))
            for r in res.scalars():
                try:
                    d = json.loads(r.data_json or "{}")
                except Exception:
                    d = {}
                rows.append({"ts": d.get("ts", ""), "action": r.label, "detail": d.get("detail", ""),
                             "operator": d.get("operator", ""), "severity": r.severity})
    except Exception as e:
        log.warning("audit list failed: %s", e)
    return {"ok": True, "records": rows}


@router.get("/api/aigc/audit/export")
async def audit_export():
    import csv
    data = await audit_list(limit=100)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["时间", "动作", "操作人(人/AI)", "内容快照", "级别"])
    for r in data["records"]:
        w.writerow([r["ts"], r["action"], r["operator"], r["detail"], r["severity"]])
    return Response(content=buf.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="AIGC25_audit.csv"'})
