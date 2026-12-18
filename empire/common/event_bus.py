"""实时事件总线 — CloudEvents 格式 + SSE 推送 + 持久化 + 全量流量监控。

核心能力:
  - publish_event(): 发布 CloudEvents 1.0 格式事件，自动持久化 + SSE 推送
  - get_sse_stream(): SSE 事件流生成器，支持筛选
  - query_events(): 历史事件查询（分页/筛选/搜索）
  - get_traffic_stats(): 全量流量统计（速率/分布/延迟/错误/健康评分）
  - natural_language_query(): LLM 自然语言查询事件

事件格式: CloudEvents 1.0
持久化: SQLite EventLog 表
实时推送: SSE (Server-Sent Events)
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncGenerator

from sqlalchemy import select, func, desc, and_

from empire.common.db import SessionLocal
from empire.common.llm import chat as call_llm

log = logging.getLogger("empire.event_bus")

# ======================================================================
# 事件严重级别 → 颜色编码
# ======================================================================
SEVERITY_COLORS = {
    "info": "white",
    "success": "green",
    "warning": "yellow",
    "error": "red",
}

# 事件类型 → 严重级别映射
_TYPE_SEVERITY: dict[str, str] = {
    "build.completed": "success",
    "build.fail": "error",
    "order.placed": "info",
    "order.delivered": "success",
    "order.refunded": "warning",
    "asset.ready": "success",
    "build.start": "info",
    "raw.pain.signals": "info",
    "analyzed.pain.items": "info",
    "product.dev.queue": "info",
    "listing.created": "success",
}

# 事件类型 → 中文描述映射
_TYPE_LABELS: dict[str, str] = {
    "raw.pain.signals": "情报采集",
    "analyzed.pain.items": "痛点分析",
    "product.dev.queue": "研发队列",
    "product.build.start": "构建开始",
    "product.build.complete": "构建完成",
    "product.build.fail": "构建失败",
    "product.asset.ready": "资产就绪",
    "listing.created": "上架成功",
    "order.placed": "订单创建",
    "order.delivered": "订单发货",
    "order.refunded": "订单退款",
    "hotspot.detected": "热点发现",
    "strategy.matched": "策略匹配",
    "action.executed": "动作执行",
}

# 模块映射: topic → 模块名
_TOPIC_MODULE: dict[str, str] = {
    "raw.pain.signals": "intelligence",
    "analyzed.pain.items": "intelligence",
    "product.dev.queue": "research",
    "product.build.start": "factory",
    "product.build.complete": "factory",
    "product.build.fail": "factory",
    "product.asset.ready": "factory",
    "listing.created": "store",
    "order.placed": "store",
    "order.delivered": "store",
    "order.refunded": "store",
    "hotspot.detected": "arbitrage",
    "strategy.matched": "arbitrage",
    "action.executed": "arbitrage",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _get_severity(event_type: str) -> str:
    """根据事件类型推断严重级别 — 两阶段匹配: 子串优先，模糊兜底。"""
    if event_type in _TYPE_SEVERITY:
        return _TYPE_SEVERITY[event_type]
    # Pass 1: 子串匹配 (更精确，优先级高)
    for key, sev in _TYPE_SEVERITY.items():
        if key in event_type:
            return sev
    # Pass 2: 模糊匹配 (关键部分匹配，兜底)
    for key, sev in _TYPE_SEVERITY.items():
        key_parts = [p for p in key.split(".") if len(p) > 2]
        matched = sum(1 for p in key_parts if p in event_type)
        if matched >= max(1, len(key_parts) - 1):
            return sev
    return "info"


def _get_module(event_type: str) -> str:
    """根据事件类型推断所属模块 — 基于关键词的灵活匹配。"""
    et = event_type.lower()
    # 按模块关键词匹配，覆盖各种事件命名风格
    if any(kw in et for kw in ("intelligence", "raw.pain", "analyzed.pain", "pain", "signal", "crawler")):
        return "intelligence"
    if any(kw in et for kw in ("factory", "build", "asset", "construct")):
        return "factory"
    if any(kw in et for kw in ("store", "listing", "order", "sales", "ship", "refund")):
        return "store"
    if any(kw in et for kw in ("arbitrage", "hotspot", "strategy", "action", "monitor")):
        return "arbitrage"
    if any(kw in et for kw in ("research", "dev.queue", "dev", "plan", "design")):
        return "research"
    # 回退到原 _TOPIC_MODULE 映射
    for key, mod in _TOPIC_MODULE.items():
        if key in et:
            return mod
    return "system"


def _get_label(event_type: str) -> str:
    """获取事件类型中文标签 — 两阶段匹配: 子串优先，模糊兜底。"""
    # Pass 1: 子串匹配
    for key, label in _TYPE_LABELS.items():
        if key in event_type:
            return label
    # Pass 2: 模糊匹配
    for key, label in _TYPE_LABELS.items():
        key_parts = [p for p in key.split(".") if len(p) > 2]
        matched = sum(1 for p in key_parts if p in event_type)
        if matched >= max(1, len(key_parts) - 1):
            return label
    return event_type.split(".")[-1] if event_type else "unknown"


# ======================================================================
# CloudEvents 构造
# ======================================================================
def create_cloud_event(
    event_type: str,
    source: str,
    data: dict[str, Any] | None = None,
    subject: str = "",
) -> dict[str, Any]:
    """创建 CloudEvents 1.0 格式事件。

    Args:
        event_type: 事件类型，如 "com.empire.intelligence.raw.signal"
        source: 事件来源，如 "/intelligence/crawler/reddit"
        data: 业务数据
        subject: 事件主题

    Returns:
        CloudEvents 1.0 格式的字典
    """
    # 从 event_type 中提取 short type (去掉 com.empire. 前缀)
    short_type = event_type.replace("com.empire.", "") if event_type.startswith("com.empire.") else event_type

    severity = _get_severity(short_type)
    module = _get_module(short_type)
    label = _get_label(short_type)

    event = {
        "specversion": "1.0",
        "type": event_type,
        "short_type": short_type,
        "source": source,
        "subject": subject or "",
        "id": str(uuid.uuid4()),
        "time": _utcnow().isoformat(),
        "datacontenttype": "application/json",
        "severity": severity,
        "module": module,
        "label": label,
        "loop_id": (data or {}).get("loop_id", ""),  # V5.0: 关联的商业闭环ID
        "data": data or {},
    }
    return event


# ======================================================================
# 事件总线核心
# ======================================================================
class EventBus:
    """实时事件总线 — SSE 推送 + 内存指标 + 持久化。"""

    def __init__(self) -> None:
        # SSE 订阅者队列: subscriber_id → asyncio.Queue
        self._subscribers: dict[str, asyncio.Queue] = {}
        self._subscriber_filters: dict[str, dict] = {}

        # 内存指标 (ring buffer)
        self._event_times: deque[float] = deque(maxlen=10000)  # 用于计算速率
        self._module_counts: dict[str, int] = defaultdict(int)
        self._type_counts: dict[str, int] = defaultdict(int)
        self._error_times: deque[float] = deque(maxlen=5000)
        self._latencies: deque[float] = deque(maxlen=1000)

        # 最近事件内存缓存 (用于 SSE 新连接的历史回溯)
        self._recent_events: deque[dict] = deque(maxlen=200)

        # 统计
        self._total_events: int = 0
        self._total_errors: int = 0
        self._started_at: datetime = _utcnow()

    # ------------------------------------------------------------------ 发布
    async def publish(self, event: dict[str, Any]) -> None:
        """发布事件 — 持久化 + SSE 推送 + 指标更新。"""
        self._total_events += 1

        # 更新内存指标
        now_ts = time.time()
        self._event_times.append(now_ts)

        short_type = event.get("short_type", event.get("type", ""))
        module = event.get("module", _get_module(short_type))
        severity = event.get("severity", "info")

        self._module_counts[module] += 1
        self._type_counts[short_type] += 1

        if severity == "error":
            self._total_errors += 1
            self._error_times.append(now_ts)

        # 记录延迟 (从事件 time 字段计算)
        try:
            event_time = datetime.fromisoformat(event["time"].replace("Z", "+00:00"))
            latency = (now_ts - event_time.timestamp()) * 1000  # ms
            if latency >= 0:
                self._latencies.append(latency)
        except Exception:
            pass

        # 缓存最近事件
        self._recent_events.append(event)

        # 持久化到数据库 (异步，不阻塞)
        try:
            await self._persist(event)
        except Exception as e:
            log.error("事件持久化失败: %s", e)

        # 推送到所有匹配的 SSE 订阅者
        await self._push_to_subscribers(event)

    async def _persist(self, event: dict[str, Any]) -> None:
        """将事件持久化到 SQLite（带重试，避免 database is locked）。"""
        from empire.common.db import EventLog
        import asyncio as _aio

        for attempt in range(5):
            try:
                async with SessionLocal() as session:
                    record = EventLog(
                        event_id=event["id"],
                        event_type=event.get("type", ""),
                        short_type=event.get("short_type", ""),
                        source=event.get("source", ""),
                        subject=event.get("subject", ""),
                        severity=event.get("severity", "info"),
                        module=event.get("module", "system"),
                        label=event.get("label", ""),
                        loop_id=event.get("loop_id", ""),  # V5.0
                        data_json=json.dumps(event.get("data", {}), ensure_ascii=False),
                        raw_json=json.dumps(event, ensure_ascii=False),
                        created_at=datetime.fromisoformat(event["time"].replace("Z", "+00:00")) if "time" in event else _utcnow(),
                    )
                    session.add(record)
                    await session.commit()
                return
            except Exception as e:
                if "locked" in str(e).lower() and attempt < 4:
                    await _aio.sleep(0.5 * (attempt + 1))
                    continue
                # On final failure, log and swallow — event persistence is best-effort
                log.warning("Event persistence skipped after retries: %s", e)
                return

    async def _push_to_subscribers(self, event: dict[str, Any]) -> None:
        """推送到所有匹配的 SSE 订阅者。"""
        dead_subscribers: list[str] = []

        for sub_id, queue in self._subscribers.items():
            # 检查筛选条件
            filt = self._subscriber_filters.get(sub_id, {})
            if not self._matches_filter(event, filt):
                continue

            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # 队列满，丢弃最旧的事件
                try:
                    queue.get_nowait()
                    queue.put_nowait(event)
                except Exception:
                    dead_subscribers.append(sub_id)

        # 清理失效订阅
        for sub_id in dead_subscribers:
            self.unsubscribe(sub_id)

    def _matches_filter(self, event: dict[str, Any], filt: dict) -> bool:
        """检查事件是否匹配筛选条件。"""
        if not filt:
            return True

        # 按模块筛选
        if filt.get("module") and event.get("module") != filt["module"]:
            return False

        # 按严重级别筛选
        if filt.get("severity") and event.get("severity") != filt["severity"]:
            return False

        # 按事件类型筛选
        if filt.get("type"):
            event_type = event.get("short_type", "")
            if filt["type"] not in event_type:
                return False

        # 按关键词筛选
        if filt.get("keyword"):
            keyword = filt["keyword"].lower()
            event_text = json.dumps(event, ensure_ascii=False).lower()
            if keyword not in event_text:
                return False

        # 按 loop_id 筛选 (V5.0)
        if filt.get("loop_id") and event.get("loop_id") != filt["loop_id"]:
            return False

        return True

    # ------------------------------------------------------------------ 订阅
    def subscribe_sse(self, filt: dict | None = None) -> tuple[str, asyncio.Queue]:
        """创建一个 SSE 订阅。返回 (subscriber_id, queue)。"""
        sub_id = str(uuid.uuid4())[:8]
        queue: asyncio.Queue = asyncio.Queue(maxsize=500)

        # 发送最近的事件作为初始回溯
        for event in list(self._recent_events):
            if self._matches_filter(event, filt or {}):
                try:
                    queue.put_nowait(event)
                except asyncio.QueueFull:
                    break

        self._subscribers[sub_id] = queue
        self._subscriber_filters[sub_id] = filt or {}
        log.info("SSE 订阅者已连接: %s (当前共 %d 个)", sub_id, len(self._subscribers))
        return sub_id, queue

    def unsubscribe(self, sub_id: str) -> None:
        """取消 SSE 订阅。"""
        self._subscribers.pop(sub_id, None)
        self._subscriber_filters.pop(sub_id, None)
        log.info("SSE 订阅者已断开: %s (剩余 %d 个)", sub_id, len(self._subscribers))

    async def sse_stream(self, sub_id: str, queue: asyncio.Queue) -> AsyncGenerator[str, None]:
        """SSE 事件流生成器。"""
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=30.0)
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    # 发送心跳保持连接
                    yield f": heartbeat {int(time.time())}\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            self.unsubscribe(sub_id)

    # ------------------------------------------------------------------ 查询
    async def query_events(
        self,
        module: str = "",
        severity: str = "",
        event_type: str = "",
        keyword: str = "",
        start_time: str = "",
        end_time: str = "",
        loop_id: str = "",  # V5.0
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """查询历史事件（从数据库）。"""
        from empire.common.db import EventLog

        conditions = []
        if module:
            conditions.append(EventLog.module == module)
        if severity:
            conditions.append(EventLog.severity == severity)
        if event_type:
            conditions.append(EventLog.short_type.contains(event_type))
        if keyword:
            conditions.append(EventLog.data_json.contains(keyword))
        if loop_id:  # V5.0
            conditions.append(EventLog.loop_id == loop_id)

        async with SessionLocal() as session:
            # 查询总数
            count_stmt = select(func.count(EventLog.id))
            if conditions:
                count_stmt = count_stmt.where(and_(*conditions))
            total = (await session.execute(count_stmt)).scalar() or 0

            # 查询数据
            stmt = select(EventLog).order_by(desc(EventLog.created_at))
            if conditions:
                stmt = stmt.where(and_(*conditions))
            stmt = stmt.limit(limit).offset(offset)

            result = await session.execute(stmt)
            records = result.scalars().all()

            events = []
            for r in records:
                events.append({
                    "id": r.event_id,
                    "type": r.event_type,
                    "short_type": r.short_type,
                    "source": r.source,
                    "subject": r.subject,
                    "severity": r.severity,
                    "module": r.module,
                    "label": r.label,
                    "loop_id": r.loop_id,  # V5.0
                    "data": json.loads(r.data_json) if r.data_json else {},
                    "time": r.created_at.isoformat() if r.created_at else "",
                })

            return {
                "events": events,
                "total": total,
                "limit": limit,
                "offset": offset,
            }

    # ------------------------------------------------------------------ 统计
    def get_traffic_stats(self) -> dict[str, Any]:
        """获取全量流量统计。"""
        now = time.time()

        # 事件速率 (最近60秒)
        recent_60s = sum(1 for t in self._event_times if now - t < 60)
        recent_5min = sum(1 for t in self._event_times if now - t < 300)
        recent_1hour = sum(1 for t in self._event_times if now - t < 3600)

        # 错误速率
        recent_errors_60s = sum(1 for t in self._error_times if now - t < 60)
        recent_errors_5min = sum(1 for t in self._error_times if now - t < 300)

        # 延迟统计
        latencies = sorted(self._latencies)
        p50 = latencies[len(latencies) // 2] if latencies else 0
        p95 = latencies[int(len(latencies) * 0.95)] if latencies else 0
        p99 = latencies[int(len(latencies) * 0.99)] if latencies else 0

        # 错误率
        error_rate = (self._total_errors / self._total_events * 100) if self._total_events > 0 else 0

        # 健康评分 (0-100)
        health_score = self._calculate_health_score(error_rate, p95, len(self._subscribers))

        # 模块分布
        module_dist = dict(sorted(self._module_counts.items(), key=lambda x: -x[1]))

        # 事件类型分布 (top 10)
        type_dist = dict(sorted(self._type_counts.items(), key=lambda x: -x[1])[:10])

        # 错误趋势 (最近5分钟每分钟错误数)
        error_trend = []
        for i in range(5, 0, -1):
            window_start = now - i * 60
            window_end = now - (i - 1) * 60
            count = sum(1 for t in self._error_times if window_start <= t < window_end)
            error_trend.append({"minute": f"-{i}min", "count": count})
        error_trend.append({"minute": "now", "count": sum(1 for t in self._error_times if now - t < 60)})

        return {
            "total_events": self._total_events,
            "total_errors": self._total_errors,
            "error_rate": round(error_rate, 2),
            "events_per_min": round(recent_60s / 60, 1) if recent_60s > 0 else 0,
            "events_5min": recent_5min,
            "events_1hour": recent_1hour,
            "errors_per_min": round(recent_errors_60s / 60, 1) if recent_errors_60s > 0 else 0,
            "errors_5min": recent_errors_5min,
            "latency_ms": {
                "p50": round(p50, 1),
                "p95": round(p95, 1),
                "p99": round(p99, 1),
            },
            "health_score": health_score,
            "module_distribution": module_dist,
            "type_distribution": type_dist,
            "error_trend": error_trend,
            "active_subscribers": len(self._subscribers),
            "uptime_seconds": (_utcnow() - self._started_at).total_seconds(),
        }

    def _calculate_health_score(self, error_rate: float, p95_latency: float, subscribers: int) -> int:
        """计算系统健康评分 (0-100)。"""
        score = 100
        # 错误率扣分
        score -= min(error_rate * 2, 30)
        # 延迟扣分
        if p95_latency > 1000:
            score -= 20
        elif p95_latency > 500:
            score -= 10
        elif p95_latency > 200:
            score -= 5
        # 没有订阅者扣分（说明没人监控）
        if subscribers == 0:
            score -= 5
        return max(0, int(score))

    # ------------------------------------------------------------------ 自然语言查询
    async def natural_language_query(self, question: str) -> dict[str, Any]:
        """使用 LLM 对事件数据进行自然语言查询。

        Args:
            question: 用户的自然语言问题

        Returns:
            包含回答和相关事件的字典
        """
        # 先收集上下文数据
        stats = self.get_traffic_stats()

        # 查询最近的事件（根据问题关键词）
        recent_events = list(self._recent_events)[-50:]
        events_text = "\n".join(
            f"[{e.get('time', '')}] {e.get('label', '')} | {e.get('source', '')} | {json.dumps(e.get('data', {}), ensure_ascii=False)[:200]}"
            for e in recent_events
        )

        # 构建 LLM 提示
        system_prompt = """你是"AI商业帝国"的事件总线智能助手。你可以查询和分析系统中的所有业务事件。

系统当前状态:
- 总事件数: {total_events}
- 总错误数: {total_errors}
- 错误率: {error_rate}%
- 事件速率: {events_per_min} 事件/分钟
- P95延迟: {p95_latency}ms
- 健康评分: {health_score}/100
- 模块分布: {module_dist}
- 事件类型分布: {type_dist}

最近事件列表:
{events_text}

请用中文回答用户的问题。如果问题涉及具体数据，请基于上述信息分析。如果信息不足，请说明需要哪些额外数据。回答要简洁、专业。""".format(
            total_events=stats["total_events"],
            total_errors=stats["total_errors"],
            error_rate=stats["error_rate"],
            events_per_min=stats["events_per_min"],
            p95_latency=stats["latency_ms"]["p95"],
            health_score=stats["health_score"],
            module_dist=json.dumps(stats["module_distribution"], ensure_ascii=False),
            type_dist=json.dumps(stats["type_distribution"], ensure_ascii=False),
            events_text=events_text,
        )

        try:
            answer = await call_llm(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": question},
                ],
                temperature=0.3,
                max_tokens=1024,
            )
        except Exception as e:
            log.error("LLM 查询失败: %s", e)
            answer = f"智能查询暂时不可用: {e}"

        return {
            "question": question,
            "answer": answer,
            "context_stats": {
                "total_events": stats["total_events"],
                "health_score": stats["health_score"],
                "error_rate": stats["error_rate"],
            },
        }


# ======================================================================
# 单例
# ======================================================================
_bus: EventBus | None = None


def get_event_bus() -> EventBus:
    """获取全局事件总线单例。"""
    global _bus
    if _bus is None:
        _bus = EventBus()
    return _bus


async def publish_event(
    event_type: str,
    source: str,
    data: dict[str, Any] | None = None,
    subject: str = "",
) -> dict[str, Any]:
    """发布一个 CloudEvents 格式事件到事件总线。

    Args:
        event_type: 事件类型 (如 "com.empire.intelligence.raw.signal")
        source: 事件来源 (如 "/intelligence/crawler/reddit")
        data: 业务数据
        subject: 事件主题

    Returns:
        创建的事件字典
    """
    event = create_cloud_event(event_type, source, data, subject)
    bus = get_event_bus()
    await bus.publish(event)
    return event
