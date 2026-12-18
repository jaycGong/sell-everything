"""
V4.0 选品套利引擎 — 实物商品选品决策核心

功能:
  1. 毛利判定：毛利率门限 + 最低单位毛利
  2. 周转估算：基于价格/热度/历史销量估算周转天数
  3. 试错上限：单款商品最大投入成本 + 最大库存数量
  4. 选品评分：综合毛利+周转+风险的选品打分
  5. 采购建议：根据评分给出采购数量建议

设计原则:
  - 保守优先：宁可错过，不可错买
  - 数据驱动：所有决策基于真实价格和历史数据
  - 小步试错：首批小批量验证，跑通后再加量
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlalchemy import select, func

from empire.common.db import (
    SessionLocal,
    SkuInventory,
    Order,
    OrderStatus,
    InventoryTransaction,
)

log = logging.getLogger(__name__)


# ================================================================
# 配置常量
# ================================================================

@dataclass
class ArbitrageConfig:
    """选品套利配置参数。"""
    # 毛利门限
    min_profit_rate: float = 0.30  # 最低毛利率 30%
    min_unit_profit_cents: int = 1500  # 最低单位毛利 15元

    # 周转目标
    target_turnover_days: int = 14  # 目标周转天数 14天
    max_turnover_days: int = 30  # 最大可接受周转天数 30天

    # 试错上限
    max_cost_per_sku_cents: int = 50000  # 单款最大投入 500元
    max_quantity_per_sku: int = 20  # 单款最大数量 20件
    min_first_batch_qty: int = 2  # 首批最小采购量
    max_first_batch_qty: int = 5  # 首批最大采购量

    # 清仓规则
    clearance_day_1: int = 21  # 第一次降价天数
    clearance_day_2: int = 35  # 清仓天数
    clearance_discount_1: float = 0.90  # 第一次降价 10%
    clearance_discount_final: float = 0.70  # 最终清仓 7折
    min_clearance_profit_rate: float = 0.10  # 清仓最低毛利率 10%

    # 评分权重
    profit_weight: float = 0.45
    turnover_weight: float = 0.35
    risk_weight: float = 0.20


DEFAULT_CONFIG = ArbitrageConfig()


# ================================================================
# 毛利判定
# ================================================================

async def check_profitability(
    cost_price_cents: int,
    selling_price_cents: int,
    config: ArbitrageConfig = DEFAULT_CONFIG,
) -> dict:
    """检查商品是否满足毛利要求。

    Args:
        cost_price_cents: 采购成本价（分）
        selling_price_cents: 预计售价（分）
        config: 选品配置

    Returns:
        {
            passed: bool,
            profit_rate: float,  # 毛利率
            unit_profit_cents: int,  # 单位毛利（分）
            unit_profit_yuan: float,  # 单位毛利（元）
            reason: str,  # 不通过原因
            min_required_profit_rate: float,
            min_required_unit_profit_cents: int,
        }
    """
    if cost_price_cents <= 0:
        return {
            "passed": False,
            "profit_rate": 0,
            "unit_profit_cents": 0,
            "unit_profit_yuan": 0,
            "reason": "成本价必须大于0",
            "min_required_profit_rate": config.min_profit_rate,
            "min_required_unit_profit_cents": config.min_unit_profit_cents,
        }

    unit_profit = selling_price_cents - cost_price_cents
    profit_rate = unit_profit / selling_price_cents if selling_price_cents > 0 else 0

    passed_rate = profit_rate >= config.min_profit_rate
    passed_unit = unit_profit >= config.min_unit_profit_cents
    passed = passed_rate and passed_unit

    reasons = []
    if not passed_rate:
        reasons.append(f"毛利率 {profit_rate*100:.1f}% 低于门限 {config.min_profit_rate*100:.0f}%")
    if not passed_unit:
        reasons.append(f"单位毛利 {unit_profit/100:.1f}元 低于门限 {config.min_unit_profit_cents/100:.0f}元")

    return {
        "passed": passed,
        "profit_rate": round(profit_rate, 4),
        "profit_rate_pct": round(profit_rate * 100, 2),
        "unit_profit_cents": unit_profit,
        "unit_profit_yuan": round(unit_profit / 100, 2),
        "reason": "; ".join(reasons) if reasons else "毛利达标",
        "min_required_profit_rate": config.min_profit_rate,
        "min_required_unit_profit_cents": config.min_unit_profit_cents,
        "cost_price_cents": cost_price_cents,
        "selling_price_cents": selling_price_cents,
    }


# ================================================================
# 周转估算
# ================================================================

async def estimate_turnover(
    sku_code: str | None = None,
    category: str = "",
    selling_price_cents: int = 0,
    market_demand_score: float = 0.5,  # 0-1，市场需求热度
    config: ArbitrageConfig = DEFAULT_CONFIG,
) -> dict:
    """估算商品周转天数。

    周转估算逻辑:
    1. 有历史销售数据的 SKU：基于历史销量计算
    2. 新品：基于品类均价、价格竞争力、市场热度估算

    Args:
        sku_code: SKU 编码（有历史数据时用）
        category: 品类
        selling_price_cents: 售价（分）
        market_demand_score: 市场需求热度（0-1）
        config: 选品配置

    Returns:
        {
            estimated_days: int,  # 估算周转天数
            confidence: float,  # 估算置信度（0-1）
            method: str,  # 估算方法：historical / estimated
            daily_sales_est: float,  # 估算日销量
            factors: {...},  # 影响因子明细
        }
    """
    factors = {}

    # 方法1：有历史数据，基于历史销量计算
    if sku_code:
        historical = await _calc_historical_turnover(sku_code)
        if historical and historical.get("daily_sales", 0) > 0:
            daily_sales = historical["daily_sales"]
            avg_stock = historical.get("avg_stock", 0)
            estimated_days = round(avg_stock / daily_sales) if daily_sales > 0 else 999
            return {
                "estimated_days": min(estimated_days, 999),
                "confidence": 0.8,
                "method": "historical",
                "daily_sales_est": round(daily_sales, 2),
                "avg_stock": avg_stock,
                "total_sold": historical.get("total_sold", 0),
                "factors": historical.get("factors", {}),
            }

    # 方法2：新品估算
    # 基准周转天数：30天
    base_days = 30
    factors["base_days"] = base_days

    # 价格因子：价格越低周转越快
    price_yuan = selling_price_cents / 100
    if price_yuan <= 0:
        price_factor = 1.0
    elif price_yuan < 30:
        price_factor = 0.6  # 低价品周转快
    elif price_yuan < 100:
        price_factor = 0.8
    elif price_yuan < 300:
        price_factor = 1.0
    elif price_yuan < 1000:
        price_factor = 1.3
    else:
        price_factor = 1.8  # 高价品周转慢
    factors["price_factor"] = price_factor

    # 市场需求因子：热度越高周转越快
    demand_score = max(0.0, min(1.0, market_demand_score))
    # 0.0 → 1.5倍，0.5 → 1.0倍，1.0 → 0.5倍
    demand_factor = 1.5 - demand_score
    factors["demand_factor"] = demand_factor

    # 品类因子（简化版，后续可接入品类图谱）
    category_factor = 1.0
    category_lower = category.lower()
    fast_categories = ["beauty", "digital", "accessory", "daily", "beauty_health"]
    slow_categories = ["luxury", "furniture", "large_appliance"]
    if any(cat in category_lower for cat in fast_categories):
        category_factor = 0.8
    elif any(cat in category_lower for cat in slow_categories):
        category_factor = 1.4
    factors["category_factor"] = category_factor

    estimated_days = round(base_days * price_factor * demand_factor * category_factor)
    estimated_days = max(3, min(estimated_days, 180))  # 限制在 3-180 天

    # 日销量估算（假设库存10件）
    daily_sales_est = round(10 / estimated_days, 3) if estimated_days > 0 else 0

    # 置信度：新品估算置信度较低
    confidence = 0.4

    return {
        "estimated_days": estimated_days,
        "confidence": confidence,
        "method": "estimated",
        "daily_sales_est": daily_sales_est,
        "target_days": config.target_turnover_days,
        "max_acceptable_days": config.max_turnover_days,
        "within_target": estimated_days <= config.target_turnover_days,
        "within_max": estimated_days <= config.max_turnover_days,
        "factors": factors,
    }


async def _calc_historical_turnover(sku_code: str) -> dict | None:
    """基于历史销售数据计算周转。"""
    async with SessionLocal() as session:
        # 获取 SKU
        sku_result = await session.execute(
            select(SkuInventory).where(SkuInventory.sku_code == sku_code)
        )
        sku = sku_result.scalars().first()
        if not sku:
            return None

        # 计算近30天销量
        thirty_days_ago = datetime.now(timezone.utc) - timedelta(days=30)
        valid_statuses = [
            OrderStatus.PAID.value,
            OrderStatus.SHIPPED.value,
            OrderStatus.DELIVERED.value,
        ]

        sales_result = await session.execute(
            select(func.coalesce(func.sum(Order.quantity), 0)).where(
                Order.sku_id == sku.id,
                Order.created_at >= thirty_days_ago,
                Order.status.in_(valid_statuses),
            )
        )
        total_sold = sales_result.scalar() or 0

        if total_sold <= 0:
            return None

        daily_sales = total_sold / 30

        # 平均库存（简化：用当前库存近似）
        avg_stock = sku.quantity + total_sold  # 当前库存 + 已售出 = 近似初始库存

        return {
            "daily_sales": daily_sales,
            "avg_stock": avg_stock,
            "total_sold": total_sold,
            "factors": {
                "period_days": 30,
                "total_sold_30d": total_sold,
            },
        }


# ================================================================
# 试错上限检查
# ================================================================

async def check_trial_limit(
    cost_price_cents: int,
    proposed_quantity: int,
    sku_code: str | None = None,
    config: ArbitrageConfig = DEFAULT_CONFIG,
) -> dict:
    """检查是否超过试错上限。

    Args:
        cost_price_cents: 单位成本（分）
        proposed_quantity: 拟采购数量
        sku_code: SKU 编码（用于检查已有库存）
        config: 选品配置

    Returns:
        {
            passed: bool,
            total_cost_cents: int,
            total_cost_yuan: float,
            total_quantity: int,
            max_cost_cents: int,
            max_quantity: int,
            reason: str,
            suggested_quantity: int,  # 建议采购量
        }
    """
    existing_quantity = 0
    existing_cost = 0

    # 如果 SKU 已存在，加上现有库存
    if sku_code:
        async with SessionLocal() as session:
            sku_result = await session.execute(
                select(SkuInventory).where(SkuInventory.sku_code == sku_code)
            )
            sku = sku_result.scalars().first()
            if sku:
                existing_quantity = sku.quantity
                existing_cost = sku.quantity * sku.avg_cost_price

    total_quantity = existing_quantity + proposed_quantity
    total_cost = existing_cost + proposed_quantity * cost_price_cents

    # 检查数量上限
    quantity_ok = total_quantity <= config.max_quantity_per_sku
    # 检查成本上限
    cost_ok = total_cost <= config.max_cost_per_sku_cents

    passed = quantity_ok and cost_ok

    reasons = []
    if not quantity_ok:
        reasons.append(
            f"总数量 {total_quantity} 超过上限 {config.max_quantity_per_sku} 件"
        )
    if not cost_ok:
        reasons.append(
            f"总投入 {total_cost/100:.1f}元 超过上限 {config.max_cost_per_sku_cents/100:.0f}元"
        )

    # 计算建议采购量
    remaining_qty_budget = max(0, config.max_quantity_per_sku - existing_quantity)
    remaining_cost_budget = max(0, config.max_cost_per_sku_cents - existing_cost)
    max_by_cost = remaining_cost_budget // cost_price_cents if cost_price_cents > 0 else 0
    suggested_quantity = int(min(remaining_qty_budget, max_by_cost, proposed_quantity))
    suggested_quantity = max(0, suggested_quantity)

    return {
        "passed": passed,
        "total_cost_cents": total_cost,
        "total_cost_yuan": round(total_cost / 100, 2),
        "total_quantity": total_quantity,
        "existing_quantity": existing_quantity,
        "proposed_quantity": proposed_quantity,
        "max_cost_cents": config.max_cost_per_sku_cents,
        "max_cost_yuan": config.max_cost_per_sku_cents / 100,
        "max_quantity": config.max_quantity_per_sku,
        "reason": "; ".join(reasons) if reasons else "试错额度充足",
        "suggested_quantity": suggested_quantity,
        "remaining_qty_budget": remaining_qty_budget,
        "remaining_cost_budget_cents": remaining_cost_budget,
        "remaining_cost_budget_yuan": round(remaining_cost_budget / 100, 2),
    }


# ================================================================
# 选品综合评分
# ================================================================

async def score_product(
    cost_price_cents: int,
    selling_price_cents: int,
    category: str = "",
    market_demand_score: float = 0.5,
    sku_code: str | None = None,
    config: ArbitrageConfig = DEFAULT_CONFIG,
) -> dict:
    """选品综合评分。

    综合得分 = 毛利得分×45% + 周转得分×35% + 风险得分×20%

    Args:
        cost_price_cents: 成本价（分）
        selling_price_cents: 售价（分）
        category: 品类
        market_demand_score: 市场需求热度（0-1）
        sku_code: SKU 编码（有历史数据时更准）
        config: 选品配置

    Returns:
        {
            overall_score: float,  # 0-100
            grade: str,  # S/A/B/C/D
            recommendation: str,  # 建议：强烈推荐/可以尝试/谨慎考虑/不建议
            profit_score: float,
            turnover_score: float,
            risk_score: float,
            profitability: {...},
            turnover: {...},
            trial_limit: {...},
        }
    """
    # 1. 毛利评分
    profit_check = await check_profitability(cost_price_cents, selling_price_cents, config)

    profit_rate = profit_check["profit_rate"]
    # 评分：毛利率 10%→0分，30%→60分，50%→80分，100%→100分
    if profit_rate <= 0.10:
        profit_score = 0
    elif profit_rate <= 0.30:
        profit_score = (profit_rate - 0.10) / 0.20 * 60
    elif profit_rate <= 0.50:
        profit_score = 60 + (profit_rate - 0.30) / 0.20 * 20
    else:
        profit_score = 80 + min((profit_rate - 0.50) / 0.50 * 20, 20)
    profit_score = round(profit_score, 1)

    # 2. 周转评分
    turnover_est = await estimate_turnover(
        sku_code=sku_code,
        category=category,
        selling_price_cents=selling_price_cents,
        market_demand_score=market_demand_score,
        config=config,
    )

    turnover_days = turnover_est["estimated_days"]
    # 评分：7天→100分，14天→80分，30天→60分，60天→30分，90天+→0分
    if turnover_days <= 7:
        turnover_score = 100
    elif turnover_days <= 14:
        turnover_score = 80 + (14 - turnover_days) / 7 * 20
    elif turnover_days <= 30:
        turnover_score = 60 + (30 - turnover_days) / 16 * 20
    elif turnover_days <= 60:
        turnover_score = 30 + (60 - turnover_days) / 30 * 30
    elif turnover_days <= 90:
        turnover_score = (90 - turnover_days) / 30 * 30
    else:
        turnover_score = 0
    turnover_score = round(turnover_score, 1)

    # 3. 风险评分（试错上限 + 清仓风险）
    trial_check = await check_trial_limit(
        cost_price_cents=cost_price_cents,
        proposed_quantity=config.min_first_batch_qty,
        sku_code=sku_code,
        config=config,
    )

    # 风险评分：投入越低风险越小，得分越高
    total_cost_yuan = trial_check["total_cost_yuan"]
    max_cost_yuan = config.max_cost_per_sku_cents / 100
    if total_cost_yuan <= max_cost_yuan * 0.2:
        risk_score = 95  # 投入很少，风险很低
    elif total_cost_yuan <= max_cost_yuan * 0.5:
        risk_score = 80
    elif total_cost_yuan <= max_cost_yuan * 0.8:
        risk_score = 60
    elif total_cost_yuan <= max_cost_yuan:
        risk_score = 40
    else:
        risk_score = 20

    # 清仓风险：周转慢的清仓风险高
    clearance_risk_penalty = 0
    if turnover_days > config.clearance_day_1:
        clearance_risk_penalty = 10
    if turnover_days > config.clearance_day_2:
        clearance_risk_penalty = 20
    risk_score = max(0, risk_score - clearance_risk_penalty)
    risk_score = round(risk_score, 1)

    # 综合得分
    overall_score = round(
        profit_score * config.profit_weight
        + turnover_score * config.turnover_weight
        + risk_score * config.risk_weight,
        1,
    )

    # 评级
    if overall_score >= 85:
        grade = "S"
        recommendation = "强烈推荐"
    elif overall_score >= 70:
        grade = "A"
        recommendation = "可以尝试"
    elif overall_score >= 55:
        grade = "B"
        recommendation = "谨慎考虑"
    elif overall_score >= 40:
        grade = "C"
        recommendation = "不建议"
    else:
        grade = "D"
        recommendation = "强烈不建议"

    # 首批采购量建议
    first_batch_qty = _suggest_first_batch_quantity(
        profit_score, turnover_score, config
    )

    return {
        "overall_score": overall_score,
        "grade": grade,
        "recommendation": recommendation,
        "profit_score": profit_score,
        "turnover_score": turnover_score,
        "risk_score": risk_score,
        "first_batch_suggested_qty": first_batch_qty,
        "profitability": profit_check,
        "turnover": turnover_est,
        "trial_limit": trial_check,
        "score_weights": {
            "profit": config.profit_weight,
            "turnover": config.turnover_weight,
            "risk": config.risk_weight,
        },
    }


def _suggest_first_batch_quantity(
    profit_score: float,
    turnover_score: float,
    config: ArbitrageConfig,
) -> int:
    """建议首批采购量。"""
    # 综合得分越高，首批可以越多
    composite = (profit_score + turnover_score) / 2

    if composite >= 80:
        qty = config.max_first_batch_qty
    elif composite >= 60:
        qty = config.max_first_batch_qty - 1
    elif composite >= 40:
        qty = config.min_first_batch_qty + 1
    else:
        qty = config.min_first_batch_qty

    return max(config.min_first_batch_qty, min(qty, config.max_first_batch_qty))


# ================================================================
# 清仓止损检查（库存级）
# ================================================================

async def run_clearance_check(config: ArbitrageConfig = DEFAULT_CONFIG) -> dict:
    """批量检查所有 SKU，执行清仓止损策略。

    清仓规则:
    - 在库超 21 天 → 自动降价 10%（最多 3 次）
    - 在库超 35 天 → 标记清仓，价格打 7 折（不低于成本价的 1.1 倍）

    Returns:
        {
            checked_count: int,
            reduced_count: int,
            clearance_count: int,
            actions: [...],
        }
    """
    from empire.arbitrage.inventory_manager import update_sku

    async with SessionLocal() as session:
        # 获取所有活跃 SKU
        result = await session.execute(
            select(SkuInventory).where(
                SkuInventory.status.in_(["active", "low_stock"])
            )
        )
        skus = result.scalars().all()

        actions = []
        reduced_count = 0
        clearance_count = 0

        now = datetime.now(timezone.utc)

        for sku in skus:
            if sku.quantity <= 0:
                continue

            # 计算在库天数（基于最后一次入库时间或创建时间）
            days_in_stock = await _calc_days_in_stock(session, sku.id, sku.created_at)

            sku_action = {
                "sku_code": sku.sku_code,
                "name": sku.name,
                "days_in_stock": days_in_stock,
                "current_price": sku.selling_price,
                "action": "none",
            }

            # 清仓阶段：超过 35 天
            if days_in_stock >= config.clearance_day_2:
                if sku.status != "clearance":
                    # 计算清仓价：7折，但不低于成本的 1.1 倍
                    clearance_price = int(sku.selling_price * config.clearance_discount_final)
                    min_price = int(sku.avg_cost_price * (1 + config.min_clearance_profit_rate))
                    final_price = max(clearance_price, min_price)

                    if final_price < sku.selling_price:
                        try:
                            await update_sku(
                                sku.sku_code,
                                selling_price=final_price,
                                status="clearance",
                            )
                            sku_action["action"] = "clearance"
                            sku_action["new_price"] = final_price
                            sku_action["price_reduction"] = sku.selling_price - final_price
                            clearance_count += 1
                        except Exception as e:
                            sku_action["error"] = str(e)

            # 降价阶段：超过 21 天
            elif days_in_stock >= config.clearance_day_1:
                # 检查降价次数（简化：直接降一次）
                if sku.status in ("active", "low_stock"):
                    new_price = int(sku.selling_price * config.clearance_discount_1)
                    min_price = int(sku.avg_cost_price * (1 + config.min_clearance_profit_rate))
                    final_price = max(new_price, min_price)

                    if final_price < sku.selling_price:
                        try:
                            await update_sku(
                                sku.sku_code,
                                selling_price=final_price,
                            )
                            sku_action["action"] = "price_reduction"
                            sku_action["new_price"] = final_price
                            sku_action["price_reduction"] = sku.selling_price - final_price
                            reduced_count += 1
                        except Exception as e:
                            sku_action["error"] = str(e)

            actions.append(sku_action)

        log.info(
            "清仓检查完成：检查 %d 个 SKU，降价 %d 个，清仓 %d 个",
            len(skus), reduced_count, clearance_count,
        )

        return {
            "checked_count": len(skus),
            "reduced_count": reduced_count,
            "clearance_count": clearance_count,
            "actions": actions,
        }


async def _calc_days_in_stock(session, sku_id: int, created_at: datetime) -> int:
    """计算 SKU 在库天数（基于最后一次入库时间）。"""
    from empire.common.db import InventoryTransactionType

    # 找最后一次入库记录
    result = await session.execute(
        select(InventoryTransaction)
        .where(
            InventoryTransaction.sku_id == sku_id,
            InventoryTransaction.tx_direction == "in",
        )
        .order_by(InventoryTransaction.created_at.desc())
        .limit(1)
    )
    last_in = result.scalars().first()

    if last_in:
        last_date = last_in.created_at
    else:
        last_date = created_at

    # 确保时区一致
    if last_date.tzinfo is None:
        last_date = last_date.replace(tzinfo=timezone.utc)

    now = datetime.now(timezone.utc)
    days = (now - last_date).days
    return max(0, days)


# ================================================================
# 选品决策入口
# ================================================================

async def arbitrage_decision(
    product_name: str,
    cost_price_cents: int,
    selling_price_cents: int,
    category: str = "",
    market_demand_score: float = 0.5,
    sku_code: str | None = None,
    config: ArbitrageConfig = DEFAULT_CONFIG,
) -> dict:
    """选品套利决策入口。

    一站式判断：能不能做？做多少？预期收益如何？

    Args:
        product_name: 商品名称
        cost_price_cents: 采购成本（分）
        selling_price_cents: 预计售价（分）
        category: 品类
        market_demand_score: 市场需求热度（0-1）
        sku_code: 已有 SKU 编码（可选）
        config: 配置

    Returns:
        {
            can_proceed: bool,  # 是否可以做
            decision: str,  # 决策结论
            score: {...},  # 综合评分
            first_batch: {...},  # 首批建议
            expected_profit: {...},  # 预期收益
            risks: [...],  # 风险提示
        }
    """
    # 综合评分
    score_result = await score_product(
        cost_price_cents=cost_price_cents,
        selling_price_cents=selling_price_cents,
        category=category,
        market_demand_score=market_demand_score,
        sku_code=sku_code,
        config=config,
    )

    # 试错检查（按建议首批数量）
    first_batch_qty = score_result["first_batch_suggested_qty"]
    trial_check = await check_trial_limit(
        cost_price_cents=cost_price_cents,
        proposed_quantity=first_batch_qty,
        sku_code=sku_code,
        config=config,
    )

    # 决策
    can_proceed = score_result["overall_score"] >= 55 and trial_check["passed"]

    if can_proceed:
        if score_result["grade"] in ("S", "A"):
            decision = "推荐入场，首批小批量验证"
        else:
            decision = "可以尝试，严格控制首批数量"
    else:
        if score_result["overall_score"] < 55:
            decision = "暂不建议入场，综合评分偏低"
        else:
            decision = "试错额度不足，建议减少采购量"

    # 预期收益（按首批数量）
    actual_qty = min(first_batch_qty, trial_check["suggested_quantity"])
    unit_profit = selling_price_cents - cost_price_cents
    expected_total_profit = unit_profit * actual_qty
    expected_roi = expected_total_profit / (cost_price_cents * actual_qty) if cost_price_cents > 0 else 0

    # 风险提示
    risks = []
    if score_result["profit_score"] < 50:
        risks.append("毛利偏低，价格波动容易亏损")
    if score_result["turnover_score"] < 50:
        risks.append("周转偏慢，可能需要降价清仓")
    if not trial_check["passed"]:
        risks.append("试错额度不足")
    if score_result["turnover"]["estimated_days"] > config.clearance_day_1:
        risks.append("预计在库时间较长，可能触发自动降价")

    return {
        "product_name": product_name,
        "can_proceed": can_proceed,
        "decision": decision,
        "grade": score_result["grade"],
        "overall_score": score_result["overall_score"],
        "recommendation": score_result["recommendation"],
        "first_batch": {
            "suggested_quantity": actual_qty,
            "total_cost_cents": cost_price_cents * actual_qty,
            "total_cost_yuan": round(cost_price_cents * actual_qty / 100, 2),
        },
        "expected_profit": {
            "unit_profit_cents": unit_profit,
            "unit_profit_yuan": round(unit_profit / 100, 2),
            "total_profit_cents": expected_total_profit,
            "total_profit_yuan": round(expected_total_profit / 100, 2),
            "roi": round(expected_roi, 4),
            "roi_pct": round(expected_roi * 100, 2),
        },
        "profitability": score_result["profitability"],
        "turnover": score_result["turnover"],
        "trial_limit": trial_check,
        "risks": risks,
        "score_detail": {
            "profit_score": score_result["profit_score"],
            "turnover_score": score_result["turnover_score"],
            "risk_score": score_result["risk_score"],
        },
    }
