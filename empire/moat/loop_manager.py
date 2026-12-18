"""V5.0 闭环管理器 — 监听事件流，自动串联 DecisionLoop 全生命周期。

这是 Phase 2 的核心集成文件：通过订阅关键事件，
自动创建和更新 DecisionLoop，让每一个"痛点→产品→订单"的流程
都自动形成一个可追踪的商业闭环。

集成方式：在 server.py 的 register_event_handlers() 中调用 setup_loop_tracking()
即可开启闭环追踪。
"""
from __future__ import annotations

import logging
from typing import Any

from empire.common import events
from empire.common.db import (
    DecisionLoopStatus,
    SessionLocal,
    PainItem,
    DemandCluster,
    WorkOrder,
    Product,
    Order,
)
from empire.moat.decision_loop import create_loop_from_pain, update_loop_status

log = logging.getLogger("empire.moat.loop_manager")


def setup_loop_tracking() -> None:
    """注册闭环追踪事件监听器。

    在系统启动时调用一次，自动监听所有关键事件，
    实时更新 DecisionLoop 的状态。
    """
    # 痛点分析完成 → 创建 DecisionLoop
    events.subscribe(events.TOPIC_ANALYZED, _on_pain_analyzed)

    # 进入研发队列 → 更新状态为 decision_pending（或直接 approved）
    events.subscribe(events.TOPIC_DEV_QUEUE, _on_dev_queue)

    # 构建开始 → building
    events.subscribe(events.TOPIC_BUILD_START, _on_build_start)

    # 构建完成 → listed（资产就绪即算构建完成）
    events.subscribe(events.TOPIC_ASSET_READY, _on_asset_ready)

    # 订单创建 → first_order
    events.subscribe(events.TOPIC_ORDER_PLACED, _on_order_placed)

    # 订单交付 → completed（数字产品交付即闭环完成）
    events.subscribe(events.TOPIC_ORDER_DELIVERED, _on_order_delivered)

    log.info("Loop tracking setup complete — listening to 6 event topics")


# ------------------------------------------------------------------
# 事件处理器
# ------------------------------------------------------------------

async def _on_pain_analyzed(payload: dict[str, Any]) -> None:
    """痛点分析完成事件 → 检查是否需要创建 DecisionLoop。

    注意：不是每个痛点都会形成闭环。只有进入研发队列的才会。
    这里我们先不创建，等到 TOPIC_DEV_QUEUE 时再创建，
    因为那时才有明确的"做"的决策。
    """
    # 暂不在这里创建 — 研发队列事件中创建更准确
    pass


async def _on_dev_queue(payload: dict[str, Any]) -> None:
    """进入研发队列 → 创建 DecisionLoop（状态：decision_pending 或 approved）。

    研发队列事件有两种来源：
    1. scorer.py 自动评分后进入（有 cluster_id）
    2. research/agent.py 研发代理生成工单后（有 work_order_id + cluster_id）

    我们需要找到对应的 PainItem 来创建闭环。
    """
    try:
        cluster_id = payload.get("cluster_id")
        if not cluster_id:
            return

        # 检查是否已存在此 cluster 的 loop
        async with SessionLocal() as session:
            from empire.common.db import DecisionLoop
            result = await session.execute(
                __import__("sqlalchemy").select(DecisionLoop).where(
                    DecisionLoop.cluster_id == cluster_id
                )
            )
            existing = result.scalars().first()
            if existing:
                log.debug("Loop already exists for cluster %d: %s", cluster_id, existing.loop_id)
                return

        # 找到 cluster 的第一个 pain_item
        async with SessionLocal() as session:
            cluster = await session.get(DemandCluster, cluster_id)
            if not cluster:
                log.warning("_on_dev_queue: cluster %d not found", cluster_id)
                return

            # 获取 cluster 关联的 pain items
            from sqlalchemy import select
            result = await session.execute(
                select(PainItem).where(PainItem.cluster_id == cluster_id).limit(1)
            )
            pain_item = result.scalars().first()

            if not pain_item:
                log.warning("_on_dev_queue: no pain item found for cluster %d", cluster_id)
                return

            # 创建 DecisionLoop
            loop = await create_loop_from_pain(pain_item, cluster)

            # 更新为 decision_pending 状态（已经进入研发队列=已经决定做）
            # 如果事件中有 work_order_id，说明已经到了研发阶段
            has_work_order = "work_order_id" in payload

            decision_data = {
                "action": "product_create",
                "selected_product_type": payload.get("product_type", payload.get("desired_solution_type", "")),
                "expected_profit": payload.get("suggested_price", 0) * 10,  # 粗略预估
                "expected_time_to_build": "3h",
                "confidence_score": payload.get("final_score", 0.5),
                "decision_reasoning": f"自动进入研发队列，评分 {payload.get('final_score', 'N/A')}",
                "decided_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
                "source": "auto_scored" if not has_work_order else "research_agent",
            }

            execution_data = {
                "cluster_id": cluster_id,
                "work_order_id": payload.get("work_order_id"),
            }

            status = DecisionLoopStatus.APPROVED if has_work_order else DecisionLoopStatus.DECISION_PENDING

            updated = await update_loop_status(
                loop.loop_id,
                status,
                data={"decision": decision_data, "execution": execution_data}
            )

            # 把 loop_id 注入事件系统 — 记录到事件 data 中
            # 注意：事件已经发布了，这里我们只能记录到 loop 本身
            # 后续事件会通过 cluster_id/product_id 关联回来

            log.info(
                "Decision loop created from dev queue: %s (cluster=%d, status=%s)",
                loop.loop_id, cluster_id, status.value if hasattr(status, 'value') else status
            )

    except Exception as e:
        log.error("_on_dev_queue handler error: %s", e, exc_info=True)


async def _on_build_start(payload: dict[str, Any]) -> None:
    """构建开始 → 更新状态为 building。"""
    try:
        loop = await _find_loop_from_payload(payload)
        if not loop:
            return

        await update_loop_status(
            loop.loop_id,
            DecisionLoopStatus.BUILDING,
            data={"execution": {"build_started_at": _now_iso()}}
        )
        log.info("Loop %s → building", loop.loop_id)

    except Exception as e:
        log.error("_on_build_start handler error: %s", e)


async def _on_asset_ready(payload: dict[str, Any]) -> None:
    """资产就绪（构建完成）→ 更新状态为 listed，关联 product_id。"""
    try:
        product_id = payload.get("product_id")
        if not product_id:
            return

        loop = await _find_loop_from_payload(payload)
        if not loop:
            return

        await update_loop_status(
            loop.loop_id,
            DecisionLoopStatus.LISTED,
            data={
                "product_id": product_id,
                "execution": {
                    "product_id": product_id,
                    "sku": payload.get("sku", ""),
                    "build_completed_at": _now_iso(),
                }
            }
        )
        log.info("Loop %s → listed (product=%d)", loop.loop_id, product_id)

    except Exception as e:
        log.error("_on_asset_ready handler error: %s", e)


async def _on_order_placed(payload: dict[str, Any]) -> None:
    """订单创建 → 更新状态为 first_order（如果是该产品首单）。"""
    try:
        product_id = payload.get("product_id")
        order_id = payload.get("order_id")
        if not product_id:
            return

        loop = await _find_loop_from_payload(payload)
        if not loop:
            return

        # 检查是否已经有 first_order 标记
        if loop.status == DecisionLoopStatus.FIRST_ORDER.value or loop.first_order_at:
            return  # 已经标记过首单

        await update_loop_status(
            loop.loop_id,
            DecisionLoopStatus.FIRST_ORDER,
            data={
                "execution": {
                    "first_order_at": _now_iso(),
                    "first_order_id": order_id,
                }
            }
        )
        log.info("Loop %s → first_order (order=%d)", loop.loop_id, order_id)

    except Exception as e:
        log.error("_on_order_placed handler error: %s", e)


async def _on_order_delivered(payload: dict[str, Any]) -> None:
    """订单交付 → 更新结果层数据（累计收入等）。"""
    try:
        product_id = payload.get("product_id")
        order_id = payload.get("order_id")
        amount = payload.get("amount", 0)
        if not product_id:
            return

        loop = await _find_loop_from_payload(payload)
        if not loop:
            return

        # 更新 result 中的收入数据（累加）
        current_result = loop.result or {}
        revenue = current_result.get("revenue_total", 0) + (amount or 0)
        order_count = current_result.get("order_count", 0) + 1

        result_data = {
            "revenue_total": revenue,
            "order_count": order_count,
            "last_order_at": _now_iso(),
        }

        # 如果是首单交付且状态还是 first_order，推进到"进行中"
        # （我们用 marketing 状态表示"已首单，在持续产生收入"）
        new_status = None
        if loop.status in (DecisionLoopStatus.FIRST_ORDER.value, DecisionLoopStatus.LISTED.value):
            new_status = DecisionLoopStatus.MARKETING

        await update_loop_status(
            loop.loop_id,
            new_status or loop.status,
            data={"result": result_data}
        )

        log.info(
            "Loop %s revenue updated: ¥%.2f (%d orders)",
            loop.loop_id, revenue / 100, order_count
        )

        # --- V5.0 知识库 & 信任资产 ---

        # 每5单或首次到达 marketing 状态时，创建/更新知识案例
        if order_count >= 1 and (order_count == 1 or order_count % 5 == 0):
            try:
                from empire.moat import create_case_from_loop, update_case_outcome
                # 尝试创建（内部会检查是否已存在）
                case = await create_case_from_loop(loop.loop_id)
                if case:
                    await update_case_outcome(loop.loop_id)
                    log.info("Knowledge case updated: %s (orders=%d)", case.case_id, order_count)
            except Exception as e:
                log.warning("Failed to update knowledge case for loop %s: %s", loop.loop_id, e)

        # 更新社交证明数据
        try:
            from empire.moat import update_social_proof_for_product
            await update_social_proof_for_product(product_id)
        except Exception as e:
            log.warning("Failed to update social proof for product %s: %s", product_id, e)

    except Exception as e:
        log.error("_on_order_delivered handler error: %s", e)


# ------------------------------------------------------------------
# 辅助函数
# ------------------------------------------------------------------

async def _find_loop_from_payload(payload: dict[str, Any]):
    """智能查找 DecisionLoop — 按优先级尝试多种方式。

    查找优先级:
    1. payload.loop_id (最高效，直接匹配)
    2. payload.cluster_id (通过聚类直接找)
    3. payload.product_id (通过产品 → 工单 → 聚类 → loop)
    4. payload.work_order_id (通过工单 → 聚类 → loop)
    """
    # 1. 直接 loop_id
    loop_id = payload.get("loop_id")
    if loop_id:
        async with SessionLocal() as session:
            from empire.common.db import DecisionLoop
            result = await session.execute(
                __import__("sqlalchemy").select(DecisionLoop).where(
                    DecisionLoop.loop_id == loop_id
                )
            )
            loop = result.scalars().first()
            if loop:
                return loop

    # 2. cluster_id
    cluster_id = payload.get("cluster_id")
    if cluster_id:
        async with SessionLocal() as session:
            from empire.common.db import DecisionLoop
            result = await session.execute(
                __import__("sqlalchemy").select(DecisionLoop).where(
                    DecisionLoop.cluster_id == cluster_id
                )
            )
            loop = result.scalars().first()
            if loop:
                return loop

    # 3. product_id
    product_id = payload.get("product_id")
    if product_id:
        loop = await _find_loop_by_product(product_id)
        if loop:
            return loop

    # 4. work_order_id
    work_order_id = payload.get("work_order_id")
    if work_order_id:
        loop = await _find_loop_by_work_order(work_order_id)
        if loop:
            return loop

    return None


async def _find_loop_by_work_order(work_order_id: int):
    """通过工单找到对应的 DecisionLoop（work_order → cluster → loop）。"""
    async with SessionLocal() as session:
        wo = await session.get(WorkOrder, work_order_id)
        if not wo or not wo.cluster_id:
            return None

        from empire.common.db import DecisionLoop
        result = await session.execute(
            __import__("sqlalchemy").select(DecisionLoop).where(
                DecisionLoop.cluster_id == wo.cluster_id
            )
        )
        return result.scalars().first()


async def _find_loop_by_product(product_id: int):
    """通过产品找到对应的 DecisionLoop（product → work_order → cluster → loop）。"""
    async with SessionLocal() as session:
        # 先尝试直接通过 product_id 找
        from empire.common.db import DecisionLoop
        result = await session.execute(
            __import__("sqlalchemy").select(DecisionLoop).where(
                DecisionLoop.product_id == product_id
            )
        )
        direct = result.scalars().first()
        if direct:
            return direct

        # 通过 work_order → cluster 找
        product = await session.get(Product, product_id)
        if not product or not product.work_order_id:
            return None

        wo = await session.get(WorkOrder, product.work_order_id)
        if not wo or not wo.cluster_id:
            return None

        result = await session.execute(
            __import__("sqlalchemy").select(DecisionLoop).where(
                DecisionLoop.cluster_id == wo.cluster_id
            )
        )
        loop = result.scalars().first()

        # 找到后顺便把 product_id 存到 loop 里，加速后续查询
        if loop and not loop.product_id:
            loop.product_id = product_id
            await session.commit()

        return loop


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
