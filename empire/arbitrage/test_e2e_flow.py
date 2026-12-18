"""
V4.0 实物套利端到端测试脚本

测试完整流程：
  1. 选品决策（毛利判定 + 周转估算 + 试错上限）
  2. SKU 入库（创建 SKU + 采购入库）
  3. 订单创建（模拟销售订单）
  4. 库存扣减（验证库存联动）
  5. 经营统计（验证毛利/客单价/退款率）
  6. 清仓止损（验证 21天降价/35天清仓规则）
  7. V4 看板数据验证

使用方法:
  python -m empire.arbitrage.test_e2e_flow
"""
from __future__ import annotations

import asyncio
import logging
import sys
from datetime import datetime, timezone, timedelta

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("e2e_test")


async def test_1_arbitrage_decision():
    """测试1：选品套利决策。"""
    log.info("=" * 60)
    log.info("测试1：选品套利决策")
    log.info("=" * 60)

    from empire.arbitrage.product_arbitrage_engine import arbitrage_decision

    # 测试商品：蓝牙耳机
    result = await arbitrage_decision(
        product_name="蓝牙耳机 白色 99新",
        cost_price_cents=3500,  # 成本 35元
        selling_price_cents=8900,  # 售价 89元
        category="digital.accessory",
        market_demand_score=0.7,  # 市场热度较高
    )

    log.info("商品: %s", result["product_name"])
    log.info("综合评分: %.1f 分 (%s)", result["overall_score"], result["grade"])
    log.info("决策: %s", result["decision"])
    log.info("毛利: %.2f元 (%.1f%%)",
             result["expected_profit"]["unit_profit_yuan"],
             result["profitability"]["profit_rate_pct"])
    log.info("预计周转: %d 天", result["turnover"]["estimated_days"])
    log.info("首批建议: %d 件，投入 %.2f 元",
             result["first_batch"]["suggested_quantity"],
             result["first_batch"]["total_cost_yuan"])
    log.info("预期利润: %.2f 元 (ROI %.1f%%)",
             result["expected_profit"]["total_profit_yuan"],
             result["expected_profit"]["roi_pct"])
    log.info("风险提示: %s", result["risks"] if result["risks"] else "无")

    assert result["can_proceed"] == True, "选品应该通过"
    assert result["overall_score"] > 0, "评分应该大于0"

    log.info("✅ 测试1通过：选品决策正常\n")
    return result


async def test_2_inventory_management():
    """测试2：库存管理（创建SKU + 入库）。"""
    log.info("=" * 60)
    log.info("测试2：库存管理")
    log.info("=" * 60)

    from empire.arbitrage.inventory_manager import (
        create_sku, stock_in, get_inventory_stats, get_sku
    )

    sku_code = f"TEST-E2E-{int(datetime.now().timestamp())}"

    # 2.1 创建 SKU
    log.info("2.1 创建 SKU: %s", sku_code)
    sku = await create_sku(
        sku_code=sku_code,
        name="测试商品-蓝牙耳机",
        category="digital.accessory",
        cost_price=3500,  # 35元
        selling_price=8900,  # 89元
        quantity=0,
        supplier="测试供应商",
        min_stock=2,
        max_stock=50,
    )
    log.info("  SKU ID: %d, 编码: %s", sku.id, sku.sku_code)
    log.info("  成本: %.2f元, 售价: %.2f元",
             sku.cost_price / 100, sku.selling_price / 100)
    log.info("  最低售价: %.2f元 (%.0f%% 毛利底线)",
             sku.min_selling_price / 100,
             (sku.min_selling_price - sku.cost_price) / sku.cost_price * 100)

    # 2.2 入库 5 件
    log.info("\n2.2 采购入库 5 件")
    result = await stock_in(
        sku_code=sku_code,
        quantity=5,
        unit_price=3400,  # 34元，比初始略低
        supplier="深圳华强北",
        remark="首批采购",
    )
    sku_after = await get_sku(sku_code)
    log.info("  入库后库存: %d 件", sku_after.quantity)
    log.info("  加权平均成本: %.2f元", sku_after.avg_cost_price / 100)
    log.info("  库存总值: %.2f元", (sku_after.quantity * sku_after.avg_cost_price) / 100)

    assert sku_after.quantity == 5, "库存应该是5件"

    # 2.3 库存统计
    log.info("\n2.3 库存统计")
    stats = await get_inventory_stats()
    log.info("  SKU 总数: %d", stats["total_skus"])
    log.info("  库存总数量: %d", stats["total_quantity"])
    log.info("  库存总价值: %.2f元", stats["total_value_yuan"])
    log.info("  低库存: %d, 缺货: %d, 清仓中: %d",
             stats["low_stock"], stats["out_of_stock"], stats["clearance"])

    log.info("✅ 测试2通过：库存管理正常\n")
    return sku_code, sku.id


async def test_3_order_flow(sku_code: str, sku_id: int):
    """测试3：订单流程（创建订单 + 库存扣减 + 状态变更）。"""
    log.info("=" * 60)
    log.info("测试3：订单流程")
    log.info("=" * 60)

    from empire.arbitrage.order_manager import (
        create_order, update_order_status, get_order_stats, list_orders
    )
    from empire.common.db import OrderStatus, Product, SessionLocal
    from empire.arbitrage.inventory_manager import get_sku
    from sqlalchemy import select

    # 获取一个 product_id（旧表 product_id 非空）
    async with SessionLocal() as session:
        prod_result = await session.execute(select(Product).limit(1))
        prod = prod_result.scalars().first()
        if not prod:
            # 创建一个测试产品
            from empire.common.db import ProductType
            prod = Product(
                sku=f"TEST-PROD-{int(datetime.now().timestamp())}",
                name="测试产品",
                description="测试用产品",
                product_type=ProductType.INFO_GUIDE,
            )
            session.add(prod)
            await session.flush()
        product_id = prod.id

    # 3.1 创建待付款订单
    log.info("3.1 创建待付款订单")
    order = await create_order(
        platform_order_id=f"TEST-ORDER-{int(datetime.now().timestamp())}",
        platform="xianyu",
        sku_id=sku_id,
        product_id=product_id,
        amount=8900,  # 89元
        quantity=1,
        buyer_nick="测试买家001",
        status=OrderStatus.PENDING,
    )
    log.info("  订单ID: %d, 平台订单号: %s", order.id, order.platform_order_id)
    log.info("  金额: %.2f元, 数量: %d", order.amount / 100, order.quantity)
    log.info("  状态: %s", order.status.value)

    # 检查库存：待付款不应扣减
    sku_before = await get_sku(sku_code)
    log.info("  待付款时库存: %d 件 (可用: %d)",
             sku_before.quantity, sku_before.available_qty)
    assert sku_before.quantity == 5, "待付款不应扣减库存"

    # 3.2 订单付款 → 扣减库存
    log.info("\n3.2 订单付款 → 扣减库存")
    order = await update_order_status(order.id, OrderStatus.PAID)
    log.info("  付款后状态: %s", order.status.value)
    log.info("  成本金额: %.2f元", order.cost_amount / 100)
    log.info("  毛利: %.2f元", (order.amount - order.cost_amount) / 100)

    sku_after_paid = await get_sku(sku_code)
    log.info("  付款后库存: %d 件 (可用: %d, 预留: %d)",
             sku_after_paid.quantity,
             sku_after_paid.available_qty,
             sku_after_paid.reserved_qty)
    assert sku_after_paid.quantity == 4, "付款后库存应为4件"
    assert sku_after_paid.reserved_qty == 1, "应有1件预留"

    # 3.3 订单发货
    log.info("\n3.3 订单发货")
    order = await update_order_status(order.id, OrderStatus.SHIPPED)
    log.info("  发货后状态: %s", order.status.value)
    log.info("  发货时间: %s", order.shipped_at)

    # 3.4 订单确认收货
    log.info("\n3.4 订单确认收货")
    order = await update_order_status(order.id, OrderStatus.DELIVERED)
    log.info("  收货后状态: %s", order.status.value)
    log.info("  收货时间: %s", order.delivered_at)

    # 3.5 再创建一个订单
    log.info("\n3.5 创建第二个订单并付款")
    order2 = await create_order(
        platform_order_id=f"TEST-ORDER-2-{int(datetime.now().timestamp())}",
        platform="xianyu",
        sku_id=sku_id,
        amount=8500,  # 85元（稍低）
        quantity=1,
        buyer_nick="测试买家002",
        status=OrderStatus.PAID,
    )
    log.info("  订单2 ID: %d, 金额: %.2f元", order2.id, order2.amount / 100)

    sku_after_2 = await get_sku(sku_code)
    log.info("  库存: %d 件 (可用: %d)",
             sku_after_2.quantity, sku_after_2.available_qty)
    assert sku_after_2.quantity == 3, "两个订单后库存应为3件"

    # 3.6 订单统计
    log.info("\n3.6 订单统计")
    stats = await get_order_stats(days=30)
    log.info("  统计周期: %d 天", stats["period_days"])
    log.info("  总订单数: %d (有效: %d)", stats["total_orders"], stats["valid_orders"])
    log.info("  总销售额: %.2f元", stats["total_revenue_yuan"])
    log.info("  总成本: %.2f元", stats["total_cost_yuan"])
    log.info("  总毛利: %.2f元 (毛利率 %.1f%%)",
             stats["total_profit_yuan"], stats["profit_rate_pct"])
    log.info("  客单价: %.2f元", stats["avg_order_value_yuan"])
    log.info("  退款率: %.1f%%", stats["refund_rate_pct"])

    assert stats["total_orders"] >= 2, "至少应有2个订单"
    assert stats["total_profit_yuan"] > 0, "应该有正毛利"

    log.info("✅ 测试3通过：订单流程正常\n")
    return stats


async def test_4_refund_flow(sku_code: str, sku_id: int):
    """测试4：退款流程（库存回退）。"""
    log.info("=" * 60)
    log.info("测试4：退款流程")
    log.info("=" * 60)

    from empire.arbitrage.order_manager import (
        create_order, update_order_status, get_order_stats
    )
    from empire.common.db import OrderStatus
    from empire.arbitrage.inventory_manager import get_sku

    # 创建一个订单
    order = await create_order(
        platform_order_id=f"TEST-REFUND-{int(datetime.now().timestamp())}",
        platform="xianyu",
        sku_id=sku_id,
        amount=8900,
        quantity=1,
        buyer_nick="退款测试买家",
        status=OrderStatus.PAID,
    )

    sku_before = await get_sku(sku_code)
    log.info("退款前库存: %d 件", sku_before.quantity)

    # 执行退款
    order = await update_order_status(order.id, OrderStatus.REFUNDED, remark="买家申请退款")
    log.info("退款后状态: %s", order.status.value)

    sku_after = await get_sku(sku_code)
    log.info("退款后库存: %d 件", sku_after.quantity)

    assert sku_after.quantity == sku_before.quantity + 1, "退款后库存应该+1"

    # 检查退款率
    stats = await get_order_stats(days=30)
    log.info("当前退款率: %.1f%% (%d 笔退款)",
             stats["refund_rate_pct"],
             stats.get("by_status", {}).get("refunded", 0))

    log.info("✅ 测试4通过：退款流程正常\n")


async def test_5_clearance_logic(sku_code: str):
    """测试5：清仓止损逻辑。"""
    log.info("=" * 60)
    log.info("测试5：清仓止损逻辑")
    log.info("=" * 60)

    from empire.arbitrage.inventory_manager import get_sku, update_sku
    from empire.arbitrage.product_arbitrage_engine import run_clearance_check
    from datetime import timedelta
    from sqlalchemy import update
    from empire.common.db import SessionLocal, SkuInventory, InventoryTransaction

    # 手动把 SKU 的创建时间改早，模拟在库 25 天
    log.info("5.1 模拟 SKU 在库 25 天（触发降价）")
    async with SessionLocal() as session:
        old_date = datetime.now(timezone.utc) - timedelta(days=25)
        await session.execute(
            update(SkuInventory)
            .where(SkuInventory.sku_code == sku_code)
            .values(created_at=old_date)
        )
        # 同时改一条入库记录
        await session.execute(
            update(InventoryTransaction)
            .where(InventoryTransaction.sku_code == sku_code)
            .values(created_at=old_date)
        )
        await session.commit()

    sku = await get_sku(sku_code)
    log.info("  当前售价: %.2f元, 状态: %s", sku.selling_price / 100, sku.status)

    # 执行清仓检查
    log.info("\n5.2 执行清仓检查")
    result = await run_clearance_check()
    log.info("  检查 SKU 数: %d", result["checked_count"])
    log.info("  降价 SKU 数: %d", result["reduced_count"])
    log.info("  清仓 SKU 数: %d", result["clearance_count"])

    for action in result["actions"]:
        if action["sku_code"] == sku_code:
            log.info("  目标 SKU: %s → %s", action["sku_code"], action["action"])
            if action.get("new_price"):
                log.info("    新价格: %.2f元 (降价 %.2f元)",
                         action["new_price"] / 100,
                         action.get("price_reduction", 0) / 100)

    # 验证价格已降低
    sku_after = await get_sku(sku_code)
    log.info("\n  降价后售价: %.2f元", sku_after.selling_price / 100)
    assert sku_after.selling_price < sku.selling_price, "应该执行了降价"

    log.info("\n5.3 模拟在库 40 天（触发清仓）")
    async with SessionLocal() as session:
        old_date = datetime.now(timezone.utc) - timedelta(days=40)
        await session.execute(
            update(SkuInventory)
            .where(SkuInventory.sku_code == sku_code)
            .values(created_at=old_date)
        )
        await session.execute(
            update(InventoryTransaction)
            .where(InventoryTransaction.sku_code == sku_code)
            .values(created_at=old_date)
        )
        await session.commit()

    result2 = await run_clearance_check()
    log.info("  清仓 SKU 数: %d", result2["clearance_count"])

    sku_clearance = await get_sku(sku_code)
    log.info("  清仓后状态: %s, 售价: %.2f元",
             sku_clearance.status, sku_clearance.selling_price / 100)

    log.info("✅ 测试5通过：清仓止损逻辑正常\n")


async def test_6_dashboard_data():
    """测试6：V4 看板数据完整性。"""
    log.info("=" * 60)
    log.info("测试6：V4 看板数据")
    log.info("=" * 60)

    from empire.common.db import SessionLocal, HotEvent, ArbitrageStrategy, TradingAction, MonitorSource
    from empire.common.db import SkuInventory, Order, OrderStatus
    from sqlalchemy import select, func
    from datetime import timedelta

    async with SessionLocal() as session:
        # 热点统计
        hotspot_total = (await session.execute(select(func.count(HotEvent.id)))).scalar() or 0
        log.info("热点事件总数: %d", hotspot_total)

        # 策略统计
        strategy_total = (await session.execute(select(func.count(ArbitrageStrategy.id)))).scalar() or 0
        log.info("套利策略总数: %d", strategy_total)

        # 动作统计
        action_total = (await session.execute(select(func.count(TradingAction.id)))).scalar() or 0
        log.info("交易动作总数: %d", action_total)

        # 监控源统计
        monitor_total = (await session.execute(select(func.count(MonitorSource.id)))).scalar() or 0
        log.info("监控源总数: %d", monitor_total)

        # 库存统计
        inv_skus = (await session.execute(select(func.count(SkuInventory.id)))).scalar() or 0
        inv_qty = (await session.execute(select(func.coalesce(func.sum(SkuInventory.quantity), 0)))).scalar() or 0
        inv_value = (await session.execute(
            select(func.coalesce(func.sum(SkuInventory.quantity * SkuInventory.avg_cost_price), 0))
        )).scalar() or 0
        log.info("库存: %d 个 SKU, %d 件, %.2f元 总值",
                 inv_skus, inv_qty, inv_value / 100)

        # 订单统计（经营级指标）
        thirty_days_ago = datetime.now(timezone.utc) - timedelta(days=30)
        valid_statuses = [OrderStatus.PAID.value, OrderStatus.SHIPPED.value, OrderStatus.DELIVERED.value]

        orders_30d = (await session.execute(
            select(func.count(Order.id)).where(Order.created_at >= thirty_days_ago)
        )).scalar() or 0

        revenue = (await session.execute(
            select(func.coalesce(func.sum(Order.amount), 0)).where(
                Order.created_at >= thirty_days_ago,
                Order.status.in_(valid_statuses),
            )
        )).scalar() or 0

        cost_total = (await session.execute(
            select(func.coalesce(func.sum(Order.cost_amount), 0)).where(
                Order.created_at >= thirty_days_ago,
                Order.status.in_(valid_statuses),
            )
        )).scalar() or 0
        profit = revenue - cost_total

        log.info("近30天订单: %d 笔", orders_30d)
        log.info("近30天销售额: %.2f元, 毛利: %.2f元", revenue / 100, profit / 100)

        # 验证数据完整性
        assert inv_skus > 0, "应该有库存SKU"
        assert orders_30d > 0, "应该有订单数据"

    log.info("✅ 测试6通过：看板数据完整\n")


async def test_7_persona_engine():
    """测试7：人设引擎基础版。"""
    log.info("=" * 60)
    log.info("测试7：人设引擎")
    log.info("=" * 60)

    from empire.arbitrage.persona_engine import (
        seed_preset_personas,
        list_personas,
        get_default_persona,
        match_persona_for_product,
        generate_persona_description,
        evaluate_human_likeness,
        ProductInfo,
    )

    # 7.1 初始化预设人设
    log.info("7.1 初始化预设人设")
    count = await seed_preset_personas()
    log.info("  创建预设人设: %d 个", count)

    # 7.2 列出所有人设
    personas = await list_personas()
    log.info("  人设总数: %d", len(personas))
    for p in personas[:3]:
        log.info("    - %s (%s), 调性: %s",
                 p.name, p.persona_id,
                 p.tone.value if hasattr(p.tone, 'value') else str(p.tone))

    assert len(personas) >= 5, "至少应有5个预设人设"

    # 7.3 获取默认人设
    default_persona = await get_default_persona()
    log.info("\n7.2 默认人设: %s", default_persona.name if default_persona else "无")
    assert default_persona is not None, "应该有默认人设"

    # 7.4 人设匹配
    log.info("\n7.3 人设匹配（数码品类 + 闲鱼平台）")
    matched = await match_persona_for_product(
        category="digital.accessory",
        platform="xianyu",
    )
    log.info("  匹配人设: %s", matched.name if matched else "无")
    assert matched is not None, "应该能匹配到人设"

    # 7.5 人设化文案生成
    log.info("\n7.4 人设化文案生成")
    product = ProductInfo(
        name="蓝牙耳机 Pro",
        price_yuan=89.0,
        condition="99新",
        category="digital.accessory",
        brand="小米",
        purchase_date="2026年3月",
        reason="买了新耳机，这个闲置了",
        features=["主动降噪", "续航30小时", "蓝牙5.3", "触控操作"],
        flaws=["充电盒有轻微划痕"],
        accessories=["充电线", "说明书", "备用耳塞"],
        original_price=199.0,
    )

    result = await generate_persona_description(
        product=product,
        persona=default_persona,
        platform="xianyu",
    )

    log.info("  使用人设: %s", result["persona_name"])
    log.info("  人设调性: %s", result["tone"])
    log.info("  生成标题: %s", result["title"])
    log.info("  生成描述:")
    for line in result["description"].split("\n")[:5]:
        log.info("    %s", line[:80])
    if len(result["description"].split("\n")) > 5:
        log.info("    ...")

    assert result["title"], "标题不应为空"
    assert result["description"], "描述不应为空"
    assert len(result["description"]) > 50, "描述应该有一定长度"

    # 7.6 人味程度评估
    log.info("\n7.5 人味程度评估")
    eval_result = evaluate_human_likeness(result["description"])
    log.info("  人味评分: %.1f 分 (%s)", eval_result["score"], eval_result["grade"])
    log.info("  各维度:")
    for dim, score in eval_result["dimensions"].items():
        log.info("    - %s: %.0f 分", dim, score)
    if eval_result["suggestions"]:
        log.info("  优化建议:")
        for s in eval_result["suggestions"]:
            log.info("    - %s", s)

    assert eval_result["score"] > 0, "人味评分应该大于0"

    log.info("✅ 测试7通过：人设引擎正常\n")
    return result


async def test_8_content_factory():
    """测试8：内容工厂简化版。"""
    log.info("=" * 60)
    log.info("测试8：内容工厂")
    log.info("=" * 60)

    from empire.arbitrage.content_factory import (
        generate_platform_content,
        generate_multiplatform_content,
        generate_ab_variants,
        ContentGenerationRequest,
    )

    # 8.1 单平台内容生成
    log.info("8.1 单平台内容生成（闲鱼）")
    request = ContentGenerationRequest(
        product_name="蓝牙耳机 Pro",
        price_yuan=89.0,
        category="digital.accessory",
        condition="99新",
        brand="小米",
        platform="xianyu",
        humanize_level=0.5,
        variant_count=1,
    )
    contents = await generate_platform_content(request)
    assert len(contents) >= 1
    c = contents[0]
    log.info("  平台: %s", c.platform)
    log.info("  人设: %s", c.persona_name)
    log.info("  人味评分: %.1f 分", c.human_score)
    log.info("  标题: %s", c.title)
    log.info("  标签: %s", ", ".join(c.tags[:5]))
    assert c.title, "标题不应为空"
    assert c.content, "内容不应为空"
    assert len(c.tags) > 0, "应该有标签"

    # 8.2 多平台内容生成
    log.info("\n8.2 多平台内容生成")
    multi_result = await generate_multiplatform_content(
        product_name="蓝牙耳机 Pro",
        price_yuan=89.0,
        category="digital.accessory",
        condition="99新",
        brand="小米",
        platforms=["xianyu", "xiaohongshu", "douyin"],
        humanize_level=0.5,
    )
    log.info("  生成平台数: %d", len(multi_result))
    for platform, data in multi_result.items():
        log.info("    - %s: 人味分 %.1f, 标题: %s",
                 platform, data["human_score"], data["title"][:30])

    assert len(multi_result) == 3, "应该生成3个平台的内容"

    # 8.3 A/B 测试变体生成
    log.info("\n8.3 A/B 测试变体生成")
    variants = await generate_ab_variants(
        product_name="蓝牙耳机 Pro",
        price_yuan=89.0,
        category="digital.accessory",
        condition="99新",
        platform="xianyu",
        variant_count=3,
    )
    log.info("  生成变体数: %d", len(variants))
    for v in variants:
        log.info("    - 变体%d [%s]: 人味分 %.1f, %s",
                 v["variant_id"], v["angle"],
                 v["human_score"], v["title"][:30])

    assert len(variants) == 3, "应该生成3个变体"

    # 8.4 不同人味程度对比
    log.info("\n8.4 不同人味程度对比")
    for level in [0.0, 0.3, 0.7]:
        req = ContentGenerationRequest(
            product_name="蓝牙耳机",
            price_yuan=89.0,
            platform="xianyu",
            humanize_level=level,
            variant_count=1,
        )
        cs = await generate_platform_content(req)
        if cs:
            log.info("  人味级 %.1f: 评分 %.1f 分", level, cs[0].human_score)

    log.info("✅ 测试8通过：内容工厂正常\n")
    return multi_result


async def main():
    """主测试流程。"""
    log.info("🚀 V4.0 实物套利端到端测试开始")
    log.info("测试时间: %s\n", datetime.now().isoformat())

    try:
        # 初始化数据库
        from empire.common.db import init_db
        await init_db()
        log.info("数据库初始化完成\n")

        # 测试1：选品决策
        decision_result = await test_1_arbitrage_decision()

        # 测试2：库存管理
        sku_code, sku_id = await test_2_inventory_management()

        # 测试3：订单流程
        order_stats = await test_3_order_flow(sku_code, sku_id)

        # 测试4：退款流程
        await test_4_refund_flow(sku_code, sku_id)

        # 测试5：清仓止损
        await test_5_clearance_logic(sku_code)

        # 测试6：看板数据
        await test_6_dashboard_data()

        # 测试7：人设引擎
        persona_result = await test_7_persona_engine()

        # 测试8：内容工厂
        content_result = await test_8_content_factory()

        log.info("=" * 60)
        log.info("🎉 所有测试通过！端到端流程验证完成")
        log.info("=" * 60)
        log.info("验证的完整链路：")
        log.info("  选品决策 → SKU入库 → 订单创建 → 库存扣减 →")
        log.info("  订单流转 → 退款回库 → 清仓止损 → 经营统计 →")
        log.info("  人设引擎 → 内容工厂 → 多平台生成 → 人味评估 → 看板数据")
        log.info("\n核心指标：")
        log.info("  综合评分: %.1f 分 (%s)",
                 decision_result["overall_score"], decision_result["grade"])
        log.info("  毛利率: %.1f%%", decision_result["profitability"]["profit_rate_pct"])
        log.info("  首批投入: %.2f 元", decision_result["first_batch"]["total_cost_yuan"])
        log.info("  预期 ROI: %.1f%%", decision_result["expected_profit"]["roi_pct"])
        log.info("  人设: %s (%s)",
                 persona_result["persona_name"], persona_result["tone"])
        log.info("  生成平台: %d 个", len(content_result))

        return True

    except Exception as e:
        log.error("❌ 测试失败: %s", e, exc_info=True)
        return False


if __name__ == "__main__":
    success = asyncio.run(main())
    sys.exit(0 if success else 1)
