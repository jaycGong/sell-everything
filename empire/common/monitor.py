"""Empire monitor — real-time metrics tracking for the control dashboard.

Tracks:
  - Pipeline throughput (events per minute per topic)
  - Revenue time-series (daily/hourly snapshots)
  - Build success/failure rates
  - Pricing experiment progress
  - System health (uptime, queue depths, scheduler status)

Data is kept in-memory (ring buffers) for the MVP. For production,
swap with Prometheus + Grafana or InfluxDB.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from empire.common import events

log = logging.getLogger("empire.monitor")

# Ring buffer sizes
MAX_EVENT_HISTORY = 500
MAX_TIMESERIES_POINTS = 144  # 24h at 10-min intervals
MAX_RECENT_EVENTS = 100


@dataclass
class EventRecord:
    topic: str
    timestamp: datetime
    payload_summary: str


@dataclass
class RevenuePoint:
    timestamp: datetime
    revenue: int  # in fen
    orders: int


@dataclass
class BuildStat:
    timestamp: datetime
    work_order_id: int
    product_name: str
    success: bool
    duration_sec: float
    heal_attempts: int


@dataclass
class PipelineStage:
    """Tracks items flowing through one pipeline stage."""
    name: str
    entered: int = 0
    completed: int = 0
    failed: int = 0
    last_activity: datetime | None = None

    @property
    def in_flight(self) -> int:
        return self.entered - self.completed - self.failed

    @property
    def success_rate(self) -> float:
        total = self.completed + self.failed
        return self.completed / total if total > 0 else 0.0


class Monitor:
    """Singleton metrics collector — the empire's telemetry nerve center."""

    def __init__(self) -> None:
        self._started_at: datetime = datetime.now(timezone.utc)

        # Event stream
        self._event_history: deque[EventRecord] = deque(maxlen=MAX_RECENT_EVENTS)
        self._topic_counts: dict[str, int] = defaultdict(int)
        self._topic_rates: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=60))

        # Revenue time-series
        self._revenue_series: deque[RevenuePoint] = deque(maxlen=MAX_TIMESERIES_POINTS)

        # Build stats
        self._build_stats: deque[BuildStat] = deque(maxlen=MAX_EVENT_HISTORY)

        # Pipeline stages
        self._stages: dict[str, PipelineStage] = {
            "intelligence": PipelineStage("Intelligence (Collect)"),
            "analysis": PipelineStage("Analysis (Extract)"),
            "scoring": PipelineStage("Scoring (Cluster)"),
            "research": PipelineStage("R&D (Plan)"),
            "factory": PipelineStage("Factory (Build)"),
            "store": PipelineStage("Store (List & Sell)"),
        }

        # Pricing experiments snapshot
        self._pricing_snapshots: deque[dict] = deque(maxlen=MAX_TIMESERIES_POINTS)

        # Alert/incident log
        self._alerts: deque[dict] = deque(maxlen=50)

        # Heartbeat
        self._last_heartbeat: datetime = datetime.now(timezone.utc)

    # ------------------------------------------------------------------ properties
    @property
    def uptime_seconds(self) -> float:
        return (datetime.now(timezone.utc) - self._started_at).total_seconds()

    @property
    def started_at(self) -> datetime:
        return self._started_at

    @property
    def last_heartbeat(self) -> datetime:
        return self._last_heartbeat

    # ------------------------------------------------------------------ event recording
    def record_event(self, topic: str, payload: Any) -> None:
        """Record an event flowing through the bus."""
        now = datetime.now(timezone.utc)
        summary = str(payload)[:120] if payload else ""
        self._event_history.append(EventRecord(topic=topic, timestamp=now, payload_summary=summary))
        self._topic_counts[topic] += 1

        # Track rate (events in last 60s window)
        self._topic_rates[topic].append(time.time())

        # Map events to pipeline stages
        stage_map = {
            events.TOPIC_RAW_PAIN: "intelligence",
            events.TOPIC_ANALYZED: "analysis",
            events.TOPIC_DEV_QUEUE: "scoring",
            events.TOPIC_BUILD_START: "research",
            events.TOPIC_BUILD_COMPLETE: "factory",
            events.TOPIC_BUILD_FAIL: "factory",
            events.TOPIC_ASSET_READY: "store",
            events.TOPIC_ORDER_PLACED: "store",
            events.TOPIC_ORDER_DELIVERED: "store",
            events.TOPIC_ORDER_REFUNDED: "store",
        }
        stage_name = stage_map.get(topic)
        if stage_name and stage_name in self._stages:
            stage = self._stages[stage_name]
            stage.last_activity = now
            if topic in (events.TOPIC_BUILD_COMPLETE, events.TOPIC_ORDER_DELIVERED):
                stage.completed += 1
            elif topic == events.TOPIC_BUILD_FAIL:
                stage.failed += 1
            elif topic == events.TOPIC_RAW_PAIN:
                stage.entered += 1
            elif topic in (events.TOPIC_ANALYZED, events.TOPIC_DEV_QUEUE, events.TOPIC_BUILD_START, events.TOPIC_ASSET_READY):
                stage.entered += 1

        # Alert on build failures
        if topic == events.TOPIC_BUILD_FAIL:
            self._alerts.append({
                "timestamp": now.isoformat(),
                "level": "error",
                "message": f"Build failed: {summary[:80]}",
            })

        # Alert on refunds
        if topic == events.TOPIC_ORDER_REFUNDED:
            self._alerts.append({
                "timestamp": now.isoformat(),
                "level": "warning",
                "message": f"Order refunded: {summary[:80]}",
            })

    def record_build(self, wo_id: int, product_name: str, success: bool, duration: float, heal_attempts: int = 0) -> None:
        self._build_stats.append(BuildStat(
            timestamp=datetime.now(timezone.utc),
            work_order_id=wo_id,
            product_name=product_name,
            success=success,
            duration_sec=duration,
            heal_attempts=heal_attempts,
        ))

    def record_revenue_snapshot(self, revenue: int, orders: int) -> None:
        self._revenue_series.append(RevenuePoint(
            timestamp=datetime.now(timezone.utc),
            revenue=revenue,
            orders=orders,
        ))

    def record_pricing_snapshot(self, snapshot: dict) -> None:
        self._pricing_snapshots.append(snapshot)

    def heartbeat(self) -> None:
        self._last_heartbeat = datetime.now(timezone.utc)

    def add_alert(self, level: str, message: str) -> None:
        self._alerts.append({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": level,
            "message": message,
        })

    # ------------------------------------------------------------------ queries
    def event_rate(self, topic: str, window_sec: int = 60) -> float:
        """Events per second for a topic in the last window."""
        rates = self._topic_rates.get(topic)
        if not rates:
            return 0.0
        now = time.time()
        recent = sum(1 for t in rates if now - t < window_sec)
        return recent / window_sec

    def get_summary(self) -> dict:
        """Full summary for the dashboard API."""
        now = datetime.now(timezone.utc)

        # Build stats
        builds = list(self._build_stats)
        build_success = sum(1 for b in builds if b.success)
        build_fail = sum(1 for b in builds if not b.success)
        avg_build_time = sum(b.duration_sec for b in builds) / len(builds) if builds else 0
        total_heals = sum(b.heal_attempts for b in builds)

        # Event rates (events/min)
        event_rates = {}
        for topic in self._topic_counts:
            rate_per_sec = self.event_rate(topic, 60)
            event_rates[topic] = round(rate_per_sec * 60, 1)  # per minute

        # Pipeline stages
        stages_data = {}
        for name, stage in self._stages.items():
            stages_data[name] = {
                "label": stage.name,
                "entered": stage.entered,
                "completed": stage.completed,
                "failed": stage.failed,
                "in_flight": stage.in_flight,
                "success_rate": round(stage.success_rate, 3),
                "last_activity": stage.last_activity.isoformat() if stage.last_activity else None,
            }

        # Revenue series
        rev_series = [
            {
                "timestamp": r.timestamp.isoformat(),
                "revenue": r.revenue,
                "orders": r.orders,
            }
            for r in self._revenue_series
        ]

        # Recent events
        recent_events = [
            {
                "topic": e.topic,
                "timestamp": e.timestamp.isoformat(),
                "summary": e.payload_summary,
            }
            for e in reversed(self._event_history)
        ]

        # Alerts
        alerts = list(reversed(self._alerts))

        # Pricing snapshots
        pricing = list(self._pricing_snapshots)

        return {
            "uptime_seconds": round(self.uptime_seconds, 0),
            "started_at": self.started_at.isoformat(),
            "last_heartbeat": self._last_heartbeat.isoformat(),
            "total_events": dict(self._topic_counts),
            "event_rates_per_min": event_rates,
            "pipeline_stages": stages_data,
            "build_stats": {
                "total": len(builds),
                "success": build_success,
                "failed": build_fail,
                "success_rate": round(build_success / len(builds), 3) if builds else 0,
                "avg_build_time_sec": round(avg_build_time, 1),
                "total_heal_attempts": total_heals,
            },
            "revenue_series": rev_series,
            "recent_events": recent_events[:50],
            "alerts": alerts[:20],
            "pricing_snapshots": pricing[-10:],
        }


# Singleton
monitor = Monitor()


# ------------------------------------------------------------------ event bus integration
async def _on_any_event(topic: str, payload: Any) -> None:
    """Universal event listener — records all bus traffic."""
    monitor.record_event(topic, payload)


def setup_monitoring() -> None:
    """Subscribe the monitor to all known event topics."""
    all_topics = [
        events.TOPIC_RAW_PAIN,
        events.TOPIC_ANALYZED,
        events.TOPIC_DEV_QUEUE,
        events.TOPIC_BUILD_START,
        events.TOPIC_BUILD_COMPLETE,
        events.TOPIC_BUILD_FAIL,
        events.TOPIC_ASSET_READY,
        events.TOPIC_LISTING_CREATED,
        events.TOPIC_ORDER_PLACED,
        events.TOPIC_ORDER_DELIVERED,
        events.TOPIC_ORDER_REFUNDED,
    ]
    for topic in all_topics:
        # Wrap in a closure to capture topic
        def make_handler(t):
            async def handler(payload):
                await _on_any_event(t, payload)
            return handler
        events.subscribe(topic, make_handler(topic))
    log.info("Monitor subscribed to %d event topics", len(all_topics))


async def heartbeat_loop() -> None:
    """Background task — updates heartbeat every 30 seconds."""
    while True:
        monitor.heartbeat()
        await asyncio.sleep(30)
