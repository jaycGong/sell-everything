"""V5.0 历史数据回填脚本 — 把已有产品/订单关联到 DecisionLoop。

用法:
    python -m empire.moat.backfill_historical

功能:
    1. 扫描所有已有产品，为每个产品创建一个 DecisionLoop
    2. 根据产品的工单、订单数据填充各阶段时间
    3. 计算并回填收入数据
    4. 幂等安全：已存在 loop 的产品不会重复创建
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select, func

from empire.common.db import (
    SessionLocal,
    Product,
    WorkOrder,
    Order,
    OrderStatus,
    DemandCluster,
    PainItem,
    DecisionLoop,
    DecisionLoopStatus,
)
from empire.moat.decision_loop import generate_loop_id

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
log = logging.getLogger("empire.moat.backfill")


async def backfill_products() -> dict:
    """为所有已有产品创建 DecisionLoop。

    Returns:
        统计信息 dict
    """
    stats = {
        "total_products": 0,
        "created_loops": 0,
        "already_existed": 0,
        "with_work_order": 0,
        "with_orders": 0,
        "with_cluster": 0,
    }

    async with SessionLocal() as session:
        # 统计产品总数
        result = await session.execute(select(func.count(Product.id)))
        stats["total_products"] = result.scalar() or 0

        # 获取所有产品
        result = await session.execute(
            select(Product).order_by(Product.created_at)
        )
        products = result.scalars().all()

        for product in products:
            # 检查是否已存在 loop
            existing = await session.execute(
                select(DecisionLoop).where(DecisionLoop.product_id == product.id)
            )
            if existing.scalars().first():
                stats["already_existed"] += 1
                continue

            # 尝试找关联的工单
            wo = None
            cluster = None
            pain_item = None

            if product.work_order_id:
                wo = await session.get(WorkOrder, product.work_order_id)
                stats["with_work_order"] += 1
                if wo and wo.cluster_id:
                    cluster = await session.get(DemandCluster, wo.cluster_id)
                    stats["with_cluster"] += 1
                    # 找一个 pain item
                    pain_result = await session.execute(
                        select(PainItem).where(PainItem.cluster_id == cluster.id).limit(1)
                    )
                    pain_item = pain_result.scalars().first()

            # 统计订单数和收入
            order_result = await session.execute(
                select(func.count(Order.id)).where(Order.product_id == product.id)
            )
            order_count = order_result.scalar() or 0
            if order_count > 0:
                stats["with_orders"] += 1

            revenue_result = await session.execute(
                select(func.coalesce(func.sum(Order.amount), 0)).where(
                    Order.product_id == product.id,
                    Order.status == OrderStatus.DELIVERED,
                )
            )
            total_revenue = revenue_result.scalar() or 0

            # 找首单时间
            first_order_result = await session.execute(
                select(func.min(Order.created_at)).where(Order.product_id == product.id)
            )
            first_order_at = first_order_result.scalar()

            # 找最近交付时间
            last_delivery_result = await session.execute(
                select(func.max(Order.delivered_at)).where(
                    Order.product_id == product.id,
                    Order.delivered_at.isnot(None),
                )
            )
            last_delivered_at = last_delivery_result.scalar()

            # 确定状态
            if order_count > 0:
                status = DecisionLoopStatus.MARKETING  # 有订单 = 在运营中
            elif product.is_active:
                status = DecisionLoopStatus.LISTED  # 已上架
            elif wo and wo.status.value == "building":
                status = DecisionLoopStatus.BUILDING
            else:
                status = DecisionLoopStatus.APPROVED

            # 构建 pain_signal
            pain_signal = {}
            if pain_item:
                pain_signal = {
                    "source": pain_item.platform or "historical",
                    "original_text": pain_item.pain_summary or "",
                    "analyzed_summary": pain_item.pain_summary or product.name,
                    "intent_score": pain_item.sentiment_intensity / 5.0,
                    "detected_category": pain_item.tool_category or "",
                    "detected_at": pain_item.created_at.isoformat(),
                }
            else:
                pain_signal = {
                    "source": "historical_backfill",
                    "original_text": product.name,
                    "analyzed_summary": product.description or product.name,
                    "intent_score": 0.5,
                    "detected_category": product.product_type.value if hasattr(product.product_type, 'value') else str(product.product_type),
                    "detected_at": product.created_at.isoformat(),
                }

            # 构建 decision
            decision = {
                "action": "product_create",
                "selected_product_type": product.product_type.value if hasattr(product.product_type, 'value') else str(product.product_type),
                "confidence_score": 0.6,
                "decision_reasoning": "历史数据回填",
                "decided_at": wo.created_at.isoformat() if wo else product.created_at.isoformat(),
                "source": "historical_backfill",
            }

            # 构建 execution
            execution = {
                "cluster_id": cluster.id if cluster else None,
                "work_order_id": wo.id if wo else None,
                "product_id": product.id,
                "sku": product.sku,
                "build_started_at": wo.created_at.isoformat() if wo else None,
                "build_completed_at": product.created_at.isoformat(),
                "first_order_at": first_order_at.isoformat() if first_order_at else None,
            }

            # 构建 result
            result_data = {
                "revenue_total": total_revenue,
                "order_count": order_count,
                "first_order_at": first_order_at.isoformat() if first_order_at else None,
                "last_order_at": last_delivered_at.isoformat() if last_delivered_at else None,
            }

            # 创建 DecisionLoop
            loop = DecisionLoop(
                loop_id=generate_loop_id(),
                pain_signal=pain_signal,
                decision=decision,
                execution=execution,
                result=result_data,
                cluster_id=cluster.id if cluster else None,
                product_id=product.id,
                status=status.value,
                detected_at=pain_item.created_at if pain_item else product.created_at,
                decided_at=wo.created_at if wo else product.created_at,
                build_started_at=wo.created_at if wo else None,
                build_completed_at=product.created_at,
                listed_at=product.created_at if product.is_active else None,
                first_order_at=first_order_at,
                completed_at=None,
            )

            session.add(loop)
            stats["created_loops"] += 1

            if stats["created_loops"] % 10 == 0:
                log.info("Backfill progress: %d/%d loops created", stats["created_loops"], stats["total_products"])
                await session.commit()

        await session.commit()

    return stats


async def backfill_feedback_loops() -> dict:
    """为已有反馈记录补上 loop_id（通过 product_id 关联）。"""
    stats = {"updated": 0, "total": 0}

    async with SessionLocal() as session:
        from empire.common.db import CustomerFeedback
        result = await session.execute(select(CustomerFeedback))
        feedbacks = result.scalars().all()
        stats["total"] = len(feedbacks)

        for fb in feedbacks:
            if fb.loop_id:
                continue
            # 通过 product_id 找 loop
            loop_result = await session.execute(
                select(DecisionLoop).where(DecisionLoop.product_id == fb.product_id).limit(1)
            )
            loop = loop_result.scalars().first()
            if loop:
                fb.loop_id = loop.loop_id
                stats["updated"] += 1

        await session.commit()

    return stats


async def main() -> None:
    log.info("=" * 60)
    log.info("V5.0 历史数据回填开始")
    log.info("=" * 60)

    # Step 1: 产品 → DecisionLoop
    log.info("\n[Step 1] 回填产品 DecisionLoop...")
    product_stats = await backfill_products()
    log.info("  产品总数: %d", product_stats["total_products"])
    log.info("  新建闭环: %d", product_stats["created_loops"])
    log.info("  已存在跳过: %d", product_stats["already_existed"])
    log.info("  有关联工单: %d", product_stats["with_work_order"])
    log.info("  有关联聚类: %d", product_stats["with_cluster"])
    log.info("  有订单数据: %d", product_stats["with_orders"])

    # Step 2: 反馈 → loop_id
    log.info("\n[Step 2] 回填反馈 loop_id...")
    fb_stats = await backfill_feedback_loops()
    log.info("  反馈总数: %d", fb_stats["total"])
    log.info("  更新关联: %d", fb_stats["updated"])

    log.info("\n" + "=" * 60)
    log.info("回填完成！")
    log.info("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
