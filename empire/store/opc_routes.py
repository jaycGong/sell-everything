"""SAIG #30 — OPC 市集摊主一句话开店

三句话 → AI 自动生成店铺页、商品卡、知识库、二维码。
超预期亮点：一键营销素材、摊主数据看板、访客反馈回流。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import qrcode
import io
import re
import uuid as _uuid
import httpx
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, UploadFile, File, Request, Header
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, func

from empire.common.db import (
    OPCStore, OPCStoreProduct, OPCMarketingAsset, OPCFeedback,
    SessionLocal, EventLog,
)
from empire.common.llm import chat, chat_json, text_to_image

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
2. 商品价格必须根据品类、商品名、手工/量产特征**估一个合理的参考市场价**：
   - 手工/手作类：¥68-280（如手工首饰 ¥128，手工陶杯 ¥88）
   - 食品/花束类：¥18-128（如鲜花束 ¥58，手工饼干 ¥28）
   - 文玩/定制类：¥168-680（如定制皮具 ¥398，香薰蜡烛 ¥68）
   - 用具体数字字符串，格式如 "¥128" 或 "¥88-128"，**严禁写"待确认"**
   - 如果摊主明确说了没有价格，才写"待确认"（极少数情况）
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
# 底座能力：text_to_image 图片生成（cover_generator.py 同款 API）
# ---------------------------------------------------------------------------
IMAGE_API = "https://trae-api-cn.mchost.guru/api/ide/v1/text_to_image"

# 保存目录 —— 必须与 app.py 里 mount 的 static 路径一致
_COVER_DIR = Path(__file__).parent.parent.parent / "data" / "cover_images"
_COVER_DIR.mkdir(parents=True, exist_ok=True)


async def _gen_product_image(product_name: str, category: str, shop_style: str = "",
                             slug_prefix: str = "opc") -> str:
    """调底座图片 API，把图片二进制保存到本地，返回 /static/cover_images/xxx.jpg。"""
    try:
        # 生成唯一文件名
        import hashlib as _h, uuid as _u
        key = f"{slug_prefix}_{product_name}_{_u.uuid4().hex[:6]}"
        safe_key = _h.md5(key.encode()).hexdigest()[:16]
        out_path = _COVER_DIR / f"opc_{safe_key}.jpg"

        prompt = (
            f"{product_name}, professional product photography, "
            f"{category}, {shop_style}, white background, "
            f"clean studio lighting, e-commerce product shot, "
            f"high quality, no text, no watermark"
        )
        # 优先走 SAIG markyin 图片模型（wan2.7-image-pro），失败再走底座旧 API
        img_bytes = await text_to_image(prompt)
        if img_bytes:
            out_path.write_bytes(img_bytes)
            url = f"/static/cover_images/{out_path.name}"
            log.info("Img saved (markyin): %s (%d bytes)", url, len(img_bytes))
            return url

        params = {"prompt": prompt, "image_size": "square_hd"}

        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
            r = await c.get(IMAGE_API, params=params)
            if r.status_code != 200:
                log.warning("Img API %d for '%s'", r.status_code, product_name)
                return ""
            ct = (r.headers.get("content-type") or "").lower()
            if "image" not in ct:
                log.warning("Img API bad content-type '%s' for '%s': %s", ct, product_name, r.text[:100] if r.text else "")
                return ""

        out_path.write_bytes(r.content)
        url = f"/static/cover_images/{out_path.name}"
        log.info("Img saved: %s (%d bytes)", url, len(r.content))
        return url

    except Exception as e:
        log.warning("Image gen failed for '%s': %s", product_name, e)
        return ""


# ---------------------------------------------------------------------------
# 价格 fallback —— LLM 有时偷懒写 "待确认"，这里根据品类估个合理市场价
# ---------------------------------------------------------------------------
_PRICE_KEYWORDS = [
    (["花", "束", "篮", "鲜花", "花艺"], (58, 128)),
    (["珍珠", "手链", "耳饰", "项链", "首饰", "饰品", "戒指"], (128, 280)),
    (["咖啡", "茶", "饼干", "食品", "小吃", "糖", "饼", "热干面", "豆皮"], (18, 68)),
    (["皮具", "钱包", "皮包"], (298, 680)),
    (["陶瓷", "陶杯", "手工", "编织", "香薰蜡烛"], (68, 168)),
    (["香薰", "蜡烛"], (48, 88)),
    (["书", "笔记本", "文具", "纸"], (28, 68)),
    (["皂", "肥皂"], (38, 88)),
    (["画", "相框", "装饰", "家居"], (88, 268)),
    (["配件", "挂饰", "钥匙扣", "钥匙包"], (28, 88)),
]

def _estimate_price(name: str, category: str = "", desc: str = "") -> str:
    text = (name or "" + category or "" + desc or "").lower()
    for kws, (lo, hi) in _PRICE_KEYWORDS:
        if any(k in text for k in kws):
            if lo == hi:
                return f"¥{lo}"
            return f"¥{lo}-{hi}"
    return "¥88-168"


# ---------------------------------------------------------------------------
# POST /api/opc/generate — 三句话生成店铺（全局 try-catch 防 Failed to fetch）
# ---------------------------------------------------------------------------
@router.post("/api/opc/generate")
async def generate_store(req: GenerateRequest):
    sentences = [s.strip() for s in req.sentences if s.strip()]
    if len(sentences) < 3:
        raise HTTPException(400, "请提供完整的三句话")

    try:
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
            log.warning("LLM unavailable — using template fallback")
            result = _template_fallback(sentences)
            elapsed = 0.0

        raw_name = result.get("shop_name", "我的小店")
        slug = _make_slug(raw_name)
        owner_name = _extract_owner(sentences)
        style_str = ", ".join(result.get("style_keywords", []))
        admin_key = _uuid.uuid4().hex[:6]  # 店主管理口令，开店时一次性展示

        # ========= 底座能力：给每个商品生成封面图 =========
        products = result.get("products", [])
        for i, p in enumerate(products):
            try:
                img_url = await _gen_product_image(
                    p.get("name", f"商品{i+1}"),
                    p.get("category", ""),
                    style_str,
                    slug_prefix=slug,
                )
                p["cover_image_url"] = img_url
                p["_image_gen_ok"] = bool(img_url)
            except Exception as ie:
                log.warning("Image gen error for product %s: %s", p.get("name"), ie)
                p["cover_image_url"] = ""
                p["_image_gen_ok"] = False

        # ========= 存 DB =========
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
                admin_key=admin_key,
                status="live",
            )
            session.add(store)
            await session.flush()

            for i, p in enumerate(products):
                name = p.get("name", f"商品{i+1}")
                cat = p.get("category", "")
                # 🔥 价格 fallback：LLM 还是给 "待确认" 的话，根据品类估个合理市场价
                raw_price = str(p.get("price", "待确认"))
                if raw_price in ("待确认", "", None) or "待确认" in raw_price:
                    raw_price = _estimate_price(name, cat, str(p.get("description", "")))
                stock = str(p.get("stock", "少量现货") or "少量现货")
                if stock in ("待确认", "", None):
                    stock = "少量现货"
                session.add(OPCStoreProduct(
                    store_id=store.id,
                    name=name,
                    category=cat,
                    description=str(p.get("description", "")),
                    price=raw_price,
                    stock=stock,
                    highlights=p.get("highlights", []),
                    cover_image_url=p.get("cover_image_url", ""),
                    sort_order=i,
                ))

            await session.commit()

            # ===== 写 EventLog 审计 =====
            import uuid as _u
            img_ok_count = sum(1 for p in products if p.get("_image_gen_ok"))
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
                    "cover_images_generated": img_ok_count,
                    "sentences_preview": sentences[0][:30] if sentences else "",
                }, ensure_ascii=False),
            )
            session.add(ev)
            await session.commit()

        # 清理临时标记
        for p in products:
            p.pop("_image_gen_ok", None)

        # =========== 超预期亮点1: 异步后台生成 6 张营销素材 ===========
        store_id_after_commit = store.id  # store 是 flush 过的，有 id
        prod_for_task = [dict(p) for p in products]  # 拷贝副本
        asyncio.create_task(
            _async_generate_marketing(
                slug=slug,
                store_id=store_id_after_commit,
                shop_name=raw_name,
                tagline=result.get("tagline", ""),
                description=result.get("description", ""),
                style_str=style_str,
                products=prod_for_task,
                accent_color=result.get("accent_color", "#c0392b"),
            )
        )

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
            "admin_key": admin_key,
            "admin_url": f"/opc/{slug}/admin",
        }

    except HTTPException:
        raise
    except Exception as e:
        log.exception("generate_store FAILED: %s", e)
        raise HTTPException(
            500,
            detail=f"生成店铺失败：{str(e)[:200]}",
        )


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
            "cover_image_url": p.cover_image_url or "",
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

    # 🔥 EventLog 审计 — 比赛验收必备
    import uuid as _u
    severity = "success" if not (answer == fallback) else "info"
    ev = EventLog(
        event_id=_u.uuid4().hex,
        event_type="com.empire.opc.chat",
        short_type="store.chat",
        source="opc_routes",
        subject=slug,
        severity=severity,
        module="opc",
        label="ai-customer-service",
        data_json=json.dumps({
            "visitor": req.visitor_name,
            "question": req.message[:200],
            "answer": answer[:200],
            "used_fallback": answer == fallback,
            "store_id": store.id,
        }, ensure_ascii=False),
    )
    # 用新 session 写，避免和上面 read session 冲突
    async with SessionLocal() as s2:
        s2.add(ev)
        await s2.commit()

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
async def store_qrcode(slug: str, request: Request):
    """生成店铺分享二维码 PNG。
    URL 优先使用客户端实际访问的 host header（适配 ngrok/cloudflared tunnel）；
    PUBLIC_BASE_URL 仅在 host 不可用时兜底。
    """
    from urllib.parse import quote
    host = request.headers.get("host") or request.url.netloc
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    if host and not host.startswith("localhost") and not host.startswith("127.0.0.1"):
        # 外网请求 → 用真实 tunnel 域名
        url = f"{proto}://{host}/opc/{slug}"
    else:
        # 本地请求 → 兜底用 PUBLIC_BASE_URL
        pub_base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
        if pub_base:
            url = f"{pub_base}/opc/{slug}"
        else:
            url = f"{proto}://{host}/opc/{slug}"
    qr = qrcode.QRCode(version=None, box_size=8, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#333333", back_color="#ffffff")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    # header 只放 latin-1 兼容的 URL-encode 版本，避免 UnicodeEncodeError
    safe_url = quote(url, safe=":/?=&%#@!*")
    return StreamingResponse(buf, media_type="image/png",
                             headers={"X-Target-Url": safe_url, "Cache-Control": "no-cache"})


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
.p-item .p-thumb { width:100%; aspect-ratio:1/1; object-fit:cover; border-radius:8px; margin-bottom:8px; background:#1a2a38; }
.p-item .p-thumb.ph { display:flex; align-items:center; justify-content:center; font-size:22px; font-weight:bold; color:#7a8fa3; letter-spacing:2px; background:linear-gradient(135deg,#1a2a38,#3498db22); }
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
    <a class="btn btn-alt" id="r-admin" target="_blank">🔐 店主管理后台</a>
  </div>
  <p class="sub" id="r-key" style="margin-top:12px;color:#00d4aa;font-weight:bold;"></p>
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
    $('r-admin').href = data.admin_url || `/opc/${encodeURIComponent(slug)}/admin`;
    if (data.admin_key) {
      $('r-key').textContent = `🔑 你的管理口令：${data.admin_key}（请立即保存！进入管理后台可编辑商品、上传图片）`;
    }
    const grid = $('r-products');
    grid.innerHTML = data.products.map(p => `
      <div class="p-item">
      ${p.cover_image_url ? `<img class="p-thumb" src="${p.cover_image_url}" loading="lazy">` : `<div class="p-thumb ph">${p.name.slice(0,3)}</div>`}
      <div class="pname">${p.name}</div>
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

    # 选第一张有图的商品做 og:image（分享带图）
    _og_img = ""
    for _p in products:
        if _p and _p.get("cover_image_url"):
            _og_img = _p["cover_image_url"]
            break
    _site_url = f"/opc/{slug}"

    product_html = ""
    import hashlib as _h
    for p in products:
        img = p.get("cover_image_url", "") if p else ""
        name = (p or {}).get("name", "商品")
        cat = (p or {}).get("category", "")
        stock = (p or {}).get("stock", "")
        desc = (p or {}).get("description", "")
        price = (p or {}).get("price", "待确认")
        hl = " · ".join((p or {}).get("highlights", []))
        # 给无图商品一个确定性渐变（基于商品名 hash）
        _hash = int(_h.md5(name.encode()).hexdigest()[:6], 16)
        h1 = (_hash % 360)
        h2 = ((_hash >> 8) % 360)
        if img:
            p_img_html = f'<img class="p-cover" src="{img}" alt="{name}" loading="lazy">'
        else:
            p_img_html = (
                f'<div class="p-placeholder" style="background:'
                f'linear-gradient(135deg, hsl({h1},70%,85%), hsl({h2},70%,75%));">'
                f'<span>{name[:4]}</span></div>'
            )
        product_html += (
            f'<div class="product" onclick="addToCart(\'{name}\', \'{price}\', this)">'
            f'<div class="p-card-cover">{p_img_html}</div>'
            f'<div class="p-card-body">'
            f'<div class="p-card-top">'
            f'<h3>{name}</h3>'
            f'<span class="p-price">{price}</span>'
            f'</div>'
            f'<div class="p-card-meta">'
            f'<span class="p-cat">{cat}</span>'
            f'<span class="p-stock">· {stock}</span>'
            f'</div>'
            f'<p class="p-desc">{desc}</p>'
            f'{hl and f"<div class=\"p-hl\">{hl}</div>" or ""}'
            f'<button class="buy-btn" onclick="event.stopPropagation();addToCart(\'{name}\', \'{price}\', this)">🛒 购买</button>'
            f'</div></div>'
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
<meta property="og:title" content="{shop_name} — 黎黄陂路市集">
<meta property="og:description" content="{tagline or description[:80]}">
<meta property="og:type" content="website">
<meta property="og:url" content="{_site_url}">
{_og_img and f'<meta property="og:image" content="{_og_img}">' or ''}
<meta name="description" content="{tagline or description[:100]}">
<style>
  body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
         margin: 0; padding: 0; color: #222; background: #fafaf7; }}
  .hero {{ background: {accent}; color: white; padding: 40px 20px 32px; text-align: center; }}
  .hero h1 {{ margin: 0; font-size: 34px; font-weight: 800; letter-spacing: 1px; }}
  .hero .tagline {{ margin-top: 6px; opacity: .85; }}
  .hero .owner {{ margin-top: 14px; font-size: 14px; opacity: .75; }}
  .container {{ max-width: 1200px; margin: 0 auto; padding: 24px 20px 100px; }}
  .about {{ background: white; padding: 18px; border-radius: 12px; margin-bottom: 20px; }}
  .products {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 16px; }}
  @media (max-width: 480px) {{ .products {{ grid-template-columns: 1fr; }} }}
  .product {{ display: flex; flex-direction: column; background: white;
              border-radius: 14px; overflow: hidden;
              box-shadow: 0 2px 10px rgba(0,0,0,.06);
              transition: transform .18s, box-shadow .18s; cursor: pointer; }}
  .product:hover {{ transform: translateY(-3px); box-shadow: 0 6px 20px rgba(0,0,0,.10); }}
  .p-card-cover {{ aspect-ratio: 1/1; overflow: hidden; background: #f5f5f5; }}
  .p-cover {{ width: 100%; height: 100%; object-fit: cover; display: block;
              transition: transform .25s; }}
  .product:hover .p-cover {{ transform: scale(1.04); }}
  .p-placeholder {{ width: 100%; height: 100%; display:flex; align-items:center;
                   justify-content:center; color: #6b4f4f; font-size: 22px;
                   font-weight: bold; letter-spacing: 3px; }}
  .p-card-body {{ padding: 12px 14px 14px; display: flex; flex-direction: column; gap: 4px; }}
  .p-card-top {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; }}
  .p-card-top h3 {{ margin: 0; font-size: 15px; font-weight: 600; color: #1a1a1a;
                    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; }}
  .p-price {{ font-size: 17px; font-weight: 700; color: {accent}; white-space: nowrap; }}
  .p-card-meta {{ font-size: 12px; color: #777; }}
  .p-desc {{ margin: 4px 0 0; font-size: 13px; color: #666; line-height: 1.5;
              display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
              overflow: hidden; }}
  .p-hl {{ font-size: 11px; color: #888; margin-top: 2px; }}
  .buy-btn {{ width: 100%; margin-top: 8px; padding: 8px; border: none;
              border-radius: 8px; background: {accent}; color: white;
              font-size: 13px; font-weight: 600; cursor: pointer;
              transition: opacity .15s; }}
  .buy-btn:hover {{ opacity: .85; }}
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
  .section-title {{ font-size: 16px; margin: 28px 0 12px; color: #333; }}
  .faq {{ background: white; padding: 14px 16px; border-radius: 10px; margin-bottom: 8px; font-size: 14px; }}
  .chat {{ position: fixed; right: 16px; bottom: 16px; width: 340px; height: 460px;
           background: white; border-radius: 14px; box-shadow: 0 4px 24px rgba(0,0,0,.18);
           display: flex; flex-direction: column; overflow: hidden; z-index: 100;
           transition: transform .25s ease, opacity .25s; }}
  .chat.hidden {{ transform: translateX(380px); opacity: 0; pointer-events: none; }}
  /* 默认收起，只露悬浮按钮 — 点击展开 */
  .chat-head {{ background: {accent}; color: white; padding: 10px 14px; font-size: 14px; cursor: pointer; }}
  .chat-head .close {{ float: right; opacity: .7; font-weight: bold; }}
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
    <p style="margin-top:10px;"><a href="/opc/{slug}/admin" style="color:#999;font-size:12px;text-decoration:none;">🔐 店主管理入口</a></p>
  </div>
</div>

<button class="chat-toggle" onclick="toggleChat()" id="toggle">💬</button>
<div class="chat hidden" id="chat">
  <div class="chat-head" onclick="toggleChat()">🤖 店铺智能体 · {shop_name} <span class="close">✕</span></div>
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


@router.get("/opc/{slug}", response_class=HTMLResponse)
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
            "cover_image_url": p.cover_image_url or "",
        } for p in r2.scalars().all()]

    return HTMLResponse(_STORE_HTML(
        store.slug, store.shop_name, store.tagline, store.owner_name,
        store.description, store.accent_color or "#c0392b",
        store.knowledge_base or {}, products,
    ))


# =========================================================================
# 🔥 #30 超预期亮点 1: 一键营销素材 — 开店即营销（复用 LLM + 图片底座）
# =========================================================================

MARKETING_SYSTEM = """你是 OPC 市集小店的营销策划师。根据店铺信息，生成 6 张不同平台的推广素材。

严格规则：
1. 每条素材必须包含真实的商品信息，不要编造店铺没有的商品。
2. 文案要口语化、有市集烟火气，不要用"首屈一指""业内领先"等广告极限词。
3. 小红书文案必须有 emoji、分段、话题标签；朋友圈文案更简短直接。
4. 图片 prompt 要适合 text_to_image API（商品+场景+风格）。

输出格式（严格 JSON）：
{
  "assets": [
    {
      "platform": "xiaohongshu",
      "asset_type": "graphic",
      "title": "标题（15字以内）",
      "copy_text": "完整小红书文案（含 emoji、分段、#话题）",
      "hashtags": ["#黎黄陂路市集", "#手作"],
      "image_prompt": "图片生成提示词（商品+场景风格）"
    },
    {再一条小红书...},
    {
      "platform": "wechat_moments",
      "asset_type": "graphic",
      "title": "朋友圈文案标题",
      "copy_text": "简短朋友圈文案（2-3句）",
      "hashtags": [],
      "image_prompt": "..."
    },
    {朋友圈2...},
    {
      "platform": "douyin",
      "asset_type": "short_video_hook",
      "title": "抖音短视频标题",
      "copy_text": "短视频脚本或口播文案",
      "hashtags": [],
      "image_prompt": "..."
    },
    {抖音2...}
  ]
}"""


async def _async_generate_marketing(*, slug: str, store_id: int, shop_name: str,
                                    tagline: str, description: str,
                                    style_str: str, products: list,
                                    accent_color: str) -> None:
    """后台异步任务：生成 6 张营销素材 + 存 DB + 写 EventLog。"""
    try:
        log.info("[Marketing] START slug=%s products=%d", slug, len(products))

        # --- Step 1: LLM 生成文案 + 图片 prompt ---
        prod_summary = "\n".join(
            f"- {p.get('name')}（{p.get('category','')}）: {p.get('description','')}"
            for p in products
        )
        user_prompt = f"""店铺名称：{shop_name}
Slogan：{tagline}
风格：{style_str}
介绍：{description[:200]}

商品列表：
{prod_summary}

请生成 6 张推广素材：2张小红书 + 2张朋友圈 + 2张抖音。"""

        result = await chat_json([
            {"role": "system", "content": MARKETING_SYSTEM},
            {"role": "user", "content": user_prompt},
        ])
        assets = (result or {}).get("assets", []) if result else []
        if not assets:
            log.warning("[Marketing] LLM returned empty, using fallback")
            assets = _marketing_fallback(shop_name, products, style_str)

        # --- Step 2: 给每条素材生成封面图（复用 text_to_image 底座，串行避免超时）---
        saved_count = 0
        for idx, a in enumerate(assets):
            if idx >= 3:  # 最多生成 3 张图，后台不卡
                a["_img_url"] = ""
                a["_idx"] = idx
                continue
            try:
                img_prompt = a.get("image_prompt", "") or f"{shop_name}, {style_str}, market stall, professional photography"
                img_url = await _gen_product_image(
                    product_name=a.get("title", shop_name),
                    category=a.get("platform", "marketing"),
                    shop_style=style_str,
                    slug_prefix=f"mkt_{slug}",
                )
                a["_img_url"] = img_url
                a["_idx"] = idx
            except Exception as e:
                log.warning("[Marketing] img %d failed: %s", idx, e)
                a["_img_url"] = ""
                a["_idx"] = idx

        # --- Step 3: 存 DB ---
        async with SessionLocal() as session:
            for a in assets:
                session.add(OPCMarketingAsset(
                    store_id=store_id,
                    platform=a.get("platform", "xiaohongshu"),
                    asset_type=a.get("asset_type", "graphic"),
                    title=a.get("title", "")[:200],
                    copy_text=a.get("copy_text", ""),
                    image_url=a.get("_img_url", ""),
                    hashtags=a.get("hashtags", []),
                    sort_order=a.get("_idx", 0),
                ))
            await session.commit()

            # --- EventLog 审计 ---
            ev = EventLog(
                event_id=_uuid.uuid4().hex,
                event_type="com.empire.opc.marketing.generated",
                short_type="marketing.generated",
                source="opc_routes",
                subject=slug,
                severity="success",
                module="opc",
                label="marketing-auto-generated",
                data_json=json.dumps({
                    "asset_count": len(assets),
                    "with_images": sum(1 for a in assets if a.get("_img_url")),
                    "platforms": list({a.get("platform", "") for a in assets}),
                }, ensure_ascii=False),
            )
            session.add(ev)
            await session.commit()

        log.info("[Marketing] DONE slug=%s assets=%d", slug, len(assets))

    except Exception as e:
        log.exception("[Marketing] FAILED slug=%s: %s", slug, e)


def _marketing_fallback(shop_name: str, products: list, style: str) -> list:
    """LLM 不可用时的固定 6 张模板。"""
    p_name = products[0].get("name", shop_name) if products else shop_name
    return [
        {"platform": "xiaohongshu", "asset_type": "graphic", "title": f"{shop_name}来黎黄陂路啦！",
         "copy_text": f"✨ 姐妹们！黎黄陂路市集挖到宝了～\n\n🏪 {shop_name}\n主打 {p_name}，{style}风格拿捏住了\n摊主超nice，价格也实在\n\n📍 地址：黎黄陂路市集\n⏰ 时间：每周末 10:00-19:00\n\n#黎黄陂路市集 #武汉探店 #{shop_name}",
         "hashtags": ["#黎黄陂路市集", "#武汉探店"], "image_prompt": f"{shop_name} market stall, warm sunset, crowd, Wuhan street"},
        {"platform": "xiaohongshu", "asset_type": "graphic", "title": f"市集宝藏小店｜{p_name}",
         "copy_text": f"🌸 今天逛市集发现的宝藏！\n\n{p_name} 做得太用心了\n每一件都不一样，完全不撞款\n摊主说都是亲手做的，要等3天预定\n\n冲啊姐妹们，晚了就没了！\n\n#手作市集 #宝藏小店",
         "hashtags": ["#手作市集", "#宝藏小店"], "image_prompt": f"{p_name} close-up product photography, craft market"},
        {"platform": "wechat_moments", "asset_type": "graphic", "title": f"周末去哪？黎黄陂路找我",
         "copy_text": f"🍃 本周末黎黄陂路市集见！{shop_name} 带着 {p_name} 来了～ 每一件都是亲手做的，等你来挑。",
         "hashtags": [], "image_prompt": f"weekend market vibe, warm sunlight, friends shopping"},
        {"platform": "wechat_moments", "asset_type": "graphic", "title": f"新货到啦｜{shop_name}",
         "copy_text": f"🆕 刚做完一批 {p_name}，只有 5 件。来市集直接找我，手慢无。",
         "hashtags": [], "image_prompt": f"new handmade products on wooden table, market stall"},
        {"platform": "douyin", "asset_type": "short_video_hook", "title": f"市集摊主的一天｜{shop_name}",
         "copy_text": f"【镜头】市集清晨，摊主摆摊\n【口播】大家好我是 {shop_name} 的摊主，今天给大家看看我是怎么准备市集的～\n【结尾】想看更多市集日常，点个关注吧！",
         "hashtags": [], "image_prompt": "early morning market stall setup, warm light, lifestyle vlog"},
        {"platform": "douyin", "asset_type": "short_video_hook", "title": f"30秒带你看 {p_name} 怎么做的",
         "copy_text": f"【镜头快切】原材料→制作→成品\n【口播】这个 {p_name} 要经过 5 步才能做好，你猜卖多少钱？\n【结尾】评论区告诉我～",
         "hashtags": [], "image_prompt": "craft process close-up shots, artisan at work"},
    ]


@router.get("/api/opc/stores/{slug}/marketing")
async def get_store_marketing(slug: str):
    """获取店铺的营销素材列表（超预期亮点1对外API）。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        r2 = await session.execute(
            select(OPCMarketingAsset).where(OPCMarketingAsset.store_id == store.id)
            .order_by(OPCMarketingAsset.platform, OPCMarketingAsset.sort_order))
        assets = r2.scalars().all()
        return [{
            "platform": a.platform,
            "asset_type": a.asset_type,
            "title": a.title,
            "copy_text": a.copy_text,
            "image_url": a.image_url,
            "hashtags": a.hashtags or [],
        } for a in assets]


# =========================================================================
# 🔥 #30 超预期亮点 2: 摊主数据看板 — EventLog 驱动的访问/咨询/转化
# =========================================================================

@router.get("/api/opc/stores/{slug}/dashboard")
async def get_store_dashboard(slug: str):
    """摊主后台聚合数据（超预期亮点2）。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")

        store_id = store.id

        # 从 EventLog 聚合 — 这是底座审计能力
        now = datetime.utcnow()
        week_ago = now - timedelta(days=7)

        # 订单数
        r_orders = await session.execute(
            select(func.count()).select_from(EventLog).where(
                EventLog.module == "opc",
                EventLog.event_type == "com.empire.opc.order.created",
                EventLog.subject.like("%"),
            ))
        # 精确匹配 subject 里含有 store slug
        r_orders2 = await session.execute(
            select(EventLog).where(
                EventLog.module == "opc",
                EventLog.event_type == "com.empire.opc.order.created",
            ))
        all_order_events = r_orders2.scalars().all()
        order_count = 0
        for ev in all_order_events:
            try:
                dj = json.loads(ev.data_json or "{}")
                if dj.get("store_slug") == slug:
                    order_count += 1
            except Exception:
                pass

        # 咨询数 — 通过 chat 调用次数
        r_chats = await session.execute(
            select(func.count()).select_from(EventLog).where(
                EventLog.module == "opc",
                EventLog.event_type.like("%chat%"),
            ))
        chat_count = r_chats.scalar() or 0

        # 商品数
        r_prods = await session.execute(
            select(func.count()).select_from(OPCStoreProduct).where(
                OPCStoreProduct.store_id == store_id))
        prod_count = r_prods.scalar() or 0

        # 反馈数
        r_fb = await session.execute(
            select(func.count()).select_from(OPCFeedback).where(
                OPCFeedback.store_id == store_id))
        fb_count = r_fb.scalar() or 0

        # 营销素材数
        r_mkt = await session.execute(
            select(func.count()).select_from(OPCMarketingAsset).where(
                OPCMarketingAsset.store_id == store_id))
        mkt_count = r_mkt.scalar() or 0

        # 转化率估算（有咨询且有订单就有转化）
        conversion = round(order_count / chat_count * 100, 1) if chat_count > 0 else 0

        # 最近反馈
        r_fb_list = await session.execute(
            select(OPCFeedback).where(OPCFeedback.store_id == store_id)
            .order_by(OPCFeedback.created_at.desc()).limit(5))
        recent_fb = [{
            "visitor": f.visitor_name,
            "message": f.message,
            "sentiment": f.sentiment,
            "category": f.category,
            "time": f.created_at.isoformat() if f.created_at else "",
        } for f in r_fb_list.scalars().all()]

        return {
            "shop_name": store.shop_name,
            "slug": slug,
            "stats": {
                "products": prod_count,
                "orders": order_count,
                "consultations": chat_count,
                "feedbacks": fb_count,
                "marketing_assets": mkt_count,
                "conversion_rate_pct": conversion,
            },
            "recent_feedbacks": recent_fb,
            "frontend_url": f"/opc/{slug}",
        }


# =========================================================================
# 🔥 #30 超预期亮点 3: 访客反馈回流 → AI 产品优化建议
# =========================================================================

class FeedbackRequest(BaseModel):
    visitor_name: str = "匿名顾客"
    message: str
    category: str = "general"   # product/service/price/other


@router.post("/api/opc/stores/{slug}/feedback")
async def submit_feedback(slug: str, req: FeedbackRequest):
    """访客留言 → LLM 情感分析 → 存 DB（超预期亮点3）。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")

        # LLM 情感分析（底座能力复用）
        sentiment = "neutral"
        try:
            sr = await chat([
                {"role": "system", "content": "判断下面顾客反馈的情感倾向，只输出 positive / neutral / negative 三个词之一。"},
                {"role": "user", "content": req.message},
            ])
            sr = (sr or "").strip().lower()
            if "positive" in sr:
                sentiment = "positive"
            elif "negative" in sr:
                sentiment = "negative"
        except Exception as e:
            log.warning("Sentiment analysis failed: %s", e)

        fb = OPCFeedback(
            store_id=store.id,
            visitor_name=req.visitor_name[:50],
            message=req.message[:1000],
            sentiment=sentiment,
            category=req.category[:30],
        )
        session.add(fb)

        ev = EventLog(
            event_id=_uuid.uuid4().hex,
            event_type="com.empire.opc.feedback.submitted",
            short_type="feedback.submitted",
            source="opc_routes",
            subject=slug,
            severity="info" if sentiment != "negative" else "warning",
            module="opc",
            label="visitor-feedback",
            data_json=json.dumps({
                "sentiment": sentiment,
                "category": req.category,
                "visitor": req.visitor_name[:20],
            }, ensure_ascii=False),
        )
        session.add(ev)
        await session.commit()

    return {"ok": True, "sentiment": sentiment, "thanks": "感谢反馈！店主会尽快看～"}


@router.get("/api/opc/stores/{slug}/feedback/insights")
async def feedback_insights(slug: str):
    """汇总反馈 → AI 输出产品优化建议。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")

        r2 = await session.execute(
            select(OPCFeedback).where(OPCFeedback.store_id == store.id)
            .order_by(OPCFeedback.created_at.desc()).limit(50))
        fbs = r2.scalars().all()

    if not fbs:
        return {"insights": "暂无反馈，等顾客来了就有啦～", "total_feedbacks": 0}

    fb_text = "\n".join(
        f"- [{f.sentiment}/{f.category}] {f.visitor_name}: {f.message}"
        for f in fbs
    )
    prompt = f"""店铺 {store.shop_name} 的顾客反馈：
{fb_text}

请给店主输出 3-5 条可落地的产品/服务优化建议，每条一句话。"""

    try:
        insights = await chat([
            {"role": "system", "content": "你是市集小店的经营顾问。基于顾客反馈给出具体、可执行的建议。"},
            {"role": "user", "content": prompt},
        ])
    except Exception as e:
        log.warning("Insights LLM failed: %s", e)
        insights = "（AI 暂时不可用，稍后再来看看）"

    return {"insights": insights, "total_feedbacks": len(fbs)}


# =========================================================================
# 🔥 #30 店主授权 + 商品管理（编辑信息 / 上传图片）
# =========================================================================

ALLOWED_IMG_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
_MAX_IMG_SIZE = 5 * 1024 * 1024  # 5 MB


def _check_admin_key(store, key: str):
    """店主管理鉴权：口令不匹配一律 403。"""
    if not store.admin_key or not key or key.strip() != store.admin_key:
        raise HTTPException(403, "管理口令不正确，请联系店主获取授权")


def _admin_event(session, slug: str, action: str, detail: dict):
    session.add(EventLog(
        event_id=_uuid.uuid4().hex,
        event_type=f"com.empire.opc.{action}",
        short_type=action,
        source="opc_routes",
        subject=slug,
        severity="info",
        module="opc",
        label="store-admin",
        data_json=json.dumps(detail, ensure_ascii=False),
    ))


@router.post("/api/opc/stores/{slug}/admin/login")
async def admin_login(slug: str, body: dict):
    """店主授权进入管理界面：校验管理口令。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        if not store.admin_key:
            raise HTTPException(403, "该店铺尚未开通管理口令（老店铺请联系管理员初始化）")
        _check_admin_key(store, str(body.get("key", "")))
        _admin_event(session, slug, "admin.login", {"shop_name": store.shop_name})
        await session.commit()
        return {"ok": True, "shop_name": store.shop_name}


class ProductEditRequest(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    description: Optional[str] = None
    price: Optional[str] = None
    stock: Optional[str] = None
    highlights: Optional[list[str]] = None
    sort_order: Optional[int] = None


@router.get("/api/opc/stores/{slug}/admin/products")
async def admin_list_products(slug: str, x_admin_key: str = Header(default="")):
    """管理界面商品列表（带 id，需店主授权）。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        _check_admin_key(store, x_admin_key)
        r2 = await session.execute(
            select(OPCStoreProduct).where(OPCStoreProduct.store_id == store.id)
            .order_by(OPCStoreProduct.sort_order))
        return [{
            "id": p.id, "name": p.name, "category": p.category,
            "description": p.description, "price": p.price, "stock": p.stock,
            "highlights": p.highlights or [], "cover_image_url": p.cover_image_url or "",
            "sort_order": p.sort_order,
        } for p in r2.scalars().all()]


@router.put("/api/opc/stores/{slug}/products/{pid}")
async def admin_update_product(slug: str, pid: int, req: ProductEditRequest,
                               x_admin_key: str = Header(default="")):
    """店主编辑商品信息（名称/分类/描述/价格/库存/亮点）。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        _check_admin_key(store, x_admin_key)
        r2 = await session.execute(
            select(OPCStoreProduct).where(OPCStoreProduct.id == pid,
                                           OPCStoreProduct.store_id == store.id))
        p = r2.scalars().first()
        if not p:
            raise HTTPException(404, "商品不存在")

        changed = {}
        for field in ("name", "category", "description", "price", "stock"):
            val = getattr(req, field)
            if val is not None:
                val = val.strip()
                if field == "name" and not val:
                    raise HTTPException(400, "商品名称不能为空")
                if val != getattr(p, field):
                    changed[field] = {"old": getattr(p, field), "new": val}
                    setattr(p, field, val)
        if req.highlights is not None:
            changed["highlights"] = {"new": req.highlights}
            p.highlights = req.highlights
        if req.sort_order is not None:
            p.sort_order = req.sort_order

        _admin_event(session, slug, "product.updated",
                     {"product_id": pid, "product_name": p.name, "changed": changed})
        await session.commit()
        return {"ok": True, "product_id": pid, "changed_fields": list(changed)}


class ProductCreateRequest(BaseModel):
    name: str
    category: str = ""
    description: str = ""
    price: str = "待确认"
    stock: str = "少量现货"
    highlights: list[str] = []


@router.post("/api/opc/stores/{slug}/admin/products")
async def admin_create_product(slug: str, req: ProductCreateRequest,
                               x_admin_key: str = Header(default="")):
    """店主新增商品。"""
    name = req.name.strip()
    if not name:
        raise HTTPException(400, "商品名称不能为空")
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        _check_admin_key(store, x_admin_key)
        r2 = await session.execute(
            select(func.max(OPCStoreProduct.sort_order))
            .where(OPCStoreProduct.store_id == store.id))
        max_order = r2.scalar() or 0
        p = OPCStoreProduct(
            store_id=store.id, name=name, category=req.category.strip(),
            description=req.description.strip(), price=req.price.strip() or "待确认",
            stock=req.stock.strip() or "少量现货", highlights=req.highlights,
            sort_order=max_order + 1,
        )
        session.add(p)
        await session.flush()
        _admin_event(session, slug, "product.created",
                     {"product_id": p.id, "product_name": name})
        await session.commit()
        return {"ok": True, "product_id": p.id}


@router.delete("/api/opc/stores/{slug}/products/{pid}")
async def admin_delete_product(slug: str, pid: int,
                               x_admin_key: str = Header(default="")):
    """店主下架（删除）商品。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        _check_admin_key(store, x_admin_key)
        r2 = await session.execute(
            select(OPCStoreProduct).where(OPCStoreProduct.id == pid,
                                           OPCStoreProduct.store_id == store.id))
        p = r2.scalars().first()
        if not p:
            raise HTTPException(404, "商品不存在")
        pname = p.name
        await session.delete(p)
        _admin_event(session, slug, "product.deleted",
                     {"product_id": pid, "product_name": pname})
        await session.commit()
        return {"ok": True, "deleted": pname}


@router.post("/api/opc/stores/{slug}/products/{pid}/upload-image")
async def upload_product_image(slug: str, pid: int, file: UploadFile = File(...),
                               x_admin_key: str = Header(default="")):
    """摊主手动上传/替换商品图（真实场景：店主想换自己拍的图）。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        _check_admin_key(store, x_admin_key)
        r2 = await session.execute(
            select(OPCStoreProduct).where(OPCStoreProduct.id == pid,
                                           OPCStoreProduct.store_id == store.id))
        product = r2.scalars().first()
        if not product:
            raise HTTPException(404, "商品不存在")

    # 校验文件类型 + 大小
    ct = (file.content_type or "").lower()
    if ct not in ALLOWED_IMG_TYPES:
        raise HTTPException(400, f"只支持 JPG/PNG/WebP/GIF，收到 {ct}")
    data = await file.read()
    if len(data) > _MAX_IMG_SIZE:
        raise HTTPException(400, "图片超过 5MB")
    if len(data) < 100:
        raise HTTPException(400, "图片太小，可能损坏")

    # 保存
    import hashlib as _h
    ext = "jpg" if "jpeg" in ct else (ct.split("/")[-1] or "jpg")
    safe = _h.md5(f"up_{slug}_{pid}_{_uuid.uuid4().hex[:8]}".encode()).hexdigest()[:16]
    out_path = _COVER_DIR / f"opc_up_{safe}.{ext}"
    out_path.write_bytes(data)
    url = f"/static/cover_images/{out_path.name}"

    # 更新 DB
    async with SessionLocal() as session:
        r3 = await session.execute(
            select(OPCStoreProduct).where(OPCStoreProduct.id == pid))
        p = r3.scalars().first()
        old = p.cover_image_url
        p.cover_image_url = url
        await session.commit()

        # EventLog 审计
        _admin_event(session, slug, "product_image.uploaded",
                     {"product_id": pid, "product_name": p.name,
                      "old": old, "new": url})
        await session.commit()

    return {"ok": True, "image_url": url, "product": p.name}


@router.post("/api/opc/stores/{slug}/products/{pid}/regen-image")
async def regen_product_image(slug: str, pid: int):
    """重新 AI 生成商品图（真实场景：店主对当前图不满意）。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        r2 = await session.execute(
            select(OPCStoreProduct).where(OPCStoreProduct.id == pid,
                                           OPCStoreProduct.store_id == store.id))
        product = r2.scalars().first()
        if not product:
            raise HTTPException(404, "商品不存在")
        style_str = store.style_keywords or ""

    new_url = await _gen_product_image(
        product_name=product.name,
        category=product.category or "",
        shop_style=style_str,
        slug_prefix=slug,
    )
    if not new_url:
        raise HTTPException(502, "图片生成服务暂时不可用，请稍后重试")

    async with SessionLocal() as session:
        r3 = await session.execute(
            select(OPCStoreProduct).where(OPCStoreProduct.id == pid))
        p = r3.scalars().first()
        p.cover_image_url = new_url
        await session.commit()

    return {"ok": True, "image_url": new_url, "product": product.name}


@router.post("/api/opc/stores/{slug}/regen-all-images")
async def regen_store_all_images(slug: str):
    """批量给一家店的所有无图商品补图（解决存量数据问题）。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        r2 = await session.execute(
            select(OPCStoreProduct).where(OPCStoreProduct.store_id == store.id))
        products = r2.scalars().all()

    style_str = store.style_keywords or ""
    results = []
    for p in products:
        if p.cover_image_url:
            results.append({"product": p.name, "skipped": "已有图"})
            continue
        try:
            url = await _gen_product_image(
                product_name=p.name,
                category=p.category or "",
                shop_style=style_str,
                slug_prefix=slug,
            )
            if url:
                async with SessionLocal() as s2:
                    r3 = await s2.execute(
                        select(OPCStoreProduct).where(OPCStoreProduct.id == p.id))
                    pp = r3.scalars().first()
                    pp.cover_image_url = url
                    await s2.commit()
                results.append({"product": p.name, "ok": True, "image_url": url})
            else:
                results.append({"product": p.name, "ok": False, "reason": "API 不可用"})
        except Exception as e:
            results.append({"product": p.name, "ok": False, "reason": str(e)})

    success = sum(1 for r in results if r.get("ok"))
    return {"slug": slug, "total": len(products), "generated": success, "results": results}


@router.post("/api/opc/regen-all-missing-images")
async def regen_all_missing_images():
    """全库一键补图 — 给所有没有 cover_image_url 的商品 AI 生成图片（运维用）。"""
    async with SessionLocal() as session:
        r = await session.execute(
            select(OPCStoreProduct).where(
                (OPCStoreProduct.cover_image_url == "") |
                (OPCStoreProduct.cover_image_url.is_(None))))
        missing = r.scalars().all()
        total = len(missing)
        if total == 0:
            return {"ok": True, "message": "所有商品都有图啦！", "total": 0}

    results = {"generated": 0, "failed": 0, "skipped": 0, "items": []}
    for idx, p in enumerate(missing):
        try:
            style_str = ""
            async with SessionLocal() as s2:
                rs = await s2.execute(
                    select(OPCStore).where(OPCStore.id == p.store_id))
                st = rs.scalars().first()
                if st:
                    style_str = st.style_keywords or ""
            url = await _gen_product_image(
                product_name=p.name,
                category=p.category or "",
                shop_style=style_str,
                slug_prefix=f"batch_{idx}",
            )
            if url:
                async with SessionLocal() as s2:
                    r3 = await s2.execute(
                        select(OPCStoreProduct).where(OPCStoreProduct.id == p.id))
                    pp = r3.scalars().first()
                    pp.cover_image_url = url
                    await s2.commit()
                results["generated"] += 1
                results["items"].append({"product": p.name, "store_id": p.store_id, "ok": True})
            else:
                results["failed"] += 1
                results["items"].append({"product": p.name, "ok": False, "reason": "API"})
        except Exception as e:
            results["failed"] += 1
            results["items"].append({"product": p.name, "ok": False, "reason": str(e)})

    results["total"] = total
    return results


# =========================================================================
# 🔥 #30 摊主后台 HTML — /opc/{slug}/admin
# =========================================================================
_OPC_ADMIN_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>📊 {shop_name} · 摊主后台</title>
<style>
* { box-sizing: border-box; }
body { margin:0; font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
       background: linear-gradient(135deg,#1a1a2e,#16213e,#0f3460); min-height:100vh; color:#e8ecf1; }
.hd { padding: 20px; background: linear-gradient(135deg, {accent}, #c0392b); display:flex; justify-content:space-between; align-items:center; }
.hd h1 { margin:0; font-size:18px; }
.hd a { color:white; text-decoration:none; font-size:13px; opacity:.9; }
.wrap { max-width:900px; margin:24px auto; padding:0 16px; }

.cards { display:grid; grid-template-columns:repeat(6,1fr); gap:12px; }
@media(max-width:700px){ .cards { grid-template-columns:repeat(3,1fr); } }
.card { background:#0f1923; border:1px solid #1f3040; border-radius:12px; padding:14px; text-align:center; }
.card .num { font-size:28px; font-weight:bold; color:{accent}; }
.card .lb { font-size:12px; color:#9ab0c5; margin-top:4px; }

.section { background:#0f1923; border:1px solid #1f3040; border-radius:12px; padding:18px; margin-top:20px; }
.section h2 { margin:0 0 12px; font-size:15px; color:#00d4aa; }

.mkt-grid { display:grid; grid-template-columns:repeat(2,1fr); gap:10px; }
@media(max-width:600px){ .mkt-grid { grid-template-columns:1fr; } }
.mkt-card { background:#1a2a38; border:1px solid #1f3040; border-radius:10px; overflow:hidden; }
.mkt-card img { width:100%; aspect-ratio:1/1; object-fit:cover; background:#f5f5f5; display:block; }
.mkt-card .mkt-body { padding:10px 12px; }
.mkt-card .platform { display:inline-block; padding:2px 8px; border-radius:4px; font-size:11px; font-weight:bold; }
.mkt-card .platform.xiaohongshu { background:#ff244233; color:#ff2442; }
.mkt-card .platform.wechat_moments { background:#07c16033; color:#07c160; }
.mkt-card .platform.douyin { background:#fe2c5533; color:#fe2c55; }
.mkt-card h4 { margin:6px 0 4px; font-size:14px; }
.mkt-card p { margin:0; font-size:12px; color:#9ab0c5; line-height:1.5; white-space:pre-wrap; }

.fb-item { background:#1a2a38; padding:10px 12px; border-radius:8px; margin-bottom:8px; font-size:13px; }
.fb-item .who { color:#9ab0c5; font-size:11px; margin-bottom:4px; }
.fb-item .badge { display:inline-block; padding:1px 6px; border-radius:3px; font-size:10px; margin-left:6px; }
.fb-item .badge.positive { background:#27ae6033; color:#27ae60; }
.fb-item .badge.negative { background:#e74c3c33; color:#e74c3c; }
.fb-item .badge.neutral { background:#7f8c8d33; color:#95a5a6; }

.insights { background:linear-gradient(135deg,#1a2a38,#16213e); border-left:3px solid #00d4aa; padding:14px; border-radius:8px; white-space:pre-wrap; font-size:13px; line-height:1.7; }

/* ===== 店主授权登录门 ===== */
.login-gate { max-width:400px; margin:80px auto; background:#0f1923; border:1px solid #1f3040;
              border-radius:16px; padding:32px 28px; text-align:center; }
.login-gate .lock { font-size:44px; }
.login-gate h2 { margin:12px 0 6px; font-size:18px; color:#e8ecf1; }
.login-gate p { margin:0 0 20px; font-size:13px; color:#9ab0c5; line-height:1.6; }
.login-gate input { width:100%; padding:12px 14px; background:#1a2a38; border:1px solid #3498db44;
                    border-radius:10px; color:white; font-size:16px; text-align:center;
                    letter-spacing:4px; outline:none; }
.login-gate input:focus { border-color:#00d4aa; }
.login-gate button { width:100%; margin-top:14px; padding:12px; background:{accent}; color:white;
                     border:none; border-radius:10px; font-size:15px; font-weight:bold; cursor:pointer; }
.login-gate button:disabled { opacity:.5; cursor:not-allowed; }
.login-gate .err { color:#e74c3c; font-size:13px; margin-top:10px; min-height:18px; }
.hidden { display:none !important; }

/* ===== 商品管理 ===== */
.prod-row { display:flex; gap:14px; background:#1a2a38; border:1px solid #1f3040;
            border-radius:10px; padding:12px; margin-bottom:10px; align-items:flex-start; }
.prod-row .thumb { width:88px; height:88px; border-radius:8px; object-fit:cover;
                   background:#0f1923; flex-shrink:0; }
.prod-row .thumb-ph { width:88px; height:88px; border-radius:8px; flex-shrink:0;
                      display:flex; align-items:center; justify-content:center;
                      background:#0f1923; color:#7a8fa3; font-size:12px; }
.prod-row .info { flex:1; min-width:0; }
.prod-row .info h4 { margin:0 0 4px; font-size:14px; color:#e8ecf1; }
.prod-row .info .meta { font-size:12px; color:#9ab0c5; margin-bottom:6px; }
.prod-row .info .desc { font-size:12px; color:#7a8fa3; line-height:1.5;
                        overflow:hidden; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; }
.prod-row .ops { display:flex; flex-direction:column; gap:6px; flex-shrink:0; }
.prod-row .ops button { padding:6px 12px; border-radius:6px; border:1px solid #1f3040;
                        background:#0f1923; color:#9ab0c5; font-size:12px; cursor:pointer; white-space:nowrap; }
.prod-row .ops button:hover { border-color:#00d4aa; color:#00d4aa; }
.prod-row .ops button.danger:hover { border-color:#e74c3c; color:#e74c3c; }

.edit-form { background:#16213e; border:1px solid #00d4aa44; border-radius:10px;
             padding:14px; margin-bottom:10px; }
.edit-form label { display:block; font-size:11px; color:#9ab0c5; margin:8px 0 3px; }
.edit-form input, .edit-form textarea { width:100%; padding:8px 10px; background:#0f1923;
             border:1px solid #1f3040; border-radius:6px; color:#e8ecf1; font-size:13px; outline:none; }
.edit-form input:focus, .edit-form textarea:focus { border-color:#00d4aa; }
.edit-form textarea { resize:vertical; min-height:56px; font-family:inherit; }
.edit-form .row2 { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
.edit-form .btns { margin-top:12px; display:flex; gap:8px; }
.edit-form .btns button { padding:8px 18px; border-radius:8px; border:none; font-size:13px;
                          font-weight:bold; cursor:pointer; }
.edit-form .save { background:#00d4aa; color:#0f1923; }
.edit-form .cancel { background:#1f3040; color:#9ab0c5; }
.add-btn { padding:10px 18px; background:#00d4aa22; border:1px dashed #00d4aa88; color:#00d4aa;
           border-radius:10px; font-size:13px; font-weight:bold; cursor:pointer; width:100%; }
.add-btn:hover { background:#00d4aa33; }
.toast { position:fixed; top:20px; left:50%; transform:translateX(-50%); background:#00d4aa;
         color:#0f1923; padding:10px 22px; border-radius:24px; font-size:14px; font-weight:bold;
         z-index:999; box-shadow:0 4px 20px rgba(0,0,0,.4); display:none; }
.toast.err { background:#e74c3c; color:white; }
</style>
</head>
<body>
<div class="hd">
  <h1>📊 {shop_name} · 摊主后台</h1>
  <div>
    <a href="{frontend_url}" target="_blank">🏪 打开店铺</a>
    <a href="/opc" style="margin-left:14px;">← 返回首页</a>
  </div>
</div>

<div class="login-gate" id="gate">
  <div class="lock">🔐</div>
  <h2>店主授权登录</h2>
  <p>这里是「{shop_name}」的管理后台。<br>请输入开店时获得的 6 位管理口令。</p>
  <input id="key-input" maxlength="12" placeholder="管理口令" autocomplete="off">
  <button id="login-btn" onclick="doLogin()">进入管理后台</button>
  <div class="err" id="login-err"></div>
</div>

<div class="toast" id="toast"></div>

<div class="wrap hidden" id="admin-main">
  <div class="section" style="margin-top:0;">
    <h2>📦 商品管理 · 编辑信息 / 上传图片</h2>
    <div id="prod-list">加载中...</div>
    <button class="add-btn" onclick="showAddForm()">＋ 新增商品</button>
    <div id="add-form-slot"></div>
  </div>
  <div class="cards">
    <div class="card"><div class="num" id="c-prod">-</div><div class="lb">商品</div></div>
    <div class="card"><div class="num" id="c-order">-</div><div class="lb">订单</div></div>
    <div class="card"><div class="num" id="c-chat">-</div><div class="lb">咨询</div></div>
    <div class="card"><div class="num" id="c-fb">-</div><div class="lb">反馈</div></div>
    <div class="card"><div class="num" id="c-mkt">-</div><div class="lb">营销素材</div></div>
    <div class="card"><div class="num" id="c-cvr">-</div><div class="lb">转化%</div></div>
  </div>

  <div class="section">
    <h2>✨ AI 自动生成的推广素材</h2>
    <div class="mkt-grid" id="mkt-grid">加载中...</div>
  </div>

  <div class="section">
    <h2>💬 顾客反馈 · AI 优化建议</h2>
    <div class="insights" id="insights">分析中...</div>
    <div style="margin-top:14px;"><b>最近反馈：</b></div>
    <div id="fb-list" style="margin-top:8px;"></div>
  </div>
</div>
<script>
(async () => {
  const slug = "{slug}";
  try {
    const d = await (await fetch(`/api/opc/stores/${slug}/dashboard`)).json();
    const s = d.stats;
    document.getElementById("c-prod").textContent = s.products;
    document.getElementById("c-order").textContent = s.orders;
    document.getElementById("c-chat").textContent = s.consultations;
    document.getElementById("c-fb").textContent = s.feedbacks;
    document.getElementById("c-mkt").textContent = s.marketing_assets;
    document.getElementById("c-cvr").textContent = s.conversion_rate_pct;

    document.getElementById("fb-list").innerHTML = (d.recent_feedbacks||[]).map(f=>
      `<div class="fb-item"><div class="who">${f.visitor} <span class="badge ${f.sentiment}">${f.sentiment}</span></div>${f.message}</div>`
    ).join("") || '<p style="color:#7a8fa3;font-size:12px;">暂无反馈</p>';
  } catch(e) { console.error(e); }

  try {
    const m = await (await fetch(`/api/opc/stores/${slug}/marketing`)).json();
    document.getElementById("mkt-grid").innerHTML = m.length ? m.map(a => `
      <div class="mkt-card">
        ${a.image_url ? `<img src="${a.image_url}" loading="lazy">` : ''}
        <div class="mkt-body">
          <span class="platform ${a.platform}">${a.platform}</span>
          <h4>${a.title}</h4>
          <p>${a.copy_text}</p>
        </div>
      </div>`).join("") : '<p style="color:#7a8fa3;font-size:12px;">营销素材生成中（开店后几秒自动产出）...</p>';
  } catch(e) { document.getElementById("mkt-grid").textContent = "暂无"; }

  try {
    const ins = await (await fetch(`/api/opc/stores/${slug}/feedback/insights`)).json();
    document.getElementById("insights").textContent = ins.insights;
  } catch(e) { document.getElementById("insights").textContent = "加载失败"; }
})();

// ===== 店主授权 + 商品管理 =====
const SLUG = "{slug}";
const ENC = encodeURIComponent(SLUG);
let ADMIN_KEY = sessionStorage.getItem("opc_admin_" + SLUG) || "";
let PRODUCTS = [];

function esc(s) {
  return String(s == null ? "" : s).replace(/&/g,"&amp;").replace(/</g,"&lt;")
    .replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");
}

function toast(msg, isErr) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = "toast" + (isErr ? " err" : "");
  t.style.display = "block";
  setTimeout(() => { t.style.display = "none"; }, 2500);
}

async function api(path, opts = {}) {
  opts.headers = Object.assign({ "X-Admin-Key": ADMIN_KEY }, opts.headers || {});
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || ("HTTP " + r.status));
  return data;
}

async function doLogin() {
  const key = document.getElementById("key-input").value.trim();
  const err = document.getElementById("login-err");
  const btn = document.getElementById("login-btn");
  if (!key) { err.textContent = "请输入管理口令"; return; }
  btn.disabled = true; err.textContent = "";
  try {
    await fetch(`/api/opc/stores/${ENC}/admin/login`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key }),
    }).then(async r => {
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || ("HTTP " + r.status));
      return d;
    });
    ADMIN_KEY = key;
    sessionStorage.setItem("opc_admin_" + SLUG, key);
    enterAdmin();
  } catch (e) {
    err.textContent = e.message;
  } finally { btn.disabled = false; }
}

function enterAdmin() {
  document.getElementById("gate").classList.add("hidden");
  document.getElementById("admin-main").classList.remove("hidden");
  loadProducts();
}

async function loadProducts() {
  const box = document.getElementById("prod-list");
  try {
    PRODUCTS = await api(`/api/opc/stores/${ENC}/admin/products`);
    renderProducts();
  } catch (e) {
    if (String(e.message).includes("口令")) {
      sessionStorage.removeItem("opc_admin_" + SLUG);
      ADMIN_KEY = "";
      document.getElementById("gate").classList.remove("hidden");
      document.getElementById("admin-main").classList.add("hidden");
      document.getElementById("login-err").textContent = "授权已失效，请重新登录";
    } else {
      box.textContent = "加载失败：" + e.message;
    }
  }
}

function renderProducts() {
  const box = document.getElementById("prod-list");
  box.innerHTML = PRODUCTS.map(p => `
    <div id="prod-${p.id}">
      <div class="prod-row">
        ${p.cover_image_url
          ? `<img class="thumb" src="${esc(p.cover_image_url)}" loading="lazy">`
          : `<div class="thumb-ph">暂无图片</div>`}
        <div class="info">
          <h4>${esc(p.name)}</h4>
          <div class="meta">${esc(p.price)} · ${esc(p.category)} · ${esc(p.stock)}</div>
          <div class="desc">${esc(p.description)}</div>
        </div>
        <div class="ops">
          <button onclick="showEditForm(${p.id})">✏️ 编辑</button>
          <button onclick="pickImage(${p.id})">🖼️ 换图</button>
          <button class="danger" onclick="delProduct(${p.id})">🗑️ 下架</button>
        </div>
      </div>
      <div id="edit-slot-${p.id}"></div>
      <input type="file" id="file-${p.id}" accept="image/jpeg,image/png,image/webp,image/gif"
             style="display:none" onchange="uploadImage(${p.id}, this)">
    </div>`).join("") || '<p style="color:#7a8fa3;font-size:13px;">还没有商品，点击下方新增。</p>';
}

function formHTML(p) {
  const v = p || { name:"", category:"", description:"", price:"", stock:"", highlights:[] };
  return `
    <label>商品名称</label><input id="f-name" value="${esc(v.name)}" maxlength="100">
    <div class="row2">
      <div><label>分类</label><input id="f-cat" value="${esc(v.category)}"></div>
      <div><label>价格（如 ¥128 或 ¥88-128）</label><input id="f-price" value="${esc(v.price)}"></div>
    </div>
    <div class="row2">
      <div><label>库存（如 少量现货）</label><input id="f-stock" value="${esc(v.stock)}"></div>
      <div><label>亮点（逗号分隔）</label><input id="f-hl" value="${esc((v.highlights||[]).join("，"))}"></div>
    </div>
    <label>商品描述</label><textarea id="f-desc">${esc(v.description)}</textarea>`;
}

function readForm() {
  return {
    name: document.getElementById("f-name").value.trim(),
    category: document.getElementById("f-cat").value.trim(),
    price: document.getElementById("f-price").value.trim(),
    stock: document.getElementById("f-stock").value.trim(),
    description: document.getElementById("f-desc").value.trim(),
    highlights: document.getElementById("f-hl").value.split(/[,，]/).map(s=>s.trim()).filter(Boolean),
  };
}

function showEditForm(pid) {
  const p = PRODUCTS.find(x => x.id === pid);
  const slot = document.getElementById("edit-slot-" + pid);
  slot.innerHTML = `<div class="edit-form">${formHTML(p)}
    <div class="btns">
      <button class="save" onclick="saveProduct(${pid})">💾 保存</button>
      <button class="cancel" onclick="document.getElementById('edit-slot-${pid}').innerHTML=''">取消</button>
    </div></div>`;
}

async function saveProduct(pid) {
  const body = readForm();
  if (!body.name) { toast("商品名称不能为空", true); return; }
  try {
    await api(`/api/opc/stores/${ENC}/products/${pid}`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    toast("✅ 已保存，店铺前台即时生效");
    loadProducts();
  } catch (e) { toast("保存失败：" + e.message, true); }
}

function showAddForm() {
  const slot = document.getElementById("add-form-slot");
  slot.innerHTML = `<div class="edit-form" style="margin-top:10px;">${formHTML(null)}
    <div class="btns">
      <button class="save" onclick="addProduct()">＋ 新增上架</button>
      <button class="cancel" onclick="document.getElementById('add-form-slot').innerHTML=''">取消</button>
    </div></div>`;
}

async function addProduct() {
  const body = readForm();
  if (!body.name) { toast("商品名称不能为空", true); return; }
  try {
    await api(`/api/opc/stores/${ENC}/admin/products`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    document.getElementById("add-form-slot").innerHTML = "";
    toast("✅ 新商品已上架，记得上传图片");
    loadProducts();
  } catch (e) { toast("新增失败：" + e.message, true); }
}

async function delProduct(pid) {
  const p = PRODUCTS.find(x => x.id === pid);
  if (!confirm(`确定下架「${p ? p.name : pid}」吗？此操作不可恢复。`)) return;
  try {
    await api(`/api/opc/stores/${ENC}/products/${pid}`, { method: "DELETE" });
    toast("已下架");
    loadProducts();
  } catch (e) { toast("下架失败：" + e.message, true); }
}

function pickImage(pid) { document.getElementById("file-" + pid).click(); }

async function uploadImage(pid, input) {
  const f = input.files && input.files[0];
  input.value = "";
  if (!f) return;
  if (f.size > 5 * 1024 * 1024) { toast("图片不能超过 5MB", true); return; }
  const fd = new FormData();
  fd.append("file", f);
  toast("上传中...");
  try {
    await api(`/api/opc/stores/${ENC}/products/${pid}/upload-image`, { method: "POST", body: fd });
    toast("✅ 图片已更新，前台即时生效");
    loadProducts();
  } catch (e) { toast("上传失败：" + e.message, true); }
}

document.getElementById("key-input").addEventListener("keydown", e => {
  if (e.key === "Enter") doLogin();
});
if (ADMIN_KEY) {
  // 本会话已登录过，直接校验进入
  fetch(`/api/opc/stores/${ENC}/admin/login`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key: ADMIN_KEY }),
  }).then(r => { if (r.ok) enterAdmin(); else sessionStorage.removeItem("opc_admin_" + SLUG); });
}
</script>
</body>
</html>
"""


@router.get("/opc/{slug}/admin", response_class=HTMLResponse)
async def opc_store_admin(slug: str):
    """摊主后台数据看板 HTML（超预期亮点2+3合集）。"""
    async with SessionLocal() as session:
        r = await session.execute(select(OPCStore).where(OPCStore.slug == slug))
        store = r.scalars().first()
        if not store:
            raise HTTPException(404, "店铺不存在")
    # 模板含大量 CSS/JS 花括号，不能用 str.format，只做占位符替换
    html = _OPC_ADMIN_HTML
    for k, v in {
        "{shop_name}": store.shop_name,
        "{slug}": slug,
        "{accent}": store.accent_color or "#c0392b",
        "{frontend_url}": f"/opc/{slug}",
    }.items():
        html = html.replace(k, v)
    return HTMLResponse(html)
