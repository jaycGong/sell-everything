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

from empire.common.db import OPCStore, OPCStoreProduct, SessionLocal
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

    return {
        "store": {
            "slug": slug,
            "shop_name": raw_name,
            "owner_name": owner_name,
            "tagline": result.get("tagline", ""),
            "product_count": len(products),
            "generated_in_seconds": round(elapsed, 1),
        },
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
</script>
</body>
</html>
"""


@router.get("/opc", response_class=HTMLResponse)
async def opc_generate_page():
    return HTMLResponse(GENERATE_HTML)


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
