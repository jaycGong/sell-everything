"""
V4.0 订单管理 — 实物商品订单同步与库存联动

功能:
- 闲鱼订单同步（已卖出/待发货/已收货）
- 订单入库（去重，按 platform_order_id）
- 订单状态变更自动联动库存（付款扣库存、退款回库存）
- 订单统计（销售额、毛利、退货率等）
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select, func, and_

from empire.common.db import (
    SessionLocal,
    Order,
    OrderStatus,
    SkuInventory,
    InventoryTransaction,
    InventoryTransactionType,
)

log = logging.getLogger(__name__)


# ================================================================
# 订单 CRUD
# ================================================================

async def get_order_by_platform_id(platform_order_id: str, platform: str = "xianyu") -> Optional[Order]:
    """根据平台订单号获取订单。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(Order).where(
                Order.platform_order_id == platform_order_id,
                Order.platform == platform,
            )
        )
        return result.scalars().first()


async def create_order(
    *,
    platform_order_id: str,
    platform: str = "xianyu",
    sku_id: int | None = None,
    product_id: int | None = None,
    amount: int = 0,
    cost_amount: int = 0,
    quantity: int = 1,
    buyer_nick: str = "",
    status: OrderStatus = OrderStatus.PENDING,
    shipping_fee: int = 0,
    remark: str = "",
    extra: dict | None = None,
    paid_at: datetime | None = None,
) -> Order:
    """创建新订单。

    如果是已付款订单，会自动扣减库存。
    """
    async with SessionLocal() as session:
        # 检查是否已存在
        existing = await session.execute(
            select(Order).where(
                Order.platform_order_id == platform_order_id,
                Order.platform == platform,
            )
        )
        if existing.scalars().first():
            raise ValueError(f"订单已存在: {platform_order_id}")

        # 兼容性处理：旧表 product_id 非空，如果 product_id 为 None，找一个产品
        effective_product_id = product_id
        if effective_product_id is None:
            from empire.common.db import Product
            first_prod = await session.execute(select(Product).limit(1))
            prod = first_prod.scalars().first()
            if prod:
                effective_product_id = prod.id

        order = Order(
            platform_order_id=platform_order_id,
            platform=platform,
            sku_id=sku_id,
            product_id=effective_product_id,
            amount=amount,
            cost_amount=cost_amount,
            quantity=quantity,
            buyer_nick=buyer_nick,
            status=status,
            shipping_fee=shipping_fee,
            remark=remark,
            extra=extra or {},
            paid_at=paid_at,
        )
        session.add(order)
        await session.flush()

        # 如果是已付款状态，扣减库存
        if status in (OrderStatus.PAID, OrderStatus.SHIPPED, OrderStatus.DELIVERED):
            await _deduct_stock(session, order)

        await session.commit()
        await session.refresh(order)

        log.info("创建订单: %s, 金额: %d 分, 状态: %s", platform_order_id, amount, status.value)
        return order


async def update_order_status(
    order_id: int,
    new_status: OrderStatus,
    *,
    remark: str = "",
) -> Optional[Order]:
    """更新订单状态，并联动库存。"""
    async with SessionLocal() as session:
        order = await session.get(Order, order_id)
        if not order:
            return None

        old_status = order.status
        if old_status == new_status:
            return order

        order.status = new_status
        if remark:
            order.remark = remark

        # 状态变更联动
        # PENDING → PAID: 扣库存
        if old_status == OrderStatus.PENDING and new_status == OrderStatus.PAID:
            await _deduct_stock(session, order)
            order.paid_at = datetime.now(timezone.utc)

        # PAID → SHIPPED: 记录发货时间
        elif old_status == OrderStatus.PAID and new_status == OrderStatus.SHIPPED:
            order.shipped_at = datetime.now(timezone.utc)

        # SHIPPED → DELIVERED: 记录收货时间
        elif old_status == OrderStatus.SHIPPED and new_status == OrderStatus.DELIVERED:
            order.delivered_at = datetime.now(timezone.utc)

        # PAID/DELIVERED → REFUNDED/CANCELLED: 回库存
        elif (
            old_status in (OrderStatus.PAID, OrderStatus.SHIPPED)
            and new_status in (OrderStatus.REFUNDED, OrderStatus.CANCELLED)
        ):
            await _return_stock(session, order)

        await session.commit()
        await session.refresh(order)

        log.info("订单 %s 状态变更: %s → %s", order.platform_order_id, old_status.value, new_status.value)
        return order


async def _deduct_stock(session, order: Order):
    """扣减库存（订单付款时调用）。"""
    if not order.sku_id or order.quantity <= 0:
        return

    sku = await session.get(SkuInventory, order.sku_id)
    if not sku:
        log.warning("库存扣减失败：SKU 不存在, sku_id=%s", order.sku_id)
        return

    if sku.available_qty < order.quantity:
        log.warning("库存不足：%s 可用 %d，订单需要 %d",
                    sku.sku_code, sku.available_qty, order.quantity)
        # 还是扣，记录为负库存，后续人工处理
        pass

    # 计算成本
    unit_cost = sku.avg_cost_price
    total_cost = unit_cost * order.quantity
    if order.cost_amount == 0:
        order.cost_amount = total_cost

    # 更新 SKU 库存
    sku.quantity -= order.quantity
    sku.reserved_qty += order.quantity
    sku.available_qty = sku.quantity - sku.reserved_qty

    # 更新状态
    if sku.quantity <= 0:
        sku.status = "out_of_stock"
    elif sku.available_qty <= sku.min_stock:
        sku.status = "low_stock"

    # 记录流水
    tx = InventoryTransaction(
        sku_id=sku.id,
        sku_code=sku.sku_code,
        tx_type=InventoryTransactionType.SALE.value,
        tx_direction="out",
        quantity_change=order.quantity,
        unit_price=unit_cost,
        total_amount=total_cost,
        order_id=order.id,
        balance_after=sku.quantity,
        remark=f"订单 {order.platform_order_id} 出库",
    )
    session.add(tx)

    log.info("库存扣减: %s -%d, 剩余 %d", sku.sku_code, order.quantity, sku.quantity)


async def _return_stock(session, order: Order):
    """退回库存（退款/取消时调用）。"""
    if not order.sku_id or order.quantity <= 0:
        return

    sku = await session.get(SkuInventory, order.sku_id)
    if not sku:
        return

    # 更新 SKU 库存
    sku.quantity += order.quantity
    if sku.reserved_qty >= order.quantity:
        sku.reserved_qty -= order.quantity
    else:
        sku.reserved_qty = 0
    sku.available_qty = sku.quantity - sku.reserved_qty

    # 更新状态
    if sku.quantity > 0 and sku.available_qty > sku.min_stock:
        sku.status = "active"

    # 记录流水
    unit_cost = order.cost_amount // order.quantity if order.quantity > 0 else 0
    tx = InventoryTransaction(
        sku_id=sku.id,
        sku_code=sku.sku_code,
        tx_type=InventoryTransactionType.RETURN.value,
        tx_direction="in",
        quantity_change=order.quantity,
        unit_price=unit_cost,
        total_amount=order.cost_amount,
        order_id=order.id,
        balance_after=sku.quantity,
        remark=f"订单 {order.platform_order_id} 退货/取消",
    )
    session.add(tx)

    log.info("库存退回: %s +%d, 当前 %d", sku.sku_code, order.quantity, sku.quantity)


async def list_orders(
    *,
    platform: str = "",
    status: str = "",
    sku_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Order], int]:
    """订单列表。"""
    async with SessionLocal() as session:
        query = select(Order)
        conditions = []

        if platform:
            conditions.append(Order.platform == platform)
        if status:
            conditions.append(Order.status == status)
        if sku_id:
            conditions.append(Order.sku_id == sku_id)

        if conditions:
            query = query.where(and_(*conditions))

        total = (await session.execute(
            select(func.count(Order.id)).select_from(query.subquery())
        )).scalar() or 0

        query = query.order_by(Order.created_at.desc()).offset(offset).limit(limit)
        orders = (await session.execute(query)).scalars().all()

        return list(orders), total


# ================================================================
# 发货管理
# ================================================================

async def ship_order(
    order_id: int,
    *,
    tracking_number: str,
    tracking_company: str = "",
    remark: str = "",
) -> Optional[Order]:
    """订单发货：录入物流信息并更新状态为已发货。

    Args:
        order_id: 订单 ID
        tracking_number: 物流单号
        tracking_company: 物流公司（如：顺丰、圆通、中通...）
        remark: 备注

    Returns:
        更新后的订单对象，不存在返回 None
    """
    async with SessionLocal() as session:
        order = await session.get(Order, order_id)
        if not order:
            return None

        # 只有 PAID 状态的订单才能发货
        if order.status not in (OrderStatus.PAID, OrderStatus.PENDING):
            log.warning("订单 %s 当前状态为 %s，无法发货",
                        order.platform_order_id, order.status.value)
            # 不报错，直接返回（允许重复操作）
            if order.status == OrderStatus.SHIPPED:
                return order
            return None

        # 如果是 PENDING 状态，先扣库存再发货
        if order.status == OrderStatus.PENDING:
            await _deduct_stock(session, order)
            order.paid_at = datetime.now(timezone.utc)

        # 录入物流信息
        order.tracking_number = tracking_number
        order.tracking_company = tracking_company
        order.status = OrderStatus.SHIPPED
        order.shipped_at = datetime.now(timezone.utc)
        if remark:
            order.remark = remark

        # 发货时：预留库存转为已出库
        if order.sku_id:
            sku = await session.get(SkuInventory, order.sku_id)
            if sku:
                sku.reserved_qty = max(0, sku.reserved_qty - order.quantity)
                sku.available_qty = sku.quantity - sku.reserved_qty

        await session.commit()
        await session.refresh(order)

        log.info("订单 %s 已发货：%s %s",
                 order.platform_order_id, tracking_company, tracking_number)
        return order


async def batch_ship_orders(shipments: list[dict]) -> dict:
    """批量发货。

    Args:
        shipments: [{"order_id": 1, "tracking_number": "SF123", "tracking_company": "顺丰"}, ...]

    Returns:
        {"success": True, "shipped": n, "failed": n, "errors": [...]}
    """
    shipped = 0
    failed = 0
    errors = []

    for item in shipments:
        try:
            order_id = item.get("order_id")
            tracking_number = item.get("tracking_number", "")
            tracking_company = item.get("tracking_company", "")
            if not order_id or not tracking_number:
                failed += 1
                errors.append(f"缺少参数: {item}")
                continue
            result = await ship_order(
                order_id=order_id,
                tracking_number=tracking_number,
                tracking_company=tracking_company,
                remark=item.get("remark", ""),
            )
            if result:
                shipped += 1
            else:
                failed += 1
                errors.append(f"订单 {order_id} 发货失败")
        except Exception as e:
            failed += 1
            errors.append(f"订单 {item.get('order_id')}: {str(e)}")

    return {
        "success": True,
        "shipped": shipped,
        "failed": failed,
        "errors": errors,
    }


# ================================================================
# 订单统计（经营级指标）
# ================================================================

async def get_order_stats(days: int = 30) -> dict:
    """获取订单统计数据（经营级指标）。

    Returns:
        {
            total_orders: 总订单数,
            total_revenue: 总销售额（分）,
            total_profit: 总毛利（分）,
            total_quantity: 总销量,
            avg_order_value: 客单价（分）,
            profit_rate: 毛利率,
            by_status: {status: count},
            refund_rate: 退款率,
            sku_rank: [...],  # SKU 销量排行
        }
    """
    async with SessionLocal() as session:
        from datetime import timedelta
        since = datetime.now(timezone.utc) - timedelta(days=days)

        # 基础统计
        total_orders = (await session.execute(
            select(func.count(Order.id)).where(Order.created_at >= since)
        )).scalar() or 0

        # 有效订单（已付款及以上）
        valid_statuses = [OrderStatus.PAID.value, OrderStatus.SHIPPED.value, OrderStatus.DELIVERED.value]
        valid_cond = and_(Order.created_at >= since, Order.status.in_(valid_statuses))

        valid_count = (await session.execute(
            select(func.count(Order.id)).where(valid_cond)
        )).scalar() or 0

        total_revenue = (await session.execute(
            select(func.coalesce(func.sum(Order.amount), 0)).where(valid_cond)
        )).scalar() or 0

        total_cost = (await session.execute(
            select(func.coalesce(func.sum(Order.cost_amount), 0)).where(valid_cond)
        )).scalar() or 0

        total_quantity = (await session.execute(
            select(func.coalesce(func.sum(Order.quantity), 0)).where(valid_cond)
        )).scalar() or 0

        total_profit = total_revenue - total_cost
        profit_rate = round(total_profit / total_revenue, 4) if total_revenue > 0 else 0
        avg_order_value = round(total_revenue / valid_count, 0) if valid_count > 0 else 0

        # 按状态分布
        by_status_rows = (await session.execute(
            select(Order.status, func.count(Order.id))
            .where(Order.created_at >= since)
            .group_by(Order.status)
        )).all()
        by_status = {row[0].value if hasattr(row[0], 'value') else str(row[0]): row[1] for row in by_status_rows}

        # 退款率
        refund_count = by_status.get("refunded", 0) + by_status.get("cancelled", 0)
        refund_rate = round(refund_count / total_orders, 4) if total_orders > 0 else 0

        # SKU 销量排行（Top 10）
        sku_rank_rows = (await session.execute(
            select(
                Order.sku_id,
                func.sum(Order.quantity).label("qty"),
                func.sum(Order.amount).label("revenue"),
            )
            .where(
                Order.created_at >= since,
                Order.status.in_(valid_statuses),
                Order.sku_id.isnot(None),
            )
            .group_by(Order.sku_id)
            .order_by(func.sum(Order.quantity).desc())
            .limit(10)
        )).all()

        sku_rank = []
        for row in sku_rank_rows:
            sku = await session.get(SkuInventory, row.sku_id)
            sku_rank.append({
                "sku_id": row.sku_id,
                "sku_code": sku.sku_code if sku else "",
                "sku_name": sku.name if sku else "",
                "quantity": row.qty or 0,
                "revenue": row.revenue or 0,
            })

        return {
            "period_days": days,
            "total_orders": total_orders,
            "valid_orders": valid_count,
            "total_revenue_cents": total_revenue,
            "total_revenue_yuan": round(total_revenue / 100, 2),
            "total_cost_cents": total_cost,
            "total_cost_yuan": round(total_cost / 100, 2),
            "total_profit_cents": total_profit,
            "total_profit_yuan": round(total_profit / 100, 2),
            "total_quantity": total_quantity,
            "avg_order_value_cents": int(avg_order_value),
            "avg_order_value_yuan": round(avg_order_value / 100, 2),
            "profit_rate": profit_rate,
            "profit_rate_pct": round(profit_rate * 100, 2),
            "by_status": by_status,
            "refund_rate": refund_rate,
            "refund_rate_pct": round(refund_rate * 100, 2),
            "sku_rank": sku_rank,
        }


# ================================================================
# 闲鱼订单同步 → 入库
# ================================================================

async def sync_xianyu_orders_to_db(account_id: str = "default") -> dict:
    """同步闲鱼订单并入库。

    1. 调用 xianyu_adapter.sync_orders 抓取订单
    2. 去重（按 platform_order_id）
    3. 新订单入库 + 自动扣减库存
    4. 状态变更的订单更新状态

    Returns:
        {success, new_count, updated_count, total_count, orders: [...]}
    """
    from empire.arbitrage.xianyu_adapter import sync_orders

    log.info("开始同步闲鱼订单...")
    result = await sync_orders(account_id=account_id)

    if not result.get("success"):
        return {"success": False, "error": result.get("error", "同步失败")}

    orders_data = result.get("orders", [])
    new_count = 0
    updated_count = 0

    for order_data in orders_data:
        platform_order_id = order_data.get("order_id", "") or order_data.get("id", "")
        if not platform_order_id:
            # 用标题 + 买家 + 价格生成一个伪 ID
            platform_order_id = f"XY-{order_data.get('title', '')[:20]}-{order_data.get('buyer', '')[:10]}-{order_data.get('price', 0)}"

        # 检查是否已存在
        existing = await get_order_by_platform_id(platform_order_id, platform="xianyu")

        mapped_status = order_data.get("mapped_status", "pending")
        try:
            status_enum = OrderStatus(mapped_status)
        except ValueError:
            status_enum = OrderStatus.PENDING

        price_yuan = order_data.get("price", 0)
        amount_cents = int(price_yuan * 100)

        if existing:
            # 更新状态（如果变了）
            if existing.status != status_enum:
                await update_order_status(existing.id, status_enum)
                updated_count += 1
        else:
            # 新订单
            try:
                await create_order(
                    platform_order_id=platform_order_id,
                    platform="xianyu",
                    amount=amount_cents,
                    quantity=1,
                    buyer_nick=order_data.get("buyer", ""),
                    status=status_enum,
                    extra={
                        "title": order_data.get("title", ""),
                        "raw_status": order_data.get("status", ""),
                        "time": order_data.get("time", ""),
                    },
                )
                new_count += 1
            except ValueError:
                # 可能是并发导致的重复，忽略
                pass

    log.info("闲鱼订单同步完成：新增 %d, 更新 %d, 共 %d",
             new_count, updated_count, len(orders_data))

    return {
        "success": True,
        "new_count": new_count,
        "updated_count": updated_count,
        "total_count": len(orders_data),
        "synced_at": datetime.now(timezone.utc).isoformat(),
    }
