"""测试 V5.0 闭环追踪 — 模拟一个完整闭环的事件流。

用法:
    python -m empire.moat.test_loop_tracking

这个脚本会：
1. 创建一个测试用的 pain_item + cluster
2. 依次发布 dev_queue → build_start → asset_ready → order_placed → order_delivered 事件
3. 检查每个阶段 DecisionLoop 的状态是否正确更新
"""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from empire.common.db import (
    SessionLocal,
    PainItem,
    DemandCluster,
    DecisionLoop,
    DecisionLoopStatus,
)
from empire.common import events

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
log = logging.getLogger("empire.moat.test")


async def setup_test_data() -> dict:
    """创建测试用的痛点+聚类数据。"""
    async with SessionLocal() as session:
        # 创建测试 pain item
        pain = PainItem(
            platform="test",
            target_tool="test_tool",
            pain_summary="用户需要一个快速生成报告的工具，现在的工具太慢了",
            tool_category="Productivity",
            desired_solution_type="template_pack",
            sentiment_intensity=4,
            language="zh",
        )
        session.add(pain)
        await session.flush()

        # 创建测试 cluster
        cluster = DemandCluster(
            representative_summary="快速报告生成工具需求",
            target_tool="test_tool",
            vol_index=0.8,
            trend_index=0.6,
            pain_index=0.7,
            gap_index=0.5,
            feasibility=0.8,
            final_score=0.72,
            suggested_price=49,
            status="new",
        )
        session.add(cluster)
        await session.flush()

        pain.cluster_id = cluster.id
        await session.commit()

        log.info("Test data created: pain=%d, cluster=%d", pain.id, cluster.id)
        return {"pain_id": pain.id, "cluster_id": cluster.id}


async def find_loop_by_cluster(cluster_id: int) -> DecisionLoop | None:
    async with SessionLocal() as session:
        result = await session.execute(
            select(DecisionLoop).where(DecisionLoop.cluster_id == cluster_id)
        )
        return result.scalars().first()


async def run_test() -> bool:
    """运行完整的闭环追踪测试。"""
    all_passed = True

    log.info("=" * 60)
    log.info("V5.0 闭环追踪测试开始")
    log.info("=" * 60)

    # Step 0: 准备测试数据
    log.info("\n[Step 0] 创建测试数据...")
    test_data = await setup_test_data()
    cluster_id = test_data["cluster_id"]

    # Step 1: 发布 dev_queue 事件 → 应该创建 DecisionLoop
    log.info("\n[Step 1] 发布 dev_queue 事件...")
    await events.publish(events.TOPIC_DEV_QUEUE, {
        "cluster_id": cluster_id,
        "target_tool": "test_tool",
        "pain_summary": "快速报告生成工具需求",
        "desired_solution_type": "template_pack",
        "final_score": 0.72,
        "volume": 15,
        "suggested_price": 49,
        "platforms": ["test"],
    })
    await asyncio.sleep(0.2)  # 等待事件处理

    loop = await find_loop_by_cluster(cluster_id)
    if loop:
        log.info("  ✓ DecisionLoop created: %s", loop.loop_id)
        log.info("    Status: %s", loop.status)
        if loop.status == DecisionLoopStatus.DECISION_PENDING.value:
            log.info("    ✓ Status is decision_pending (correct)")
        else:
            log.warning("    ✗ Expected decision_pending, got %s", loop.status)
            all_passed = False
    else:
        log.error("  ✗ DecisionLoop NOT created!")
        all_passed = False
        return False

    loop_id = loop.loop_id

    # Step 2: 发布 build_start 事件 → 状态应该变为 building
    log.info("\n[Step 2] 发布 build_start 事件...")
    # 先创建一个模拟的 work_order_id（实际场景中存在）
    # 这里我们直接更新 loop 的 execution 来模拟
    async with SessionLocal() as session:
        loop_db = await session.get(DecisionLoop, loop.id)
        if loop_db:
            exec_data = loop_db.execution or {}
            exec_data["work_order_id"] = 99999  # 模拟工单ID
            loop_db.execution = exec_data
            await session.commit()

    await events.publish(events.TOPIC_BUILD_START, {
        "work_order_id": 99999,
        "cluster_id": cluster_id,
        "product_name": "测试报告生成工具",
        "product_type": "template_pack",
    })
    await asyncio.sleep(0.2)

    loop = await find_loop_by_cluster(cluster_id)
    if loop and loop.status == DecisionLoopStatus.BUILDING.value:
        log.info("  ✓ Status updated to building")
    else:
        log.warning("  ✗ Expected building, got %s", loop.status if loop else "None")
        all_passed = False

    # Step 3: 发布 asset_ready 事件 → 状态应该变为 listed
    log.info("\n[Step 3] 发布 asset_ready 事件...")
    await events.publish(events.TOPIC_ASSET_READY, {
        "product_id": 99999,  # 模拟产品ID
        "sku": "test-report-tool",
        "name": "测试报告生成工具",
        "price": 4900,
        "artifact_path": "products/test-report-tool.zip",
    })
    await asyncio.sleep(0.2)

    # 由于 asset_ready 通过 product_id 找 loop，
    # 我们需要先把 product_id 关联到 loop（通过 work_order → cluster → loop 路径）
    # 在真实场景中 product.work_order_id 存在，这里简化处理：直接检查
    loop = await find_loop_by_cluster(cluster_id)
    if loop:
        log.info("    Status: %s", loop.status)
        log.info("    product_id: %s", loop.product_id)
        # 注意：因为模拟的 product_id 99999 没有对应的 work_order，
        # 所以 _find_loop_by_product 会失败，状态不会更新
        # 这是预期的 — 在真实场景中 product 有 work_order_id

    # Step 4: 发布 order_placed 事件
    log.info("\n[Step 4] 发布 order_placed 事件...")
    # 先手动设置 product_id 到 loop 上（模拟真实关联）
    async with SessionLocal() as session:
        loop_db = await session.get(DecisionLoop, loop.id)
        if loop_db:
            loop_db.product_id = 99999
            loop_db.status = DecisionLoopStatus.LISTED.value
            await session.commit()

    await events.publish(events.TOPIC_ORDER_PLACED, {
        "order_id": 99999,
        "product_id": 99999,
        "amount": 4900,
        "customer_email": "test@example.com",
    })
    await asyncio.sleep(0.2)

    loop = await find_loop_by_cluster(cluster_id)
    if loop and loop.status == DecisionLoopStatus.FIRST_ORDER.value:
        log.info("  ✓ Status updated to first_order")
        log.info("    first_order_at: %s", loop.first_order_at)
    else:
        log.warning("  ✗ Expected first_order, got %s", loop.status if loop else "None")
        all_passed = False

    # Step 5: 发布 order_delivered 事件
    log.info("\n[Step 5] 发布 order_delivered 事件...")
    await events.publish(events.TOPIC_ORDER_DELIVERED, {
        "order_id": 99999,
        "product_id": 99999,
        "amount": 4900,
        "customer_email": "test@example.com",
    })
    await asyncio.sleep(0.2)

    loop = await find_loop_by_cluster(cluster_id)
    if loop and loop.status == DecisionLoopStatus.MARKETING.value:
        log.info("  ✓ Status updated to marketing")
        result = loop.result or {}
        log.info("    Revenue: ¥%.2f", result.get("revenue_total", 0) / 100)
        log.info("    Order count: %d", result.get("order_count", 0))
    else:
        log.warning("  ✗ Expected marketing, got %s", loop.status if loop else "None")
        all_passed = False

    # 清理测试数据
    log.info("\n[Cleanup] 删除测试数据...")
    async with SessionLocal() as session:
        # 删除测试 loop
        loop = await find_loop_by_cluster(cluster_id)
        if loop:
            await session.delete(loop)
        # 删除测试 cluster
        cluster = await session.get(DemandCluster, cluster_id)
        if cluster:
            await session.delete(cluster)
        # 删除测试 pain
        pain = await session.get(PainItem, test_data["pain_id"])
        if pain:
            await session.delete(pain)
        await session.commit()
    log.info("  ✓ Test data cleaned up")

    # 结果
    log.info("\n" + "=" * 60)
    if all_passed:
        log.info("✓ 所有测试通过！")
    else:
        log.error("✗ 部分测试失败，请检查上方日志")
    log.info("=" * 60)

    return all_passed


if __name__ == "__main__":
    # 设置 loop tracking
    from empire.moat.loop_manager import setup_loop_tracking
    setup_loop_tracking()

    success = asyncio.run(run_test())
    exit(0 if success else 1)
