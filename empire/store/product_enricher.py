"""Product Enricher — generates complete product content via LLM.

For each product, this module generates:
  1. Pain points solved — what specific pains this product addresses
  2. Usage guide — step-by-step how-to (Markdown)
  3. Table of contents — what's inside the product
  4. Main marketing copy — compelling sales copy for the storefront
  5. Multi-platform marketing copy — 小红书/抖音/微博/知乎/B站 versions
  6. SEO keywords & tags
  7. Delivery info — how the product is delivered to the customer

Usage:
  # Enrich a single product
  python -m empire.store.product_enricher --product-id 1

  # Enrich all products missing content
  python -m empire.store.product_enricher --all

  # API call from store app
  from empire.store.product_enricher import enrich_product, enrich_all_products
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone

from sqlalchemy import select, text

from config.settings import settings
from empire.common import llm, events
from empire.common.db import (
    DemandCluster, PainItem, Product, ProductType, SessionLocal, WorkOrder,
)

log = logging.getLogger("empire.store.enricher")

ENRICH_SYSTEM = """你是一位资深数字产品营销专家和技术作家。
你需要为数字产品生成完整的营销和交付内容，包括痛点分析、使用指南、产品目录、营销文案等。
所有内容必须用中文撰写，专业、有吸引力、可直接使用。"""

ENRICH_USER_TEMPLATE = """请为以下数字产品生成完整的产品内容。

产品信息:
- 名称: {product_name}
- 类型: {product_type}
- 描述: {description}
- 价格: {price}元
- 相关痛点: {pain_points}
- 营销要点: {marketing_points}
- FAQ: {faq_text}

请生成以下内容，以JSON格式返回:

{{
  "pain_points_solved": "该产品解决的具体痛点（2-3句话，描述用户遇到什么问题，本产品如何解决）",
  "usage_guide": "使用指南（Markdown格式，包含安装/使用步骤、注意事项、常见问题解决方案，至少5个步骤）",
  "table_of_contents": ["目录项1", "目录项2", "目录项3", "目录项4", "目录项5"],
  "marketing_copy": "主营销文案（200-300字，突出产品价值、解决什么问题、为什么选择我们，包含CTA）",
  "seo_keywords": "关键词1,关键词2,关键词3,关键词4,关键词5",
  "tags": "标签1,标签2,标签3",
  "delivery_info": {{
    "delivery_method": "即时下载",
    "delivery_description": "购买后立即获得下载链接，72小时内有效",
    "file_format": "ZIP压缩包",
    "file_size": "约10MB",
    "support": "提供7天无理由退款保障，购买后可通过邮件获取技术支持"
  }}
}}"""

PLATFORM_COPY_SYSTEM = """你是一位社交媒体营销专家，擅长为不同平台撰写符合平台调性的营销文案。
每个平台的文案风格和长度都不同，你需要根据平台特性精准创作。"""

PLATFORM_COPY_TEMPLATE = """请为以下产品生成5个平台的营销文案。

产品名称: {product_name}
产品描述: {description}
价格: {price}元
解决的痛点: {pain_points}
核心卖点: {marketing_points}

请以JSON格式返回，key为平台名，value为该平台的营销文案:

{{
  "xiaohongshu": "小红书风格（500字以内，使用emoji，标题吸引眼球，正文用要点列出，结尾带话题标签如#数字产品#效率工具#）",
  "douyin": "抖音风格（200字以内，口语化，前3秒抓住注意力，引导互动，结尾引导评论或关注）",
  "weibo": "微博风格（140字以内，简洁有力，带话题标签如#好物推荐#，引导转发）",
  "zhihu": "知乎风格（300字左右，专业理性，以回答问题的形式呈现，展示专业度）",
  "bilibili": "B站风格（200字左右，二次元友好，用轻松幽默的语气介绍，结尾求三连）"
}}"""


# ------------------------------------------------------------------ Core functions

async def _fetch_product_context(product: Product) -> dict:
    """Fetch related pain points and work order for context."""
    context = {
        "pain_points": "无关联痛点",
        "marketing_points": [],
        "faq_text": product.faq_text or "无",
    }

    async with SessionLocal() as session:
        # Fetch related pain points via work_order -> cluster -> pain_items
        if product.work_order_id:
            wo = await session.get(WorkOrder, product.work_order_id)
            if wo:
                # Get marketing_points from work order plan
                if wo.plan and isinstance(wo.plan, dict):
                    context["marketing_points"] = wo.plan.get("marketing_points", [])
                elif hasattr(wo, "marketing_points") and wo.marketing_points:
                    context["marketing_points"] = wo.marketing_points if isinstance(wo.marketing_points, list) else []

                # Fetch related pain items via cluster
                if wo.cluster_id:
                    stmt = (
                        select(PainItem)
                        .where(PainItem.cluster_id == wo.cluster_id)
                        .order_by(PainItem.sentiment_intensity.desc())
                        .limit(5)
                    )
                    result = await session.execute(stmt)
                    pains = result.scalars().all()
                    if pains:
                        pain_texts = [f"- {p.pain_summary} (工具: {p.target_tool}, 强度: {p.sentiment_intensity}/5)" for p in pains]
                        context["pain_points"] = "\n".join(pain_texts)

        # If no pain points from cluster, try to find by product name keywords
        if context["pain_points"] == "无关联痛点":
            # Search for pain items matching product name keywords
            keywords = product.name.split()[:3]
            for kw in keywords:
                stmt = (
                    select(PainItem)
                    .where(PainItem.pain_summary.contains(kw))
                    .order_by(PainItem.sentiment_intensity.desc())
                    .limit(3)
                )
                result = await session.execute(stmt)
                pains = result.scalars().all()
                if pains:
                    pain_texts = [f"- {p.pain_summary} (工具: {p.target_tool})" for p in pains]
                    context["pain_points"] = "\n".join(pain_texts)
                    break

    return context


async def enrich_product(product_id: int) -> bool:
    """Generate and save all enrichment content for a single product.

    Returns True on success, False on failure.
    """
    log.info("Enriching product #%d ...", product_id)

    async with SessionLocal() as session:
        product = await session.get(Product, product_id)
        if not product:
            log.error("Product #%d not found", product_id)
            return False

        # Fetch context
        ctx = await _fetch_product_context(product)

        # --- Hotspot Research (Phase 2-1: 热点调研步骤) ---
        hotspot_result = _empty_hotspot_result()
        if settings.agentkey_enabled:
            try:
                from empire.store.hotspot_research import research_hotspots_for_product
                # 提取行业关键词（从产品名称和标签中）
                industry_kw = _extract_industry_keywords(product)
                hotspot_result = await research_hotspots_for_product(
                    product_name=product.name,
                    description=product.description or "",
                    industry_keywords=industry_kw,
                )
                if hotspot_result.get("hot_topics"):
                    log.info("Hotspot research: %d topics found for product #%d",
                             len(hotspot_result["hot_topics"]), product_id)
            except Exception as exc:
                log.warning("Hotspot research failed for product #%d: %s", product_id, exc)

        # Build the enrichment prompt (Phase 2-2: 热点融入 prompt)
        base_prompt = ENRICH_USER_TEMPLATE.format(
            product_name=product.name,
            product_type=product.product_type.value,
            description=product.description or "（无描述）",
            price=product.price,
            pain_points=ctx["pain_points"],
            marketing_points=json.dumps(ctx["marketing_points"], ensure_ascii=False) if ctx["marketing_points"] else "无",
            faq_text=(product.faq_text or "无")[:500],
        )

        # 注入热点调研结果到 prompt
        if hotspot_result.get("hot_topics"):
            from empire.store.hotspot_research import inject_hotspots_into_prompt
            prompt = inject_hotspots_into_prompt(base_prompt, hotspot_result)
        else:
            prompt = base_prompt

        # Call LLM for main enrichment (use strong tier for higher quality)
        try:
            result = await llm.chat_json(
                messages=[
                    {"role": "system", "content": ENRICH_SYSTEM},
                    {"role": "user", "content": prompt},
                ],
                tier="strong",
                temperature=0.7,
                max_tokens=4096,
            )
            # Validate: if LLM returned empty or missing critical fields, use fallback
            if not result or not result.get("marketing_copy") or not result.get("usage_guide"):
                log.warning("LLM returned empty/invalid enrichment for product #%d, using fallback", product_id)
                result = _fallback_enrichment(product, ctx)
        except Exception as exc:
            log.error("LLM enrichment failed for product #%d: %s", product_id, exc)
            result = _fallback_enrichment(product, ctx)

        # Call LLM for platform-specific marketing copy
        base_platform_prompt = PLATFORM_COPY_TEMPLATE.format(
            product_name=product.name,
            description=product.description or product.name,
            price=product.price,
            pain_points=ctx["pain_points"],
            marketing_points=json.dumps(ctx["marketing_points"], ensure_ascii=False) if ctx["marketing_points"] else product.name,
        )

        # 注入热点到平台文案 prompt (Phase 2-2)
        if hotspot_result.get("hot_topics"):
            from empire.store.hotspot_research import inject_hotspots_into_prompt
            platform_prompt = inject_hotspots_into_prompt(base_platform_prompt, hotspot_result)
        else:
            platform_prompt = base_platform_prompt

        try:
            platform_result = await llm.chat_json(
                messages=[
                    {"role": "system", "content": PLATFORM_COPY_SYSTEM},
                    {"role": "user", "content": platform_prompt},
                ],
                tier="fast",
                temperature=0.8,
            )
            if not platform_result:
                log.warning("Platform copy empty for product #%d, using fallback", product_id)
                platform_result = _fallback_platform_copy(product, result.get("marketing_copy", ""))
        except Exception as exc:
            log.warning("Platform copy generation failed for product #%d: %s", product_id, exc)
            platform_result = _fallback_platform_copy(product, result.get("marketing_copy", ""))

        # Apply enrichment to product
        product.pain_points_solved = json.dumps(result.get("pain_points_solved", ""), ensure_ascii=False)
        product.usage_guide = result.get("usage_guide", "")
        product.table_of_contents = json.dumps(result.get("table_of_contents", []), ensure_ascii=False)
        product.marketing_copy = result.get("marketing_copy", "")
        product.marketing_copy_platforms = json.dumps(platform_result, ensure_ascii=False)
        product.seo_keywords = result.get("seo_keywords", "")
        product.tags = result.get("tags", "")
        product.delivery_info = json.dumps(result.get("delivery_info", {}), ensure_ascii=False)
        product.enriched = True
        product.enriched_at = datetime.now(timezone.utc)

        await session.commit()

        # Publish enrichment event
        await events.publish(
            "product.enriched",
            {
                "product_id": product_id,
                "product_name": product.name,
                "subject": f"Product enriched: {product.name}",
                "enriched_fields": [
                    "pain_points_solved", "usage_guide", "table_of_contents",
                    "marketing_copy", "marketing_copy_platforms", "seo_keywords", "tags", "delivery_info"
                ],
            },
        )

        log.info("Product #%d enriched successfully: %s", product_id, product.name)
        return True


async def enrich_all_products(max_count: int = 100, *, force_incomplete: bool = True) -> dict:
    """Enrich all products that haven't been enriched yet.

    Args:
        max_count: Maximum number of products to enrich
        force_incomplete: Also re-enrich products marked enriched but with empty content

    Returns {"total": N, "success": N, "failed": N}
    """
    log.info("=== Batch product enrichment starting ===")

    async with SessionLocal() as session:
        if force_incomplete:
            # Enrich both unenriched AND enriched-but-empty products
            stmt = (
                select(Product)
                .where(
                    (Product.enriched == False)  # noqa: E712
                    | (
                        (Product.enriched == True)  # noqa: E712
                        & ((Product.marketing_copy == "") | (Product.usage_guide == ""))
                    )
                )
                .order_by(Product.created_at.desc())
                .limit(max_count)
            )
        else:
            stmt = (
                select(Product)
                .where(Product.enriched == False)  # noqa: E712
                .order_by(Product.created_at.desc())
                .limit(max_count)
            )
        result = await session.execute(stmt)
        products = result.scalars().all()

    total = len(products)
    success = 0
    failed = 0

    for p in products:
        try:
            ok = await enrich_product(p.id)
            if ok:
                success += 1
            else:
                failed += 1
        except Exception as exc:
            log.error("Failed to enrich product #%d: %s", p.id, exc)
            failed += 1
        # Small delay to avoid rate limiting
        await asyncio.sleep(0.5)

    log.info("=== Batch enrichment complete: %d/%d success, %d failed ===", success, total, failed)
    return {"total": total, "success": success, "failed": failed}


def _fallback_platform_copy(product: Product, base_copy: str = "") -> dict:
    """Generate platform-specific marketing copy without LLM (fallback)."""
    base = base_copy or f"{product.name} — 专业数字产品解决方案"
    return {
        "xiaohongshu": f"🌟 好物推荐 | {product.name}\n\n{base[:200]}\n\n💰 仅需{product.price}元，立即获取！\n\n#数字产品 #效率工具 #好物推荐",
        "douyin": f"🔥 {product.name}来了！\n{base[:100]}\n仅需{product.price}元，点击下方链接购买！\n#数字产品 #好物推荐",
        "weibo": f"【好物推荐】{product.name} — 仅需{product.price}元，解决你的实际问题。{base[:80]} #好物推荐 #数字产品",
        "zhihu": f"推荐一款实用的数字产品：{product.name}。\n\n{base[:200]}\n\n产品价格为{product.price}元，性价比很高，适合有相关需求的用户。",
        "bilibili": f"哈喽大家好~今天推荐一款超实用的产品：{product.name}！\n\n{base[:150]}\n\n仅需{product.price}元，感兴趣的朋友可以了解一下~\n记得三连支持哦！",
    }


def _empty_hotspot_result() -> dict:
    """空的热点调研结果（默认值）。"""
    return {
        "hot_topics": [],
        "hot_keywords": [],
        "marketing_angles": [],
        "caveats": [],
    }


def _extract_industry_keywords(product: Product) -> list[str]:
    """从产品信息中提取行业关键词，用于热点搜索。"""
    keywords = []
    # 从产品名称提取关键词（取前2个核心词）
    name_parts = [p for p in product.name.split() if len(p) >= 2]
    keywords.extend(name_parts[:2])
    # 从标签提取
    if product.tags:
        tag_parts = [t.strip() for t in product.tags.split(",") if t.strip()]
        keywords.extend(tag_parts[:2])
    # 根据产品类型追加行业词
    ptype = product.product_type.value if hasattr(product.product_type, 'value') else str(product.product_type)
    type_kw_map = {
        "launcher_pack": ["效率工具", "自动化"],
        "template_pack": ["模板", "设计素材"],
        "info_guide": ["知识付费", "行业报告"],
        "report": ["行业研报", "市场分析"],
        "video_course": ["在线课程", "技能学习"],
    }
    if ptype in type_kw_map:
        keywords.extend(type_kw_map[ptype])
    # 去重
    seen = set()
    unique = []
    for kw in keywords:
        if kw and kw not in seen:
            seen.add(kw)
            unique.append(kw)
    return unique[:5]  # 最多5个关键词


def _fallback_enrichment(product: Product, ctx: dict) -> dict:
    """Generate basic enrichment without LLM (fallback)."""
    ptype_names = {
        "launcher_pack": "一键安装包",
        "template_pack": "模板包",
        "info_guide": "信息指南",
        "mini_web_app": "迷你Web应用",
    }
    type_name = ptype_names.get(product.product_type.value, "数字产品")

    return {
        "pain_points_solved": f"本产品针对{product.name}使用过程中的常见问题，提供一站式解决方案。通过{type_name}形式，帮助用户快速解决问题，提升效率。",
        "usage_guide": f"""## 使用指南

### 第一步：下载产品
购买后点击下载链接，获取{type_name}压缩包。

### 第二步：解压文件
将下载的ZIP文件解压到本地目录。

### 第三步：阅读说明
打开README文件，了解产品内容和使用方法。

### 第四步：开始使用
按照指南步骤操作，如有问题参考FAQ部分。

### 第五步：获取支持
如遇到问题，可通过邮件联系获取技术支持。

### 注意事项
- 请妥善保存下载链接，72小时内有效
- 建议在安静环境下仔细阅读指南
- 如需退款，7天内可申请无理由退款
""",
        "table_of_contents": [
            "产品概述",
            "快速开始",
            "详细使用说明",
            "常见问题解答(FAQ)",
            "技术支持与售后",
        ],
        "marketing_copy": f"""🎯 {product.name} — 你需要的{type_name}

你是否在使用过程中遇到各种问题，浪费大量时间？

{product.name} 正是为此而生。这是一款精心打造的{type_name}，旨在帮助用户快速解决问题。

✅ 核心价值：省时、省力、一步到位
✅ 适合人群：所有需要{product.name}的用户
✅ 即买即用：购买后立即下载，无需等待

现在购买仅需 {product.price} 元，即可获得完整解决方案。

💡 7天无理由退款保障，放心购买！""",
        "seo_keywords": f"{product.name},{type_name},数字产品,解决方案",
        "tags": f"{type_name},数字产品,解决方案",
        "delivery_info": {
            "delivery_method": "即时下载",
            "delivery_description": "购买后立即获得下载链接，72小时内有效",
            "file_format": "ZIP压缩包",
            "file_size": "约10MB",
            "support": "提供7天无理由退款保障，购买后可通过邮件获取技术支持",
        },
    }


# ------------------------------------------------------------------ CLI entry point

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Enrich products with LLM-generated content")
    parser.add_argument("--product-id", type=int, help="Enrich a single product by ID")
    parser.add_argument("--all", action="store_true", help="Enrich all unenriched products")
    args = parser.parse_args()

    if args.product_id:
        ok = asyncio.run(enrich_product(args.product_id))
        print(f"Product #{args.product_id}: {'SUCCESS' if ok else 'FAILED'}")
    elif args.all:
        result = asyncio.run(enrich_all_products())
        print(f"Batch enrichment: {result}")
    else:
        parser.print_help()
