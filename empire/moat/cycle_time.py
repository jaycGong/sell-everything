"""V5.0 闭环速度监控与瓶颈识别引擎。

从事件总线的 event_logs 表中提取时间数据，分析每个商业闭环的全链路耗时，
自动识别瓶颈环节，并给出优化建议。

核心能力：
  - 按 loop_id 提取单条闭环的完整时间线
  - 计算各阶段耗时（信号→分析→决策→构建→上架→营销→首单→完成）
  - 统计整体闭环时间分布
  - 自动识别瓶颈环节（对比历史均值）
  - 生成速度优化建议
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, desc, and_, func

from empire.common.db import EventLog, SessionLocal, DecisionLoop

log = logging.getLogger("empire.moat.cycle_time")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(ts: str) -> datetime:
    """解析 ISO 时间字符串，兼容 Z 后缀。"""
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


# 闭环阶段定义 — 每个阶段由起始事件类型和结束事件类型界定
# 顺序就是商业闭环的时间线
CYCLE_STAGES = [
    {
        "key": "signal_to_analysis",
        "name": "痛点发现→AI分析",
        "start_types": ["raw.pain.signals", "com.empire.raw.pain.signals"],
        "end_types": ["analyzed.pain.items", "com.empire.analyzed.pain.items"],
        "description": "从原始信号采集到完成AI结构化分析",
    },
    {
        "key": "analysis_to_decision",
        "name": "AI分析→决策确认",
        "start_types": ["analyzed.pain.items", "com.empire.analyzed.pain.items"],
        "end_types": ["product.dev.queue", "com.empire.product.dev.queue"],
        "description": "从分析完成到人工确认研发（进入研发队列）",
    },
    {
        "key": "decision_to_build",
        "name": "决策确认→构建开始",
        "start_types": ["product.dev.queue", "com.empire.product.dev.queue"],
        "end_types": ["product.build.start", "com.empire.product.build.start"],
        "description": "从进入研发队列到构建任务实际开始",
    },
    {
        "key": "build_time",
        "name": "构建耗时",
        "start_types": ["product.build.start", "com.empire.product.build.start"],
        "end_types": ["product.build.complete", "product.asset.ready",
                      "com.empire.product.build.complete", "com.empire.product.asset.ready"],
        "description": "产品构建的总耗时",
    },
    {
        "key": "build_to_listing",
        "name": "构建完成→上架",
        "start_types": ["product.asset.ready", "com.empire.product.asset.ready"],
        "end_types": ["listing.created", "com.empire.listing.created"],
        "description": "从资产就绪到完成商品上架",
    },
    {
        "key": "listing_to_marketing",
        "name": "上架→营销发布",
        "start_types": ["listing.created", "com.empire.listing.created"],
        "end_types": ["marketing.publish", "com.empire.marketing.publish"],
        "description": "从上架完成到营销内容发布",
    },
    {
        "key": "marketing_to_first_inquiry",
        "name": "营销发布→首次咨询",
        "start_types": ["marketing.publish", "com.empire.marketing.publish"],
        "end_types": ["inquiry.first", "com.empire.inquiry.first"],
        "description": "从内容发布到收到第一个用户咨询",
    },
    {
        "key": "inquiry_to_first_order",
        "name": "首次咨询→首单成交",
        "start_types": ["inquiry.first", "com.empire.inquiry.first"],
        "end_types": ["order.placed", "com.empire.order.placed"],
        "description": "从用户咨询到下单支付",
    },
    {
        "key": "order_to_cash",
        "name": "下单→到账",
        "start_types": ["order.placed", "com.empire.order.placed"],
        "end_types": ["order.delivered", "com.empire.order.delivered"],
        "description": "数字产品通常下单即到账（自动交付）",
    },
]

# 关键里程碑事件类型（用于构建时间线）
MILESTONE_EVENT_TYPES = [
    "raw.pain.signals",
    "analyzed.pain.items",
    "product.dev.queue",
    "product.build.start",
    "product.build.complete",
    "product.asset.ready",
    "listing.created",
    "marketing.publish",
    "order.placed",
    "order.delivered",
    "order.refunded",
]


class CycleTimeAnalyzer:
    """闭环速度分析器 — 基于 event_logs 数据计算各阶段耗时。"""

    def __init__(self) -> None:
        self._stage_map = {s["key"]: s for s in CYCLE_STAGES}

    # ------------------------------------------------------------------ 单条闭环分析
    async def analyze_loop(self, loop_id: str) -> dict[str, Any]:
        """分析单个决策闭环的全链路耗时。

        Args:
            loop_id: 决策闭环 ID

        Returns:
            包含各阶段耗时、总耗时、瓶颈识别的分析结果
        """
        events = await self._get_loop_events(loop_id)
        if not events:
            return {
                "loop_id": loop_id,
                "has_data": False,
                "message": "未找到该闭环的事件数据",
            }

        stages = self._calculate_stages(events)
        total_time = self._calculate_total_time(stages)
        bottleneck = self._identify_bottleneck(stages)

        return {
            "loop_id": loop_id,
            "has_data": True,
            "total_cycle_time_seconds": total_time,
            "total_cycle_time_human": _format_duration(total_time),
            "stages": stages,
            "bottleneck": bottleneck,
            "milestone_count": len(events),
            "first_event_at": events[0]["time"],
            "last_event_at": events[-1]["time"],
        }

    async def _get_loop_events(self, loop_id: str) -> list[dict[str, Any]]:
        """获取某个 loop 的所有里程碑事件，按时间排序。"""
        async with SessionLocal() as session:
            query = (
                select(EventLog)
                .where(EventLog.loop_id == loop_id)
                .order_by(EventLog.created_at.asc())
            )
            result = await session.execute(query)
            logs = result.scalars().all()

            events = []
            for log_entry in logs:
                events.append({
                    "event_id": log_entry.event_id,
                    "type": log_entry.short_type or log_entry.event_type,
                    "label": log_entry.label,
                    "time": log_entry.created_at.isoformat(),
                    "module": log_entry.module,
                    "subject": log_entry.subject,
                })
            return events

    def _calculate_stages(self, events: list[dict]) -> list[dict]:
        """计算各阶段的耗时。"""
        stages = []
        for stage_def in CYCLE_STAGES:
            stage = self._find_stage_duration(events, stage_def)
            stages.append(stage)
        return stages

    def _find_stage_duration(self, events: list[dict], stage_def: dict) -> dict:
        """在事件列表中找到某个阶段的起止事件并计算耗时。"""
        start_event = None
        end_event = None

        for evt in events:
            evt_type = evt.get("type", "")
            if not start_event and evt_type in stage_def["start_types"]:
                start_event = evt
            if start_event and evt_type in stage_def["end_types"]:
                end_event = evt
                break

        # 如果没有在 start 之后找到 end，可能事件顺序不对，尝试反向查找
        if start_event and not end_event:
            # 阶段还未完成
            duration = None
        elif start_event and end_event:
            start_time = _parse_iso(start_event["time"])
            end_time = _parse_iso(end_event["time"])
            duration = (end_time - start_time).total_seconds()
        else:
            duration = None

        return {
            "key": stage_def["key"],
            "name": stage_def["name"],
            "description": stage_def["description"],
            "duration_seconds": duration,
            "duration_human": _format_duration(duration) if duration else "未完成",
            "status": "completed" if duration else "pending",
            "start_event": start_event,
            "end_event": end_event,
        }

    def _calculate_total_time(self, stages: list[dict]) -> float:
        """计算总闭环时间（从第一个阶段开始到最后一个完成的阶段结束）。"""
        completed = [s for s in stages if s["duration_seconds"] is not None]
        if not completed:
            return 0.0

        # 总时间 = 第一个阶段的开始 到 最后一个完成阶段的结束
        first_start = _parse_iso(completed[0]["start_event"]["time"])
        last_end = _parse_iso(completed[-1]["end_event"]["time"])
        return (last_end - first_start).total_seconds()

    def _identify_bottleneck(self, stages: list[dict]) -> dict | None:
        """识别当前闭环的瓶颈环节（耗时最长的已完成阶段）。"""
        completed = [s for s in stages if s["duration_seconds"] is not None]
        if not completed:
            return None

        longest = max(completed, key=lambda s: s["duration_seconds"])
        return {
            "stage_key": longest["key"],
            "stage_name": longest["name"],
            "duration_seconds": longest["duration_seconds"],
            "duration_human": longest["duration_human"],
            "percentage_of_total": round(
                longest["duration_seconds"] / self._calculate_total_time(stages) * 100, 1
            ) if self._calculate_total_time(stages) > 0 else 0,
        }

    # ------------------------------------------------------------------ 全局统计
    async def get_overall_stats(
        self,
        days: int = 30,
        category: str = "",
    ) -> dict[str, Any]:
        """获取全局闭环速度统计。

        Args:
            days: 统计最近多少天
            category: 按品类筛选（暂未实现）

        Returns:
            包含平均值、中位数、分布等统计数据
        """
        since = _utcnow() - timedelta(days=days)

        # 获取所有完成了至少一个阶段的 loop
        # 简化版：直接统计各阶段的事件时间差
        stats = {
            "period_days": days,
            "total_loops_tracked": 0,
            "completed_loops": 0,
            "avg_total_cycle_time_seconds": 0,
            "avg_total_cycle_time_human": "",
            "stage_averages": {},
            "overall_bottleneck": None,
        }

        # 获取所有有 loop_id 的事件
        async with SessionLocal() as session:
            # 先获取所有唯一的 loop_id
            result = await session.execute(
                select(EventLog.loop_id)
                .where(
                    and_(
                        EventLog.loop_id != "",
                        EventLog.created_at >= since,
                    )
                )
                .distinct()
            )
            loop_ids = [row[0] for row in result.all() if row[0]]

        stats["total_loops_tracked"] = len(loop_ids)

        # 逐个分析 loop
        all_stages_durations: dict[str, list[float]] = {s["key"]: [] for s in CYCLE_STAGES}
        total_times = []
        completed_count = 0

        for loop_id in loop_ids[:50]:  # 限制数量，避免性能问题
            loop_analysis = await self.analyze_loop(loop_id)
            if not loop_analysis["has_data"]:
                continue

            if loop_analysis["total_cycle_time_seconds"] > 0:
                total_times.append(loop_analysis["total_cycle_time_seconds"])
                completed_count += 1

            for stage in loop_analysis["stages"]:
                if stage["duration_seconds"] is not None:
                    all_stages_durations[stage["key"]].append(stage["duration_seconds"])

        stats["completed_loops"] = completed_count

        # 计算总平均
        if total_times:
            avg_total = sum(total_times) / len(total_times)
            stats["avg_total_cycle_time_seconds"] = round(avg_total, 1)
            stats["avg_total_cycle_time_human"] = _format_duration(avg_total)

        # 计算各阶段平均
        stage_avgs = {}
        for stage_key, durations in all_stages_durations.items():
            if durations:
                avg = sum(durations) / len(durations)
                stage_def = self._stage_map.get(stage_key, {})
                stage_avgs[stage_key] = {
                    "name": stage_def.get("name", stage_key),
                    "avg_seconds": round(avg, 1),
                    "avg_human": _format_duration(avg),
                    "sample_count": len(durations),
                }

        stats["stage_averages"] = stage_avgs

        # 找出全局瓶颈（平均耗时最长的阶段）
        if stage_avgs:
            bottleneck_stage = max(
                stage_avgs.values(),
                key=lambda s: s["avg_seconds"]
            )
            stats["overall_bottleneck"] = {
                "stage_name": bottleneck_stage["name"],
                "avg_seconds": bottleneck_stage["avg_seconds"],
                "avg_human": bottleneck_stage["avg_human"],
                "suggestion": _get_optimization_suggestion(
                    self._get_stage_key_by_name(bottleneck_stage["name"])
                ),
            }

        return stats

    def _get_stage_key_by_name(self, name: str) -> str:
        for stage in CYCLE_STAGES:
            if stage["name"] == name:
                return stage["key"]
        return ""

    # ------------------------------------------------------------------ 瓶颈分析报告
    async def get_bottleneck_report(self, days: int = 14) -> dict[str, Any]:
        """生成瓶颈分析报告，包含具体优化建议。"""
        stats = await self.get_overall_stats(days=days)

        # 按耗时排序各阶段
        sorted_stages = sorted(
            [v for v in stats["stage_averages"].values()],
            key=lambda s: s["avg_seconds"],
            reverse=True,
        )

        report = {
            "period_days": days,
            "total_loops": stats["total_loops_tracked"],
            "avg_total_time": stats["avg_total_cycle_time_human"],
            "ranked_stages": sorted_stages,
            "top_3_bottlenecks": [],
            "recommendations": [],
        }

        for i, stage in enumerate(sorted_stages[:3]):
            stage_key = self._get_stage_key_by_name(stage["name"])
            bottleneck = {
                "rank": i + 1,
                "stage_name": stage["name"],
                "avg_duration": stage["avg_human"],
                "impact": f"占总闭环时间约 {_estimate_impact(stage['avg_seconds'], stats['avg_total_cycle_time_seconds'])}%",
                "suggestion": _get_optimization_suggestion(stage_key),
            }
            report["top_3_bottlenecks"].append(bottleneck)
            report["recommendations"].append(bottleneck["suggestion"])

        return report

    # ------------------------------------------------------------------ 速度趋势
    async def get_speed_trend(self, days: int = 30) -> dict[str, Any]:
        """获取闭环速度趋势（按天统计平均闭环时间）。"""
        since = _utcnow() - timedelta(days=days)

        async with SessionLocal() as session:
            # 获取每天的事件数作为活跃度指标
            # 简化版：统计每天的事件总数
            result = await session.execute(
                select(
                    func.date(EventLog.created_at).label("day"),
                    func.count().label("event_count"),
                )
                .where(
                    and_(
                        EventLog.created_at >= since,
                        EventLog.loop_id != "",
                    )
                )
                .group_by(func.date(EventLog.created_at))
                .order_by(func.date(EventLog.created_at))
            )
            rows = result.all()

        trend = []
        for row in rows:
            trend.append({
                "date": str(row.day),
                "event_count": row.event_count,
            })

        return {
            "period_days": days,
            "daily_activity": trend,
        }


# ======================================================================
# 便捷函数
# ======================================================================

_analyzer: CycleTimeAnalyzer | None = None


def _get_analyzer() -> CycleTimeAnalyzer:
    global _analyzer
    if _analyzer is None:
        _analyzer = CycleTimeAnalyzer()
    return _analyzer


async def get_cycle_time_stats(days: int = 30) -> dict[str, Any]:
    """获取闭环速度统计（便捷函数）。"""
    return await _get_analyzer().get_overall_stats(days=days)


async def get_bottleneck_analysis(days: int = 14) -> dict[str, Any]:
    """获取瓶颈分析报告（便捷函数）。"""
    return await _get_analyzer().get_bottleneck_report(days=days)


async def get_loop_timeline(loop_id: str) -> dict[str, Any]:
    """获取单个闭环的时间线分析（便捷函数）。"""
    return await _get_analyzer().analyze_loop(loop_id)


# ======================================================================
# 工具函数
# ======================================================================

def _format_duration(seconds: float | None) -> str:
    """将秒数格式化为人类可读的时长。"""
    if seconds is None:
        return "未知"
    if seconds < 0:
        return "即时"

    s = int(seconds)
    if s < 60:
        return f"{s}秒"
    elif s < 3600:
        minutes = s // 60
        secs = s % 60
        return f"{minutes}分{secs}秒" if secs > 0 else f"{minutes}分钟"
    elif s < 86400:
        hours = s // 3600
        minutes = (s % 3600) // 60
        return f"{hours}小时{minutes}分" if minutes > 0 else f"{hours}小时"
    else:
        days = s // 86400
        hours = (s % 86400) // 3600
        return f"{days}天{hours}小时" if hours > 0 else f"{days}天"


def _estimate_impact(stage_avg: float, total_avg: float) -> str:
    """估算某个阶段占总时间的百分比。"""
    if total_avg <= 0:
        return "?"
    pct = (stage_avg / total_avg) * 100
    # 注意：各阶段可能有重叠或间隔，所以总和可能不等于100%
    return str(round(min(pct, 95), 1))


def _get_optimization_suggestion(stage_key: str) -> str:
    """针对不同瓶颈阶段给出优化建议。"""
    suggestions = {
        "signal_to_analysis": (
            "痛点信号采集到分析的时间较长。建议：(1) 增加采集频率，"
            "(2) 优化批量分析队列，减少等待时间，(3) 对高意向信号优先处理。"
        ),
        "analysis_to_decision": (
            "AI分析到人工决策的等待时间较长。建议：(1) 引入商业判断知识库自动评分，"
            "低于阈值自动跳过，高于阈值自动进入研发，(2) 设置决策提醒，避免遗漏，"
            "(3) 批量决策，减少上下文切换成本。"
        ),
        "decision_to_build": (
            "研发队列等待时间较长。建议：(1) 增加构建并发数，"
            "(2) 按优先级排序队列，高价值产品先做，(3) 模板化产品减少构建时间。"
        ),
        "build_time": (
            "产品构建耗时较长。建议：(1) 优化构建脚本，减少重复步骤，"
            "(2) 增加构建模板复用，(3) 对于高频品类，预构建半成品。"
        ),
        "build_to_listing": (
            "构建完成到上架的间隔较长。建议：(1) 自动化上架流程，"
            "(2) 预填商品信息模板，(3) 多平台同时上架。"
        ),
        "listing_to_marketing": (
            "上架到营销发布间隔较长。建议：(1) 营销文案在构建阶段就同步生成，"
            "(2) 预设定时发布，上架后自动触发，(3) 多平台内容批量生成。"
        ),
        "marketing_to_first_inquiry": (
            "内容发布后到首次咨询时间较长。建议：(1) 优化内容发布时间（与目标用户活跃时段对齐），"
            "(2) 增加内容投放渠道，(3) 使用更有吸引力的标题和封面。"
        ),
        "inquiry_to_first_order": (
            "咨询到成交的转化周期较长。建议：(1) 优化话术和产品介绍，"
            "(2) 增加信任资产展示（客户证言、成功案例），(3) 限时优惠促进决策。"
        ),
        "order_to_cash": (
            "数字产品通常下单即到账，此阶段应为即时。如果耗时较长，"
            "建议检查支付回调和自动交付流程是否正常。"
        ),
    }
    return suggestions.get(stage_key, "持续监控，积累更多数据后分析具体原因。")
