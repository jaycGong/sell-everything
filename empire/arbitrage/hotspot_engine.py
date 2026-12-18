"""热点检测引擎 — 全域供需失衡信号实时探测。

核心能力:
  - detect_hotspots(): 主检测循环，扫描 RawSignal 寻找热点信号
  - analyze_hot_event(): 用 LLM 深度分析热点事件 (含规则降级)
  - get_trending_keywords(): 获取最近 N 小时热门关键词
  - check_calendar_triggers(): 检查事件日历触发 (618/双11/春节等)

检测维度:
  1. 速度异常 — 某关键词在单位时间内声量飙升 (环比增长 > 200%)
  2. 互动异常 — 某帖子互动数据远超同类
  3. 跨平台共振 — 同一关键词在多个平台同时出现声量增长
  4. 日历触发 — 节日/大促等可预测事件
  5. 权威源触发 — 新闻API/官方公告/头部博主等权威信号

热点事件 ID 格式: HOT-YYYYMMDD-NNN
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import func, select

from config.settings import settings
from empire.common.db import HotEvent, RawSignal, SessionLocal

log = logging.getLogger("empire.arbitrage.hotspot")

# 尝试导入品类关键词池 (可选依赖，失败时使用内置最小关键词集)
try:
    from empire.arbitrage.category_graph import get_all_keyword_pairs
    _CATEGORY_KEYWORDS: list[tuple[str, str]] = get_all_keyword_pairs()
except Exception:
    log.warning("无法导入 category_graph 关键词池，使用空集")
    _CATEGORY_KEYWORDS = []


# ======================================================================
# 配置常量
# ======================================================================

# 速度异常: 环比增长阈值 (200% => 当前/上一个 > 3.0)
SPEED_GROWTH_THRESHOLD = 3.0

# 速度异常: 最小绝对声量 (当前窗口内至少出现这么多次才算)
SPEED_MIN_ABSOLUTE = 3

# 互动异常: 超过同类均值的倍数
INTERACTION_ANOMALY_MULTIPLIER = 3.0

# 跨平台共振: 最少平台数
CROSS_PLATFORM_MIN_PLATFORMS = 2

# 检测窗口大小 (分钟)
DETECTION_WINDOW_MINUTES = 60

# LLM 请求超时 (秒)
LLM_TIMEOUT = 60


# ======================================================================
# 内置事件日历
# ======================================================================
CALENDAR_EVENTS: list[dict[str, Any]] = [
    {
        "name": "春节",
        "month": 2,
        "day": 17,
        "type": "traditional_festival",
        "lead_days": 30,
        "related_categories": ["daily.food", "daily.home", "service.local"],
        "arbitrage_hint": "年货礼盒、春联装饰、返乡礼品、保健品需求激增",
        "keywords": ["年货", "礼盒", "春联", "红包", "年夜饭", "送礼"],
    },
    {
        "name": "情人节",
        "month": 2,
        "day": 14,
        "type": "romantic_festival",
        "lead_days": 14,
        "related_categories": ["daily.beauty", "luxury.luxury_goods.jewelry", "service.skill"],
        "arbitrage_hint": "鲜花、珠宝、美妆礼品、情侣定制需求激增",
        "keywords": ["情人节", "礼物", "鲜花", "情侣", "限定"],
    },
    {
        "name": "38女神节",
        "month": 3,
        "day": 8,
        "type": "shopping_festival",
        "lead_days": 10,
        "related_categories": ["daily.beauty", "daily.home", "luxury.luxury_goods"],
        "arbitrage_hint": "美妆护肤、女装、珠宝饰品大促",
        "keywords": ["女神节", "女王节", "38", "美妆", "护肤"],
    },
    {
        "name": "618大促",
        "month": 6,
        "day": 18,
        "type": "shopping_festival",
        "lead_days": 21,
        "related_categories": ["daily.beauty", "daily.home", "luxury.electronics", "daily.maternity"],
        "arbitrage_hint": "全品类大促，电子产品、美妆、家居清仓机会",
        "keywords": ["618", "大促", "满减", "优惠券", "打折"],
    },
    {
        "name": "520表白日",
        "month": 5,
        "day": 20,
        "type": "romantic_festival",
        "lead_days": 7,
        "related_categories": ["luxury.luxury_goods.jewelry", "daily.beauty", "trendy.figure"],
        "arbitrage_hint": "限定礼品、珠宝、潮玩联名款需求增长",
        "keywords": ["520", "表白", "礼物", "限定"],
    },
    {
        "name": "开学季",
        "month": 9,
        "day": 1,
        "type": "seasonal_event",
        "lead_days": 21,
        "related_categories": ["daily.home", "luxury.electronics", "service.skill"],
        "arbitrage_hint": "文具、数码产品、教辅资料、宿舍用品需求激增",
        "keywords": ["开学", "文具", "宿舍", "学生", "教辅"],
    },
    {
        "name": "七夕",
        "month": 8,
        "day": 19,
        "type": "traditional_festival",
        "lead_days": 14,
        "related_categories": ["luxury.luxury_goods.jewelry", "daily.beauty", "trendy.figure"],
        "arbitrage_hint": "珠宝首饰、美妆礼盒、限定潮玩需求增长",
        "keywords": ["七夕", "中国情人节", "礼物", "限定"],
    },
    {
        "name": "双11大促",
        "month": 11,
        "day": 11,
        "type": "shopping_festival",
        "lead_days": 21,
        "related_categories": ["daily.beauty", "daily.home", "luxury.electronics", "daily.maternity"],
        "arbitrage_hint": "年度最大电商大促，全品类囤货/清仓机会",
        "keywords": ["双11", "双十一", "大促", "满减", "优惠券", "尾款"],
    },
    {
        "name": "双12大促",
        "month": 12,
        "day": 12,
        "type": "shopping_festival",
        "lead_days": 14,
        "related_categories": ["daily.home", "daily.food", "daily.beauty"],
        "arbitrage_hint": "双11返场 + 年货预热，家居食品清仓",
        "keywords": ["双12", "双十二", "大促", "清仓", "年货"],
    },
    {
        "name": "圣诞节",
        "month": 12,
        "day": 25,
        "type": "western_festival",
        "lead_days": 14,
        "related_categories": ["trendy.figure", "luxury.luxury_goods", "daily.beauty"],
        "arbitrage_hint": "限定潮玩、奢侈品礼品、美妆圣诞限定需求增长",
        "keywords": ["圣诞", "Christmas", "限定", "礼物", "联名"],
    },
    {
        "name": "国庆黄金周",
        "month": 10,
        "day": 1,
        "type": "holiday",
        "lead_days": 14,
        "related_categories": ["service.local", "daily.food", "luxury.electronics"],
        "arbitrage_hint": "旅游服务、特产食品、数码产品出行需求激增",
        "keywords": ["国庆", "黄金周", "旅游", "出行", "特产"],
    },
    {
        "name": "台风季",
        "month": 7,
        "day": None,  # 持续性季节事件
        "type": "seasonal_event",
        "lead_days": 0,
        "duration_days": 90,
        "related_categories": ["daily.home", "daily.food", "service.local"],
        "arbitrage_hint": "应急物资、囤货食品、防水用品需求突发增长",
        "keywords": ["台风", "暴雨", "囤货", "应急", "防汛"],
    },
    {
        "name": "母亲节",
        "month": 5,
        "day": 10,
        "type": "romantic_festival",
        "lead_days": 10,
        "related_categories": ["daily.beauty", "luxury.luxury_goods.jewelry", "daily.food"],
        "arbitrage_hint": "保健品、美妆、珠宝、鲜花礼品需求增长",
        "keywords": ["母亲节", "礼物", "保健品", "鲜花"],
    },
    {
        "name": "父亲节",
        "month": 6,
        "day": 15,
        "type": "romantic_festival",
        "lead_days": 10,
        "related_categories": ["luxury.luxury_goods.watch", "luxury.electronics", "daily.food"],
        "arbitrage_hint": "腕表、数码产品、酒类礼品需求增长",
        "keywords": ["父亲节", "礼物", "手表", "酒"],
    },
]


# ======================================================================
# 内部辅助函数
# ======================================================================
def _utcnow() -> datetime:
    """获取当前 UTC 时间。"""
    return datetime.now(timezone.utc)


def _extract_signal_keywords(text: str) -> list[str]:
    """从文本中提取关键词 (基于品类关键词池匹配)。

    匹配品类知识图谱中预定义的关键词，返回去重后的命中关键词列表。
    同一关键词可能出现在多个品类的关键词组中，此处去重避免频率统计膨胀。
    """
    if not text:
        return []
    text_lower = text.lower()
    matched: set[str] = set()
    for kw, _cat_code in _CATEGORY_KEYWORDS:
        if kw and kw.lower() in text_lower:
            matched.add(kw)
    return list(matched)


def _extract_all_keywords(text: str) -> list[str]:
    """从文本中提取关键词 (品类关键词池 + 简单中文二元组)。

    用于热门关键词统计，兼顾预定义词和新涌现词。
    返回去重后的关键词列表。
    """
    matched_set: set[str] = set(_extract_signal_keywords(text))

    # 简单中文二元组提取 (捕获未在关键词池中的新词)
    # 仅提取 2-4 字的中文连续片段
    if text:
        cjk_chunks = re.findall(r"[\u4e00-\u9fff]{2,4}", text)
        # 过滤掉太常见的停用词
        stop = {"的话", "一是", "可以", "什么", "怎么", "如果", "因为", "所以", "但是", "这个", "那个"}
        for chunk in cjk_chunks:
            if chunk not in stop and len(chunk) >= 2:
                matched_set.add(chunk)

    return list(matched_set)


async def _generate_event_id(session) -> str:
    """生成热点事件 ID: HOT-YYYYMMDD-NNN。

    查询当天已有的事件数量，递增序号。
    """
    today = _utcnow()
    date_str = today.strftime("%Y%m%d")
    prefix = f"HOT-{date_str}-"

    # 查询当天已有的事件数量
    result = await session.execute(
        select(func.count(HotEvent.id)).where(HotEvent.event_id.like(f"{prefix}%"))
    )
    count = result.scalar() or 0
    return f"{prefix}{count + 1:03d}"


def _get_interaction_score(meta: dict) -> int:
    """从信号的 meta 字典中提取互动总分。

    支持常见的互动指标字段: likes, comments, shares, views, retweets, upvotes。
    """
    if not meta:
        return 0
    score = 0
    for field in ("likes", "comments", "shares", "retweets", "upvotes"):
        val = meta.get(field, 0)
        try:
            score += int(val)
        except (TypeError, ValueError):
            pass
    # views 单独加权 (量级更大)
    views = meta.get("views", 0)
    try:
        score += int(views) // 10
    except (TypeError, ValueError):
        pass
    return score


async def _get_category_for_keyword(keyword: str) -> tuple[int | None, str]:
    """通过关键词查找关联品类，返回 (category_id, category_name)。"""
    try:
        from empire.arbitrage.category_graph import find_category_by_keyword
        matches = await find_category_by_keyword(keyword)
        if matches:
            top = matches[0]
            return top["id"], top["name"]
    except Exception:
        pass
    return None, ""


async def _get_category_for_hit(hit: dict[str, Any]) -> tuple[int | None, str]:
    """根据检测结果查找关联品类。

    对于日历事件，使用 trigger_details.related_categories 中的品类代码查找品类。
    对于权威源事件，使用 trigger_details.related_categories 查找。
    对于其他事件，使用关键词查找品类。
    """
    trigger_type = hit.get("trigger_type", "")
    details = hit.get("trigger_details", {})

    # 日历事件 / 权威源: 使用 related_categories 品类代码查找
    if trigger_type in ("calendar", "authority"):
        related_codes = details.get("related_categories", [])
        if related_codes:
            try:
                from empire.arbitrage.category_graph import get_category_by_code
                for code in related_codes:
                    cat = await get_category_by_code(code)
                    if cat:
                        log.debug("品类映射成功: %s -> id=%d, name=%s", code, cat["id"], cat["name"])
                        return cat["id"], cat["name"]
                log.warning("日历/权威源事件品类映射失败: codes=%s 均未找到", related_codes)
            except Exception as e:
                log.warning("品类映射异常 (codes=%s): %s", related_codes, e)
        # 降级: 用关键词查找
        keyword = hit.get("keyword", "")
        return await _get_category_for_keyword(keyword)

    # 其他事件: 用关键词查找
    keyword = hit.get("keyword", "")
    cat_id, cat_name = await _get_category_for_keyword(keyword)
    if not cat_id:
        log.debug("关键词「%s」未匹配到品类，将尝试创建候选品类节点", keyword)
    return cat_id, cat_name


def _build_event_title(keyword: str, trigger_type: str, details: dict) -> str:
    """根据触发类型构建热点事件标题。"""
    type_names = {
        "speed_anomaly": "声量飙升",
        "interaction_anomaly": "互动爆表",
        "cross_platform": "跨平台共振",
        "calendar": "日历事件",
        "authority": "权威信号",
    }
    action = type_names.get(trigger_type, "热点信号")
    if trigger_type == "cross_platform":
        platforms = details.get("platforms", [])
        return f"[{action}] 「{keyword}」在{','.join(platforms)}等平台同时升温"
    elif trigger_type == "calendar":
        return f"[{action}] 「{keyword}」即将到来"
    elif trigger_type == "interaction_anomaly":
        platform = details.get("platform", "")
        score = details.get("interaction_score", 0)
        return f"[{action}] 「{keyword}」在{platform}互动量达{score}"
    elif trigger_type == "authority":
        source_type = details.get("source_type", "")
        authority_keywords = details.get("authority_keywords", [])
        hint = authority_keywords[0] if authority_keywords else (source_type or "权威信号")
        return f"[{action}] 「{keyword}」触发权威源 ({hint})"
    else:
        change = details.get("volume_change", 0)
        return f"[{action}] 「{keyword}」声量环比增长{change}%"


# ======================================================================
# 检测器: 速度异常
# ======================================================================
async def _detect_speed_anomalies(
    window_minutes: int = DETECTION_WINDOW_MINUTES,
) -> list[dict[str, Any]]:
    """检测关键词声量速度异常 (环比增长 > 200%)。

    比较最近一个窗口与上一个窗口的关键词频率，
    如果某关键词增长超过阈值且绝对量达标，则标记为异常。
    """
    now = _utcnow()
    current_start = now - timedelta(minutes=window_minutes)
    previous_start = current_start - timedelta(minutes=window_minutes)

    anomalies: list[dict[str, Any]] = []

    async with SessionLocal() as session:
        # 查询当前窗口的信号
        cur_result = await session.execute(
            select(RawSignal).where(RawSignal.collected_at >= current_start)
        )
        current_signals = list(cur_result.scalars().all())

        # 查询上一个窗口的信号
        prev_result = await session.execute(
            select(RawSignal).where(
                RawSignal.collected_at >= previous_start,
                RawSignal.collected_at < current_start,
            )
        )
        previous_signals = list(prev_result.scalars().all())

    if not current_signals:
        return []

    # 统计关键词频率
    current_counts: Counter[str] = Counter()
    current_signal_map: dict[str, list[int]] = defaultdict(list)
    for sig in current_signals:
        text = f"{sig.title} {sig.raw_text}"
        kws = _extract_all_keywords(text)
        for kw in kws:
            current_counts[kw] += 1
            current_signal_map[kw].append(sig.id)

    previous_counts: Counter[str] = Counter()
    for sig in previous_signals:
        text = f"{sig.title} {sig.raw_text}"
        kws = _extract_all_keywords(text)
        previous_counts.update(kws)

    # 检测异常增长
    for keyword, cur_count in current_counts.items():
        if cur_count < SPEED_MIN_ABSOLUTE:
            continue

        prev_count = previous_counts.get(keyword, 0)
        if prev_count == 0:
            # 新涌现关键词 (从零到有)
            growth_pct = 999
        else:
            ratio = cur_count / prev_count
            if ratio < SPEED_GROWTH_THRESHOLD:
                continue
            growth_pct = int((ratio - 1) * 100)

        anomalies.append({
            "keyword": keyword,
            "trigger_type": "speed_anomaly",
            "trigger_details": {
                "keyword": keyword,
                "current_count": cur_count,
                "previous_count": prev_count,
                "volume_change": growth_pct,
                "time_window": f"{window_minutes}min",
                "platforms": list({s.platform.value for s in current_signals if keyword in f"{s.title} {s.raw_text}"}),
            },
            "signal_ids": current_signal_map[keyword][:20],
        })

    # 按增长幅度排序，取 top 10
    anomalies.sort(key=lambda x: x["trigger_details"]["volume_change"], reverse=True)
    return anomalies[:10]


# ======================================================================
# 检测器: 互动异常
# ======================================================================
async def _detect_interaction_anomalies(
    window_hours: int = 6,
) -> list[dict[str, Any]]:
    """检测互动数据异常的帖子。

    查询最近 N 小时的信号，计算各平台互动均值，
    如果某信号的互动分数超过同类均值的 N 倍，则标记为异常。
    """
    now = _utcnow()
    since = now - timedelta(hours=window_hours)

    async with SessionLocal() as session:
        result = await session.execute(
            select(RawSignal).where(RawSignal.collected_at >= since)
        )
        signals = list(result.scalars().all())

    if not signals:
        return []

    # 按平台分组计算互动分数
    platform_scores: dict[str, list[int]] = defaultdict(list)
    signal_scores: list[tuple[RawSignal, int]] = []
    for sig in signals:
        score = _get_interaction_score(sig.meta or {})
        if score > 0:
            platform_scores[sig.platform.value].append(score)
            signal_scores.append((sig, score))

    if not signal_scores:
        return []

    # 计算各平台互动均值
    platform_avg: dict[str, float] = {}
    for platform, scores in platform_scores.items():
        platform_avg[platform] = sum(scores) / len(scores)

    anomalies: list[dict[str, Any]] = []
    for sig, score in signal_scores:
        platform = sig.platform.value
        avg = platform_avg.get(platform, 0)
        if avg > 0 and score >= avg * INTERACTION_ANOMALY_MULTIPLIER:
            # 提取关键词用于关联品类
            text = f"{sig.title} {sig.raw_text}"
            keywords = _extract_signal_keywords(text)
            primary_kw = keywords[0] if keywords else (sig.title[:20] if sig.title else sig.raw_text[:20])

            anomalies.append({
                "keyword": primary_kw,
                "trigger_type": "interaction_anomaly",
                "trigger_details": {
                    "keyword": primary_kw,
                    "platform": platform,
                    "interaction_score": score,
                    "platform_avg": round(avg, 1),
                    "multiplier": round(score / avg, 1),
                    "url": sig.url,
                    "title": sig.title[:200] if sig.title else "",
                },
                "signal_ids": [sig.id],
            })

    # 按互动分数排序
    anomalies.sort(key=lambda x: x["trigger_details"]["interaction_score"], reverse=True)
    return anomalies[:10]


# ======================================================================
# 检测器: 跨平台共振
# ======================================================================
async def _detect_cross_platform_resonance(
    window_hours: int = 6,
) -> list[dict[str, Any]]:
    """检测跨平台共振 — 同一关键词在多个平台同时出现声量增长。

    统计最近窗口内每个关键词在哪些平台出现，
    如果出现在 2+ 平台且总声量达到阈值，则标记为共振。
    """
    now = _utcnow()
    current_start = now - timedelta(hours=window_hours)
    previous_start = current_start - timedelta(hours=window_hours)

    async with SessionLocal() as session:
        cur_result = await session.execute(
            select(RawSignal).where(RawSignal.collected_at >= current_start)
        )
        current_signals = list(cur_result.scalars().all())

        prev_result = await session.execute(
            select(RawSignal).where(
                RawSignal.collected_at >= previous_start,
                RawSignal.collected_at < current_start,
            )
        )
        previous_signals = list(prev_result.scalars().all())

    if not current_signals:
        return []

    # 当前窗口: 关键词 -> {平台: 次数}
    current_kw_platforms: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    current_signal_map: dict[str, list[int]] = defaultdict(list)
    for sig in current_signals:
        text = f"{sig.title} {sig.raw_text}"
        kws = _extract_all_keywords(text)
        platform = sig.platform.value
        for kw in kws:
            current_kw_platforms[kw][platform] += 1
            current_signal_map[kw].append(sig.id)

    # 上一窗口: 关键词 -> {平台: 次数}
    previous_kw_platforms: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for sig in previous_signals:
        text = f"{sig.title} {sig.raw_text}"
        kws = _extract_all_keywords(text)
        platform = sig.platform.value
        for kw in kws:
            previous_kw_platforms[kw][platform] += 1

    anomalies: list[dict[str, Any]] = []
    for keyword, platform_counts in current_kw_platforms.items():
        # 至少在 N 个平台出现
        if len(platform_counts) < CROSS_PLATFORM_MIN_PLATFORMS:
            continue

        total_current = sum(platform_counts.values())
        if total_current < SPEED_MIN_ABSOLUTE:
            continue

        # 检查是否在多个平台都有增长
        growing_platforms: list[str] = []
        for platform, count in platform_counts.items():
            prev_count = previous_kw_platforms.get(keyword, {}).get(platform, 0)
            if prev_count == 0 or count > prev_count:
                growing_platforms.append(platform)

        # 至少在 2 个平台有增长
        if len(growing_platforms) < CROSS_PLATFORM_MIN_PLATFORMS:
            continue

        # 计算总体增长
        total_prev = sum(previous_kw_platforms.get(keyword, {}).values())
        if total_prev > 0:
            growth_pct = int((total_current / total_prev - 1) * 100)
        else:
            growth_pct = 999

        anomalies.append({
            "keyword": keyword,
            "trigger_type": "cross_platform",
            "trigger_details": {
                "keyword": keyword,
                "platforms": growing_platforms,
                "platform_counts": dict(platform_counts),
                "total_current": total_current,
                "total_previous": total_prev,
                "volume_change": growth_pct,
                "time_window": f"{window_hours}h",
            },
            "signal_ids": list(set(current_signal_map[keyword]))[:20],
        })

    # 按平台数和总声量排序
    anomalies.sort(
        key=lambda x: (
            len(x["trigger_details"]["platforms"]),
            x["trigger_details"]["total_current"],
        ),
        reverse=True,
    )
    return anomalies[:10]


# ======================================================================
# 日历触发检测
# ======================================================================
async def check_calendar_triggers() -> list[dict[str, Any]]:
    """检查事件日历触发。

    遍历 CALENDAR_EVENTS，如果当前日期在事件的预热窗口内
    (事件日期前 lead_days 天内)，则生成日历触发信号。

    Returns:
        触发的日历事件列表。
    """
    now = _utcnow()
    current_year = now.year
    triggers: list[dict[str, Any]] = []

    for event in CALENDAR_EVENTS:
        month = event["month"]
        day = event.get("day")
        lead_days = event.get("lead_days", 0)

        # 持续性季节事件 (如台风季，day=None)
        if day is None:
            duration = event.get("duration_days", 30)
            try:
                event_start = datetime(current_year, month, 1, tzinfo=timezone.utc)
                event_end = event_start + timedelta(days=duration)
                if event_start <= now <= event_end:
                    triggers.append({
                        "keyword": event["name"],
                        "trigger_type": "calendar",
                        "trigger_details": {
                            "keyword": event["name"],
                            "event_name": event["name"],
                            "event_type": event["type"],
                            "arbitrage_hint": event["arbitrage_hint"],
                            "related_categories": event["related_categories"],
                            "keywords": event["keywords"],
                            "days_until": 0,
                            "is_active": True,
                        },
                        "signal_ids": [],
                    })
            except ValueError:
                pass
            continue

        # 固定日期事件
        try:
            event_date = datetime(current_year, month, day, tzinfo=timezone.utc)
        except ValueError:
            continue

        # 如果事件已过，检查明年
        if now > event_date + timedelta(days=1):
            try:
                event_date = datetime(current_year + 1, month, day, tzinfo=timezone.utc)
            except ValueError:
                continue

        days_until = (event_date - now).days

        # 在预热窗口内 (事件前 lead_days 天到事件当天)
        if -1 <= days_until <= lead_days:
            triggers.append({
                "keyword": event["name"],
                "trigger_type": "calendar",
                "trigger_details": {
                    "keyword": event["name"],
                    "event_name": event["name"],
                    "event_type": event["type"],
                    "event_date": event_date.strftime("%Y-%m-%d"),
                    "days_until": days_until,
                    "arbitrage_hint": event["arbitrage_hint"],
                    "related_categories": event["related_categories"],
                    "keywords": event["keywords"],
                },
                "signal_ids": [],
            })

    log.info("日历触发检查完成，发现 %d 个即将到来的事件", len(triggers))
    return triggers


# ======================================================================
# 检测器: 权威源触发
# ======================================================================
async def _detect_authority_signals(
    window_hours: int = 12,
) -> list[dict[str, Any]]:
    """检测权威源触发 — 新闻API、头部博主、官方公告等。

    权威源信号特征:
      - signal 的 meta 中包含 is_authority=True 或 authority_level 字段
      - signal 的 platform 为 news / rss / official 等权威来源
      - signal 的 meta 中包含 source_type=news/policy/announcement

    在MVP阶段，如果信号没有显式权威标记，则检查文本中是否包含
    政策/官方/发布会/公告等关键词，作为弱权威信号。
    """
    now = _utcnow()
    since = now - timedelta(hours=window_hours)

    async with SessionLocal() as session:
        result = await session.execute(
            select(RawSignal).where(RawSignal.collected_at >= since)
        )
        signals = list(result.scalars().all())

    if not signals:
        return []

    # 权威关键词
    AUTHORITY_KEYWORDS = [
        "政策", "官方", "公告", "发布会", "声明", "通知", "规定",
        "禁止", "解禁", "上线", "发布", "召回", "停售", "限量发售",
        "official", "announcement", "policy", "banned", "recall",
    ]

    anomalies: list[dict[str, Any]] = []
    for sig in signals:
        meta = sig.meta or {}
        is_authority = meta.get("is_authority", False)
        source_type = meta.get("source_type", "")
        authority_level = meta.get("authority_level", 0)

        # 显式权威标记
        is_explicit = is_authority or authority_level > 0 or source_type in ("news", "policy", "announcement")

        # 弱权威信号: 文本中包含权威关键词
        text = f"{sig.title} {sig.raw_text}"
        matched_kw = [kw for kw in AUTHORITY_KEYWORDS if kw.lower() in text.lower()]
        is_weak = len(matched_kw) >= 1

        if not is_explicit and not is_weak:
            continue

        # 提取关键词用于关联品类
        keywords = _extract_signal_keywords(text)
        primary_kw = keywords[0] if keywords else (sig.title[:20] if sig.title else "权威信号")

        # 推断相关品类
        related_cats = meta.get("related_categories", [])

        anomalies.append({
            "keyword": primary_kw,
            "trigger_type": "authority",
            "trigger_details": {
                "keyword": primary_kw,
                "platform": sig.platform.value,
                "title": sig.title[:200] if sig.title else "",
                "url": sig.url,
                "is_explicit": is_explicit,
                "authority_keywords": matched_kw[:5],
                "authority_level": authority_level,
                "source_type": source_type,
                "related_categories": related_cats,
                "matched_text": matched_kw[0] if matched_kw else "",
            },
            "signal_ids": [sig.id],
        })

    # 按权威级别和互动分数排序
    anomalies.sort(
        key=lambda x: (
            x["trigger_details"].get("authority_level", 0),
            len(x["trigger_details"].get("authority_keywords", [])),
        ),
        reverse=True,
    )
    return anomalies[:10]


# ======================================================================
# 主检测循环
# ======================================================================
async def detect_hotspots() -> list[dict[str, Any]]:
    """主检测循环 — 扫描最近的 RawSignal 寻找热点信号。

    依次执行五类检测:
      1. 速度异常检测
      2. 互动异常检测
      3. 跨平台共振检测
      4. 日历触发检测
      5. 权威源触发检测

    将检测结果写入 HotEvent 表，返回新创建的事件列表。

    Returns:
        新创建的热点事件字典列表。
    """
    log.info("热点检测引擎启动 — 开始扫描")

    all_hits: list[dict[str, Any]] = []

    # 1. 速度异常
    try:
        speed_hits = await _detect_speed_anomalies()
        all_hits.extend(speed_hits)
        log.info("速度异常检测: 发现 %d 个信号", len(speed_hits))
    except Exception as e:
        log.error("速度异常检测失败: %s", e, exc_info=True)

    # 2. 互动异常
    try:
        interaction_hits = await _detect_interaction_anomalies()
        all_hits.extend(interaction_hits)
        log.info("互动异常检测: 发现 %d 个信号", len(interaction_hits))
    except Exception as e:
        log.error("互动异常检测失败: %s", e, exc_info=True)

    # 3. 跨平台共振
    try:
        resonance_hits = await _detect_cross_platform_resonance()
        all_hits.extend(resonance_hits)
        log.info("跨平台共振检测: 发现 %d 个信号", len(resonance_hits))
    except Exception as e:
        log.error("跨平台共振检测失败: %s", e, exc_info=True)

    # 4. 日历触发
    try:
        calendar_hits = await check_calendar_triggers()
        all_hits.extend(calendar_hits)
        log.info("日历触发检测: 发现 %d 个信号", len(calendar_hits))
    except Exception as e:
        log.error("日历触发检测失败: %s", e, exc_info=True)

    # 5. 权威源触发
    try:
        authority_hits = await _detect_authority_signals()
        all_hits.extend(authority_hits)
        log.info("权威源触发检测: 发现 %d 个信号", len(authority_hits))
    except Exception as e:
        log.error("权威源触发检测失败: %s", e, exc_info=True)

    # 去重: 相同关键词 + 相同触发类型只保留一个
    seen: set[str] = set()
    unique_hits: list[dict[str, Any]] = []
    for hit in all_hits:
        key = f"{hit['keyword']}:{hit['trigger_type']}"
        if key not in seen:
            seen.add(key)
            unique_hits.append(hit)

    # 写入数据库 (含跨运行去重)
    created_events: list[dict[str, Any]] = []
    if unique_hits:
        async with SessionLocal() as session:
            for hit in unique_hits:
                try:
                    keyword = hit["keyword"]
                    trigger_type = hit["trigger_type"]
                    details = hit["trigger_details"]

                    # 跨运行去重: 检查最近24小时内是否已存在相同 keyword+trigger_type 的事件
                    dedup_cutoff = _utcnow() - timedelta(hours=24)
                    existing_title = f"「{keyword}」"
                    dedup_result = await session.execute(
                        select(HotEvent.id).where(
                            HotEvent.title.like(f"%{existing_title}%"),
                            HotEvent.trigger_type == trigger_type,
                            HotEvent.detected_at >= dedup_cutoff,
                        ).limit(1)
                    )
                    if dedup_result.scalar() is not None:
                        log.info("跳过重复事件: keyword=%s, trigger_type=%s (近24小时已存在)", keyword, trigger_type)
                        continue

                    event_id = await _generate_event_id(session)

                    # 查找关联品类
                    cat_id, cat_name = await _get_category_for_hit(hit)

                    # 品类映射失败时，自动创建候选品类节点
                    if not cat_id and keyword and trigger_type not in ("calendar",):
                        try:
                            from empire.arbitrage.category_graph import create_candidate_category
                            platforms = details.get("platforms", [])
                            if not platforms and details.get("platform"):
                                platforms = [details["platform"]]
                            candidate = await create_candidate_category(
                                keyword=keyword,
                                source_text=details.get("title", ""),
                                detected_platforms=platforms or None,
                            )
                            if candidate:
                                log.info("自动创建候选品类: %s -> %s", keyword, candidate["code"])
                        except Exception as e:
                            log.debug("候选品类创建失败 (keyword=%s): %s", keyword, e)

                    title = _build_event_title(keyword, trigger_type, details)

                    # 收集相关 URL
                    related_urls: list[str] = []
                    signal_ids = hit.get("signal_ids", [])
                    if signal_ids:
                        url_result = await session.execute(
                            select(RawSignal.url).where(RawSignal.id.in_(signal_ids[:10]))
                        )
                        related_urls = [row[0] for row in url_result.all() if row[0]]

                    event = HotEvent(
                        event_id=event_id,
                        title=title,
                        summary=f"关键词「{keyword}」触发{trigger_type}信号",
                        trigger_type=trigger_type,
                        trigger_details=details,
                        category_id=cat_id,
                        category_name=cat_name,
                        ai_analysis={},
                        status="detected",
                        hotness_score=0.0,
                        related_signal_ids=signal_ids,
                        related_urls=related_urls,
                        detected_at=_utcnow(),
                        expires_at=_utcnow() + timedelta(days=7),
                    )
                    session.add(event)
                    created_events.append({
                        "event_id": event_id,
                        "title": title,
                        "keyword": keyword,
                        "trigger_type": trigger_type,
                        "category_name": cat_name,
                    })
                except Exception as e:
                    log.error("创建热点事件失败 (keyword=%s): %s", hit.get("keyword"), e)

            await session.commit()

    log.info("热点检测完成: 发现 %d 个信号，创建 %d 个热点事件",
             len(unique_hits), len(created_events))
    return created_events


# ======================================================================
# LLM 分析 (含规则降级)
# ======================================================================
async def _call_llm(prompt: str, system: str = "") -> dict[str, Any]:
    """调用 OpenAI 兼容接口进行 LLM 分析。

    使用 httpx.AsyncClient 直接调用 /chat/completions 端点。
    如果 LLM 不可用或调用失败，返回空字典 (由调用方降级处理)。
    """
    if not settings.openai_api_key:
        log.debug("LLM API key 未配置，跳过 LLM 调用")
        return {}

    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": settings.llm_fast_model,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": 2048,
        "response_format": {"type": "json_object"},
    }

    headers = {
        "Authorization": f"Bearer {settings.openai_api_key}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(timeout=LLM_TIMEOUT) as client:
            resp = await client.post(
                f"{settings.openai_base_url}/chat/completions",
                json=payload,
                headers=headers,
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            return json.loads(content)
    except httpx.HTTPStatusError as e:
        log.warning("LLM 调用 HTTP 错误: %s — %s", e.response.status_code, e.response.text[:200])
    except httpx.RequestError as e:
        log.warning("LLM 调用网络错误: %s", e)
    except (json.JSONDecodeError, KeyError, IndexError) as e:
        log.warning("LLM 返回解析失败: %s", e)

    return {}


def _heuristic_analysis(event: HotEvent, keyword: str) -> dict[str, Any]:
    """基于规则的启发式分析 (LLM 降级方案)。

    根据触发类型、品类元数据等规则推断热点类型、窗口期和热度分数。
    """
    trigger_type = event.trigger_type
    details = event.trigger_details or {}

    # 推断热点类型
    if trigger_type == "calendar":
        event_type = "policy_driven"
        window = "2-4 周"
        confidence = 0.8
    elif trigger_type == "authority":
        event_type = "policy_driven"
        window = "1-3 周"
        confidence = 0.75
    elif trigger_type == "cross_platform":
        event_type = "social"
        window = "1-2 周"
        confidence = 0.7
    elif trigger_type == "speed_anomaly":
        change = details.get("volume_change", 0)
        if change > 500:
            event_type = "short_term"
            window = "3-7 天"
        else:
            event_type = "social"
            window = "1-2 周"
        confidence = 0.6
    elif trigger_type == "interaction_anomaly":
        event_type = "short_term"
        window = "3-5 天"
        confidence = 0.5
    else:
        event_type = "short_term"
        window = "1 周"
        confidence = 0.4

    # 计算热度分数 (0-100)
    score = 0.0
    if trigger_type == "speed_anomaly":
        change = details.get("volume_change", 0)
        count = details.get("current_count", 0)
        score = min(100, 30 + change / 10 + count * 2)
    elif trigger_type == "interaction_anomaly":
        multiplier = details.get("multiplier", 1)
        score = min(100, 40 + multiplier * 5)
    elif trigger_type == "cross_platform":
        platforms = len(details.get("platforms", []))
        total = details.get("total_current", 0)
        score = min(100, 35 + platforms * 10 + total * 2)
    elif trigger_type == "calendar":
        days = details.get("days_until", 0)
        if days <= 3:
            score = 80
        elif days <= 7:
            score = 65
        elif days <= 14:
            score = 50
        else:
            score = 35
    elif trigger_type == "authority":
        level = details.get("authority_level", 0)
        kw_count = len(details.get("authority_keywords", []))
        score = min(100, 45 + level * 15 + kw_count * 8)

    # 提取关键实体 (简单分词)
    key_entities: list[str] = [keyword]
    title = event.title or ""
    # 从标题中提取引号内容
    quoted = re.findall(r"[「「\"](.+?)[」」\"]", title)
    key_entities.extend(quoted)

    return {
        "event_type": event_type,
        "arbitrage_window": window,
        "confidence": round(confidence, 2),
        "key_entities": list(set(key_entities))[:10],
        "sentiment": "positive",
        "hotness_score": round(score, 1),
        "analysis_method": "heuristic",
        "summary": f"基于规则分析: 「{keyword}」属于{event_type}类型，"
                   f"建议套利窗口期{window}，置信度{confidence:.0%}。",
    }


async def analyze_hot_event(event_id: str) -> dict[str, Any]:
    """用 LLM 分析热点事件。

    分析内容:
      - 判断热点类型 (短期炒作/长期趋势/政策驱动/社会事件)
      - 预估套利窗口期
      - 提取关键实体
      - 设置 hotness_score

    如果 LLM 不可用，自动降级为基于规则的启发式分析。

    Args:
        event_id: 热点事件 ID (如 HOT-20260802-001)。

    Returns:
        分析结果字典，包含 event_type, arbitrage_window, confidence,
        key_entities, sentiment, hotness_score 等字段。
    """
    async with SessionLocal() as session:
        result = await session.execute(
            select(HotEvent).where(HotEvent.event_id == event_id)
        )
        event = result.scalars().first()

        if event is None:
            log.error("热点事件 %s 不存在", event_id)
            return {"error": "event not found", "event_id": event_id}

        keyword = event.trigger_details.get("keyword", "") if event.trigger_details else ""
        if not keyword:
            keyword = event.title or "未知关键词"

        # 更新状态为分析中
        event.status = "analyzing"
        await session.commit()

        # 尝试 LLM 分析
        system_prompt = (
            "你是一个套利热点分析专家。请分析给定的热点信号，判断其类型和套利价值。"
            "返回严格的 JSON 格式，包含以下字段:\n"
            "{\n"
            '  "event_type": "short_term|long_trend|policy_driven|social",\n'
            '  "arbitrage_window": "预估套利窗口期，如 3-7天 / 1-2周 / 2-4周",\n'
            '  "confidence": 0.0-1.0 的浮点数,\n'
            '  "key_entities": ["关键实体1", "关键实体2"],\n'
            '  "sentiment": "positive|negative|neutral",\n'
            '  "hotness_score": 0-100 的数值,\n'
            '  "summary": "一句话分析总结"\n'
            "}\n"
            "event_type 含义:\n"
            "  short_term: 短期炒作，窗口期短 (数天到一周)\n"
            "  long_trend: 长期趋势，窗口期长 (数周到数月)\n"
            "  policy_driven: 政策/节日驱动，可预测\n"
            "  social: 社会事件驱动，不可预测但声量大"
        )

        trigger_desc = json.dumps(event.trigger_details, ensure_ascii=False, indent=2)
        user_prompt = (
            f"热点事件标题: {event.title}\n"
            f"触发类型: {event.trigger_type}\n"
            f"触发详情: {trigger_desc}\n"
            f"关联品类: {event.category_name or '未分类'}\n"
            f"关键词: {keyword}\n\n"
            f"请分析此热点信号的套利价值。"
        )

        llm_result = await _call_llm(user_prompt, system_prompt)

        if llm_result and "event_type" in llm_result:
            # LLM 分析成功
            analysis = llm_result
            analysis["analysis_method"] = "llm"
            # 确保 hotness_score 是数值
            try:
                analysis["hotness_score"] = float(analysis.get("hotness_score", 50))
            except (TypeError, ValueError):
                analysis["hotness_score"] = 50.0
            log.info("LLM 分析成功: %s -> %s (score=%.1f)",
                     event_id, analysis.get("event_type"), analysis["hotness_score"])
        else:
            # 降级为启发式分析
            log.info("LLM 不可用，使用启发式分析: %s", event_id)
            analysis = _heuristic_analysis(event, keyword)

        # 更新事件
        event.ai_analysis = analysis
        event.hotness_score = analysis.get("hotness_score", 0.0)
        event.analyzed_at = _utcnow()
        event.status = "actionable"
        await session.commit()

        log.info("热点事件 %s 分析完成: type=%s, score=%.1f, method=%s",
                 event_id, analysis.get("event_type"),
                 event.hotness_score, analysis.get("analysis_method"))

        return analysis


# ======================================================================
# 热门关键词统计
# ======================================================================
async def get_trending_keywords(hours: int = 24) -> list[dict[str, Any]]:
    """获取最近 N 小时的热门关键词。

    统计 RawSignal 中出现频率最高的关键词，按频率降序排列。

    Args:
        hours: 统计时间窗口 (小时)。

    Returns:
        热门关键词列表，每项包含 keyword, count, platforms, trend 等信息。
    """
    now = _utcnow()
    since = now - timedelta(hours=hours)
    prev_start = since - timedelta(hours=hours)

    async with SessionLocal() as session:
        # 当前窗口信号
        cur_result = await session.execute(
            select(RawSignal).where(RawSignal.collected_at >= since)
        )
        current_signals = list(cur_result.scalars().all())

        # 上一窗口信号 (用于计算趋势)
        prev_result = await session.execute(
            select(RawSignal).where(
                RawSignal.collected_at >= prev_start,
                RawSignal.collected_at < since,
            )
        )
        previous_signals = list(prev_result.scalars().all())

    if not current_signals:
        return []

    # 统计关键词频率和平台分布
    current_counts: Counter[str] = Counter()
    current_platforms: dict[str, set[str]] = defaultdict(set)
    for sig in current_signals:
        text = f"{sig.title} {sig.raw_text}"
        kws = _extract_all_keywords(text)
        for kw in kws:
            current_counts[kw] += 1
            current_platforms[kw].add(sig.platform.value)

    previous_counts: Counter[str] = Counter()
    for sig in previous_signals:
        text = f"{sig.title} {sig.raw_text}"
        kws = _extract_all_keywords(text)
        previous_counts.update(kws)

    # 构建结果
    trending: list[dict[str, Any]] = []
    for keyword, count in current_counts.most_common(50):
        prev_count = previous_counts.get(keyword, 0)
        if prev_count > 0:
            trend_pct = int((count / prev_count - 1) * 100)
        elif count > 0:
            trend_pct = 999  # 新出现
        else:
            trend_pct = 0

        trending.append({
            "keyword": keyword,
            "count": count,
            "platforms": sorted(current_platforms[keyword]),
            "platform_count": len(current_platforms[keyword]),
            "previous_count": prev_count,
            "trend_pct": trend_pct,
        })

    # 过滤掉过于通用的词 (只出现在1次且没有增长趋势的)
    trending = [t for t in trending if t["count"] >= 2 or t["trend_pct"] > 100]

    return trending[:30]
