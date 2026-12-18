"""V4.0 策略匹配器 — 热点事件到套利策略的决策树引擎。

五步决策流程:
  Step 1: 品类识别 (从HotEvent.category_id获取品类信息)
  Step 2: 套利模式预筛选 (读取品类的typical_arbitrage_modes)
  Step 3: 市场数据快速验证 (模拟跨平台价格对比)
  Step 4: 利润与风险评估 (计算预估利润率、风险评分、综合得分)
  Step 5: 行动方案生成 (选择得分最高的模式，生成具体步骤)

套利模式:
  - info_gap    → 信息差套利
  - platform_gap → 平台差套利
  - region_gap  → 地域差套利
  - time_gap    → 时间差套利
  - service_gap → 服务差套利
  - content_gap → 内容差套利
"""
from __future__ import annotations

import json
import logging
import random
from datetime import datetime, timezone

import httpx
from sqlalchemy import select

from config.settings import settings
from empire.common.db import (
    ArbitrageStrategy,
    Category,
    HotEvent,
    HotEventStatus,
    SessionLocal,
)

log = logging.getLogger("empire.arbitrage.strategy_matcher")

# ------------------------------------------------------------------ 常量定义

# 套利模式中文名映射
STRATEGY_MODE_NAMES: dict[str, str] = {
    "info_gap": "信息差套利",
    "platform_gap": "平台差套利",
    "region_gap": "地域差套利",
    "time_gap": "时间差套利",
    "service_gap": "服务差套利",
    "content_gap": "内容差套利",
}

# 所有支持的套利模式（当品类未配置typical_arbitrage_modes时作为默认）
ALL_MODES: list[str] = list(STRATEGY_MODE_NAMES.keys())

# 默认套利模式（当无品类信息时使用）
DEFAULT_MODES: list[str] = ["info_gap", "platform_gap", "content_gap"]

# 模拟平台列表
SIMULATED_PLATFORMS: list[str] = ["xianyu", "taobao", "xiaohongshu", "douyin", "weibo"]

# 不同模式的基准利润率范围 (min_rate, max_rate)
MODE_PROFIT_RANGES: dict[str, tuple[float, float]] = {
    "info_gap": (0.30, 0.80),       # 信息差利润高
    "platform_gap": (0.15, 0.45),   # 平台差利润中等
    "region_gap": (0.20, 0.50),     # 地域差利润中等偏上
    "time_gap": (0.10, 0.35),       # 时间差利润较低
    "service_gap": (0.40, 0.90),    # 服务差利润最高
    "content_gap": (0.25, 0.70),    # 内容差利润较高
}

# 不同模式的基准风险范围 (min_risk, max_risk)
MODE_RISK_RANGES: dict[str, tuple[float, float]] = {
    "info_gap": (0.15, 0.40),       # 信息差风险低
    "platform_gap": (0.25, 0.55),   # 平台差风险中等
    "region_gap": (0.30, 0.60),     # 地域差风险中等偏上（物流）
    "time_gap": (0.35, 0.70),       # 时间差风险高（热度消退）
    "service_gap": (0.20, 0.45),    # 服务差风险低
    "content_gap": (0.15, 0.35),    # 内容差风险最低
}

# 不同模式的典型风险因素
MODE_RISK_FACTORS: dict[str, list[str]] = {
    "info_gap": ["信息时效性短", "信息源不稳定", "竞争者快速跟进"],
    "platform_gap": ["平台规则变动", "账号风控", "价格波动"],
    "region_gap": ["物流成本不确定", "区域限制", "售后纠纷"],
    "time_gap": ["热度消退风险", "囤货资金压力", "价格下跌"],
    "service_gap": ["服务交付质量", "客户满意度", "人力成本"],
    "content_gap": ["版权风险", "内容同质化", "平台审核"],
}

# 不同模式的典型风险缓解措施
MODE_RISK_MITIGATIONS: dict[str, list[str]] = {
    "info_gap": ["快速发布抢占先机", "多渠道分发", "设置时效提醒"],
    "platform_gap": ["多平台分散运营", "关注平台公告", "设置价格预警"],
    "region_gap": ["选择可靠物流", "小批量试水", "明确退换政策"],
    "time_gap": ["控制囤货量", "设止损线", "分批释放库存"],
    "service_gap": ["标准化服务流程", "建立SOP", "预留质量缓冲"],
    "content_gap": ["使用原创素材", "多角度差异化", "遵守平台规范"],
}


# ------------------------------------------------------------------ 主入口

async def match_strategy(hot_event_id: int) -> dict:
    """主策略匹配函数 — 对热点事件执行五步决策流程，生成套利策略。

    Args:
        hot_event_id: 热点事件ID

    Returns:
        包含策略信息的字典，失败时返回 {"error": "..."}
    """
    log.info("策略匹配开始: hot_event_id=%d", hot_event_id)

    async with SessionLocal() as session:
        # 加载热点事件
        event = await session.get(HotEvent, hot_event_id)
        if event is None:
            log.error("热点事件不存在: id=%d", hot_event_id)
            return {"error": f"热点事件 {hot_event_id} 不存在"}

        # 更新事件状态为分析中
        event.status = HotEventStatus.ANALYZING.value
        await session.flush()

        # ---- Step 1: 品类识别 ----
        category = None
        if event.category_id:
            category = await session.get(Category, event.category_id)
        category_info = _get_category_info(category, event)
        log.info("Step 1 品类识别: %s (id=%s)", category_info["name"], category_info["id"])

        # ---- Step 2: 套利模式预筛选 ----
        candidate_modes = _preselect_modes(category_info)
        log.info("Step 2 模式预筛选: %s", candidate_modes)

        # ---- Step 3: 市场数据快速验证 ----
        mode_market_data: dict[str, dict] = {}
        for mode in candidate_modes:
            market = await _verify_market_data(event, mode)
            mode_market_data[mode] = market
            log.info(
                "Step 3 市场验证 [%s]: 价差=%.2f, 价差比=%.2f%%",
                mode, market["price_spread"], market["spread_ratio"] * 100,
            )

        # ---- Step 4: 利润与风险评估 ----
        mode_assessments: dict[str, dict] = {}
        for mode in candidate_modes:
            profit = await _assess_profit(mode, event)
            risk = await _assess_risk(mode, event)
            score = _calculate_overall_score(mode, event, profit, risk)
            mode_assessments[mode] = {
                "profit": profit,
                "risk": risk,
                "overall_score": score,
                "market": mode_market_data[mode],
            }
            log.info(
                "Step 4 评估 [%s]: 利润率=%.1f%%, 风险=%.2f, 综合得分=%.1f",
                mode, profit["profit_rate"] * 100, risk["risk_score"], score,
            )

        # ---- Step 5: 行动方案生成 ----
        # 选择综合得分最高的模式
        best_mode = max(mode_assessments, key=lambda m: mode_assessments[m]["overall_score"])
        best_assessment = mode_assessments[best_mode]
        log.info("Step 5 最佳模式: %s (得分=%.1f)", best_mode, best_assessment["overall_score"])

        # LLM增强分析
        llm_enhanced = await _llm_enhance_analysis(event, best_mode)

        # 合并LLM增强数据（如果可用）
        final_profit = best_assessment["profit"]
        final_risk = best_assessment["risk"]
        if llm_enhanced:
            if llm_enhanced.get("profit_estimation"):
                final_profit.update(llm_enhanced["profit_estimation"])
            if llm_enhanced.get("risk_assessment"):
                final_risk.update(llm_enhanced["risk_assessment"])
            log.info("LLM增强分析已合并")

        # 生成行动方案
        action_plan = await _generate_action_plan(
            best_mode, event, final_profit, final_risk,
        )
        # 如果LLM返回了增强的行动方案，合并之
        if llm_enhanced and llm_enhanced.get("action_plan"):
            action_plan = _merge_action_plans(action_plan, llm_enhanced["action_plan"])

        # 构建利润预估（存储格式）
        profit_estimation = {
            "estimated_buy_price": final_profit.get("estimated_buy_price", ""),
            "estimated_sell_price": final_profit.get("estimated_sell_price", ""),
            "estimated_profit_per_unit": final_profit.get("estimated_profit_per_unit", ""),
            "price_trend": final_profit.get("price_trend", "stable"),
        }

        # 构建风险评估（存储格式）
        risk_assessment = {
            "risk_score": final_risk.get("risk_score", 0.5),
            "risk_factors": final_risk.get("risk_factors", []),
            "mitigation": final_risk.get("mitigation", []),
        }

        # 构建风险警告文本
        risk_warning = _build_risk_warning(best_mode, final_risk)

        # 创建策略记录
        strategy = ArbitrageStrategy(
            hot_event_id=event.id,
            event_title=event.title,
            strategy_mode=best_mode,
            strategy_mode_name=STRATEGY_MODE_NAMES.get(best_mode, best_mode),
            category_name=event.category_name or category_info["name"],
            profit_estimation=profit_estimation,
            risk_assessment=risk_assessment,
            overall_score=round(best_assessment["overall_score"], 1),
            estimated_profit_rate=round(final_profit.get("profit_rate", 0.0), 4),
            action_plan=action_plan,
            status="pending",
            risk_warning=risk_warning,
        )
        session.add(strategy)
        await session.flush()

        # 更新热点事件状态
        event.status = HotEventStatus.ACTIONABLE.value
        event.analyzed_at = datetime.now(timezone.utc)

        await session.commit()

        log.info(
            "策略匹配完成: strategy_id=%d, 模式=%s, 得分=%.1f, 预估利润率=%.1f%%",
            strategy.id, STRATEGY_MODE_NAMES.get(best_mode), strategy.overall_score,
            strategy.estimated_profit_rate * 100,
        )

        return {
            "strategy_id": strategy.id,
            "hot_event_id": event.id,
            "strategy_mode": best_mode,
            "strategy_mode_name": STRATEGY_MODE_NAMES.get(best_mode, best_mode),
            "overall_score": strategy.overall_score,
            "estimated_profit_rate": strategy.estimated_profit_rate,
            "action_plan": action_plan,
            "risk_warning": risk_warning,
        }


# ------------------------------------------------------------------ Step 1: 品类识别

def _get_category_info(category: Category | None, event: HotEvent) -> dict:
    """从品类对象或热点事件中提取品类信息。

    Args:
        category: 品类对象（可能为None）
        event: 热点事件对象

    Returns:
        品类信息字典，包含 id, name, meta 等
    """
    if category:
        meta = category.meta or {}
        return {
            "id": category.id,
            "name": category.name,
            "code": category.code,
            "level": category.level,
            "meta": meta,
            "typical_arbitrage_modes": meta.get("typical_arbitrage_modes", DEFAULT_MODES),
            "profit_range": meta.get("profit_range", [100, 5000]),
            "risk_level": meta.get("risk_level", "medium"),
            "recommended_platforms": meta.get("recommended_platforms", SIMULATED_PLATFORMS),
        }

    # 无品类信息时使用默认值
    return {
        "id": None,
        "name": event.category_name or "未分类",
        "code": "",
        "level": 0,
        "meta": {},
        "typical_arbitrage_modes": DEFAULT_MODES,
        "profit_range": [100, 5000],
        "risk_level": "medium",
        "recommended_platforms": SIMULATED_PLATFORMS,
    }


# ------------------------------------------------------------------ Step 2: 套利模式预筛选

def _preselect_modes(category_info: dict) -> list[str]:
    """根据品类信息预筛选候选套利模式。

    读取品类的typical_arbitrage_modes，过滤无效模式。
    如果品类未配置，使用默认模式列表。

    Args:
        category_info: 品类信息字典

    Returns:
        候选套利模式列表
    """
    modes = category_info.get("typical_arbitrage_modes", DEFAULT_MODES)
    # 过滤掉无效的模式
    valid_modes = [m for m in modes if m in STRATEGY_MODE_NAMES]
    if not valid_modes:
        valid_modes = DEFAULT_MODES
    return valid_modes


# ------------------------------------------------------------------ Step 3: 市场数据快速验证

async def _verify_market_data(event: HotEvent, mode: str) -> dict:
    """市场数据快速验证 — 模拟跨平台价格对比。

    在生产环境中，这里会调用各平台API获取实时价格数据。
    MVP阶段使用模拟数据。

    Args:
        event: 热点事件对象
        mode: 套利模式

    Returns:
        市场数据字典，包含各平台价格、价差、价差比等
    """
    # 根据热点分数和品类利润区间生成基准价格
    ai_analysis = event.ai_analysis or {}
    base_price = _estimate_base_price(event)

    # 模拟各平台价格（加入随机波动）
    prices: dict[str, float] = {}
    for platform in SIMULATED_PLATFORMS:
        # 不同平台有不同的价格倾向
        platform_multiplier = _get_platform_multiplier(platform, mode)
        noise = random.uniform(0.85, 1.15)
        prices[platform] = round(base_price * platform_multiplier * noise, 2)

    max_price = max(prices.values())
    min_price = min(prices.values())
    price_spread = round(max_price - min_price, 2)
    spread_ratio = round((max_price - min_price) / min_price, 4) if min_price > 0 else 0.0

    return {
        "platforms": SIMULATED_PLATFORMS,
        "prices": prices,
        "max_price": max_price,
        "min_price": min_price,
        "price_spread": price_spread,
        "spread_ratio": spread_ratio,
        "best_buy_platform": min(prices, key=prices.get),
        "best_sell_platform": max(prices, key=prices.get),
        "verified": True,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _estimate_base_price(event: HotEvent) -> float:
    """根据热点事件信息估算基准价格。"""
    # 从AI分析中获取关键实体，估算品类价格
    ai_analysis = event.ai_analysis or {}
    confidence = ai_analysis.get("confidence", 0.5)

    # 基于热度分数调整基准价格（热度越高，价格可能越高）
    hotness = event.hotness_score / 100.0
    base = 100.0 + hotness * 400.0  # 100-500区间
    # 加入小幅随机扰动
    base *= random.uniform(0.9, 1.1)
    return round(base, 2)


def _get_platform_multiplier(platform: str, mode: str) -> float:
    """获取不同平台的价格乘数（模拟各平台价格差异）。"""
    # 平台差套利模式下，平台间价格差异更大
    if mode == "platform_gap":
        multipliers = {
            "xianyu": 0.75,       # 闲鱼价格偏低（二手）
            "taobao": 1.00,       # 淘宝基准价
            "xiaohongshu": 1.25,  # 小红书溢价（种草）
            "douyin": 1.15,       # 抖音略高（流量溢价）
            "weibo": 0.90,        # 微博偏低
        }
    elif mode == "region_gap":
        multipliers = {
            "xianyu": 0.85,
            "taobao": 1.00,
            "xiaohongshu": 1.10,
            "douyin": 1.05,
            "weibo": 0.95,
        }
    else:
        multipliers = {
            "xianyu": 0.90,
            "taobao": 1.00,
            "xiaohongshu": 1.08,
            "douyin": 1.05,
            "weibo": 0.92,
        }
    return multipliers.get(platform, 1.0)


# ------------------------------------------------------------------ Step 4: 利润评估

async def _assess_profit(mode: str, event: HotEvent) -> dict:
    """利润评估 — 计算预估买入价、卖出价、单位利润、利润率和价格趋势。

    Args:
        mode: 套利模式
        event: 热点事件对象

    Returns:
        利润评估字典:
        {
            "estimated_buy_price": "199-299",
            "estimated_sell_price": "350-500",
            "estimated_profit_per_unit": "100-200",
            "profit_rate": 0.45,
            "price_trend": "rising" | "falling" | "stable"
        }
    """
    # 获取该模式的利润率范围
    min_rate, max_rate = MODE_PROFIT_RANGES.get(mode, (0.15, 0.40))

    # 根据热点分数和AI置信度调整利润率
    ai_analysis = event.ai_analysis or {}
    confidence = ai_analysis.get("confidence", 0.5)
    hotness = event.hotness_score / 100.0

    # 热度越高，利润率倾向于上限；置信度越高，预测越可靠
    adjusted_rate = min_rate + (max_rate - min_rate) * (hotness * 0.6 + confidence * 0.4)
    # 加入小幅随机扰动
    adjusted_rate *= random.uniform(0.92, 1.05)
    adjusted_rate = max(0.05, min(adjusted_rate, 0.95))

    # 计算价格区间
    base_price = _estimate_base_price(event)
    buy_low = round(base_price * 0.8, 0)
    buy_high = round(base_price * 1.0, 0)
    sell_low = round(base_price * (1 + adjusted_rate * 0.7), 0)
    sell_high = round(base_price * (1 + adjusted_rate * 1.3), 0)
    profit_low = round(sell_low - buy_high, 0)
    profit_high = round(sell_high - buy_low, 0)

    # 价格趋势判断
    price_trend = _determine_price_trend(event)

    return {
        "estimated_buy_price": f"{int(buy_low)}-{int(buy_high)}",
        "estimated_sell_price": f"{int(sell_low)}-{int(sell_high)}",
        "estimated_profit_per_unit": f"{int(profit_low)}-{int(profit_high)}",
        "profit_rate": round(adjusted_rate, 4),
        "price_trend": price_trend,
    }


def _determine_price_trend(event: HotEvent) -> str:
    """根据热点事件信息判断价格趋势。"""
    ai_analysis = event.ai_analysis or {}
    event_type = ai_analysis.get("event_type", "")

    # 短期事件通常推高价格
    if event_type in ("short_term", "social"):
        # 热度很高时，价格上升
        if event.hotness_score > 70:
            return "rising"
        elif event.hotness_score > 40:
            return "stable"
        else:
            return "falling"

    # 政策驱动事件通常导致价格波动
    if event_type == "policy_driven":
        return "falling"

    # 长期趋势通常稳定
    if event_type == "long_trend":
        return "rising"

    # 默认稳定
    if event.hotness_score > 60:
        return "rising"
    return "stable"


# ------------------------------------------------------------------ Step 4: 风险评估

async def _assess_risk(mode: str, event: HotEvent) -> dict:
    """风险评估 — 计算风险评分、风险因素和缓解措施。

    Args:
        mode: 套利模式
        event: 热点事件对象

    Returns:
        风险评估字典:
        {
            "risk_score": 0.3,           # 0-1
            "risk_factors": [...],
            "mitigation": [...]
        }
    """
    # 获取该模式的风险范围
    min_risk, max_risk = MODE_RISK_RANGES.get(mode, (0.2, 0.5))

    ai_analysis = event.ai_analysis or {}
    confidence = ai_analysis.get("confidence", 0.5)
    hotness = event.hotness_score / 100.0

    # 热度越高（竞争可能越激烈），风险越高
    # 置信度越高，风险越低
    adjusted_risk = min_risk + (max_risk - min_risk) * (hotness * 0.5 + (1 - confidence) * 0.5)
    # 加入小幅随机扰动
    adjusted_risk *= random.uniform(0.90, 1.08)
    adjusted_risk = max(0.05, min(adjusted_risk, 0.95))

    # 获取风险因素和缓解措施
    risk_factors = list(MODE_RISK_FACTORS.get(mode, ["市场不确定性"]))

    # 根据事件特征补充风险因素
    event_type = ai_analysis.get("event_type", "")
    if event_type == "short_term":
        risk_factors.append("短期热点消退快")
    if event.hotness_score > 80:
        risk_factors.append("过热可能导致政策干预")

    # 去重
    risk_factors = list(dict.fromkeys(risk_factors))

    mitigation = list(MODE_RISK_MITIGATIONS.get(mode, ["小批量试水，控制风险敞口"]))

    return {
        "risk_score": round(adjusted_risk, 4),
        "risk_factors": risk_factors,
        "mitigation": mitigation,
    }


# ------------------------------------------------------------------ 综合得分计算

def _calculate_overall_score(mode: str, event: HotEvent, profit: dict, risk: dict) -> float:
    """计算套利模式的综合得分 (0-100)。

    评分公式:
        综合得分 = (利润得分 * 45% + 热度得分 * 30% + 置信度得分 * 25%) * (1 - 风险 * 30%)

    Args:
        mode: 套利模式
        event: 热点事件
        profit: 利润评估结果
        risk: 风险评估结果

    Returns:
        综合得分 (0-100)
    """
    # 利润得分 (0-100): 利润率50%得满分
    profit_rate = profit.get("profit_rate", 0.0)
    profit_score = min(max(profit_rate, 0) / 0.5, 1.0) * 100

    # 热度得分 (0-100): 直接使用热点分数
    hotness_score = float(event.hotness_score)

    # 置信度得分 (0-100)
    ai_analysis = event.ai_analysis or {}
    confidence = ai_analysis.get("confidence", 0.5)
    confidence_score = float(confidence) * 100

    # 基础得分
    base_score = profit_score * 0.45 + hotness_score * 0.30 + confidence_score * 0.25

    # 风险扣减
    risk_score = risk.get("risk_score", 0.5)
    risk_multiplier = 1.0 - risk_score * 0.30

    overall = base_score * risk_multiplier
    return round(max(0.0, min(overall, 100.0)), 1)


# ------------------------------------------------------------------ Step 5: 行动方案生成

async def _generate_action_plan(
    mode: str, event: HotEvent, profit: dict, risk: dict,
) -> list[dict]:
    """生成具体行动方案步骤列表。

    根据套利模式和利润/风险评估结果，生成可执行的行动步骤。
    每个步骤包含: step(步骤号), action(动作类型), detail(详细描述),
                  automation(自动化程度), status(状态)

    Args:
        mode: 套利模式
        event: 热点事件
        profit: 利润评估结果
        risk: 风险评估结果

    Returns:
        行动步骤列表
    """
    # 各模式的行动方案模板
    plan_templates: dict[str, list[dict]] = {
        "info_gap": [
            {"action": "monitor_keyword", "detail": "监控关键词「{title}」在各平台的热度变化", "automation": "全自动"},
            {"action": "monitor_price", "detail": "收集相关信息源当前售价: {buy_price}", "automation": "全自动"},
            {"action": "generate_content", "detail": "整理信息差内容，生成信息汇总报告/指南", "automation": "半自动"},
            {"action": "create_listing", "detail": "在目标平台创建信息差商品链接，定价 {sell_price}", "automation": "半自动"},
            {"action": "publish_content", "detail": "在小红书/微博/抖音发布种草内容引流", "automation": "半自动"},
            {"action": "send_alert", "detail": "设置价格和热度预警，热度下降时提醒", "automation": "全自动"},
        ],
        "platform_gap": [
            {"action": "monitor_price", "detail": "对比各平台价格，最低价平台: {buy_platform}", "automation": "全自动"},
            {"action": "monitor_stock", "detail": "监控低价平台库存情况", "automation": "全自动"},
            {"action": "auto_order", "detail": "在低价平台采购，预算控制在 {buy_price} 以内", "automation": "半自动"},
            {"action": "create_listing", "detail": "在高价平台创建商品链接，定价 {sell_price}", "automation": "半自动"},
            {"action": "monitor_keyword", "detail": "监控竞品关键词，及时调整策略", "automation": "全自动"},
            {"action": "send_alert", "detail": "设置平台规则变动和价格波动预警", "automation": "全自动"},
        ],
        "region_gap": [
            {"action": "monitor_price", "detail": "对比不同地区平台价格差异", "automation": "全自动"},
            {"action": "monitor_stock", "detail": "监控低价地区库存和物流时效", "automation": "全自动"},
            {"action": "auto_order", "detail": "在低价地区采购，控制物流成本", "automation": "半自动"},
            {"action": "create_listing", "detail": "在高价地区平台创建商品链接，定价 {sell_price}", "automation": "半自动"},
            {"action": "send_alert", "detail": "设置物流异常和区域限制预警", "automation": "全自动"},
            {"action": "daily_report", "detail": "每日生成区域套利执行报告", "automation": "全自动"},
        ],
        "time_gap": [
            {"action": "monitor_price", "detail": "监控价格趋势: {trend}，寻找低吸窗口", "automation": "全自动"},
            {"action": "monitor_keyword", "detail": "监控热度变化趋势，预判拐点", "automation": "全自动"},
            {"action": "auto_order", "detail": "价格低位时分批采购，控制囤货量", "automation": "半自动"},
            {"action": "create_listing", "detail": "提前准备商品链接，待高价窗口上架", "automation": "半自动"},
            {"action": "update_price", "detail": "根据热度变化动态调整售价", "automation": "全自动"},
            {"action": "send_alert", "detail": "设置止损线预警，热度消退时及时出货", "automation": "全自动"},
        ],
        "service_gap": [
            {"action": "monitor_keyword", "detail": "监控「{title}」相关服务需求关键词", "automation": "全自动"},
            {"action": "generate_content", "detail": "设计标准化服务方案和SOP流程", "automation": "半自动"},
            {"action": "create_listing", "detail": "创建服务商品链接，定价 {sell_price}", "automation": "半自动"},
            {"action": "publish_content", "detail": "发布服务案例和客户评价内容", "automation": "半自动"},
            {"action": "auto_reply", "detail": "设置自动回复处理常见咨询", "automation": "全自动"},
            {"action": "daily_report", "detail": "每日生成服务订单和客户反馈报告", "automation": "全自动"},
        ],
        "content_gap": [
            {"action": "monitor_keyword", "detail": "监控「{title}」相关内容需求关键词", "automation": "全自动"},
            {"action": "generate_content", "detail": "AI生成差异化原创内容/模板/素材", "automation": "半自动"},
            {"action": "create_listing", "detail": "创建内容商品链接，定价 {sell_price}", "automation": "半自动"},
            {"action": "publish_content", "detail": "多平台分发内容引流", "automation": "半自动"},
            {"action": "monitor_price", "detail": "监控同类内容售价，保持竞争力", "automation": "全自动"},
            {"action": "send_alert", "detail": "设置版权风险和内容审核预警", "automation": "全自动"},
        ],
    }

    template = plan_templates.get(mode, plan_templates["info_gap"])

    # 格式化模板中的占位符
    fmt_context = {
        "title": event.title[:30],
        "buy_price": profit.get("estimated_buy_price", "待定"),
        "sell_price": profit.get("estimated_sell_price", "待定"),
        "trend": profit.get("price_trend", "stable"),
        "buy_platform": "闲鱼",
    }

    action_plan: list[dict] = []
    for i, step_template in enumerate(template, start=1):
        detail = step_template["detail"].format(**fmt_context)
        action_plan.append({
            "step": i,
            "action": step_template["action"],
            "detail": detail,
            "automation": step_template["automation"],
            "status": "pending",
        })

    return action_plan


# ------------------------------------------------------------------ LLM增强分析

async def _llm_enhance_analysis(event: HotEvent, mode: str) -> dict:
    """用LLM增强分析 — 调用GPT生成更精准的利润预估和行动方案。

    如果LLM可用，调用OpenAI兼容接口生成增强分析。
    如果不可用或调用失败，返回空字典（使用基于规则的启发式方案）。

    Args:
        event: 热点事件对象
        mode: 选定的套利模式

    Returns:
        增强分析结果字典，可能包含:
        - profit_estimation: 增强的利润预估
        - risk_assessment: 增强的风险评估
        - action_plan: 增强的行动方案
        失败时返回空字典 {}
    """
    if not settings.openai_api_key:
        log.debug("LLM未配置，使用启发式方案")
        return {}

    mode_name = STRATEGY_MODE_NAMES.get(mode, mode)
    ai_analysis = event.ai_analysis or {}

    system_prompt = (
        "你是一个套利策略分析专家。根据给定的热点事件信息和套利模式，"
        "生成更精准的利润预估、风险评估和行动方案。\n"
        "请严格返回JSON格式，包含以下字段:\n"
        "{\n"
        '  "profit_estimation": {\n'
        '    "estimated_buy_price": "价格区间",\n'
        '    "estimated_sell_price": "价格区间",\n'
        '    "estimated_profit_per_unit": "利润区间",\n'
        '    "profit_rate": 0.0-1.0,\n'
        '    "price_trend": "rising|falling|stable"\n'
        '  },\n'
        '  "risk_assessment": {\n'
        '    "risk_score": 0.0-1.0,\n'
        '    "risk_factors": ["风险因素1", "风险因素2"],\n'
        '    "mitigation": ["缓解措施1", "缓解措施2"]\n'
        '  },\n'
        '  "action_plan": [\n'
        '    {"step": 1, "action": "动作类型", "detail": "详细描述", "automation": "全自动|半自动|手动"}\n'
        '  ]\n'
        "}"
    )

    user_prompt = (
        f"热点事件标题: {event.title}\n"
        f"事件摘要: {event.summary}\n"
        f"品类: {event.category_name}\n"
        f"热点分数: {event.hotness_score}\n"
        f"AI分析: {json.dumps(ai_analysis, ensure_ascii=False)}\n"
        f"触发类型: {event.trigger_type}\n"
        f"触发详情: {json.dumps(event.trigger_details, ensure_ascii=False)}\n"
        f"选定套利模式: {mode} ({mode_name})\n"
        f"\n请基于以上信息，生成精准的套利策略分析。"
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    raw_response = await _call_llm(messages, temperature=0.2, max_tokens=2048)
    if not raw_response:
        log.warning("LLM返回空响应，使用启发式方案")
        return {}

    # 解析JSON响应
    try:
        result = json.loads(raw_response)
        log.info("LLM增强分析成功")
        return result
    except json.JSONDecodeError:
        # 尝试从响应中提取JSON
        start = raw_response.find("{")
        end = raw_response.rfind("}")
        if start != -1 and end != -1:
            try:
                result = json.loads(raw_response[start : end + 1])
                log.info("LLM增强分析成功（从文本中提取JSON）")
                return result
            except json.JSONDecodeError:
                pass
        log.warning("LLM返回非JSON格式，使用启发式方案: %s", raw_response[:200])
        return {}


async def _call_llm(
    messages: list[dict],
    temperature: float = 0.3,
    max_tokens: int = 2048,
) -> str:
    """通过httpx.AsyncClient调用OpenAI兼容接口。

    Args:
        messages: 消息列表
        temperature: 温度参数
        max_tokens: 最大token数

    Returns:
        LLM响应文本，失败时返回空字符串
    """
    if not settings.openai_api_key:
        return ""

    headers = {
        "Authorization": f"Bearer {settings.openai_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.llm_fast_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{settings.openai_base_url}/chat/completions",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"] or ""
    except httpx.TimeoutException:
        log.warning("LLM调用超时")
        return ""
    except httpx.HTTPStatusError as e:
        log.warning("LLM调用HTTP错误: %s", e.response.status_code)
        return ""
    except Exception as e:
        log.warning("LLM调用失败: %s", e)
        return ""


# ------------------------------------------------------------------ 辅助函数

def _merge_action_plans(base_plan: list[dict], enhanced_plan: list[dict]) -> list[dict]:
    """合并规则生成的行动方案和LLM增强的行动方案。

    如果LLM方案提供了更多步骤，追加到基础方案末尾。
    如果LLM方案修改了已有步骤的detail，使用LLM版本。

    Args:
        base_plan: 规则生成的行动方案
        enhanced_plan: LLM增强的行动方案

    Returns:
        合并后的行动方案
    """
    if not enhanced_plan:
        return base_plan

    merged = list(base_plan)
    existing_actions = {step["action"] for step in merged}

    for enhanced_step in enhanced_plan:
        action_type = enhanced_step.get("action", "")
        # 如果LLM方案中有基础方案没有的动作，追加
        if action_type and action_type not in existing_actions:
            next_step = len(merged) + 1
            merged.append({
                "step": next_step,
                "action": action_type,
                "detail": enhanced_step.get("detail", ""),
                "automation": enhanced_step.get("automation", "半自动"),
                "status": "pending",
            })

    return merged


def _build_risk_warning(mode: str, risk: dict) -> str:
    """构建风险警告文本。

    Args:
        mode: 套利模式
        risk: 风险评估结果

    Returns:
        风险警告文本
    """
    mode_name = STRATEGY_MODE_NAMES.get(mode, mode)
    risk_score = risk.get("risk_score", 0.5)
    risk_factors = risk.get("risk_factors", [])
    mitigation = risk.get("mitigation", [])

    # 风险等级
    if risk_score < 0.3:
        risk_level = "低风险"
    elif risk_score < 0.6:
        risk_level = "中风险"
    else:
        risk_level = "高风险"

    parts = [f"【{mode_name}】{risk_level}（风险评分: {risk_score:.2f}）"]

    if risk_factors:
        parts.append("风险因素: " + "、".join(risk_factors))

    if mitigation:
        parts.append("建议措施: " + "、".join(mitigation))

    return "\n".join(parts)


# ------------------------------------------------------------------ 批量处理

async def match_strategies_batch(status_filter: str = "detected") -> list[dict]:
    """批量匹配策略 — 对所有指定状态的热点事件执行策略匹配。

    Args:
        status_filter: 热点事件状态过滤（默认只处理detected状态）

    Returns:
        策略匹配结果列表
    """
    results: list[dict] = []
    async with SessionLocal() as session:
        stmt = (
            select(HotEvent)
            .where(HotEvent.status == status_filter)
            .order_by(HotEvent.hotness_score.desc())
        )
        result = await session.execute(stmt)
        events = result.scalars().all()

    log.info("批量策略匹配: 发现 %d 个待处理热点事件", len(events))

    for event in events:
        try:
            result = await match_strategy(event.id)
            results.append(result)
        except Exception as e:
            log.error("策略匹配失败 [event_id=%d]: %s", event.id, e)
            results.append({"error": str(e), "hot_event_id": event.id})

    return results


# ------------------------------------------------------------------ 查询

async def get_strategies(
    status: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """获取套利策略列表。

    Args:
        status: 策略状态过滤（None表示不过滤）
        limit: 返回数量上限

    Returns:
        策略信息列表
    """
    async with SessionLocal() as session:
        stmt = select(ArbitrageStrategy).order_by(ArbitrageStrategy.overall_score.desc())
        if status:
            stmt = stmt.where(ArbitrageStrategy.status == status)
        stmt = stmt.limit(limit)
        result = await session.execute(stmt)
        strategies = result.scalars().all()

        return [
            {
                "id": s.id,
                "hot_event_id": s.hot_event_id,
                "event_title": s.event_title,
                "strategy_mode": s.strategy_mode,
                "strategy_mode_name": s.strategy_mode_name,
                "category_name": s.category_name,
                "overall_score": s.overall_score,
                "estimated_profit_rate": s.estimated_profit_rate,
                "status": s.status,
                "risk_warning": s.risk_warning[:100] if s.risk_warning else "",
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in strategies
        ]


async def get_strategy_detail(strategy_id: int) -> dict | None:
    """获取策略详细信息。

    Args:
        strategy_id: 策略ID

    Returns:
        策略详细信息字典，不存在时返回None
    """
    async with SessionLocal() as session:
        strategy = await session.get(ArbitrageStrategy, strategy_id)
        if strategy is None:
            return None

        return {
            "id": strategy.id,
            "hot_event_id": strategy.hot_event_id,
            "event_title": strategy.event_title,
            "strategy_mode": strategy.strategy_mode,
            "strategy_mode_name": strategy.strategy_mode_name,
            "category_name": strategy.category_name,
            "profit_estimation": strategy.profit_estimation,
            "risk_assessment": strategy.risk_assessment,
            "overall_score": strategy.overall_score,
            "estimated_profit_rate": strategy.estimated_profit_rate,
            "action_plan": strategy.action_plan,
            "status": strategy.status,
            "risk_warning": strategy.risk_warning,
            "approved_by": strategy.approved_by,
            "approved_at": strategy.approved_at.isoformat() if strategy.approved_at else None,
            "created_at": strategy.created_at.isoformat() if strategy.created_at else None,
            "updated_at": strategy.updated_at.isoformat() if strategy.updated_at else None,
        }


async def approve_strategy(strategy_id: int, approved_by: str = "system") -> bool:
    """审批通过策略。

    Args:
        strategy_id: 策略ID
        approved_by: 审批人

    Returns:
        是否成功
    """
    async with SessionLocal() as session:
        strategy = await session.get(ArbitrageStrategy, strategy_id)
        if strategy is None:
            return False
        strategy.status = "approved"
        strategy.approved_by = approved_by
        strategy.approved_at = datetime.now(timezone.utc)
        await session.commit()
        log.info("策略 #%d 已审批通过 (by %s)", strategy_id, approved_by)
        return True


async def reject_strategy(strategy_id: int, reason: str = "") -> bool:
    """拒绝策略。

    Args:
        strategy_id: 策略ID
        reason: 拒绝原因

    Returns:
        是否成功
    """
    async with SessionLocal() as session:
        strategy = await session.get(ArbitrageStrategy, strategy_id)
        if strategy is None:
            return False
        strategy.status = "rejected"
        if reason:
            strategy.risk_warning = (strategy.risk_warning + "\n" if strategy.risk_warning else "") + f"拒绝原因: {reason}"
        await session.commit()
        log.info("策略 #%d 已拒绝: %s", strategy_id, reason)
        return True
