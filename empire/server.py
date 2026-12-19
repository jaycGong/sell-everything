"""Main server — wires all four modules into a running system.

On startup:
  1. Initialize database
  2. Register event handlers (the event bus wiring)
  3. Start the APScheduler (intelligence + build cycles)
  4. Mount the storefront FastAPI app

Run with: python -m empire.server  or  empire serve
"""
from __future__ import annotations

import asyncio
import logging
import os

import uvicorn
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import func, select

from empire.common import events
from empire.common.db import init_db, Order, OrderStatus, SessionLocal
from empire.common.monitor import heartbeat_loop, monitor, setup_monitoring
from empire.factory.builder import _on_build_start, process_build_queue
from empire.intelligence.scheduler import setup_intel_scheduler
from empire.research.agent import _on_dev_card, process_dev_queue
from empire.store.app import on_asset_ready, store_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("empire.server")


def register_event_handlers() -> None:
    """Wire the event bus — connect producers to consumers."""
    # Monitor listens to all topics
    setup_monitoring()
    # Intelligence -> R&D
    events.subscribe(events.TOPIC_DEV_QUEUE, _on_dev_card)
    # R&D -> Factory
    events.subscribe(events.TOPIC_BUILD_START, _on_build_start)
    # Factory -> Store
    events.subscribe(events.TOPIC_ASSET_READY, on_asset_ready)
    # V5.0 Moat: DecisionLoop tracking
    try:
        from empire.moat.loop_manager import setup_loop_tracking
        setup_loop_tracking()
    except Exception as e:
        log.warning("V5.0 loop tracking setup failed: %s", e)
    log.info("Event bus wired: monitor(all) + dev_queue -> build_start -> asset_ready + v5_loop_tracking")


async def startup() -> None:
    """Initialize DB — web server starts immediately, collection runs in background."""
    log.info("=== Digital Empire starting up ===")
    await init_db()
    register_event_handlers()

    # Seed V4 category tree (idempotent — skips existing codes)
    try:
        from empire.arbitrage.category_graph import seed_categories
        inserted = await seed_categories()
        log.info("V4 category tree seeded: %d new nodes", inserted)
    except Exception as exc:
        log.warning("Category seed failed (non-fatal): %s", exc)

    log.info("=== Web server ready — pipeline starting in background ===")

    # Run initial intelligence sweep + pipeline in the background
    async def _background_pipeline():
        await asyncio.sleep(180)  # delay 180s to let API tests run first
        try:
            from empire.intelligence.scheduler import run_collection
            log.info("Running initial intelligence sweep...")
            await run_collection()

            log.info("Processing dev queue...")
            await process_dev_queue(max_items=3)

            log.info("Processing build queue...")
            await process_build_queue(max_items=2)

            log.info("=== Background pipeline startup complete ===")
        except Exception as exc:  # noqa: BLE001
            log.error("Background pipeline error: %s", exc, exc_info=True)

    asyncio.create_task(_background_pipeline())


_scheduler: AsyncIOScheduler | None = None
_story_warm_task = None  # 持强引用防预热任务被 GC 回收


async def _record_revenue_snapshot() -> None:
    """Periodic snapshot of total revenue + order count for the dashboard time-series."""
    async with SessionLocal() as session:
        revenue = await session.scalar(
            select(func.coalesce(func.sum(Order.amount), 0)).where(Order.status == OrderStatus.DELIVERED)
        ) or 0
        orders = await session.scalar(
            select(func.count()).select_from(Order).where(Order.status == OrderStatus.DELIVERED)
        ) or 0
    monitor.record_revenue_snapshot(revenue, orders)
    log.info("Revenue snapshot: ¥%.2f (%d orders)", revenue / 100, orders)


@store_app.on_event("startup")
async def _on_startup():
    global _scheduler
    await startup()
    # #23 导览文稿启动补热：看门狗重启进程后自动续跑缺失文稿，无需人工重触发
    global _story_warm_task
    from empire.store.story_guide import autostart_warm
    _story_warm_task = asyncio.create_task(autostart_warm())
    # 多项目并行验收实例：EMPIRE_LITE=1 时不启动后台调度（采集/建队列/营销定时），
    # 避免与 8000 主实例重复执行定时任务、争夺 LLM/发布额度。
    if os.getenv("EMPIRE_LITE") == "1":
        log.info("EMPIRE_LITE=1: background schedulers disabled (validation instance)")
        return
    _scheduler = AsyncIOScheduler()
    setup_intel_scheduler(_scheduler)
    # Also schedule periodic build queue processing
    _scheduler.add_job(
        process_dev_queue,
        "interval",
        minutes=15,
        id="rd_process",
        name="Process dev queue",
        kwargs={"max_items": 3},
        replace_existing=True,
    )
    _scheduler.add_job(
        process_build_queue,
        "interval",
        minutes=20,
        id="factory_build",
        name="Process build queue",
        kwargs={"max_items": 2},
        replace_existing=True,
    )
    # Periodic revenue snapshot for the dashboard time-series
    _scheduler.add_job(
        _record_revenue_snapshot,
        "interval",
        minutes=10,
        id="revenue_snapshot",
        name="Revenue snapshot",
        replace_existing=True,
    )

    # --- V4 Chapter 2: Hotspot detection + Strategy matching + Action execution ---
    async def _run_hotspot_detection():
        """Periodic hotspot detection cycle."""
        try:
            from empire.arbitrage.hotspot_engine import detect_hotspots
            events = await detect_hotspots()
            log.info("Scheduled hotspot detection: %d events", len(events))
        except Exception as exc:
            log.error("Hotspot detection failed: %s", exc)

    async def _run_strategy_matching():
        """Periodic strategy matching for detected hotspots."""
        try:
            from empire.arbitrage.strategy_matcher import match_strategies_batch
            results = await match_strategies_batch(status_filter="detected")
            log.info("Scheduled strategy matching: %d matched", len(results))
        except Exception as exc:
            log.error("Strategy matching failed: %s", exc)

    async def _run_action_execution():
        """Periodic action execution for approved strategies."""
        try:
            from empire.arbitrage.action_executor import execute_pending_actions
            summary = await execute_pending_actions(max_batch=10)
            log.info(
                "Scheduled action execution: %d executed, %d skipped, %d failed",
                summary.get("executed", 0),
                summary.get("skipped", 0),
                summary.get("failed", 0),
            )
        except Exception as exc:
            log.error("Action execution failed: %s", exc)

    _scheduler.add_job(
        _run_hotspot_detection,
        "interval",
        minutes=30,
        id="hotspot_detect",
        name="Hotspot detection",
        replace_existing=True,
    )
    _scheduler.add_job(
        _run_strategy_matching,
        "interval",
        minutes=15,
        id="strategy_match",
        name="Strategy matching",
        replace_existing=True,
    )
    _scheduler.add_job(
        _run_action_execution,
        "interval",
        minutes=10,
        id="action_execute",
        name="Action execution",
        replace_existing=True,
    )

    # --- V4 Chapter 3: Category-specific arbitrage path execution ---
    async def _run_category_paths():
        """Periodic category-specific arbitrage path execution."""
        try:
            from empire.arbitrage.category_paths import list_available_paths, execute_path
            paths = list_available_paths()
            for p in paths:
                code = p.get("category_code", "")
                if code:
                    try:
                        result = await execute_path(code)
                        log.info("Category path [%s] executed: %s", code, result.get("status", "unknown"))
                    except Exception as e:
                        log.warning("Category path [%s] failed: %s", code, e)
        except Exception as exc:
            log.error("Category paths execution failed: %s", exc)

    _scheduler.add_job(
        _run_category_paths,
        "interval",
        minutes=60,
        id="category_paths",
        name="Category arbitrage paths",
        replace_existing=True,
    )

    # --- V5.0 Marketing schedule tasks ---
    from empire.store.marketing_scheduler import (
        async_setup_marketing_scheduler,
        seed_default_tasks,
    )
    # Seed default tasks first (idempotent)
    try:
        seeded = await seed_default_tasks()
        if seeded > 0:
            log.info("Seeded %d default marketing schedule tasks", seeded)
    except Exception as exc:
        log.warning("Failed to seed default schedule tasks: %s", exc)
    # Then register active tasks with scheduler
    marketing_task_count = await async_setup_marketing_scheduler(_scheduler)

    _scheduler.start()
    log.info(
        "Schedulers started: intel@30m/10m, rd@15m, factory@20m, revenue@10m, "
        "hotspot@30m, strategy@15m, action@10m, paths@60m, marketing=%d",
        marketing_task_count,
    )

    # Start heartbeat background task
    asyncio.create_task(heartbeat_loop())
    log.info("Monitor heartbeat started (30s interval)")


@store_app.on_event("shutdown")
async def _on_shutdown():
    if _scheduler:
        _scheduler.shutdown(wait=False)
    log.info("Digital Empire shut down.")


def run(host: str = "0.0.0.0", port: int = 8000) -> None:
    """Run the server."""
    uvicorn.run(store_app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    # 多项目并行时可用 EMPIRE_PORT 指定端口，避免 8000 冲突
    run(port=int(os.getenv("EMPIRE_PORT", "8000")))
