"""SAIG #30 — OPC 市集摊主一句话开店

三句话 → AI 自动生成店铺页、商品卡、知识库、二维码。
"""
from __future__ import annotations

import json
import logging
import qrcode
import io
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from empire.common.db import OPCStore, OPCStoreProduct, SessionLocal, EventLog
from empire.common.llm import chat, chat_json

log = logging.getLogger("empire.opc")
router = APIRouter(tags=["opc"])


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------
class GenerateRequest(BaseModel):
    sentences: list[str] = Field(min_length=3, max_length=3, description="摊主说的三句话")


class ChatRequest(BaseModel):
    message: str
    visitor_name: str = "顾客"


class OrderItem(BaseModel):
    name: str
    qty: int = 1
    price: str = "待确认"


class OrderRequest(BaseModel):
    customer_name: str = "匿名顾客"
    phone: str = ""
    note: str = ""
    items: list[OrderItem]


# ---------------------------------------------------------------------------
# LLM prompt — 三句话 → 完整店铺
# ---------------------------------------------------------------------------
GENERATE_SYSTEM = """你是一个武汉市黎黄陂路 OPC 市集的店铺策划师。摊主用三句话告诉你他/她的情况，
你要帮他/她生成一个可直接上线的小店。严格遵守以下规则：

1. 店铺描述必须基于摊主给的信息，不要编造摊主没提到的经历。
2. 商品的价格和库存，如果摊主没给，统一写"待确认"（字符串，不是数字）。
3. 商品描述不要夸大，不要用"最好"、"第一"、"顶级"等极限词（广告法红线）。
4. 生成的回答必须是合法的 JSON，能被 json.loads() 解析。

输出格式：
{
  "shop_name": "店铺名称（6字以内，有市集小店感）",
  "tagline": "一句话定位（20字以内）",
  "description": "品牌介绍（3-5句，亲切）",
  "style_keywords": ["关键词1", "关键词2", "关键词3"],
  "accent_color": "#xxxxxx（一个好看的主色）",
  "products": [
    {
      "name": "商品名",
      "category": "分类",
      "description": "商品描述（1-2句）",
      "price": "价格 或 待确认",
      "stock": "库存 或 待确认",
      "highlights": ["亮点1", "亮点2"]
    }
  ],
  "knowledge_base": {
    "owner": "摊主姓名/称呼（从输入提取）",
    "greeting": "对顾客的欢迎语",
    "faq": [
      {"q": "常见问题", "a": "回答"},
      {"q": "常见问题", "a": "回答"}
    ],
    "not_covered": "顾客如果问不知道的问题怎么回复（一句话，礼貌引导联系摊主）"
  }
}

生成 3-6 款商品。knowledge_base 里至少 3 条 FAQ。"""


# ---------------------------------------------------------------------------
# POST /api/opc/generate — 三句话生成店铺
# ---------------------------------------------------------------------------
@router.post("/api/opc/generate")
async def generate_store(req: GenerateRequest):
    sentences = [s.strip() for s in req.sentences if s.strip()]
    if len(sentences) < 3:
        raise HTTPException(400, "请提供完整的三句话")

    prompt = f"""摊主的三句话：
1. {sentences[0]}
2. {sentences[1]}
3. {sentences[2]}

请按系统提示的 JSON 格式生成完整的店铺方案。"""

    start = datetime.utcnow()
    messages = [
        {"role": "system", "content": GENERATE_SYSTEM},
        {"role": "user", "content": prompt},
    ]
    result = await chat_json(messages)
    elapsed = (datetime.utcnow() - start).total_seconds()

    if not result:
        # LLM 不可用时的降级方案 — 用模板
        log.warning("LLM unavailable — using template fallback")
        result = _template_fallback(sentences)

    # 从 shop_name 生成 slug
    raw_name = result.get("shop_name", "我的小店")
    slug = _make_slug(raw_name)

    owner_name = _extract_owner(sentences)

    async with SessionLocal() as session:
        store = OPCStore(
            slug=slug,
            shop_name=raw_name,
            owner_name=owner_name,
            tagline=result.get("tagline", ""),
            description=result.get("description", ""),
            style_keywords=result.get("style_keywords", []),
            raw_input=sentences,
            knowledge_base=result.get("knowledge_base", {}),
            accent_color=result.get("accent_color", "#c0392b"),
            status="live",
        )
        session.add(store)
        await session.flush()

        products = result.get("products", [])
        for i, p in enumerate(products):
            session.add(OPCStoreProduct(
                store_id=store.id,
                name=p.get("name", f"商品{i+1}"),
                category=p.get("category", ""),
                description=p.get("description", ""),
                price=str(p.get("price", "待确认")),
                stock=str(p.get("stock", "待确认")),
                highlights=p.get("highlights", []),
                sort_order=i,
            ))

        await session.commit()

        # ===== 写 EventLog 审计（底座事件总线）=====
        import uuid as _u
        ev = EventLog(
            event_id=_u.uuid4().hex,
            event_type="com.empire.opc.store.generated",
            short_type="store.generated",
            source="opc_routes",
            subject=slug,
            severity="success",
            module="opc",
            label="store-generated",
            data_json=json.dumps({
                "shop_name": raw_name, "owner": owner_name,
                "product_count": len(products), "elapsed_s": round(elapsed, 1),
                "sentences_preview": sentences[0][:30] if sentences else "",
            }, ensure_ascii=False),
        )
        session.add(ev)
        await session.commit()

    return {
        "store": {
            "slug": slug,
            "shop_name": raw_name,
            "owner_name": owner_name,
            "tagline": result.get("tagline", ""),
            "product_count": len(products),
            "generated_in_seconds": round(elapsed, 1),
        },
        "slug": slug,
        "shop_name": raw_name,
        "owner_name": owner_name,
        "tagline": result.get("tagline", ""),
        "product_count": len(products),
        "products": products,
        "frontend_url": f"/opc/{slug}",
    }


def _template_fallback(sentences: list[str]) -> dict:
    """LLM 不可用时的固定模板降级。"""
    return {
        "shop_name": "小巷手作",
        "tagline": "用手作留住生活温度",
        "description": f"来自市集的一家小店。{sentences[0]}",
        "style_keywords": ["手作", "温暖", "市集"],
        "accent_color": "#c0392b",
        "products": [
            {"name": "手工编织小挂饰", "category": "配饰", "description": "每一件都是亲手编织，图案略有不同。", "price": "待确认", "stock": "少量现货", "highlights": ["独一无二", "手工制作"]},
            {"name": "棉麻手提袋", "category": "包袋", "description": "日常通勤和市集逛街都好用。", "price": "待确认", "stock": "现货", "highlights": ["棉麻材质", "结实耐用"]},
            {"name": "定制钥匙扣", "category": "小物", "description": "可以刻名字或简单图案。", "price": "待确认", "stock": "需预定", "highlights": ["可定制", "刻字服务"]},
        ],
        "knowledge_base": {
            "owner": "巷主",
            "greeting": "欢迎来到小巷手作，慢慢挑～",
            "faq": [
                {"q": "可以定制吗？", "a": "可以的，定制款需要提前3天联系。"},
                {"q": "营业时间？", "a": "黎黄陂路市集每周六周日 10:00-19:00。"},
                {"q": "怎么联系摊主？", "a": "可以在市集上直接找我，或者扫码加微信。"},
            ],
            "not_covered": "这个问题我不太确定，建议你直接联系摊主问一下哦～",
        },
    }


def _make_slug(name: str) -> str:
    base = re.sub(r"[^\w\u4e00-\u9fff]+", "", name)[:10] or "shop"
    import uuid
    return f"{base}-{uuid.uuid4().hex[:4]}"


def _extract_owner(sentences: list[str]) -> str:
    for s in sentences:
        m = re.search(r"(?:我叫|我是|我来自)([^\s，。,]{1,6})", s)
        if m:
            return m.group(1)
    return "摊主"


# ---------------------------------------------------------------------------
# 店铺列表 + 详情 + 商品
# ---------------------------------------------------------------------------
@router.get("/api/opc/stores")
async def list_stores():
    async with SessionLocal() as session:
        r = await session.execute(
            select(OPCStore).where(OPCStore.status == "live").order_by(OPCStore.id))
        stores = r.scalars().all()
        return [{
            "slug": s.slug,
            "shop_name": s.shop_name,
            "owner_name": s.owner_name,
            "tagline": s.tagline,
            "accent_color": s.accent_color,
        } for s in stores]


@router.get("/api/opc/stores/{slug}")
async def get_store(slug: str):
    async with SessionLocal() as session:
        r = await session.execute(
            select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        return {
            "slug": store.slug,
            "shop_name": store.shop_name,
            "owner_name": store.owner_name,
            "tagline": store.tagline,
            "description": store.description,
            "style_keywords": store.style_keywords,
            "accent_color": store.accent_color,
            "knowledge_base": store.knowledge_base,
        }


@router.get("/api/opc/stores/{slug}/products")
async def get_store_products(slug: str):
    async with SessionLocal() as session:
        r = await session.execute(
            select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        r2 = await session.execute(
            select(OPCStoreProduct).where(OPCStoreProduct.store_id == store.id)
            .order_by(OPCStoreProduct.sort_order))
        products = r2.scalars().all()
        return [{
            "name": p.name, "category": p.category,
            "description": p.description, "price": p.price,
            "stock": p.stock, "highlights": p.highlights,
        } for p in products]


# ---------------------------------------------------------------------------
# POST /api/opc/stores/{slug}/chat — AI 客服
# ---------------------------------------------------------------------------
CHAT_SYSTEM = """你是市集小店的 AI 客服，回答顾客问题时必须遵守：
1. 优先依据店主给你的知识库信息回答。
2. 不知道的问题，用店主指定的礼貌回复引导联系店主，绝对不要编造。
3. 语气亲切自然，像市集里热心的店主。
4. 回答控制在 80 字以内。"""


@router.post("/api/opc/stores/{slug}/chat")
async def store_chat(slug: str, req: ChatRequest):
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        r2 = await session.execute(
            select(OPCStoreProduct).where(OPCStoreProduct.store_id == store.id))
        products = r2.scalars().all()

    kb = store.knowledge_base or {}
    product_lines = []
    for p in products:
        line = f"- {p.name}（{p.category}）"
        if p.description:
            line += f"：{p.description}"
        if p.price and p.price != "待确认":
            line += f"，价格{p.price}"
        product_lines.append(line)

    faq_lines = [f"  - {f['q']} → {f['a']}" for f in kb.get("faq", [])]
    fallback = kb.get("not_covered", "这个问题我不太确定，建议你直接联系摊主哦～")
    greeting = kb.get("greeting", "欢迎光临～")
    owner = kb.get("owner", store.owner_name or "店主")

    context = f"""【店铺】{store.shop_name}
【店主】{owner}
【欢迎语】{greeting}
【商品列表】
{chr(10).join(product_lines)}
【常见问答】
{chr(10).join(faq_lines) if faq_lines else '  （暂无）'}
【不知道时的回复模板】{fallback}"""

    prompt = f"""{context}

顾客 {req.visitor_name} 问：{req.message}

请直接给答案，不要加前缀。"""

    messages = [
        {"role": "system", "content": CHAT_SYSTEM},
        {"role": "user", "content": prompt},
    ]
    answer = await chat(messages)

    # 最后一道兜底 — 如果 AI 返回空或太短，用 fallback
    if not answer or len(answer.strip()) < 5:
        answer = fallback

    return {"answer": answer, "used_fallback": answer == fallback}


# ---------------------------------------------------------------------------
# POST /api/opc/stores/{slug}/order — 模拟下单（存日志，返回订单号）
# ---------------------------------------------------------------------------
@router.post("/api/opc/stores/{slug}/order")
async def store_order(slug: str, req: OrderRequest):
    """接收顾客下单请求，生成订单号。纯 MVP：不扣库存、不在线支付。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")

    # 生成订单号：OPC + 时间戳 + 4位随机
    import random
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    rand = "".join(str(random.randint(0, 9)) for _ in range(4))
    order_id = f"OPC{ts}{rand}"

    # 计算总价（纯字符串解析，价格=待确认就不算）
    total_qty = sum(i.qty for i in req.items)
    nums = []
    for i in req.items:
        if i.price and i.price != "待确认":
            m = re.search(r"[0-9]+(?:\.[0-9]+)?", str(i.price))
            if m:
                nums.append(float(m.group()) * i.qty)
    total = sum(nums) if nums else None

    line_items = ", ".join(f"{i.name}×{i.qty}" for i in req.items)
    msg_parts = [f"✅ 订单 {order_id} 已提交！"]
    msg_parts.append(f"顾客 {req.customer_name or '匿名'}")
    if req.phone:
        msg_parts.append(f"电话 {req.phone}")
    msg_parts.append(f"商品：{line_items}（共 {total_qty} 件）")
    if total is not None:
        msg_parts.append(f"合计 ¥{total:.0f}")
    else:
        msg_parts.append("价格待店主确认")
    if req.note:
        msg_parts.append(f"备注：{req.note}")
    msg_parts.append(f"—— {store.shop_name} · {store.owner_name or '店主'} 会尽快联系您～")

    log.info("OPC order %s for %s (%s): %s", order_id, req.customer_name, slug, line_items)

    # ===== 写 EventLog 审计 =====
    import uuid as _u2
    async with SessionLocal() as s2:
        s2.add(EventLog(
            event_id=_u2.uuid4().hex,
            event_type="com.empire.opc.order.created",
            short_type="order.created",
            source="opc_routes",
            subject=order_id,
            severity="success",
            module="opc",
            label="order-placed",
            data_json=json.dumps({
                "store_slug": slug, "customer": req.customer_name,
                "items": line_items, "total_qty": total_qty,
                "total_price": f"¥{total:.0f}" if total is not None else "待确认",
                "phone": bool(req.phone), "has_note": bool(req.note),
            }, ensure_ascii=False),
        ))
        await s2.commit()

    return {
        "order_id": order_id,
        "store": store.shop_name,
        "customer_name": req.customer_name,
        "total_items": total_qty,
        "total_price": f"¥{total:.0f}" if total is not None else "待确认",
        "items": [{"name": i.name, "qty": i.qty, "price": i.price} for i in req.items],
        "message": "\n".join(msg_parts),
    }


# ---------------------------------------------------------------------------
# GET /api/opc/engine — LLM 实时引擎探针（底座级能力）
# ---------------------------------------------------------------------------
@router.get("/api/opc/engine")
async def opc_engine_probe():
    """探针：测 LLM 通不通。控制台显示 🟢/🟡 徽章。"""
    try:
        import time as _t
        t0 = _t.time()
        r = await chat([{"role": "user", "content": "只回复 ok"}])
        dt = _t.time() - t0
        live = bool(r and "ok" in r.lower())
    except Exception:
        live = False
        dt = 0.0
    return {
        "module": "opc",
        "order": "#30",
        "engine_live": live,
        "engine_type": "deepseek-chat" if live else "fallback",
        "latency_s": round(dt, 2),
        "icon": "🟢" if live else "🟡",
    }


# ---------------------------------------------------------------------------
# GET /api/opc/stores/{slug}/qrcode — 二维码 PNG
# ---------------------------------------------------------------------------
@router.get("/api/opc/stores/{slug}/qrcode")
async def store_qrcode(slug: str):
    url = f"/opc/{slug}"
    qr = qrcode.QRCode(version=None, box_size=8, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#333333", back_color="#ffffff")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return StreamingResponse(buf, media_type="image/png")


# =========================================================================
# GET /opc — 对话框式开店（全量重写，胜比赛用）
# =========================================================================
OPC_GEN = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>🏮 OPC 市集摊主一句话开店</title>
<style>
* { box-sizing: border-box; }
body { margin:0; font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
       background: linear-gradient(135deg, #1a1a2e, #16213e, #0f3460); min-height:100vh;
       display:flex; flex-direction:column; align-items:center; padding: 20px 12px; color:#e8ecf1; }
h1 { margin: 10px 0 2px; font-size: 22px; }
.sub { color: #9ab0c5; font-size: 13px; margin-bottom: 18px; }

/* ===== 对话框 ===== */
.chat-wrap { width: 100%; max-width: 720px; height: 520px;
             background: #0f1923; border-radius: 18px;
             border: 1px solid #1f3040; overflow: hidden;
             display: flex; flex-direction: column; box-shadow: 0 10px 40px rgba(0,0,0,.4); }
.chat-head { padding: 14px 18px; background: linear-gradient(135deg, #c0392b, #e74c3c);
             display:flex; align-items:center; gap:10px; }
.chat-head .avatar { width:36px; height:36px; background:white; border-radius:50%;
                     display:flex; align-items:center; justify-content:center; font-size:20px; }
.chat-head h3 { margin:0; font-size:15px; color:white; }
.chat-head .status { font-size:11px; color:#ffe; opacity:.9; }

.chat-log { flex:1; overflow-y:auto; padding: 16px; display:flex; flex-direction:column; gap:12px; }
.msg { max-width: 78%; padding: 10px 14px; border-radius: 14px; font-size:14px; line-height:1.5; animation: fade .3s ease; }
@keyframes fade { from{opacity:0;transform:translateY(6px);} to{opacity:1;transform:none;} }
.msg.ai { background:#1a2a38; border-top-left-radius: 4px; align-self:flex-start; color:#e8ecf1; }
.msg.you { background:linear-gradient(135deg, #c0392b, #e74c3c); color:white;
           border-top-right-radius: 4px; align-self:flex-end; }
.msg .typing { display:flex; gap:4px; }
.msg .typing span { width:7px; height:7px; background:#7a8fa3; border-radius:50%;
                    animation: blink 1.2s infinite; }
.msg .typing span:nth-child(2) { animation-delay:.2s; }
.msg .typing span:nth-child(3) { animation-delay:.4s; }
@keyframes blink { 0%,60%,100%{opacity:.3;} 30%{opacity:1;} }

.quick { display:flex; flex-wrap:wrap; gap:8px; align-self:flex-start; margin-top:-4px; }
.quick button { padding: 7px 14px; background:#1f3040; border:1px solid #3498db55;
                color:#9ab0c5; border-radius:20px; font-size:13px; cursor:pointer;
                transition: all .2s; }
.quick button:hover { background:#3498db20; color:white; border-color:#3498db; }

.chat-input { padding: 12px; border-top:1px solid #1f3040; display:flex; gap:8px; }
.chat-input input { flex:1; padding: 11px 14px; background:#1a2a38; border:1px solid #3498db33;
                    border-radius: 10px; color:white; font-size:14px; outline:none; }
.chat-input input:focus { border-color:#c0392b; }
.chat-input button { padding: 11px 22px; background:#c0392b; color:white; border:none;
                     border-radius:10px; font-weight:bold; cursor:pointer; font-size:14px; }
.chat-input button:disabled { opacity:.5; cursor:not-allowed; }

/* ===== 生成结果卡片 ===== */
.result-card { margin-top: 22px; width: 100%; max-width: 720px;
               background: linear-gradient(135deg, #1a2a38, #16213e);
               border-radius: 16px; padding: 22px; border: 1px solid #00d4aa55;
               box-shadow: 0 6px 30px rgba(0,212,170,.15); display:none;
               animation: pop .5s cubic-bezier(.2,1.4,.4,1); }
.result-card.show { display:block; }
@keyframes pop { from {opacity:0; transform:scale(.92);} to {opacity:1; transform:none;} }
.result-card h2 { margin:0; font-size:20px; color:#00d4aa; }
.result-card .sub { color:#9ab0c5; font-size:13px; margin-top:4px; }
.result-card .btn-row { margin-top: 16px; display:flex; gap:10px; flex-wrap:wrap; }
.result-card .btn { padding: 10px 18px; border-radius: 10px; font-size: 14px; font-weight:bold;
                    text-decoration:none; display:inline-block; cursor:pointer; border:none; }
.result-card .btn-primary { background:#c0392b; color:white; }
.result-card .btn-alt { background:#1f3040; color:#e8ecf1; }

.product-grid { display:grid; grid-template-columns:repeat(2,1fr); gap:10px; margin-top:14px; }
@media(max-width:560px){ .product-grid{ grid-template-columns:1fr;} }
.p-item { background:#0f1923; border:1px solid #1f3040; border-radius:10px; padding:10px 12px; }
.p-item .pname { font-weight:bold; font-size:14px; }
.p-item .pprice { color:#c0392b; font-weight:bold; font-size:13px; margin-top:2px; }
.p-item .pdesc { color:#7a8fa3; font-size:12px; margin-top:2px; }

/* ===== 样例店铺 ===== */
.demos { margin-top: 30px; width:100%; max-width:720px; }
.demos h2 { font-size:15px; color:#9ab0c5; margin-bottom:12px; }
.demo-grid { display:grid; grid-template-columns:repeat(2,1fr); gap:10px; }
@media(max-width:560px){ .demo-grid{ grid-template-columns:1fr;} }
.demo-card { background:#1a2a38; border:1px solid #1f3040; border-radius:10px;
              padding:12px; text-decoration:none; color:inherit; transition: all .2s; }
.demo-card:hover { border-color:#c0392b; transform: translateY(-2px); }
.demo-card h3 { margin:0 0 4px; font-size:15px; color:#e8ecf1; }
.demo-card p { margin:0; color:#7a8fa3; font-size:12px; }

/* 打字机光标 */
.typing-cursor::after { content:'▋'; animation: blink-cur 1s infinite; }
@keyframes blink-cur { 50% { opacity:0; } }
</style>
</head>
<body>
<h1>🏮 OPC 市集摊主一句话开店</h1>
<p class="sub">跟 AI 聊三句话，店铺+商品+客服+二维码，10 分钟内全上线。</p>

<div class="chat-wrap">
  <div class="chat-head">
    <div class="avatar">🤖</div>
    <div>
      <h3>开店小助手</h3>
      <div class="status">● AI 在线 · DeepSeek</div>
    </div>
  </div>
  <div class="chat-log" id="log"></div>
  <div class="chat-input">
    <input id="input" placeholder="你好，我是..." autofocus>
    <button id="send">发送</button>
  </div>
</div>

<div class="result-card" id="result">
  <h2 id="r-title"></h2>
  <p class="sub" id="r-sub"></p>
  <div class="product-grid" id="r-products"></div>
  <div class="btn-row">
    <a class="btn btn-primary" id="r-main" target="_blank">✨ 打开我的店铺</a>
    <a class="btn btn-alt" id="r-qr" target="_blank">📱 扫码分享</a>
  </div>
</div>

<div class="demos">
  <h2>🎯 已上线 5 家样例店铺（点进去看效果）</h2>
  <div class="demo-grid" id="demo"></div>
</div>

<script>
const $ = id => document.getElementById(id);
const log = $('log'), input = $('input'), sendBtn = $('send');

// ===== 对话框流程 =====
const STEPS = [
  { ask: "👋 你好！我是开店小助手 🤖\\n\\n告诉我 **你是谁**，在 **哪儿** 做什么生意？", quick: ["我叫阿兰，在黎黄陂路做手工", "我是老武汉味道的摊主", "我做花艺，在户部巷"] },
  { ask: "太棒了！那你 **主要卖什么** 呢？给我 2-4 样代表商品就行。", quick: ["珍珠手链和耳饰", "热干面、豆皮、糊粉", "鲜切花、花束、花篮"] },
  { ask: "好的！最后一句 — 你的店 **风格/特点** 是什么？面向谁？", quick: ["复古精致、年轻女性", "地道老武汉、街坊邻居", "文艺小清新、情侣游客"] },
];
let step = 0, conv = [];

async function typeText(text, el, speed=20) {
  // text 里 \\n 转换行
  el.innerHTML = '';
  const realText = text.replace(/\\\\n/g, '<br>');
  for (let i=0; i<realText.length; i++) {
    el.innerHTML += realText[i];
    await new Promise(r=>setTimeout(r, speed));
  }
}

async function addAI(text, withTyping=true) {
  const div = document.createElement('div');
  div.className = 'msg ai';
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
  if (withTyping) {
    div.innerHTML = '<div class="typing"><span></span><span></span><span></span></div>';
    await new Promise(r=>setTimeout(r, 900));
    div.innerHTML = '';
    await typeText(text, div, 14);
  } else {
    div.innerHTML = text.replace(/\\\\n/g, '<br>');
  }
  log.scrollTop = log.scrollHeight;
}

function addYou(text) {
  const div = document.createElement('div');
  div.className = 'msg you';
  div.textContent = text;
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

function addQuickBtns(options) {
  const div = document.createElement('div');
  div.className = 'quick';
  options.forEach(opt => {
    const b = document.createElement('button');
    b.textContent = opt;
    b.onclick = () => { input.value = opt; doSend(); };
    div.appendChild(b);
  });
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

async function start() {
  await addAI(STEPS[0].ask);
  addQuickBtns(STEPS[0].quick);
}

async function doSend() {
  const text = input.value.trim();
  if (!text || step >= STEPS.length + 1) return;
  addYou(text); input.value = ''; sendBtn.disabled = true;

  if (step < STEPS.length) {
    conv.push(text);
    step++;
    if (step < STEPS.length) {
      await addAI(STEPS[step].ask);
      addQuickBtns(STEPS[step].quick);
      sendBtn.disabled = false; input.focus();
    } else {
      // 开始生成
      await addAI("收到三句话 ✨\\n\\n🪄 正在召唤 AI 帮你生成店铺...（约 10 秒）");
      await generate();
    }
  }
}

async function generate() {
  try {
    const t0 = Date.now();
    const r = await fetch('/api/opc/generate', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({sentences: conv}),
    });
    const data = await r.json();
    const secs = ((Date.now()-t0)/1000).toFixed(1);
    const slug = data.slug;

    await addAI(`🎉 店铺已上线！耗时 **${secs}秒**\\n\\n🏪 ${data.shop_name}\\n📦 ${data.product_count} 件商品已上架\\n💬 AI 客服已待命\\n📱 二维码已生成`);

    // 结果卡片
    const card = $('result');
    card.classList.add('show');
    $('r-title').textContent = `🏪 ${data.shop_name}`;
    $('r-sub').textContent = `${data.tagline} · ${data.product_count} 件商品 · 耗时 ${secs}s`;
    $('r-main').href = data.frontend_url;
    $('r-qr').href = `/api/opc/stores/${encodeURIComponent(slug)}/qrcode`;
    const grid = $('r-products');
    grid.innerHTML = data.products.map(p => `
      <div class="p-item"><div class="pname">${p.name}</div>
      <div class="pprice">${p.price} · ${p.category}</div>
      <div class="pdesc">${p.description}</div></div>`).join('');

    sendBtn.disabled = true;
  } catch (err) {
    await addAI('❌ 生成失败：' + err.message);
    sendBtn.disabled = false;
  }
}

input.addEventListener('keydown', e => { if (e.key === 'Enter') doSend(); });
sendBtn.onclick = doSend;
start();

// ===== 样例店铺 =====
async function loadDemo() {
  try {
    const r = await fetch('/api/opc/stores');
    const stores = await r.json();
    const demo = $('demo');
    demo.innerHTML = stores.map(s => `
      <a class="demo-card" href="/opc/${encodeURIComponent(s.slug)}" target="_blank">
        <h3>${s.shop_name}</h3><p>${s.tagline || ''}</p></a>`).join('');
  } catch(e) {}
}
loadDemo();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# HTML 页面路由 — 三句话生成页 + 店铺前台
# ---------------------------------------------------------------------------

GENERATE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OPC 市集摊主一句话开店</title>
<style>
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
         max-width: 720px; margin: 40px auto; padding: 0 20px; color: #222; }
  h1 { font-size: 22px; }
  .sub { color: #888; margin-bottom: 24px; }
  label { display: block; margin-top: 16px; font-size: 14px; color: #555; }
  textarea { width: 100%; padding: 10px; border: 1px solid #ddd; border-radius: 8px;
              font-size: 15px; min-height: 60px; resize: vertical; box-sizing: border-box; }
  button { margin-top: 20px; padding: 12px 24px; background: #c0392b; color: white;
           border: none; border-radius: 8px; font-size: 15px; cursor: pointer; }
  button:disabled { background: #aaa; }
  .stores { margin-top: 40px; border-top: 1px solid #eee; padding-top: 24px; }
  .store-card { display: inline-block; width: calc(50% - 12px); margin: 6px;
                padding: 14px; border: 1px solid #eee; border-radius: 10px;
                text-decoration: none; color: inherit; box-sizing: border-box; }
  .store-card h3 { margin: 0 0 4px 0; font-size: 16px; }
  .store-card p { margin: 0; color: #888; font-size: 13px; }
  .loading { color: #888; margin-top: 16px; }
  #result { margin-top: 20px; padding: 14px; background: #f4f6f7; border-radius: 8px; display: none; }
  #result a { color: #c0392b; font-weight: bold; }
</style>
</head>
<body>
<h1>🏮 OPC 市集摊主一句话开店</h1>
<p class="sub">说三句话，AI 帮你出店铺页、商品卡和客服。10 分钟上线。</p>

<form id="f">
  <label>第一句：你是谁，在哪儿做什么</label>
  <textarea id="s1" placeholder="例：我叫阿兰，在黎黄陂路经营一家手工饰品店。"></textarea>
  <label>第二句：主要卖什么</label>
  <textarea id="s2" placeholder="例：我主要卖珍珠手链、原创耳饰和手工项链。"></textarea>
  <label>第三句：你的风格或特点</label>
  <textarea id="s3" placeholder="例：我的风格是复古、精致，主要面向年轻女性。"></textarea>
  <button id="go">✨ 生成我的店铺</button>
</form>

<div id="result"></div>

<div class="stores">
  <h2 style="font-size:16px;color:#555;margin-bottom:12px;">🎯 已上线的 5 家样例店铺</h2>
  <div id="demo"></div>
</div>

<script>
const $ = id => document.getElementById(id);

document.getElementById('f').onsubmit = async (e) => {
  e.preventDefault();
  const btn = $('go'); btn.disabled = true; btn.textContent = '生成中...';
  const sentences = [$('s1').value, $('s2').value, $('s3').value];
  const result = $('result'); result.style.display = 'block';
  result.textContent = 'AI 正在读你的三句话...';
  const t0 = Date.now();
  try {
    const r = await fetch('/api/opc/generate', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({sentences}),
    });
    const data = await r.json();
    const secs = ((Date.now()-t0)/1000).toFixed(1);
    result.innerHTML = `✅ 店铺已上线！耗时 <b>${secs}</b> 秒。
      <br>👉 <a href="${data.frontend_url}">点我打开你的店铺 →</a>
      <br>店铺名：<b>${data.store.shop_name}</b>，商品数：<b>${data.store.product_count}</b>`;
  } catch (err) {
    result.textContent = '生成失败：' + err.message;
  }
  btn.disabled = false; btn.textContent = '✨ 生成我的店铺';
};

async function loadDemo() {
  const r = await fetch('/api/opc/stores');
  const stores = await r.json();
  const demo = $('demo');
  demo.innerHTML = stores.map(s =>
    `<a class="store-card" href="/opc/${encodeURIComponent(s.slug)}">
      <h3>${s.shop_name}</h3><p>${s.tagline || ''}</p></a>`).join('');
}
loadDemo();
</script>
</body>
</html>
"""


def _STORE_HTML(slug: str, shop_name: str, tagline: str, owner: str,
                description: str, accent: str, kb: dict, products: list) -> str:
    """动态生成的店铺前台页。"""
    greeting = (kb or {}).get("greeting", "欢迎光临～")
    faqs = (kb or {}).get("faq", [])

    product_html = "".join(
        f'<div class="product">'
        f'<h3>{p["name"]}</h3>'
        f'<div class="cat">{p["category"]} · {p["stock"]}</div>'
        f'<p>{p["description"]}</p>'
        f'<div class="price">{p["price"]}</div>'
        f'<div class="hl">{" · ".join(p["highlights"])}</div>'
        f'<button class="buy" onclick="addToCart(\'{p["name"]}\', \'{p["price"]}\', this)">🛒 立即购买</button>'
        f'</div>' for p in products
    )

    faq_html = "".join(
        f'<div class="faq"><b>Q：</b>{f["q"]}<br><b>A：</b>{f["a"]}</div>' for f in faqs
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{shop_name} — 黎黄陂路市集</title>
<style>
  body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
         margin: 0; padding: 0; color: #222; background: #fafaf7; }}
  .hero {{ background: {accent}; color: white; padding: 40px 20px 32px; text-align: center; }}
  .hero h1 {{ margin: 0; font-size: 28px; }}
  .hero .tagline {{ margin-top: 6px; opacity: .85; }}
  .hero .owner {{ margin-top: 14px; font-size: 14px; opacity: .75; }}
  .container {{ max-width: 720px; margin: 0 auto; padding: 24px 20px 100px; }}
  .about {{ background: white; padding: 18px; border-radius: 12px; margin-bottom: 20px; }}
  .products {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
  @media (max-width: 500px) {{ .products {{ grid-template-columns: 1fr; }} }}
  .product {{ background: white; padding: 16px; border-radius: 12px; }}
  .product h3 {{ margin: 0 0 6px 0; font-size: 16px; }}
  .product .cat {{ color: #888; font-size: 12px; }}
  .product p {{ margin: 6px 0; font-size: 14px; color: #444; }}
  .product .price {{ font-size: 18px; font-weight: bold; color: {accent}; }}
  .product .hl {{ font-size: 12px; color: #888; margin-top: 4px; }}
  .product .buy {{ display: block; width: 100%; margin-top: 10px; padding: 9px;
                    border: none; border-radius: 8px; background: {accent}; color: white;
                    font-size: 13px; cursor: pointer; font-weight: bold; }}
  .product .buy:hover {{ opacity: .88; }}
  .cart-bar {{ position: fixed; bottom: 16px; left: 50%; transform: translateX(-50%);
               background: {accent}; color: white; padding: 10px 20px;
               border-radius: 30px; cursor: pointer; box-shadow: 0 2px 16px rgba(0,0,0,.25);
               display: none; z-index: 95; font-size: 14px; }}
  .cart-bar.show {{ display: flex; align-items: center; gap: 8px; }}
  .cart-drawer {{ position: fixed; top: 0; right: 0; width: 380px; max-width: 92vw; height: 100vh;
                  background: white; z-index: 200; transform: translateX(100%);
                  transition: transform .25s; display: flex; flex-direction: column;
                  box-shadow: -4px 0 24px rgba(0,0,0,.15); }}
  .cart-drawer.open {{ transform: translateX(0); }}
  .cart-head {{ padding: 16px; background: {accent}; color: white; display: flex; justify-content: space-between; align-items: center; }}
  .cart-head h3 {{ margin: 0; font-size: 16px; }}
  .cart-head button {{ background: none; border: none; color: white; font-size: 20px; cursor: pointer; }}
  .cart-items {{ flex: 1; overflow-y: auto; padding: 12px 16px; }}
  .cart-item {{ display: flex; justify-content: space-between; align-items: center;
                padding: 10px 0; border-bottom: 1px solid #f0f0f0; font-size: 14px; }}
  .cart-item .qty {{ color: #888; font-size: 12px; margin-left: 6px; }}
  .cart-item button {{ background: #fee; color: #e74c3c; border: none; border-radius: 4px; padding: 4px 8px; cursor: pointer; font-size: 12px; }}
  .cart-foot {{ padding: 16px; border-top: 1px solid #eee; }}
  .cart-foot .total {{ font-size: 18px; font-weight: bold; margin-bottom: 10px; }}
  .cart-foot .total span {{ color: {accent}; }}
  .cart-foot .checkout {{ width: 100%; padding: 12px; background: {accent}; color: white;
                           border: none; border-radius: 10px; font-size: 15px; cursor: pointer; font-weight: bold; }}
  .order-modal {{ position: fixed; inset: 0; background: rgba(0,0,0,.5); z-index: 300;
                  display: none; align-items: center; justify-content: center; }}
  .order-modal.show {{ display: flex; }}
  .order-box {{ background: white; border-radius: 14px; padding: 24px; width: 340px; max-width: 92vw; }}
  .order-box h3 {{ margin: 0 0 12px; font-size: 18px; }}
  .order-box label {{ display: block; font-size: 12px; color: #666; margin: 10px 0 4px; }}
  .order-box input {{ width: 100%; padding: 10px; border: 1px solid #ddd; border-radius: 8px; box-sizing: border-box; font-size: 14px; }}
  .order-box .btns {{ display: flex; gap: 10px; margin-top: 16px; }}
  .order-box button {{ flex: 1; padding: 10px; border-radius: 8px; cursor: pointer; font-size: 14px; border: none; }}
  .order-box .ok {{ background: {accent}; color: white; font-weight: bold; }}
  .order-box .cancel {{ background: #eee; color: #555; }}
  .success-icon {{ font-size: 48px; text-align: center; margin: 16px 0; }}
  .success-text {{ text-align: center; font-size: 14px; color: #555; }}
</style>
  .section-title {{ font-size: 16px; margin: 28px 0 12px; color: #333; }}
  .faq {{ background: white; padding: 14px 16px; border-radius: 10px; margin-bottom: 8px; font-size: 14px; }}
  .chat {{ position: fixed; right: 16px; bottom: 16px; width: 340px; height: 460px;
           background: white; border-radius: 14px; box-shadow: 0 4px 24px rgba(0,0,0,.18);
           display: flex; flex-direction: column; overflow: hidden; z-index: 100;
           transition: transform .2s; }}
  .chat.hidden {{ transform: translateX(380px); }}
  .chat-head {{ background: {accent}; color: white; padding: 10px 14px; font-size: 14px; }}
  .chat-log {{ flex: 1; overflow-y: auto; padding: 12px; font-size: 14px; }}
  .chat-log .msg {{ margin-bottom: 10px; }}
  .chat-log .msg.bot {{ color: #333; }}
  .chat-log .msg.you {{ color: {accent}; text-align: right; }}
  .chat-input {{ display: flex; border-top: 1px solid #eee; }}
  .chat-input input {{ flex: 1; border: none; padding: 10px 12px; font-size: 14px; outline: none; }}
  .chat-input button {{ border: none; background: {accent}; color: white; padding: 0 16px; cursor: pointer; }}
  .chat-toggle {{ position: fixed; right: 16px; bottom: 16px; z-index: 99;
                 width: 56px; height: 56px; border-radius: 50%;
                 background: {accent}; color: white; border: none;
                 font-size: 24px; cursor: pointer; box-shadow: 0 2px 12px rgba(0,0,0,.2); }}
  .qr {{ text-align: center; margin: 24px 0; }}
  .qr img {{ width: 140px; height: 140px; }}
  .qr p {{ font-size: 12px; color: #888; }}
  .back {{ display: inline-block; margin: 12px 20px 0; color: white; text-decoration: none; font-size: 13px; opacity: .8; }}
</style>
</head>
<body>
<div class="hero">
  <a class="back" href="/opc">← 回到开店首页</a>
  <h1>{shop_name}</h1>
  <div class="tagline">{tagline}</div>
  <div class="owner">—— {owner}</div>
</div>

<div class="container">
  <div class="about">{description}</div>

  <h2 class="section-title">✨ 商品</h2>
  <div class="products">{product_html}</div>

  <h2 class="section-title">💬 常见问题</h2>
  {faq_html if faq_html else '<p style="color:#888;font-size:14px;">暂时没有常见问题</p>'}

  <div class="qr">
    <img src="/api/opc/stores/{slug}/qrcode" alt="扫码分享">
    <p>扫码把这家店分享给朋友</p>
  </div>
</div>

<button class="chat-toggle" onclick="toggleChat()" id="toggle">💬</button>
<div class="chat hidden" id="chat">
  <div class="chat-head">🤖 店铺智能体 · {shop_name}</div>
  <div class="chat-log" id="log"><div class="msg bot">{greeting}</div></div>
  <div class="chat-input">
    <input id="msg" placeholder="问问这家店的商品..." onkeydown="if(event.key==='Enter')send()">
    <button onclick="send()">发送</button>
  </div>
</div>

<!-- 购物车悬浮条 -->
<div class="cart-bar" id="cartBar" onclick="openCart()">🛒 <span id="cartInfo">0 件商品</span></div>

<!-- 购物车抽屉 -->
<div class="cart-drawer" id="cartDrawer">
  <div class="cart-head">
    <h3>🛒 我的购物车</h3>
    <button onclick="openCart()">✕</button>
  </div>
  <div class="cart-items" id="cartItems"></div>
  <div class="cart-foot">
    <div class="total">合计：<span id="cartTotal">¥0</span></div>
    <button class="checkout" onclick="openOrder()">去结算</button>
  </div>
</div>

<!-- 下单弹窗 -->
<div class="order-modal" id="orderModal">
  <div class="order-box" id="orderBox">
    <h3>📝 确认订单</h3>
    <label>您的称呼</label>
    <input id="o-name" placeholder="例：小明">
    <label>联系电话</label>
    <input id="o-phone" placeholder="例：138****1234">
    <label>备注（可选）</label>
    <input id="o-note" placeholder="例：下周五自取">
    <div class="btns">
      <button class="cancel" onclick="closeOrder()">取消</button>
      <button class="ok" onclick="submitOrder()">确认下单</button>
    </div>
  </div>
</div>

<script>
const chatBox = document.getElementById('chat');
const toggleBtn = document.getElementById('toggle');
function toggleChat() {{ chatBox.classList.toggle('hidden'); }}

async function send() {{
  const input = document.getElementById('msg');
  const text = input.value.trim(); if (!text) return;
  const log = document.getElementById('log');
  log.innerHTML += `<div class="msg you">${{text}}</div>`;
  input.value = '';
  const r = await fetch('/api/opc/stores/{slug}/chat', {{
    method: 'POST', headers: {{'Content-Type':'application/json'}},
    body: JSON.stringify({{message: text}}),
  }});
  const data = await r.json();
  log.innerHTML += `<div class="msg bot">${{data.answer}}</div>`;
  log.scrollTop = log.scrollHeight;
}}
document.getElementById('msg').focus();

// ===== 购物车 =====
const cart = [];

function _priceNum(s) {{
  if (!s || s === '待确认') return null;
  const m = String(s).match(/[0-9]+(?:\\.[0-9]+)?/);
  return m ? parseFloat(m[0]) : null;
}}

function addToCart(name, price, btn) {{
  const existing = cart.find(x => x.name === name);
  if (existing) existing.qty += 1;
  else cart.push({{ name, price, qty: 1 }});
  updateCart();
  if (btn) {{ btn.textContent = '✅ 已加'; setTimeout(() => btn.textContent = '🛒 立即购买', 800); }}
}}

function removeFromCart(name) {{
  const i = cart.findIndex(x => x.name === name);
  if (i >= 0) cart.splice(i, 1);
  updateCart();
}}

function updateCart() {{
  const bar = document.getElementById('cartBar');
  const info = document.getElementById('cartInfo');
  const items = document.getElementById('cartItems');
  const total = document.getElementById('cartTotal');
  const totalQty = cart.reduce((a, b) => a + b.qty, 0);
  if (totalQty === 0) {{
    bar.classList.remove('show');
    items.innerHTML = '<p style="color:#888;font-size:13px;text-align:center;margin-top:40px;">还没有选商品哦～</p>';
    total.textContent = '¥0';
    return;
  }}
  bar.classList.add('show');
  info.textContent = `${{totalQty}} 件商品 · ¥${{cart.reduce((a,b) => a + b.qty * (_priceNum(b.price) || 0), 0)}}`;
  items.innerHTML = cart.map(x =>
    `<div class="cart-item"><div><b>${{x.name}}</b><span class="qty">×${{x.qty}} · ${{x.price}}</span></div>
     <button onclick="removeFromCart('${{x.name}}')">删除</button></div>`).join('');
  const sum = cart.reduce((a, b) => a + b.qty * (_priceNum(b.price) || 0), 0);
  total.textContent = sum === 0 ? '待确认' : `¥${{sum}}`;
}}

function openCart() {{ document.getElementById('cartDrawer').classList.toggle('open'); }}
function closeCart() {{ document.getElementById('cartDrawer').classList.remove('open'); }}

function openOrder() {{
  if (cart.length === 0) {{ alert('购物车是空的'); return; }}
  closeCart();
  document.getElementById('orderModal').classList.add('show');
}}
function closeOrder() {{
  document.getElementById('orderModal').classList.remove('show');
}}

async function submitOrder() {{
  const name = document.getElementById('o-name').value.trim() || '匿名顾客';
  const phone = document.getElementById('o-phone').value.trim();
  const note = document.getElementById('o-note').value.trim();
  const items = cart.map(x => ({{ name: x.name, qty: x.qty, price: x.price }}));
  try {{
    const r = await fetch('/api/opc/stores/{slug}/order', {{
      method: 'POST', headers: {{'Content-Type':'application/json'}},
      body: JSON.stringify({{ customer_name: name, phone, note, items }}),
    }});
    const data = await r.json();
    document.getElementById('orderBox').innerHTML = `
      <h3 style="color:#27ae60;text-align:center;">🎉 下单成功</h3>
      <div class="success-icon">✅</div>
      <div class="success-text">订单号 <b>${{data.order_id}}</b><br>共 ${{data.total_items}} 件，合计 ${{data.total_price}}<br>${{data.message || '店主会尽快联系您～'}}</div>
      <div class="btns"><button class="ok" onclick="location.reload()">继续逛逛</button></div>`;
    cart.length = 0; updateCart();
  }} catch (e) {{
    alert('下单失败：' + e.message);
  }}
}}
</script>
</body>
</html>
"""


@router.get("/opc", response_class=HTMLResponse)
async def opc_generate_page():
    return HTMLResponse(OPC_GEN)


@router.get("/opc/{slug:path}", response_class=HTMLResponse)
async def opc_storefront(slug: str):
    async with SessionLocal() as session:
        r = await session.execute(
            select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        r2 = await session.execute(
            select(OPCStoreProduct).where(OPCStoreProduct.store_id == store.id)
            .order_by(OPCStoreProduct.sort_order))
        products = [{
            "name": p.name, "category": p.category,
            "description": p.description, "price": p.price,
            "stock": p.stock, "highlights": p.highlights or [],
        } for p in r2.scalars().all()]

    return HTMLResponse(_STORE_HTML(
        store.slug, store.shop_name, store.tagline, store.owner_name,
        store.description, store.accent_color or "#c0392b",
        store.knowledge_base or {}, products,
    ))
