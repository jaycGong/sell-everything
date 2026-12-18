"""V5.0 知识库 & 信任资产 — 从现有数据初始化。

用法:
    python -m empire.moat.seed_knowledge

功能:
    1. 为所有有订单数据的闭环生成知识案例
    2. 为所有产品生成社交证明
    3. 幂等安全（已存在则跳过）
"""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from empire.common.db import (
    SessionLocal,
    DecisionLoop,
    Product,
    KnowledgeCase,
    TrustAsset,
)
from empire.moat.knowledge_base import create_case_from_loop
from empire.moat.trust_assets import update_social_proof_for_product

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
log = logging.getLogger("empire.moat.seed")


async def seed_knowledge_cases() -> dict:
    """从有结果的闭环生成知识案例。"""
    stats = {"total_loops": 0, "created_cases": 0, "already_existed": 0, "no_data": 0}

    async with SessionLocal() as session:
        # 获取所有有订单数据的闭环（result.order_count > 0）
        result = await session.execute(
            select(DecisionLoop).order_by(DecisionLoop.created_at)
        )
        loops = result.scalars().all()
        stats["total_loops"] = len(loops)

    for loop in loops:
        result_data = loop.result or {}
        order_count = result_data.get("order_count", 0)

        if order_count == 0:
            stats["no_data"] += 1
            continue

        # 检查是否已存在
        async with SessionLocal() as session:
            existing = await session.execute(
                select(KnowledgeCase).where(KnowledgeCase.loop_id == loop.loop_id)
            )
            if existing.scalars().first():
                stats["already_existed"] += 1
                continue

        # 创建案例
        case = await create_case_from_loop(loop.loop_id)
        if case:
            stats["created_cases"] += 1
            if stats["created_cases"] % 10 == 0:
                log.info("Knowledge cases: %d created", stats["created_cases"])

    return stats


async def seed_social_proof() -> dict:
    """为所有产品生成社交证明。"""
    stats = {"total_products": 0, "updated": 0}

    async with SessionLocal() as session:
        result = await session.execute(select(Product))
        products = result.scalars().all()
        stats["total_products"] = len(products)

    for product in products:
        asset = await update_social_proof_for_product(product.id)
        if asset:
            stats["updated"] += 1

    return stats


async def main() -> None:
    log.info("=" * 60)
    log.info("V5.0 知识库 & 信任资产 — 数据初始化")
    log.info("=" * 60)

    # Step 1: 知识案例
    log.info("\n[Step 1] 生成知识案例...")
    kb_stats = await seed_knowledge_cases()
    log.info("  闭环总数: %d", kb_stats["total_loops"])
    log.info("  新建案例: %d", kb_stats["created_cases"])
    log.info("  已存在跳过: %d", kb_stats["already_existed"])
    log.info("  无数据跳过: %d", kb_stats["no_data"])

    # Step 2: 社交证明
    log.info("\n[Step 2] 生成社交证明...")
    sp_stats = await seed_social_proof()
    log.info("  产品总数: %d", sp_stats["total_products"])
    log.info("  已更新: %d", sp_stats["updated"])

    log.info("\n" + "=" * 60)
    log.info("初始化完成！")
    log.info("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
