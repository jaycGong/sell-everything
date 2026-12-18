"""
V4.0 上架管理 — Listing 创建、查询、内容关联

功能:
- 基于 SKU 创建 Listing（关联产品 + SKU + 人设化内容）
- Listing 查询（按 SKU/渠道/状态筛选）
- Listing 状态管理（上架/下架/售罄）
- 内容生成 → 上架 完整链路
"""

from __future__ import annotations

import logging
from typing import Optional
from datetime import datetime, timezone

from sqlalchemy import select, func

from empire.common.db import (
    SessionLocal,
    Listing,
    SkuInventory,
    Product,
)

log = logging.getLogger(__name__)


# ================================================================
# Listing CRUD
# ================================================================

async def create_listing(
    *,
    sku_code: str | None = None,
    sku_id: int | None = None,
    channel: str,
    title: str = "",
    description: str = "",
    price_cents: int = 0,
    persona_id: str = "",
    tags: list | None = None,
    external_id: str = "",
    url: str = "",
    extra: dict | None = None,
) -> Listing:
    """创建上架记录（关联 SKU + 人设化内容）。

    优先按 sku_code 查找 SKU，找不到则按 sku_id。
    Listing 会关联到 SKU 对应的 product_id。
    """
    async with SessionLocal() as session:
        # 查找 SKU
        sku = None
        if sku_code:
            result = await session.execute(
                select(SkuInventory).where(SkuInventory.sku_code == sku_code)
            )
            sku = result.scalars().first()
        elif sku_id:
            sku = await session.get(SkuInventory, sku_id)

        if not sku:
            raise ValueError(f"SKU 不存在: sku_code={sku_code}, sku_id={sku_id}")

        # 查找关联的 Product（如果有）
        product_id = 0
        if sku.product_id:
            product_id = sku.product_id
        else:
            # 尝试按名称匹配
            result = await session.execute(
                select(Product).where(Product.name.like(f"%{sku.name}%")).limit(1)
            )
            product = result.scalars().first()
            if product:
                product_id = product.id

        if not product_id:
            # 创建一个关联的 Product 占位
            product = Product(
                sku=f"TEMP-{sku.sku_code}",
                name=sku.name,
                description=sku.category or "",
                product_type="physical_goods",
                price=price_cents if price_cents > 0 else sku.selling_price,
                is_active=True,
            )
            session.add(product)
            await session.flush()
            product_id = product.id

        # 创建 Listing
        listing = Listing(
            product_id=product_id,
            sku_id=sku.id,
            channel=channel,
            title=title,
            description=description,
            price=price_cents if price_cents > 0 else sku.selling_price,
            persona_id=persona_id,
            tags=tags or [],
            external_id=external_id,
            url=url,
            extra=extra or {},
            status="active",
        )
        session.add(listing)
        await session.commit()
        await session.refresh(listing)

        log.info("创建上架记录: %s [%s] %s, sku=%s",
                 listing.id, channel, title or sku.name, sku.sku_code)
        return listing


async def get_listing(listing_id: int) -> Optional[Listing]:
    """获取单个上架记录。"""
    async with SessionLocal() as session:
        return await session.get(Listing, listing_id)


async def list_listings(
    *,
    channel: str = "",
    status: str = "",
    sku_id: int | None = None,
    sku_code: str = "",
    persona_id: str = "",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Listing], int]:
    """查询上架记录列表。"""
    async with SessionLocal() as session:
        query = select(Listing)
        conditions = []

        if channel:
            conditions.append(Listing.channel == channel)
        if status:
            conditions.append(Listing.status == status)
        if sku_id:
            conditions.append(Listing.sku_id == sku_id)
        if persona_id:
            conditions.append(Listing.persona_id == persona_id)

        if conditions:
            query = query.where(*conditions)

        # 如果按 sku_code 查，需要关联 SKU 表
        if sku_code:
            query = query.join(SkuInventory, Listing.sku_id == SkuInventory.id).where(
                SkuInventory.sku_code == sku_code
            )

        # 总数
        count_query = select(func.count()).select_from(query.subquery())
        total = (await session.execute(count_query)).scalar() or 0

        # 分页
        query = query.order_by(Listing.created_at.desc()).limit(limit).offset(offset)
        result = await session.execute(query)
        listings = result.scalars().all()

        return list(listings), total


async def update_listing_status(
    listing_id: int,
    new_status: str,
    *,
    remark: str = "",
) -> Optional[Listing]:
    """更新上架状态。"""
    valid_statuses = {"active", "paused", "sold_out", "removed"}
    if new_status not in valid_statuses:
        raise ValueError(f"无效状态: {new_status}，有效值: {valid_statuses}")

    async with SessionLocal() as session:
        listing = await session.get(Listing, listing_id)
        if not listing:
            return None

        old_status = listing.status
        listing.status = new_status

        if remark:
            if not listing.extra:
                listing.extra = {}
            listing.extra["status_remark"] = remark

        await session.commit()
        await session.refresh(listing)

        log.info("上架 %s 状态变更: %s → %s", listing_id, old_status, new_status)
        return listing


async def update_listing_content(
    listing_id: int,
    *,
    title: str | None = None,
    description: str | None = None,
    price_cents: int | None = None,
    tags: list | None = None,
    persona_id: str | None = None,
) -> Optional[Listing]:
    """更新上架内容。"""
    async with SessionLocal() as session:
        listing = await session.get(Listing, listing_id)
        if not listing:
            return None

        if title is not None:
            listing.title = title
        if description is not None:
            listing.description = description
        if price_cents is not None:
            listing.price = price_cents
        if tags is not None:
            listing.tags = tags
        if persona_id is not None:
            listing.persona_id = persona_id

        await session.commit()
        await session.refresh(listing)
        return listing


# ================================================================
# 内容生成 → 创建 Listing 一键链路
# ================================================================

async def create_listing_with_content(
    *,
    sku_code: str,
    channel: str,
    persona_id: str = "",
    humanize_level: float = 0.5,
    price_cents: int = 0,
) -> dict:
    """一键创建上架：生成人设化内容 + 创建 Listing 记录。

    Args:
        sku_code: SKU 编码
        channel: 渠道（xianyu/xiaohongshu/douyin/weibo）
        persona_id: 人设 ID（不填则自动匹配）
        humanize_level: 人味程度 0-1
        price_cents: 售价（分，不填则用 SKU 建议价）

    Returns:
        {"success": True, "listing": {...}, "content": {...}}
    """
    from empire.arbitrage.persona_engine import (
        generate_persona_description,
        ProductInfo,
        get_persona,
        match_persona_for_product,
    )
    from empire.arbitrage.content_factory import _generate_single_variant, ContentGenerationRequest

    # 1. 获取 SKU 信息
    async with SessionLocal() as session:
        result = await session.execute(
            select(SkuInventory).where(SkuInventory.sku_code == sku_code)
        )
        sku = result.scalars().first()
        if not sku:
            return {"success": False, "error": f"SKU 不存在: {sku_code}"}

    # 2. 匹配或获取人设
    persona = None
    if persona_id:
        persona = await get_persona(persona_id)

    if persona is None:
        persona = await match_persona_for_product(
            category=sku.category,
            platform=channel,
        )

    if persona is None:
        from empire.arbitrage.persona_engine import seed_preset_personas, get_default_persona
        await seed_preset_personas()
        persona = await get_default_persona()

    # 3. 构建商品信息
    product = ProductInfo(
        name=sku.name,
        price_yuan=price_cents / 100 if price_cents > 0 else float(sku.selling_price / 100),
        condition=(sku.specs or {}).get("condition", "99新"),
        category=sku.category,
        brand=(sku.specs or {}).get("brand", ""),
    )

    # 4. 生成人设化描述
    desc_result = await generate_persona_description(
        product=product,
        persona=persona,
        platform=channel,
    )

    # 5. 创建 Listing
    final_price = price_cents if price_cents > 0 else sku.selling_price
    listing = await create_listing(
        sku_code=sku_code,
        channel=channel,
        title=desc_result["title"],
        description=desc_result["description"],
        price_cents=final_price,
        persona_id=desc_result["persona_id"],
        tags=desc_result.get("tags", []),
    )

    return {
        "success": True,
        "listing": {
            "id": listing.id,
            "sku_code": sku_code,
            "channel": channel,
            "title": listing.title,
            "price_yuan": listing.price / 100,
            "persona_id": listing.persona_id,
            "persona_name": desc_result["persona_name"],
            "status": listing.status,
            "created_at": listing.created_at.isoformat() if listing.created_at else None,
        },
        "content": desc_result,
    }
