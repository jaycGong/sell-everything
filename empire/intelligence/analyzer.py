"""Pain-point analyzer — the two-layer extraction funnel.

Stage 1: fast keyword + heuristic pre-filter (replaces DistilBERT for MVP).
Stage 2: LLM (gpt-4o-mini) deep extraction to structured JSON.

Subscribes to `raw.pain.signals`, produces `analyzed.pain.items`.

Also provides:
  - classify_intent(): 6-type intent classification (求购/出售/询问/抱怨/炫耀/新闻)
  - extract_entities(): Simple NER-like entity extraction
"""
from __future__ import annotations

import json
import logging
import re

from empire.common import events, llm
from empire.common.db import PainItem, RawSignal, SessionLocal
from sqlalchemy import select

log = logging.getLogger("empire.intel.analyzer")

# --- Stage 1: fast pre-filter heuristics (high recall) ---
STRONG_PAIN = [
    "can't install", "cannot install", "installation failed", "install error",
    "dependency", "cuda out of memory", "module not found", "import error",
    "no module named", "alternative to", "wish there was", "is there a simple",
    "looking for a tool", "how do i install", "nightmare", "frustrated",
    "报错", "安装失败", "求推荐", "有没有", "装不上", "依赖冲突", "一键安装",
    "傻瓜式", "小白", "配置环境",
]
NOISE = ["thank", "thanks", "great job", "awesome", "cool project", "nice work", "👍", "🎉"]

# --- Intent classification keywords ---
INTENT_KEYWORDS: dict[str, list[str]] = {
    "purchase_intent": [
        "求购", "求推荐", "哪里买", "好想要", "想买", "求链接", "怎么买",
        "looking for", "want to buy", "where to buy", "need recommendation",
    ],
    "sell_intent": [
        "闲置出", "急售", "搬家转让", "捡漏", "转让", "低价出", "清仓",
        "selling", "for sale", "used", "second hand", "clearance",
    ],
    "inquiry_intent": [
        "纠结", "对比", "哪个好", "选哪个", "区别", "值得买吗",
        "vs", "compare", "which one", "should i buy", "difference",
    ],
    "complaint_intent": [
        "报错", "失败", "垃圾", "退款", "差评", "质量问题", "售后",
        "broken", "failed", "terrible", "refund", "worst", "scam",
    ],
    "showcase_intent": [
        "晒单", "开箱", "终于到手", "收藏", "晒图", "分享",
        "unboxing", "got it", "finally", "collection", "showcase",
    ],
    "news_intent": [
        "发布", "上线", "公告", "新闻", "政策", "通知", "召回",
        "released", "launched", "announcement", "news", "policy", "recall",
    ],
}


def classify_intent(text: str) -> dict[str, str | float]:
    """快速意图分类 — 基于关键词匹配的6类意图检测。

    返回 {"intent": "...", "confidence": 0.0-1.0}。

    意图类型:
      - purchase_intent: 求购/想要 — 用户明确想买
      - sell_intent: 出售/转让 — 用户想卖
      - inquiry_intent: 询问/对比 — 信息差机会
      - complaint_intent: 抱怨/吐槽 — 替代品机会
      - showcase_intent: 炫耀/分享 — 反向挖掘供给源
      - news_intent: 新闻/事件 — 政策/趋势信号
      - unknown: 未识别
    """
    if not text or len(text) < 5:
        return {"intent": "unknown", "confidence": 0.0}

    text_lower = text.lower()
    scores: dict[str, int] = {}

    for intent, keywords in INTENT_KEYWORDS.items():
        count = sum(1 for kw in keywords if kw.lower() in text_lower)
        if count > 0:
            scores[intent] = count

    if not scores:
        return {"intent": "unknown", "confidence": 0.0}

    best_intent = max(scores, key=scores.get)
    best_count = scores[best_intent]
    total = sum(scores.values())
    confidence = min(1.0, best_count / max(total, 1) * (1 + best_count * 0.15))

    return {"intent": best_intent, "confidence": round(confidence, 2)}


def extract_entities(text: str) -> dict[str, list[str]]:
    """简单NER实体提取 — 从文本中提取商品名、品牌、价格、地点等实体。

    使用正则模式和品类关键词池进行匹配，不依赖外部NLP模型。
    """
    if not text:
        return {"brands": [], "products": [], "prices": [], "locations": []}

    # 价格提取
    prices = re.findall(
        r"(?:¥|￥|RMB|rmb|元)\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:元|块)",
        text,
    )
    price_list = [p[0] or p[1] for p in prices if p[0] or p[1]]

    # 品牌提取 (从品类关键词池中匹配)
    try:
        from empire.arbitrage.category_graph import get_all_keyword_pairs
        keyword_pairs = get_all_keyword_pairs()
    except Exception:
        keyword_pairs = []

    text_lower = text.lower()
    brands: list[str] = []
    products: list[str] = []
    for kw, cat_code in keyword_pairs:
        if kw.lower() in text_lower:
            # 品牌类关键词 (英文大写或特定中文品牌)
            if kw[0].isupper() or kw in ("LV", "Gucci", "AJ", "Nike", "Yeezy", "KAWS", "Bearbrick"):
                brands.append(kw)
            else:
                products.append(kw)

    # 地点提取 (简单中文城市名匹配)
    location_pattern = re.findall(
        r"(北京|上海|广州|深圳|杭州|成都|武汉|南京|西安|重庆|天津|苏州|长沙|青岛|大连|厦门)",
        text,
    )

    return {
        "brands": list(set(brands))[:10],
        "products": list(set(products))[:10],
        "prices": price_list[:5],
        "locations": list(set(location_pattern))[:5],
    }


def _has_pain_heuristic(text: str) -> bool:
    t = text.lower()
    if len(t) < 15:
        return False
    if any(n in t for n in NOISE) and len(t) < 50:
        return False
    return any(p in t for p in STRONG_PAIN)


# --- Stage 2: LLM extraction prompt ---
SYSTEM_PROMPT = """You are a demand-mining AI for a digital-products business. \
Analyze user text from the internet. If the text expresses a concrete difficulty, \
error, frustration, or a clear desire for a tool/solution that could be packaged \
as a digital product (installer pack, template pack, info guide, or mini web app), \
extract it. If it does NOT express an actionable pain point, return {"has_pain": false}.

Respond ONLY with valid JSON matching this schema:
{
  "has_pain": true/false,
  "tool_category": "Installation|Configuration|Usage|Feature Request|Alternative Seeking|Other",
  "target_tool": "specific software/model/library name, or null",
  "pain_summary": "one concise sentence summarizing the problem",
  "desired_solution_type": "one-click installer|docker image|video tutorial|template pack|info guide|mini web app|alternative suggestion",
  "sentiment_intensity": 1-5,
  "language": "en|zh|other"
}"""


async def analyze_signal(signal: RawSignal) -> dict | None:
    """Run the two-layer funnel on a single raw signal. Returns structured dict or None."""
    text = f"{signal.title}\n{signal.raw_text}"[:4000]

    # Stage 1: fast filter
    if not _has_pain_heuristic(text):
        return None

    # Stage 2: LLM extraction
    result = await llm.chat_json(
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Platform: {signal.platform.value}\nText:\n{text}"},
        ],
        model=None,  # use fast model
        temperature=0.1,
    )
    if not result.get("has_pain"):
        return None
    return result


async def process_pending(max_batch: int = 50) -> int:
    """Process unprocessed raw signals through the funnel. Returns # of pain items created.

    Uses per-signal sessions to avoid holding the SQLite lock during slow LLM calls.
    """
    # Step 1: fetch pending signal IDs in a short-lived session
    async with SessionLocal() as session:
        stmt = (
            select(RawSignal.id, RawSignal.platform, RawSignal.title,
                   RawSignal.raw_text, RawSignal.url, RawSignal.external_id)
            .where(RawSignal.processed == False)  # noqa: E712
            .order_by(RawSignal.collected_at.desc())
            .limit(max_batch)
        )
        result = await session.execute(stmt)
        signal_rows = result.all()

    if not signal_rows:
        log.info("Analyzer: no pending signals")
        return 0

    created = 0
    processed = 0

    # Step 2: process each signal individually (own session per signal)
    for row in signal_rows:
        sig_id, sig_platform, sig_title, sig_raw_text, sig_url, sig_ext_id = row

        # Build a lightweight object for analyze_signal
        class _SigStub:
            __slots__ = ("id", "platform", "title", "raw_text", "url", "external_id")
        stub = _SigStub()
        stub.id = sig_id
        stub.platform = sig_platform
        stub.title = sig_title or ""
        stub.raw_text = sig_raw_text or ""
        stub.url = sig_url or ""
        stub.external_id = sig_ext_id or ""

        try:
            extracted = await analyze_signal(stub)
        except Exception as exc:
            log.warning("analyze_signal failed for #%d: %s", sig_id, exc)
            extracted = None

        # Write result in its own short-lived session (with retry for DB locks)
        import asyncio as _aio
        for db_attempt in range(8):
            try:
                async with SessionLocal() as session:
                    sig = await session.scalar(
                        select(RawSignal).where(RawSignal.id == sig_id)
                    )
                    if sig:
                        sig.processed = True

                        pain_data = None
                        if extracted:
                            pain = PainItem(
                                signal_id=sig.id,
                                platform=sig.platform.value,
                                target_tool=extracted.get("target_tool") or "",
                                pain_summary=extracted.get("pain_summary") or sig.title[:200],
                                tool_category=extracted.get("tool_category", ""),
                                desired_solution_type=extracted.get("desired_solution_type", ""),
                                sentiment_intensity=int(extracted.get("sentiment_intensity", 3)),
                                language=extracted.get("language", "en"),
                            )
                            session.add(pain)
                            await session.flush()
                            created += 1
                            log.debug("Pain item #%d: %s", pain.id, pain.pain_summary[:80])

                            # Collect event data but don't publish yet
                            pain_data = {
                                "pain_id": pain.id,
                                "platform": pain.platform,
                                "target_tool": pain.target_tool,
                                "pain_summary": pain.pain_summary,
                                "desired_solution_type": pain.desired_solution_type,
                                "sentiment_intensity": pain.sentiment_intensity,
                                "signal_url": sig.url,
                            }

                        await session.commit()
                        processed += 1

                    # Publish event AFTER commit to avoid nested DB writes
                    if pain_data:
                        try:
                            await events.publish(events.TOPIC_ANALYZED, pain_data)
                        except Exception as e:
                            log.warning("Failed to publish analyzed event for #%d: %s", sig_id, e)

                break  # success, exit retry loop
            except Exception as exc:
                if "locked" in str(exc).lower() and db_attempt < 7:
                    await _aio.sleep(1.0 * (db_attempt + 1))
                    continue
                log.error("Failed to save analysis for signal #%d: %s", sig_id, exc)
                break

    log.info("Analyzer: processed %d/%d signals, extracted %d pain items", processed, len(signal_rows), created)
    return created


async def _on_raw_signal(payload: dict) -> None:
    """Event handler: triggered on each new raw signal."""
    async with SessionLocal() as session:
        sig = await session.scalar(
            select(RawSignal).where(
                RawSignal.platform == payload.get("platform", "other"),
                RawSignal.external_id == payload.get("external_id", ""),
            )
        )
        if sig and not sig.processed:
            await process_pending(max_batch=1)
