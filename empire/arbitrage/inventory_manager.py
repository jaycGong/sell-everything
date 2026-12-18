"""V4.0 库存管理 — SKU 进销存与清仓止损。

功能:
  1. SKU 库存管理（入库/出库/调整/盘点）
  2. 加权平均成本计算
  3. 库存预警（低库存/缺货）
  4. 动态定价与清仓止损（21天降价/35天清仓）
  5. 库存流水记录

数据模型: empire.common.db.SkuInventory + InventoryTransaction
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone, timedelta
from typing import Any

from sqlalchemy import select, func

from empire.common.db import (
    SessionLocal,
    SkuInventory,
    InventoryTransaction,
    InventoryTransactionType,
    Order,
    OrderStatus,
    Listing,
)

log = logging.getLogger("empire.arbitrage.inventory")


# ================================================================
# SKU 管理
# ================================================================

async def create_sku(
    sku_code: str,
    name: str,
    *,
    product_id: int | None = None,
    category: str = "",
    specs: dict | None = None,
    cost_price: int = 0,
    selling_price: int = 0,
    min_selling_price: int = 0,
    quantity: int = 0,
    supplier: str = "",
    supplier_url: str = "",
    min_stock: int = 5,
    max_stock: int = 100,
) -> SkuInventory:
    """创建新 SKU。

    Args:
        sku_code: SKU 编码（唯一）
        name: SKU 名称
        product_id: 关联产品 ID
        category: 品类
        specs: 规格字典
        cost_price: 单位采购成本（分）
        selling_price: 建议售价（分）
        min_selling_price: 最低售价（分）
        quantity: 初始库存
        supplier: 供应商
        supplier_url: 供应商链接
        min_stock: 最低库存预警
        max_stock: 最高库存上限

    Returns:
        SkuInventory 对象
    """
    async with SessionLocal() as session:
        # 检查是否已存在
        existing = await session.execute(
            select(SkuInventory).where(SkuInventory.sku_code == sku_code)
        )
        if existing.scalars().first():
            raise ValueError(f"SKU 编码已存在: {sku_code}")

        # 计算最低售价（成本的 1.3 倍作为默认止损线）
        if min_selling_price == 0 and cost_price > 0:
            min_selling_price = int(cost_price * 1.3)  # 30% 毛利底线

        sku = SkuInventory(
            sku_code=sku_code,
            product_id=product_id,
            name=name,
            category=category,
            specs=specs or {},
            quantity=0,
            reserved_qty=0,
            available_qty=0,
            cost_price=cost_price,
            avg_cost_price=cost_price,
            selling_price=selling_price,
            min_selling_price=min_selling_price,
            supplier=supplier,
            supplier_url=supplier_url,
            min_stock=min_stock,
            max_stock=max_stock,
            status="out_of_stock" if quantity == 0 else "active",
        )
        session.add(sku)
        await session.flush()

        # 如果有初始库存，创建入库流水
        if quantity > 0:
            tx = InventoryTransaction(
                sku_id=sku.id,
                sku_code=sku_code,
                tx_type=InventoryTransactionType.INIT.value,
                tx_direction="in",
                quantity_change=quantity,
                unit_price=cost_price,
                total_amount=cost_price * quantity,
                balance_after=quantity,
                remark="初始库存",
            )
            session.add(tx)

            sku.quantity = quantity
            sku.available_qty = quantity
            sku.status = "active"
            sku.avg_cost_price = cost_price

        await session.commit()
        await session.refresh(sku)

        log.info("创建 SKU: %s (%s), 初始库存: %d", sku_code, name, quantity)
        return sku


async def get_sku(sku_code: str) -> SkuInventory | None:
    """获取 SKU 信息。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(SkuInventory).where(SkuInventory.sku_code == sku_code)
        )
        return result.scalars().first()


async def update_sku(
    sku_code: str,
    *,
    name: str | None = None,
    selling_price: int | None = None,
    min_selling_price: int | None = None,
    cost_price: int | None = None,
    status: str | None = None,
    min_stock: int | None = None,
    max_stock: int | None = None,
    supplier: str | None = None,
    supplier_url: str | None = None,
    specs: dict | None = None,
    category: str | None = None,
) -> SkuInventory | None:
    """更新 SKU 信息。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(SkuInventory).where(SkuInventory.sku_code == sku_code)
        )
        sku = result.scalars().first()
        if not sku:
            return None

        if name is not None:
            sku.name = name
        if selling_price is not None:
            sku.selling_price = selling_price
        if min_selling_price is not None:
            sku.min_selling_price = min_selling_price
        if cost_price is not None:
            sku.cost_price = cost_price
        if status is not None:
            sku.status = status
            if status == "clearance":
                sku.is_clearance = True
        if min_stock is not None:
            sku.min_stock = min_stock
        if max_stock is not None:
            sku.max_stock = max_stock
        if supplier is not None:
            sku.supplier = supplier
        if supplier_url is not None:
            sku.supplier_url = supplier_url
        if specs is not None:
            sku.specs = specs
        if category is not None:
            sku.category = category

        await session.commit()
        await session.refresh(sku)

        log.info("更新 SKU: %s", sku_code)
        return sku


async def list_skus(
    *,
    category: str = "",
    status: str = "",
    low_stock_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[SkuInventory], int]:
    """列出 SKU 列表。"""
    async with SessionLocal() as session:
        query = select(SkuInventory)

        if category:
            query = query.where(SkuInventory.category == category)
        if status:
            query = query.where(SkuInventory.status == status)
        if low_stock_only:
            query = query.where(SkuInventory.available_qty <= SkuInventory.min_stock)

        # 总数
        count_query = select(func.count()).select_from(query.subquery())
        total = await session.scalar(count_query) or 0

        # 分页
        query = query.order_by(SkuInventory.updated_at.desc()).limit(limit).offset(offset)
        result = await session.execute(query)
        skus = result.scalars().all()

        return list(skus), total


# ================================================================
# 库存变动
# ================================================================

async def stock_in(
    sku_code: str,
    quantity: int,
    unit_price: int,
    *,
    tx_type: str = "purchase",
    supplier: str = "",
    remark: str = "",
) -> dict:
    """入库操作（采购/退货/初始化）。

    Args:
        sku_code: SKU 编码
        quantity: 入库数量
        unit_price: 单价（分）
        tx_type: 交易类型 purchase|return|adjustment|init
        supplier: 供应商
        remark: 备注

    Returns:
        {"success": bool, "sku_code": str, "quantity_before": int, "quantity_after": int, "tx_id": int}
    """
    if quantity <= 0:
        return {"success": False, "error": "入库数量必须大于 0"}

    async with SessionLocal() as session:
        sku = await session.execute(
            select(SkuInventory).where(SkuInventory.sku_code == sku_code).with_for_update()
        )
        sku = sku.scalars().first()
        if not sku:
            return {"success": False, "error": f"SKU 不存在: {sku_code}"}

        qty_before = sku.quantity

        # 更新库存
        sku.quantity += quantity
        sku.available_qty += quantity

        # 更新加权平均成本
        if sku.quantity > 0 and tx_type in ("purchase", "init"):
            total_cost_before = sku.avg_cost_price * qty_before
            total_cost_new = unit_price * quantity
            sku.avg_cost_price = (total_cost_before + total_cost_new) // sku.quantity

        # 更新状态
        if sku.quantity > sku.min_stock:
            sku.status = "active"
        elif sku.quantity > 0:
            sku.status = "low_stock"

        if tx_type == "purchase":
            sku.last_purchase_at = datetime.now(timezone.utc)

        # 记录流水
        tx = InventoryTransaction(
            sku_id=sku.id,
            sku_code=sku_code,
            tx_type=tx_type,
            tx_direction="in",
            quantity_change=quantity,
            unit_price=unit_price,
            total_amount=unit_price * quantity,
            supplier=supplier,
            balance_after=sku.quantity,
            remark=remark,
        )
        session.add(tx)

        await session.commit()

        log.info("入库: %s +%d (单价: %d 分), 库存: %d -> %d",
                 sku_code, quantity, unit_price, qty_before, sku.quantity)

        return {
            "success": True,
            "sku_code": sku_code,
            "quantity_before": qty_before,
            "quantity_after": sku.quantity,
            "tx_id": tx.id,
        }


async def stock_out(
    sku_code: str,
    quantity: int,
    unit_price: int = 0,
    *,
    tx_type: str = "sale",
    order_id: int | None = None,
    listing_id: str = "",
    remark: str = "",
) -> dict:
    """出库操作（销售/损耗/调整）。

    Args:
        sku_code: SKU 编码
        quantity: 出库数量
        unit_price: 售价（分），销售时填
        tx_type: 交易类型 sale|lost|adjustment
        order_id: 关联订单 ID
        listing_id: 关联商品链接 ID
        remark: 备注

    Returns:
        {"success": bool, "sku_code": str, "quantity_before": int, "quantity_after": int, "tx_id": int}
    """
    if quantity <= 0:
        return {"success": False, "error": "出库数量必须大于 0"}

    async with SessionLocal() as session:
        sku = await session.execute(
            select(SkuInventory).where(SkuInventory.sku_code == sku_code).with_for_update()
        )
        sku = sku.scalars().first()
        if not sku:
            return {"success": False, "error": f"SKU 不存在: {sku_code}"}

        qty_before = sku.quantity

        # 检查库存
        if sku.available_qty < quantity:
            return {
                "success": False,
                "error": f"库存不足，可用: {sku.available_qty}, 需要: {quantity}",
            }

        # 更新库存
        sku.quantity -= quantity
        sku.available_qty -= quantity

        # 更新状态
        if sku.quantity == 0:
            sku.status = "out_of_stock"
        elif sku.quantity <= sku.min_stock:
            sku.status = "low_stock"

        # 记录流水
        tx = InventoryTransaction(
            sku_id=sku.id,
            sku_code=sku_code,
            tx_type=tx_type,
            tx_direction="out",
            quantity_change=-quantity,
            unit_price=unit_price,
            total_amount=unit_price * quantity,
            order_id=order_id,
            listing_id=listing_id,
            balance_after=sku.quantity,
            remark=remark,
        )
        session.add(tx)

        await session.commit()

        log.info("出库: %s -%d (售价: %d 分), 库存: %d -> %d",
                 sku_code, quantity, unit_price, qty_before, sku.quantity)

        return {
            "success": True,
            "sku_code": sku_code,
            "quantity_before": qty_before,
            "quantity_after": sku.quantity,
            "tx_id": tx.id,
        }


# ================================================================
# 动态定价 & 清仓止损
# ================================================================

async def check_clearance_eligible(sku_code: str) -> dict:
    """检查 SKU 是否符合清仓条件。

    规则:
    - 在库超 21 天 → 自动降价 10%
    - 超 35 天 → 标记清仓
    - 库存 > 0 且 listed_at 存在
    """
    sku = await get_sku(sku_code)
    if not sku:
        return {"eligible": False, "reason": "SKU 不存在"}

    if sku.quantity <= 0:
        return {"eligible": False, "reason": "无库存"}

    if not sku.listed_at:
        return {"eligible": False, "reason": "未设置上架时间"}

    days_listed = (datetime.now(timezone.utc) - sku.listed_at).days

    result = {
        "sku_code": sku_code,
        "days_listed": days_listed,
        "current_price": sku.selling_price,
        "cost_price": sku.cost_price,
        "quantity": sku.quantity,
        "price_cut_count": sku.price_cut_count,
        "is_clearance": sku.is_clearance,
    }

    if days_listed >= 35:
        result.update({
            "eligible": True,
            "action": "clearance",
            "reason": f"上架 {days_listed} 天，超过 35 天清仓线",
            "suggested_price": max(sku.min_selling_price, int(sku.selling_price * 0.7)),
        })
    elif days_listed >= 21 and sku.price_cut_count < 3:
        result.update({
            "eligible": True,
            "action": "price_cut",
            "reason": f"上架 {days_listed} 天，超过 21 天降价线",
            "suggested_price": max(sku.min_selling_price, int(sku.selling_price * 0.9)),
        })
    else:
        result.update({
            "eligible": False,
            "action": "none",
            "reason": f"上架 {days_listed} 天，未达清仓条件",
        })

    return result


async def apply_price_cut(sku_code: str, *, reason: str = "") -> dict:
    """执行降价操作（10%）。"""
    check = await check_clearance_eligible(sku_code)
    if not check.get("eligible") or check.get("action") != "price_cut":
        return {"success": False, "error": check.get("reason", "不符合降价条件")}

    new_price = check["suggested_price"]

    async with SessionLocal() as session:
        sku = await session.execute(
            select(SkuInventory).where(SkuInventory.sku_code == sku_code)
        )
        sku = sku.scalars().first()
        if not sku:
            return {"success": False, "error": "SKU 不存在"}

        old_price = sku.selling_price
        sku.selling_price = new_price
        sku.price_cut_count += 1
        sku.last_price_adjust_at = datetime.now(timezone.utc)

        await session.commit()

        log.info("SKU %s 降价: %d -> %d 分 (第 %d 次降价)",
                 sku_code, old_price, new_price, sku.price_cut_count)

        # 同步更新闲鱼 listing 价格
        # TODO: 实际调用闲鱼适配器更新价格

        return {
            "success": True,
            "sku_code": sku_code,
            "old_price": old_price,
            "new_price": new_price,
            "price_cut_count": sku.price_cut_count,
            "reason": reason or check.get("reason", ""),
        }


async def mark_clearance(sku_code: str, *, reason: str = "") -> dict:
    """标记为清仓状态。"""
    async with SessionLocal() as session:
        sku = await session.execute(
            select(SkuInventory).where(SkuInventory.sku_code == sku_code)
        )
        sku = sku.scalars().first()
        if not sku:
            return {"success": False, "error": "SKU 不存在"}

        sku.is_clearance = True
        sku.selling_price = max(sku.min_selling_price, int(sku.selling_price * 0.7))

        await session.commit()

        log.info("SKU %s 标记为清仓状态，价格调整为 %d 分", sku_code, sku.selling_price)

        return {
            "success": True,
            "sku_code": sku_code,
            "clearance_price": sku.selling_price,
            "reason": reason,
        }


async def run_clearance_check() -> dict:
    """批量检查所有有库存的 SKU，执行清仓策略。

    由定时任务调用。
    """
    async with SessionLocal() as session:
        result = await session.execute(
            select(SkuInventory).where(
                SkuInventory.quantity > 0,
                SkuInventory.status == "active",
                SkuInventory.listed_at.isnot(None),
            )
        )
        skus = result.scalars().all()

    stats = {"checked": len(skus), "price_cut": 0, "clearance": 0, "skipped": 0}
    actions = []

    for sku in skus:
        check = await check_clearance_eligible(sku.sku_code)
        if not check.get("eligible"):
            stats["skipped"] += 1
            continue

        if check["action"] == "price_cut":
            result = await apply_price_cut(sku.sku_code, reason=check["reason"])
            if result["success"]:
                stats["price_cut"] += 1
                actions.append(result)
        elif check["action"] == "clearance":
            result = await mark_clearance(sku.sku_code, reason=check["reason"])
            if result["success"]:
                stats["clearance"] += 1
                actions.append(result)

    log.info("清仓检查完成: 检查 %d 个 SKU, 降价 %d, 清仓 %d, 跳过 %d",
             stats["checked"], stats["price_cut"], stats["clearance"], stats["skipped"])

    return {"success": True, "stats": stats, "actions": actions}


# ================================================================
# 库存统计
# ================================================================

async def get_inventory_stats() -> dict:
    """获取库存总览统计。"""
    async with SessionLocal() as session:
        total_skus = await session.scalar(select(func.count(SkuInventory.id))) or 0
        total_quantity = await session.scalar(select(func.coalesce(func.sum(SkuInventory.quantity), 0))) or 0
        total_value = await session.scalar(
            select(func.coalesce(func.sum(SkuInventory.quantity * SkuInventory.avg_cost_price), 0))
        ) or 0

        low_stock = await session.scalar(
            select(func.count(SkuInventory.id)).where(
                SkuInventory.available_qty > 0,
                SkuInventory.available_qty <= SkuInventory.min_stock,
            )
        ) or 0
        out_of_stock = await session.scalar(
            select(func.count(SkuInventory.id)).where(SkuInventory.quantity == 0)
        ) or 0
        clearance = await session.scalar(
            select(func.count(SkuInventory.id)).where(SkuInventory.is_clearance == True)
        ) or 0

        # 低周转 SKU（上架超 21 天）
        from datetime import datetime, timezone, timedelta
        threshold = datetime.now(timezone.utc) - timedelta(days=21)
        slow_turnover = await session.scalar(
            select(func.count(SkuInventory.id)).where(
                SkuInventory.quantity > 0,
                SkuInventory.listed_at < threshold,
            )
        ) or 0

    return {
        "total_skus": total_skus,
        "total_quantity": total_quantity,
        "total_value_cents": total_value,
        "total_value_yuan": round(total_value / 100, 2),
        "low_stock": low_stock,
        "out_of_stock": out_of_stock,
        "clearance": clearance,
        "slow_turnover": slow_turnover,
    }


async def get_transaction_history(
    sku_code: str = "",
    *,
    tx_type: str = "",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[InventoryTransaction], int]:
    """获取库存流水记录。"""
    async with SessionLocal() as session:
        query = select(InventoryTransaction)

        if sku_code:
            query = query.where(InventoryTransaction.sku_code == sku_code)
        if tx_type:
            query = query.where(InventoryTransaction.tx_type == tx_type)

        count_query = select(func.count()).select_from(query.subquery())
        total = await session.scalar(count_query) or 0

        query = query.order_by(InventoryTransaction.created_at.desc()).limit(limit).offset(offset)
        result = await session.execute(query)
        txs = result.scalars().all()

        return list(txs), total
