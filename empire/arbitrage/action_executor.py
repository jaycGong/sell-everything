"""V4.0 通用交易动作库 — 套利策略执行层的通用动作引擎。

将套利策略的行动方案转化为可执行的交易动作，并自动执行。

动作类别:
  - 信息采集: monitor_price, monitor_stock, monitor_keyword
  - 商品操作: create_listing, update_price, delist, auto_order
  - 内容操作: generate_content, publish_content, auto_reply
  - 通知操作: send_alert, daily_report

核心函数:
  - execute_action(action_id)         执行单个交易动作
  - execute_pending_actions(max_batch) 批量执行待处理动作
  - create_actions_from_strategy(sid)  从策略生成交易动作
  - get_action_stats()                 获取动作执行统计
"""
from __future__ import annotations

import json
import logging
import random
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import func, select

from config.settings import settings
from empire.common.db import (
    ActionStatus,
    ArbitrageStrategy,
    HotEvent,
    SessionLocal,
    TradingAction,
)

log = logging.getLogger("empire.arbitrage.action_executor")


# ------------------------------------------------------------------ 动作定义

ACTION_DEFINITIONS: dict[str, dict] = {
    # ---- 信息采集类 ----
    "monitor_price": {
        "name_cn": "监控价格",
        "category": "信息采集",
        "description": "监控目标商品在各平台的价格变化，记录价格快照",
        "requires_confirmation": False,
        "default_params": {
            "product_name": "",
            "platforms": ["xianyu", "taobao", "xiaohongshu", "douyin"],
            "price_threshold": None,
            "duration_hours": 24,
            "check_interval_minutes": 30,
        },
    },
    "monitor_stock": {
        "name_cn": "监控库存",
        "category": "信息采集",
        "description": "监控目标商品在指定平台的库存情况",
        "requires_confirmation": False,
        "default_params": {
            "product_name": "",
            "platforms": ["xianyu", "taobao"],
            "stock_threshold": 5,
            "duration_hours": 48,
        },
    },
    "monitor_keyword": {
        "name_cn": "监控关键词",
        "category": "信息采集",
        "description": "监控指定关键词在各平台的热度变化和讨论量",
        "requires_confirmation": False,
        "default_params": {
            "keywords": [],
            "platforms": ["weibo", "xiaohongshu", "douyin"],
            "duration_hours": 72,
            "alert_on_trend": True,
        },
    },
    "fetch_social_trend": {
        "name_cn": "获取社媒热度",
        "category": "信息采集",
        "description": "获取社交媒体平台话题热度、 trending 榜单和讨论趋势",
        "requires_confirmation": False,
        "default_params": {
            "platforms": ["weibo", "xiaohongshu", "douyin", "bilibili"],
            "topic": "",
            "time_range": "24h",
            "top_n": 20,
        },
    },
    # ---- 商品操作类 ----
    "create_listing": {
        "name_cn": "创建商品链接",
        "category": "商品操作",
        "description": "在目标平台创建商品链接，自动生成商品文案",
        "requires_confirmation": True,
        "default_params": {
            "product_name": "",
            "platform": "xianyu",
            "price": 0,
            "description": "",
            "category": "",
            "images": [],
        },
    },
    "update_price": {
        "name_cn": "调整价格",
        "category": "商品操作",
        "description": "根据市场行情动态调整商品售价",
        "requires_confirmation": False,
        "default_params": {
            "listing_id": "",
            "platform": "",
            "new_price": 0,
            "reason": "",
            "min_price": 0,
            "max_price": 0,
        },
    },
    "delist": {
        "name_cn": "下架商品",
        "category": "商品操作",
        "description": "将商品从指定平台下架",
        "requires_confirmation": True,
        "default_params": {
            "listing_id": "",
            "platform": "",
            "reason": "",
        },
    },
    "auto_order": {
        "name_cn": "自动采购",
        "category": "商品操作",
        "description": "在低价平台自动下单采购商品",
        "requires_confirmation": True,
        "default_params": {
            "product_name": "",
            "platform": "",
            "quantity": 1,
            "max_price": 0,
            "supplier_url": "",
        },
    },
    # ---- 内容操作类 ----
    "generate_content": {
        "name_cn": "AI生成内容",
        "category": "内容操作",
        "description": "使用AI生成营销文案、种草内容、商品描述等",
        "requires_confirmation": False,
        "default_params": {
            "content_type": "种草文案",
            "topic": "",
            "platform": "xiaohongshu",
            "keywords": [],
            "tone": "轻松活泼",
            "word_count": 300,
        },
    },
    "publish_content": {
        "name_cn": "发布内容",
        "category": "内容操作",
        "description": "将生成的内容发布到目标平台",
        "requires_confirmation": True,
        "default_params": {
            "content": "",
            "platform": "",
            "title": "",
            "tags": [],
            "images": [],
        },
    },
    "auto_reply": {
        "name_cn": "自动回复",
        "category": "内容操作",
        "description": "自动回复客户咨询消息",
        "requires_confirmation": False,
        "default_params": {
            "platform": "",
            "message_type": "product_inquiry",
            "custom_reply": "",
            "faq_enabled": True,
        },
    },
    # ---- 通知操作类 ----
    "send_alert": {
        "name_cn": "发送告警",
        "category": "通知操作",
        "description": "发送价格预警、热度预警、风险提醒等通知",
        "requires_confirmation": False,
        "default_params": {
            "alert_type": "price_change",
            "level": "warning",
            "message": "",
            "channels": ["in_app"],
            "recipient": "",
        },
    },
    "daily_report": {
        "name_cn": "生成日报",
        "category": "通知操作",
        "description": "汇总当日所有套利动作的执行情况，生成日报",
        "requires_confirmation": False,
        "default_params": {
            "report_date": None,
            "include_strategies": True,
            "include_actions": True,
            "include_revenue": True,
        },
    },
}


# ------------------------------------------------------------------ 动作类型 → 执行函数映射

# 动作类型到执行函数的映射在运行时动态构建
# 未映射的动作类型将使用默认处理器


# ------------------------------------------------------------------ 主入口: 执行单个动作

async def execute_action(action_id: int) -> dict:
    """执行单个交易动作。

    根据 action_type 分发到对应的执行函数，
    更新状态为 running → success/failed，记录执行结果。

    Args:
        action_id: 交易动作ID

    Returns:
        执行结果字典，包含 status, result, error 等信息
    """
    import asyncio as _aio
    import sqlite3 as _sqlite3
    import json as _json
    import time as _time
    from config.settings import settings as _settings

    def _sync_update_status(aid: int, status: str, result: dict | None = None,
                            error: str = "", started: bool = False):
        """Synchronous SQLite update — runs in thread with retry on lock."""
        db_path = _settings.database_url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")
        for attempt in range(5):
            try:
                conn = _sqlite3.connect(db_path, timeout=5)
                conn.execute("PRAGMA busy_timeout=5000")
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                cursor = conn.cursor()

                if started:
                    cursor.execute(
                        "UPDATE trading_actions SET status=?, started_at=? WHERE id=?",
                        (status, datetime.now(timezone.utc).isoformat(), aid),
                    )
                else:
                    result_json = _json.dumps(result, ensure_ascii=False) if result else "{}"
                    cursor.execute(
                        "UPDATE trading_actions SET status=?, result=?, error_message=?, completed_at=? WHERE id=?",
                        (status, result_json, error, datetime.now(timezone.utc).isoformat(), aid),
                    )
                conn.commit()
                conn.close()
                return
            except _sqlite3.OperationalError as e:
                if "locked" in str(e).lower() and attempt < 4:
                    _time.sleep(1)
                    continue
                raise

    def _sync_load_action(aid: int):
        """Synchronous SQLite read — runs in thread with retry on lock."""
        db_path = _settings.database_url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")
        for attempt in range(5):
            try:
                conn = _sqlite3.connect(db_path, timeout=5)
                conn.execute("PRAGMA busy_timeout=5000")
                conn.row_factory = _sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("SELECT * FROM trading_actions WHERE id=?", (aid,))
                row = cursor.fetchone()
                conn.close()
                return dict(row) if row else None
            except _sqlite3.OperationalError as e:
                if "locked" in str(e).lower() and attempt < 4:
                    _time.sleep(1)
                    continue
                raise

    # Phase 1: Load action and mark as running
    row = await _aio.to_thread(_sync_load_action, action_id)
    if row is None:
        log.error("交易动作不存在: id=%d", action_id)
        return {"error": f"交易动作 {action_id} 不存在"}

    if row["status"] in (ActionStatus.SUCCESS.value, ActionStatus.RUNNING.value):
        log.warning("动作 #%d 状态为 %s，跳过执行", action_id, row["status"])
        return {"error": f"动作已处于 {row['status']} 状态", "action_id": action_id}

    action_type = row["action_type"]
    params = _json.loads(row["params"]) if isinstance(row["params"], str) else (row["params"] or {})
    action_name = ACTION_DEFINITIONS.get(action_type, {}).get("name_cn", action_type)

    await _aio.to_thread(_sync_update_status, action_id, ActionStatus.RUNNING.value, started=True)

    log.info("开始执行动作 #%d [%s] %s", action_id, action_type, action_name)

    # Phase 2: Execute action (no DB session held)
    try:
        result = await _dispatch_action(action_type, params)

        # Phase 3a: Update success
        await _aio.to_thread(_sync_update_status, action_id, ActionStatus.SUCCESS.value, result=result)

        log.info("动作 #%d [%s] 执行成功", action_id, action_type)
        return {
            "action_id": action_id,
            "status": "success",
            "result": result,
        }

    except Exception as e:
        # Phase 3b: Update failure
        error_msg = str(e)
        log.error("动作 #%d [%s] 执行失败: %s", action_id, action_type, error_msg)

        try:
            await _aio.to_thread(_sync_update_status, action_id, ActionStatus.FAILED.value, error=error_msg)
        except Exception:
            pass  # best-effort status update

        return {
            "action_id": action_id,
            "status": "failed",
            "error": error_msg,
        }


async def _dispatch_action(action_type: str, params: dict) -> dict:
    """根据动作类型分发到对应的执行函数。

    Args:
        action_type: 动作类型
        params: 动作参数

    Returns:
        执行结果字典

    Raises:
        ValueError: 未知动作类型
    """
    handlers = {
        "monitor_price": _action_monitor_price,
        "monitor_stock": _action_monitor_stock,
        "monitor_keyword": _action_monitor_keyword,
        "fetch_social_trend": _action_fetch_social_trend,
        "create_listing": _action_create_listing,
        "update_price": _action_update_price,
        "delist": _action_delist,
        "auto_order": _action_auto_order,
        "generate_content": _action_generate_content,
        "publish_content": _action_publish_content,
        "auto_reply": _action_auto_reply,
        "send_alert": _action_send_alert,
        "daily_report": _action_daily_report,
    }

    handler = handlers.get(action_type)
    if handler is None:
        raise ValueError(f"未知的动作类型: {action_type}")

    return await handler(params)


# ------------------------------------------------------------------ 批量执行

async def execute_pending_actions(max_batch: int = 10) -> dict:
    """批量执行待处理动作。

    按优先级排序（优先级数字越小越优先），跳过需要人工确认的动作。

    Args:
        max_batch: 单次最大执行数量

    Returns:
        执行结果汇总字典
    """
    executed: list[dict] = []
    skipped: list[dict] = []
    failed: list[dict] = []

    async with SessionLocal() as session:
        # 查询所有待处理动作，按优先级排序
        stmt = (
            select(TradingAction)
            .where(TradingAction.status == ActionStatus.PENDING.value)
            .order_by(TradingAction.priority.asc(), TradingAction.created_at.asc())
            .limit(max_batch * 2)  # 多取一些，因为部分会被跳过
        )
        result = await session.execute(stmt)
        actions = result.scalars().all()

    log.info("批量执行: 发现 %d 个待处理动作", len(actions))

    for action in actions:
        # 检查是否需要人工确认
        action_def = ACTION_DEFINITIONS.get(action.action_type, {})
        requires_confirmation = action_def.get("requires_confirmation", False)

        if requires_confirmation:
            # 跳过需要人工确认的动作，保持 pending 状态
            skipped.append({
                "action_id": action.id,
                "action_type": action.action_type,
                "reason": "需要人工确认",
            })
            log.info("动作 #%d [%s] 需要人工确认，跳过", action.id, action.action_type)
            continue

        if len(executed) >= max_batch:
            break

        # 执行动作
        try:
            result = await execute_action(action.id)
            if result.get("status") == "success":
                executed.append(result)
            else:
                failed.append(result)
        except Exception as e:
            log.error("动作 #%d 执行异常: %s", action.id, e)
            failed.append({
                "action_id": action.id,
                "action_type": action.action_type,
                "error": str(e),
            })

    summary = {
        "total_pending": len(actions),
        "executed": len(executed),
        "skipped": len(skipped),
        "failed": len(failed),
        "executed_details": executed,
        "skipped_details": skipped,
        "failed_details": failed,
    }

    log.info(
        "批量执行完成: 成功=%d, 跳过=%d, 失败=%d",
        len(executed), len(skipped), len(failed),
    )
    return summary


# ------------------------------------------------------------------ 具体动作执行函数

async def _action_monitor_price(params: dict) -> dict:
    """监控价格 — 闲鱼使用真实采集，其他平台模拟。

    Args:
        params: 动作参数，包含 product_name, platforms, price_threshold 等

    Returns:
        价格监控结果字典
    """
    product_name = params.get("product_name", "未知商品")
    platforms = params.get("platforms", ["xianyu", "taobao", "xiaohongshu"])
    price_threshold = params.get("price_threshold")

    base_price = random.uniform(100, 500)
    price_data: dict[str, dict] = {}

    # Phase A: 闲鱼使用真实价格采集，其他平台继续模拟
    if "xianyu" in platforms:
        try:
            from empire.arbitrage.xianyu_adapter import search_prices_cached
            xianyu_result = await search_prices_cached(product_name, max_items=20)
            if xianyu_result.get("success") and xianyu_result.get("price_stats", {}).get("count", 0) > 0:
                stats = xianyu_result["price_stats"]
                price_data["xianyu"] = {
                    "price": stats["avg"],
                    "min_price": stats["min"],
                    "max_price": stats["max"],
                    "median_price": stats["median"],
                    "in_stock": True,
                    "sellers": stats["count"],
                    "sample_count": stats["count"],
                    "source": "real",
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                log.info("闲鱼真实价格采集: %s, 均价=%.2f, 样本=%d",
                         product_name, stats["avg"], stats["count"])
            else:
                # 采集失败时降级为模拟
                log.warning("闲鱼价格采集失败，降级为模拟数据: %s", xianyu_result.get("error"))
                price_data["xianyu"] = _simulate_platform_price(base_price, "xianyu")
        except Exception as e:
            log.warning("闲鱼价格采集异常，降级为模拟: %s", e)
            price_data["xianyu"] = _simulate_platform_price(base_price, "xianyu")

    # 其他平台继续使用模拟数据
    for platform in platforms:
        if platform == "xianyu" and platform in price_data:
            continue
        price_data[platform] = _simulate_platform_price(base_price, platform)

    prices = [v["price"] for v in price_data.values()]
    min_price = min(prices) if prices else 0
    max_price = max(prices) if prices else 0
    avg_price = round(sum(prices) / len(prices), 2) if prices else 0

    alerts: list[str] = []
    if price_threshold is not None:
        if min_price < price_threshold:
            alerts.append(f"低价预警: {min_price} 低于阈值 {price_threshold}")
        if max_price > price_threshold * 2:
            alerts.append(f"高价预警: {max_price} 超过阈值 {price_threshold * 2}")

    return {
        "product_name": product_name,
        "platforms": platforms,
        "price_data": price_data,
        "min_price": min_price,
        "max_price": max_price,
        "avg_price": avg_price,
        "price_spread": round(max_price - min_price, 2),
        "alerts": alerts,
        "monitored_at": datetime.now(timezone.utc).isoformat(),
    }


def _simulate_platform_price(base_price: float, platform: str) -> dict:
    """模拟单个平台的价格数据（保留作为其他平台的 fallback）。"""
    platform_multiplier = {
        "xianyu": 0.85,
        "taobao": 1.00,
        "xiaohongshu": 1.15,
        "douyin": 1.08,
        "weibo": 0.92,
    }.get(platform, 1.0)
    noise = random.uniform(0.90, 1.10)
    price = round(base_price * platform_multiplier * noise, 2)
    return {
        "price": price,
        "in_stock": random.random() > 0.2,
        "sellers": random.randint(3, 50),
        "source": "simulated",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_monitor_stock(params: dict) -> dict:
    """监控库存 — 模拟在各平台检查库存情况。

    Args:
        params: 动作参数，包含 product_name, platforms, stock_threshold 等

    Returns:
        库存监控结果字典
    """
    product_name = params.get("product_name", "未知商品")
    platforms = params.get("platforms", ["xianyu", "taobao"])
    stock_threshold = params.get("stock_threshold", 5)

    stock_data: dict[str, dict] = {}
    low_stock_platforms: list[str] = []
    out_of_stock_platforms: list[str] = []

    for platform in platforms:
        stock = random.randint(0, 100)
        in_stock = stock > 0
        is_low = 0 < stock < stock_threshold

        stock_data[platform] = {
            "stock": stock,
            "in_stock": in_stock,
            "is_low_stock": is_low,
            "seller_count": random.randint(1, 20),
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }

        if not in_stock:
            out_of_stock_platforms.append(platform)
        elif is_low:
            low_stock_platforms.append(platform)

    alerts: list[str] = []
    if out_of_stock_platforms:
        alerts.append(f"缺货平台: {', '.join(out_of_stock_platforms)}")
    if low_stock_platforms:
        alerts.append(f"低库存平台: {', '.join(low_stock_platforms)}")

    return {
        "product_name": product_name,
        "platforms": platforms,
        "stock_data": stock_data,
        "low_stock_platforms": low_stock_platforms,
        "out_of_stock_platforms": out_of_stock_platforms,
        "alerts": alerts,
        "monitored_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_monitor_keyword(params: dict) -> dict:
    """监控关键词 — 模拟在各平台监控关键词热度和讨论量。

    Args:
        params: 动作参数，包含 keywords, platforms, duration_hours 等

    Returns:
        关键词监控结果字典
    """
    keywords = params.get("keywords", [])
    platforms = params.get("platforms", ["weibo", "xiaohongshu", "douyin"])
    alert_on_trend = params.get("alert_on_trend", True)

    if not keywords:
        return {"error": "未指定监控关键词", "monitored_at": datetime.now(timezone.utc).isoformat()}

    keyword_data: dict[str, dict] = {}
    trending_keywords: list[str] = []

    for kw in keywords:
        platform_stats: dict[str, dict] = {}
        total_volume = 0
        for platform in platforms:
            volume = random.randint(100, 10000)
            growth_rate = random.uniform(-0.3, 0.5)
            sentiment = random.choice(["positive", "neutral", "negative"])
            platform_stats[platform] = {
                "volume": volume,
                "growth_rate": round(growth_rate, 4),
                "sentiment": sentiment,
                "hotness": round(random.uniform(0, 100), 1),
            }
            total_volume += volume

        avg_growth = sum(s["growth_rate"] for s in platform_stats.values()) / len(platform_stats)
        keyword_data[kw] = {
            "total_volume": total_volume,
            "avg_growth_rate": round(avg_growth, 4),
            "platform_stats": platform_stats,
            "trend": "rising" if avg_growth > 0.15 else ("falling" if avg_growth < -0.1 else "stable"),
        }

        if avg_growth > 0.2:
            trending_keywords.append(kw)

    alerts: list[str] = []
    if alert_on_trend and trending_keywords:
        alerts.append(f"趋势上升关键词: {', '.join(trending_keywords)}")

    return {
        "keywords": keywords,
        "platforms": platforms,
        "keyword_data": keyword_data,
        "trending_keywords": trending_keywords,
        "alerts": alerts,
        "monitored_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_fetch_social_trend(params: dict) -> dict:
    """获取社媒热度 — 模拟获取各社交媒体平台的 trending 话题和热度数据。

    Args:
        params: 动作参数，包含 platforms, topic, time_range, top_n 等

    Returns:
        社媒热度结果字典
    """
    platforms = params.get("platforms", ["weibo", "xiaohongshu", "douyin", "bilibili"])
    topic = params.get("topic", "")
    time_range = params.get("time_range", "24h")
    top_n = params.get("top_n", 20)

    # 模拟话题模板
    topic_pool = [
        "AI绘画新模型发布", "ChatGPT新功能", "iPhone17爆料", "双十一攻略",
        "国货品牌崛起", "露营装备推荐", "考研倒计时", "新能源车降价",
        "职场穿搭指南", "减脂餐食谱", "宠物用品测评", "开学季好物",
        "暑期旅游攻略", "基金投资策略", "智能家居搭建", "健身打卡",
        "二手书淘宝", "数码好物分享", "美妆新品速递", "盲盒开箱",
    ]

    # 如果有指定话题，加入池中
    if topic:
        topic_pool.insert(0, topic)

    platform_trends: dict[str, list[dict]] = {}
    all_topics: dict[str, dict] = {}

    for platform in platforms:
        # 每个平台生成 top_n 个话题
        trends = []
        selected = random.sample(topic_pool, min(top_n, len(topic_pool)))

        for rank, t in enumerate(selected, 1):
            heat_score = round(random.uniform(50, 100), 1)
            volume = random.randint(10000, 5000000)
            growth = round(random.uniform(-0.2, 0.8), 4)
            sentiment = random.choice(["positive", "neutral", "negative"])

            trend_item = {
                "rank": rank,
                "topic": t,
                "heat_score": heat_score,
                "volume": volume,
                "growth_rate": growth,
                "sentiment": sentiment,
                "trend": "rising" if growth > 0.2 else ("falling" if growth < -0.1 else "stable"),
            }
            trends.append(trend_item)

            # 聚合到全局话题统计
            if t not in all_topics:
                all_topics[t] = {"platforms": [], "total_volume": 0, "max_heat": 0}
            all_topics[t]["platforms"].append(platform)
            all_topics[t]["total_volume"] += volume
            all_topics[t]["max_heat"] = max(all_topics[t]["max_heat"], heat_score)

        platform_trends[platform] = trends

    # 生成跨平台热门话题排行
    cross_platform_ranking = sorted(
        [{"topic": k, "platform_count": len(v["platforms"]),
          "total_volume": v["total_volume"], "max_heat": v["max_heat"],
          "platforms": v["platforms"]}
         for k, v in all_topics.items()],
        key=lambda x: x["total_volume"],
        reverse=True,
    )[:top_n]

    # 识别爆点话题（多平台同时上升）
    hot_topics = [
        item for item in cross_platform_ranking
        if item["platform_count"] >= 2 and item["total_volume"] > 1000000
    ]

    return {
        "platforms": platforms,
        "topic_filter": topic or "all",
        "time_range": time_range,
        "platform_trends": platform_trends,
        "cross_platform_ranking": cross_platform_ranking[:10],
        "hot_topics": hot_topics,
        "total_topics_tracked": len(all_topics),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_create_listing(params: dict) -> dict:
    """创建商品链接 — 闲鱼使用真实发布，其他平台模拟。

    Args:
        params: 动作参数，包含 product_name, platform, price, description 等

    Returns:
        商品链接创建结果字典
    """
    product_name = params.get("product_name", "未知商品")
    platform = params.get("platform", "xianyu")
    price = params.get("price", 0)
    description = params.get("description", "")
    images = params.get("images", [])
    category = params.get("category", "")

    # 如果没有描述，使用模板生成
    if not description:
        description = _generate_listing_description(product_name, platform, price)

    # 生成商品标题
    title = _generate_listing_title(product_name, platform)

    # Phase A: 闲鱼使用真实发布器，其他平台继续模拟
    if platform == "xianyu":
        try:
            from empire.arbitrage.xianyu_adapter import publish_listing
            xianyu_result = await publish_listing(
                title=title,
                price=float(price),
                description=description,
                images=images,
                category=category,
                headless=True,
            )
            if xianyu_result.get("success"):
                log.info("闲鱼真实上架成功: %s (listing_id=%s)",
                         title, xianyu_result.get("listing_id"))
                return {
                    "product_name": product_name,
                    "platform": platform,
                    "title": title,
                    "description": description,
                    "price": price,
                    "listing_id": xianyu_result.get("listing_id", ""),
                    "listing_url": xianyu_result.get("url", ""),
                    "status": "created",
                    "source": "real",
                    "note": xianyu_result.get("note", ""),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            else:
                log.warning("闲鱼上架失败，降级为模拟: %s", xianyu_result.get("error"))
        except Exception as e:
            log.warning("闲鱼上架异常，降级为模拟: %s", e)

    # 模拟创建商品链接（非闲鱼平台或闲鱼失败时的 fallback）
    listing_id = f"LIST-{platform.upper()}-{random.randint(10000, 99999)}"
    listing_url = f"https://{platform}.example.com/item/{listing_id}"

    return {
        "product_name": product_name,
        "platform": platform,
        "title": title,
        "description": description,
        "price": price,
        "listing_id": listing_id,
        "listing_url": listing_url,
        "status": "created",
        "source": "simulated",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_update_price(params: dict) -> dict:
    """调整价格 — 闲鱼使用真实调价，其他平台模拟。

    Args:
        params: 动作参数，包含 listing_id, platform, new_price, reason 等

    Returns:
        价格调整结果字典
    """
    listing_id = params.get("listing_id", "")
    platform = params.get("platform", "")
    new_price = params.get("new_price", 0)
    old_price = params.get("old_price", 0)
    reason = params.get("reason", "市场调价")
    min_price = params.get("min_price", 0)
    max_price = params.get("max_price", 0)

    # 价格区间校验
    adjusted_price = new_price
    if min_price > 0 and new_price < min_price:
        adjusted_price = min_price
        reason += f"（低于最低价 {min_price}，已调整）"
    if max_price > 0 and new_price > max_price:
        adjusted_price = max_price
        reason += f"（超过最高价 {max_price}，已调整）"

    price_change = adjusted_price - old_price if old_price > 0 else 0
    change_percent = round((price_change / old_price) * 100, 2) if old_price > 0 else 0.0

    # Phase A: 闲鱼使用真实调价
    source = "simulated"
    if platform == "xianyu" and listing_id:
        try:
            from empire.arbitrage.xianyu_adapter import update_listing_price
            result = await update_listing_price(listing_id, float(adjusted_price))
            if result.get("success"):
                source = "real"
                log.info("闲鱼调价成功: %s -> %d", listing_id, adjusted_price)
        except Exception as e:
            log.warning("闲鱼调价异常: %s", e)

    return {
        "listing_id": listing_id,
        "platform": platform,
        "old_price": old_price,
        "new_price": adjusted_price,
        "price_change": price_change,
        "change_percent": change_percent,
        "reason": reason,
        "status": "updated",
        "source": source,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_delist(params: dict) -> dict:
    """下架商品 — 闲鱼使用真实下架，其他平台模拟。

    Args:
        params: 动作参数，包含 listing_id, platform, reason 等

    Returns:
        下架结果字典
    """
    listing_id = params.get("listing_id", "")
    platform = params.get("platform", "")
    reason = params.get("reason", "手动下架")

    # Phase A: 闲鱼使用真实下架
    source = "simulated"
    if platform == "xianyu" and listing_id:
        try:
            from empire.arbitrage.xianyu_adapter import delist_item
            result = await delist_item(listing_id, reason=reason)
            if result.get("success"):
                source = "real"
                log.info("闲鱼下架成功: %s", listing_id)
        except Exception as e:
            log.warning("闲鱼下架异常: %s", e)

    return {
        "listing_id": listing_id,
        "platform": platform,
        "reason": reason,
        "status": "delisted",
        "source": source,
        "delisted_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_auto_order(params: dict) -> dict:
    """自动采购 — 模拟在低价平台自动下单采购。

    Args:
        params: 动作参数，包含 product_name, platform, quantity, max_price 等

    Returns:
        采购结果字典
    """
    product_name = params.get("product_name", "未知商品")
    platform = params.get("platform", "")
    quantity = params.get("quantity", 1)
    max_price = params.get("max_price", 0)

    # 模拟采购价格
    unit_price = round(random.uniform(max_price * 0.7, max_price * 0.95), 2) if max_price > 0 else round(random.uniform(100, 300), 2)
    total_cost = round(unit_price * quantity, 2)

    order_id = f"ORD-{platform.upper()}-{random.randint(10000, 99999)}"

    return {
        "product_name": product_name,
        "platform": platform,
        "quantity": quantity,
        "unit_price": unit_price,
        "actual_price": unit_price,  # alias for compatibility
        "total_cost": total_cost,
        "max_price": max_price,
        "order_id": order_id,
        "status": "ordered",
        "ordered_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_generate_content(params: dict) -> dict:
    """AI生成内容 — 调用LLM生成营销文案、种草内容等。

    如果LLM不可用，使用模板生成内容。

    Args:
        params: 动作参数，包含 content_type, topic, platform, keywords 等

    Returns:
        内容生成结果字典
    """
    content_type = params.get("content_type", "种草文案")
    topic = params.get("topic", "")
    platform = params.get("platform", "xiaohongshu")
    keywords = params.get("keywords", [])
    tone = params.get("tone", "轻松活泼")
    word_count = params.get("word_count", 300)

    # 尝试使用LLM生成内容
    content = await _llm_generate_content(content_type, topic, platform, keywords, tone, word_count)

    # 如果LLM不可用，使用模板生成
    if not content:
        content = _template_generate_content(content_type, topic, platform, keywords, tone)
        source = "template"
    else:
        source = "llm"

    # 生成标题
    title = _generate_content_title(content_type, topic, platform)

    # 生成标签
    tags = _generate_tags(topic, keywords, platform)

    return {
        "content_type": content_type,
        "topic": topic,
        "platform": platform,
        "title": title,
        "content": content,
        "tags": tags,
        "word_count": len(content),
        "source": source,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_publish_content(params: dict) -> dict:
    """发布内容 — 模拟将内容发布到目标平台。

    Args:
        params: 动作参数，包含 content, platform, title, tags 等

    Returns:
        内容发布结果字典
    """
    content = params.get("content", "")
    platform = params.get("platform", "")
    title = params.get("title", "")
    tags = params.get("tags", [])

    post_id = f"POST-{platform.upper()}-{random.randint(10000, 99999)}"
    post_url = f"https://{platform}.example.com/post/{post_id}"

    return {
        "platform": platform,
        "title": title,
        "content_length": len(content),
        "tags": tags,
        "post_id": post_id,
        "post_url": post_url,
        "status": "published",
        "published_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_auto_reply(params: dict) -> dict:
    """自动回复 — 模拟自动回复客户咨询。

    Args:
        params: 动作参数，包含 platform, message_type, custom_reply 等

    Returns:
        自动回复结果字典
    """
    platform = params.get("platform", "")
    message_type = params.get("message_type", "product_inquiry")
    custom_reply = params.get("custom_reply", "")
    faq_enabled = params.get("faq_enabled", True)

    # 根据消息类型选择回复模板
    if custom_reply:
        reply = custom_reply
    elif faq_enabled:
        reply_templates = {
            "product_inquiry": "您好！感谢咨询，商品有货，可以拍下后24小时内发货。如有其他问题随时联系~",
            "price_inquiry": "您好！当前价格为页面上显示价格，已是优惠价。多件购买可以申请额外折扣~",
            "shipping_inquiry": "您好！默认发顺丰，24小时内发货，一般2-3天到货。偏远地区可能稍慢~",
            "after_sale": "您好！商品支持7天无理由退换，如有质量问题请拍照发我们，第一时间处理~",
        }
        reply = reply_templates.get(message_type, "您好！感谢咨询，稍后人工客服会为您详细解答~")
    else:
        reply = "您好！您的消息已收到，客服将尽快回复~"

    return {
        "platform": platform,
        "message_type": message_type,
        "reply": reply,
        "reply_method": "custom" if custom_reply else "faq",
        "status": "replied",
        "replied_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_send_alert(params: dict) -> dict:
    """发送告警 — 生成并发送告警通知。

    Args:
        params: 动作参数，包含 alert_type, level, message, channels 等

    Returns:
        告警发送结果字典
    """
    alert_type = params.get("alert_type", "price_change")
    level = params.get("level", "warning")
    message = params.get("message", "")
    channels = params.get("channels", ["in_app"])
    recipient = params.get("recipient", "")

    # 告警级别映射
    level_map = {
        "info": "ℹ️ 提示",
        "warning": "⚠️ 警告",
        "error": "❌ 错误",
        "critical": "🚨 严重",
    }
    level_label = level_map.get(level, "⚠️ 警告")

    # 构建告警内容
    alert_content = f"{level_label}\n类型: {alert_type}\n内容: {message}"
    if recipient:
        alert_content += f"\n接收人: {recipient}"

    # 模拟发送到各渠道
    sent_channels: list[str] = []
    for channel in channels:
        # 模拟发送成功
        sent_channels.append(channel)

    return {
        "alert_type": alert_type,
        "level": level,
        "message": message,
        "channels": channels,
        "sent_channels": sent_channels,
        "recipient": recipient,
        "alert_content": alert_content,
        "status": "sent",
        "sent_at": datetime.now(timezone.utc).isoformat(),
    }


async def _action_daily_report(params: dict) -> dict:
    """生成日报 — 汇总当日套利动作执行情况。

    Args:
        params: 动作参数，包含 report_date, include_strategies 等

    Returns:
        日报结果字典
    """
    report_date = params.get("report_date")
    include_strategies = params.get("include_strategies", True)
    include_actions = params.get("include_actions", True)
    include_revenue = params.get("include_revenue", True)

    today = report_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # 查询当日数据
    report_data: dict[str, Any] = {"report_date": today}

    if include_strategies:
        async with SessionLocal() as session:
            # 当日策略统计
            stmt = select(ArbitrageStrategy).where(
                func.date(ArbitrageStrategy.created_at) == today
            )
            result = await session.execute(stmt)
            strategies = result.scalars().all()

            report_data["strategies"] = {
                "total": len(strategies),
                "by_status": _count_by_field(strategies, "status"),
                "by_mode": _count_by_field(strategies, "strategy_mode"),
                "avg_score": round(
                    sum(s.overall_score for s in strategies) / len(strategies), 1
                ) if strategies else 0,
                "avg_profit_rate": round(
                    sum(s.estimated_profit_rate for s in strategies) / len(strategies), 4
                ) if strategies else 0,
            }

    if include_actions:
        async with SessionLocal() as session:
            # 当日动作统计
            stmt = select(TradingAction).where(
                func.date(TradingAction.created_at) == today
            )
            result = await session.execute(stmt)
            actions = result.scalars().all()

            report_data["actions"] = {
                "total": len(actions),
                "by_status": _count_by_field(actions, "status"),
                "by_type": _count_by_field(actions, "action_type"),
                "success_rate": round(
                    sum(1 for a in actions if a.status == "success") / len(actions), 4
                ) if actions else 0,
            }

    if include_revenue:
        # 模拟营收数据
        report_data["revenue"] = {
            "estimated_revenue": round(random.uniform(500, 5000), 2),
            "orders": random.randint(5, 50),
            "avg_order_value": round(random.uniform(50, 200), 2),
        }

    # 生成日报文本
    report_text = _build_daily_report_text(report_data)
    report_data["report_text"] = report_text

    return {
        "report_date": today,
        "report_data": report_data,
        "status": "generated",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


# ------------------------------------------------------------------ 从策略生成动作

async def create_actions_from_strategy(strategy_id: int) -> list[dict]:
    """从策略生成交易动作。

    读取 ArbitrageStrategy.action_plan，为每个步骤创建 TradingAction 记录。

    Args:
        strategy_id: 套利策略ID

    Returns:
        创建的交易动作列表
    """
    async with SessionLocal() as session:
        strategy = await session.get(ArbitrageStrategy, strategy_id)
        if strategy is None:
            log.error("套利策略不存在: id=%d", strategy_id)
            return []

        action_plan = strategy.action_plan or []
        if not action_plan:
            log.warning("策略 #%d 没有行动方案", strategy_id)
            return []

        created_actions: list[dict] = []

        for step in action_plan:
            action_type = step.get("action", "")
            detail = step.get("detail", "")
            automation = step.get("automation", "半自动")
            step_num = step.get("step", 0)

            # 获取动作定义
            action_def = ACTION_DEFINITIONS.get(action_type, {})
            action_name = action_def.get("name_cn", action_type)

            # 构建默认参数
            default_params = action_def.get("default_params", {})
            params = dict(default_params)
            # 从策略信息中填充参数
            params["strategy_id"] = strategy_id
            params["event_title"] = strategy.event_title
            params["detail"] = detail

            # 从利润预估中提取价格信息
            profit_est = strategy.profit_estimation or {}
            if action_type in ("create_listing", "update_price"):
                sell_price_str = profit_est.get("estimated_sell_price", "")
                if sell_price_str and "-" in sell_price_str:
                    try:
                        price_low, price_high = sell_price_str.split("-")
                        params["price"] = int(price_high.strip())
                        params["min_price"] = int(price_low.strip())
                        params["max_price"] = int(price_high.strip())
                    except (ValueError, IndexError):
                        pass

            # 根据自动化程度设置优先级
            # 全自动 → 优先级高（数字小），半自动 → 中等，手动 → 低
            priority_map = {"全自动": 2, "半自动": 5, "手动": 8}
            priority = priority_map.get(automation, 5)

            # 创建交易动作记录
            action = TradingAction(
                strategy_id=strategy_id,
                hot_event_id=strategy.hot_event_id,
                action_type=action_type,
                action_name=action_name,
                target_platform=params.get("platform", ""),
                params=params,
                status=ActionStatus.PENDING.value,
                priority=priority,
                scheduled_at=datetime.now(timezone.utc),
            )
            session.add(action)
            await session.flush()

            created_actions.append({
                "action_id": action.id,
                "step": step_num,
                "action_type": action_type,
                "action_name": action_name,
                "detail": detail,
                "automation": automation,
                "priority": priority,
            })

            log.info(
                "创建动作 #%d [%s] 步骤%d: %s",
                action.id, action_type, step_num, detail[:50],
            )

        # 更新策略状态为执行中
        strategy.status = "executing"
        await session.commit()

    log.info("策略 #%d 生成了 %d 个交易动作", strategy_id, len(created_actions))
    return created_actions


# ------------------------------------------------------------------ 动作统计

async def get_action_stats() -> dict:
    """获取动作执行统计。

    Returns:
        统计信息字典，包含按状态、类型、优先级的统计
    """
    async with SessionLocal() as session:
        # 总数统计
        stmt = select(TradingAction)
        result = await session.execute(stmt)
        all_actions = result.scalars().all()

        total = len(all_actions)
        if total == 0:
            return {
                "total": 0,
                "by_status": {},
                "by_type": {},
                "by_category": {},
                "success_rate": 0,
                "recent_actions": [],
            }

        # 按状态统计
        by_status: dict[str, int] = {}
        for a in all_actions:
            by_status[a.status] = by_status.get(a.status, 0) + 1

        # 按类型统计
        by_type: dict[str, int] = {}
        for a in all_actions:
            by_type[a.action_type] = by_type.get(a.action_type, 0) + 1

        # 按类别统计
        by_category: dict[str, int] = {}
        for a in all_actions:
            action_def = ACTION_DEFINITIONS.get(a.action_type, {})
            category = action_def.get("category", "其他")
            by_category[category] = by_category.get(category, 0) + 1

        # 成功率
        success_count = by_status.get("success", 0)
        completed = success_count + by_status.get("failed", 0)
        success_rate = round(success_count / completed, 4) if completed > 0 else 0.0

        # 最近动作（按创建时间倒序，取前10）
        recent = sorted(all_actions, key=lambda a: a.created_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)[:10]
        recent_actions = [
            {
                "id": a.id,
                "action_type": a.action_type,
                "action_name": a.action_name,
                "status": a.status,
                "priority": a.priority,
                "target_platform": a.target_platform,
                "created_at": a.created_at.isoformat() if a.created_at else None,
                "completed_at": a.completed_at.isoformat() if a.completed_at else None,
                "error_message": a.error_message[:100] if a.error_message else "",
            }
            for a in recent
        ]

        return {
            "total": total,
            "by_status": by_status,
            "by_type": by_type,
            "by_category": by_category,
            "success_rate": success_rate,
            "pending_count": by_status.get("pending", 0),
            "running_count": by_status.get("running", 0),
            "success_count": success_count,
            "failed_count": by_status.get("failed", 0),
            "skipped_count": by_status.get("skipped", 0),
            "recent_actions": recent_actions,
        }


# ------------------------------------------------------------------ LLM调用

async def _llm_generate_content(
    content_type: str,
    topic: str,
    platform: str,
    keywords: list[str],
    tone: str,
    word_count: int,
) -> str:
    """通过LLM生成内容。

    如果LLM不可用或调用失败，返回空字符串（调用方会降级为模板生成）。

    Args:
        content_type: 内容类型
        topic: 主题
        platform: 目标平台
        keywords: 关键词列表
        tone: 语气风格
        word_count: 目标字数

    Returns:
        生成的内容文本，失败时返回空字符串
    """
    if not settings.openai_api_key:
        return ""

    platform_style = {
        "xiaohongshu": "小红书风格：使用emoji，分段清晰，结尾加话题标签",
        "douyin": "抖音风格：开头吸引眼球，短句为主，节奏感强",
        "weibo": "微博风格：简洁有力，话题感强，适合转发",
        "taobao": "淘宝风格：突出卖点，参数清晰，促成购买",
        "xianyu": "闲鱼风格：口语化，真诚描述，突出性价比",
    }.get(platform, "通用风格：清晰简洁，重点突出")

    system_prompt = (
        "你是一个专业的电商内容创作者。请根据要求生成营销内容。\n"
        "要求:\n"
        f"1. 内容类型: {content_type}\n"
        f"2. 主题: {topic}\n"
        f"3. 目标平台: {platform}（{platform_style}）\n"
        f"4. 关键词: {', '.join(keywords) if keywords else '无'}\n"
        f"5. 语气风格: {tone}\n"
        f"6. 目标字数: 约{word_count}字\n"
        "请直接输出内容文本，不要加额外说明。"
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"请为「{topic}」生成一篇{content_type}。"},
    ]

    return await _call_llm(messages, temperature=0.7, max_tokens=1024)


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


# ------------------------------------------------------------------ 辅助函数: 内容生成

def _generate_listing_description(product_name: str, platform: str, price: int) -> str:
    """使用模板生成商品描述。"""
    templates = [
        f"【{product_name}】现货速发！品质保证，支持验货。\n"
        f"价格实惠，仅需 {price} 元。\n"
        f"24小时内发货，顺丰包邮。\n"
        f"如有问题随时联系客服~",

        f"热销商品【{product_name}】\n"
        f"✅ 正品保证，假一赔十\n"
        f"✅ 现货充足，快速发货\n"
        f"✅ 售后无忧，7天无理由退换\n"
        f"限时特价 {price} 元，手慢无！",

        f"【{product_name}】\n"
        f"最新到货，数量有限！\n"
        f"市场价远高于此，捡漏速来。\n"
        f"定价 {price} 元，诚心出。\n"
        f"看上的直接拍，优先发货。",
    ]
    return random.choice(templates)


def _generate_listing_title(product_name: str, platform: str) -> str:
    """使用模板生成商品标题。"""
    prefixes = ["【现货速发】", "【正品保证】", "【限时特惠】", "【捡漏好物】", "【热销推荐】"]
    suffixes = ["包邮", "急出", "品质保证", "假一赔十", "24h发货"]
    prefix = random.choice(prefixes)
    suffix = random.choice(suffixes)
    return f"{prefix}{product_name} {suffix}"


def _template_generate_content(
    content_type: str,
    topic: str,
    platform: str,
    keywords: list[str],
    tone: str,
) -> str:
    """使用模板生成内容（LLM不可用时的降级方案）。"""
    kw_str = " ".join(f"#{kw}" for kw in keywords) if keywords else f"#{topic}"

    if content_type == "种草文案":
        return (
            f"今天分享一个超赞的发现！\n\n"
            f"最近被{topic}刷屏了，忍不住入手了一个，真的太香了！\n\n"
            f"先说优点:\n"
            f"1. 品质在线，做工精细\n"
            f"2. 性价比超高，同款对比过好几家\n"
            f"3. 发货速度快，包装也很用心\n\n"
            f"使用体验: 完全超出预期，真心推荐给大家！\n\n"
            f"如果你也在找{topic}，真的可以冲！\n\n"
            f"{kw_str}\n"
        )
    elif content_type == "商品描述":
        return (
            f"【{topic}】\n\n"
            f"产品亮点:\n"
            f"- 精选材质，品质保证\n"
            f"- 热门爆款，限时特价\n"
            f"- 现货充足，24小时内发货\n"
            f"- 支持7天无理由退换\n\n"
            f"购买须知: 拍下后请备注颜色/型号，如有疑问请先联系客服。\n"
        )
    elif content_type == "营销文案":
        return (
            f"🔥 {topic} 火爆来袭！\n\n"
            f"还在犹豫什么？现在就是最好的时机！\n"
            f"限量发售，先到先得！\n\n"
            f"错过再等一年，赶紧行动吧！\n"
            f"{kw_str}\n"
        )
    else:
        return (
            f"关于「{topic}」\n\n"
            f"这是一个值得关注的话题。\n"
            f"如果你感兴趣，欢迎了解更多详情。\n\n"
            f"{kw_str}\n"
        )


def _generate_content_title(content_type: str, topic: str, platform: str) -> str:
    """生成内容标题。"""
    title_templates = {
        "种草文案": [
            f"被{topic}刷屏了！真心推荐",
            f"{topic}入手测评，不吹不黑",
            f"终于买到{topic}了！太香了",
        ],
        "商品描述": [
            f"【{topic}】现货速发",
            f"{topic} 限时特价",
            f"热销{topic} 品质保证",
        ],
        "营销文案": [
            f"{topic} 火爆来袭！",
            f"限量{topic} 先到先得",
            f"错过等一年！{topic}特价",
        ],
    }
    templates = title_templates.get(content_type, [f"关于{topic}"])
    return random.choice(templates)


def _generate_tags(topic: str, keywords: list[str], platform: str) -> list[str]:
    """生成内容标签。"""
    tags = [topic]
    if keywords:
        tags.extend(keywords[:3])
    # 平台相关标签
    platform_tags = {
        "xiaohongshu": ["好物推荐", "种草", "测评"],
        "douyin": ["好物分享", "推荐", "爆款"],
        "weibo": ["热门", "推荐", "好物"],
    }
    tags.extend(platform_tags.get(platform, ["推荐"]))
    # 去重并限制数量
    return list(dict.fromkeys(tags))[:8]


# ------------------------------------------------------------------ 辅助函数: 日报

def _count_by_field(items: list, field: str) -> dict[str, int]:
    """按指定字段统计数量。"""
    counts: dict[str, int] = {}
    for item in items:
        value = getattr(item, field, "unknown")
        counts[value] = counts.get(value, 0) + 1
    return counts


def _build_daily_report_text(report_data: dict) -> str:
    """构建日报文本。"""
    lines: list[str] = []
    lines.append(f"=== 套利日报 {report_data.get('report_date', 'N/A')} ===")
    lines.append("")

    if "strategies" in report_data:
        s = report_data["strategies"]
        lines.append("【策略概况】")
        lines.append(f"  新增策略: {s['total']} 个")
        lines.append(f"  平均得分: {s['avg_score']}")
        lines.append(f"  平均利润率: {s['avg_profit_rate'] * 100:.1f}%")
        if s["by_status"]:
            status_str = ", ".join(f"{k}: {v}" for k, v in s["by_status"].items())
            lines.append(f"  状态分布: {status_str}")
        lines.append("")

    if "actions" in report_data:
        a = report_data["actions"]
        lines.append("【动作执行】")
        lines.append(f"  总动作数: {a['total']}")
        lines.append(f"  成功率: {a['success_rate'] * 100:.1f}%")
        if a["by_status"]:
            status_str = ", ".join(f"{k}: {v}" for k, v in a["by_status"].items())
            lines.append(f"  状态分布: {status_str}")
        lines.append("")

    if "revenue" in report_data:
        r = report_data["revenue"]
        lines.append("【营收概况】")
        lines.append(f"  预估营收: ¥{r['estimated_revenue']}")
        lines.append(f"  订单数: {r['orders']}")
        lines.append(f"  客单价: ¥{r['avg_order_value']}")
        lines.append("")

    lines.append("=== 报告结束 ===")
    return "\n".join(lines)


# ------------------------------------------------------------------ 查询辅助

async def get_actions(
    status: str | None = None,
    action_type: str | None = None,
    strategy_id: int | None = None,
    limit: int = 50,
) -> list[dict]:
    """查询交易动作列表。

    Args:
        status: 状态过滤
        action_type: 动作类型过滤
        strategy_id: 策略ID过滤
        limit: 返回数量上限

    Returns:
        交易动作列表
    """
    async with SessionLocal() as session:
        stmt = select(TradingAction).order_by(
            TradingAction.priority.asc(),
            TradingAction.created_at.desc(),
        )
        if status:
            stmt = stmt.where(TradingAction.status == status)
        if action_type:
            stmt = stmt.where(TradingAction.action_type == action_type)
        if strategy_id:
            stmt = stmt.where(TradingAction.strategy_id == strategy_id)
        stmt = stmt.limit(limit)
        result = await session.execute(stmt)
        actions = result.scalars().all()

        return [
            {
                "id": a.id,
                "strategy_id": a.strategy_id,
                "hot_event_id": a.hot_event_id,
                "action_type": a.action_type,
                "action_name": a.action_name,
                "target_platform": a.target_platform,
                "status": a.status,
                "priority": a.priority,
                "error_message": a.error_message[:100] if a.error_message else "",
                "created_at": a.created_at.isoformat() if a.created_at else None,
                "started_at": a.started_at.isoformat() if a.started_at else None,
                "completed_at": a.completed_at.isoformat() if a.completed_at else None,
            }
            for a in actions
        ]


async def get_action_detail(action_id: int) -> dict | None:
    """获取动作详细信息。

    Args:
        action_id: 动作ID

    Returns:
        动作详细信息字典，不存在时返回None
    """
    async with SessionLocal() as session:
        action = await session.get(TradingAction, action_id)
        if action is None:
            return None

        return {
            "id": action.id,
            "strategy_id": action.strategy_id,
            "hot_event_id": action.hot_event_id,
            "action_type": action.action_type,
            "action_name": action.action_name,
            "target_platform": action.target_platform,
            "params": action.params,
            "result": action.result,
            "status": action.status,
            "error_message": action.error_message,
            "priority": action.priority,
            "scheduled_at": action.scheduled_at.isoformat() if action.scheduled_at else None,
            "started_at": action.started_at.isoformat() if action.started_at else None,
            "completed_at": action.completed_at.isoformat() if action.completed_at else None,
            "created_at": action.created_at.isoformat() if action.created_at else None,
        }


async def skip_action(action_id: int, reason: str = "") -> bool:
    """跳过指定动作（标记为skipped）。

    Args:
        action_id: 动作ID
        reason: 跳过原因

    Returns:
        是否成功
    """
    async with SessionLocal() as session:
        action = await session.get(TradingAction, action_id)
        if action is None:
            return False
        action.status = ActionStatus.SKIPPED.value
        action.error_message = reason or "手动跳过"
        action.completed_at = datetime.now(timezone.utc)
        await session.commit()
        log.info("动作 #%d 已跳过: %s", action_id, reason)
        return True


async def retry_action(action_id: int) -> dict:
    """重试失败的动作。

    Args:
        action_id: 动作ID

    Returns:
        执行结果字典
    """
    async with SessionLocal() as session:
        action = await session.get(TradingAction, action_id)
        if action is None:
            return {"error": f"动作 {action_id} 不存在"}
        if action.status != ActionStatus.FAILED.value:
            return {"error": f"动作状态为 {action.status}，只有失败动作可以重试"}

        # 重置状态为待处理
        action.status = ActionStatus.PENDING.value
        action.error_message = ""
        action.started_at = None
        action.completed_at = None
        await session.commit()

    log.info("动作 #%d 已重置，开始重试", action_id)
    return await execute_action(action_id)
