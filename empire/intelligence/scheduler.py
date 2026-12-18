"""Intelligence scheduler — runs collectors + analyzer + scorer on intervals.

Uses APScheduler (lighter than Airflow for MVP; same DAG concept).
In production, swap to Airflow DAGs with the same task graph.
"""
from __future__ import annotations

import asyncio
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from empire.intelligence.analyzer import process_pending
from empire.intelligence.collectors.github_collector import GitHubCollector
from empire.intelligence.collectors.hackernews_collector import HackerNewsCollector
from empire.intelligence.collectors.reddit_collector import RedditCollector
from empire.intelligence.scorer import cluster_and_score

log = logging.getLogger("empire.intel.scheduler")

_collectors: list = []


async def run_collection() -> None:
    """Run all collectors sequentially (respecting rate limits)."""
    log.info("=== Collection cycle starting ===")
    gh = GitHubCollector()
    rd = RedditCollector()
    hn = HackerNewsCollector()
    try:
        await gh.run()
        await rd.run()
        await hn.run()
    finally:
        await gh.close()
        await rd.close()
        await hn.close()

    # Run channel-based collection (configured UGC platforms)
    try:
        from empire.intelligence.adapters.runner import run_channel_collection
        channel_summary = await run_channel_collection()
        log.info(
            "Channel collection: %d channels, %d texts, %d new signals",
            channel_summary.get("channels_processed", 0),
            channel_summary.get("total_texts", 0),
            channel_summary.get("new_signals", 0),
        )
    except Exception as exc:
        log.error("Channel collection failed: %s", exc, exc_info=True)

    # Immediately analyze newly collected signals
    await process_pending(max_batch=100)
    # Then re-cluster and score
    await cluster_and_score(min_cluster_size=2)
    log.info("=== Collection cycle complete ===")


async def run_analysis_only() -> None:
    """Process any pending raw signals + re-score (lighter cycle)."""
    await process_pending(max_batch=50)
    await cluster_and_score(min_cluster_size=2)


async def run_channel_only() -> None:
    """Run only channel-based collection (configured UGC platforms)."""
    try:
        from empire.intelligence.adapters.runner import run_channel_collection
        summary = await run_channel_collection()
        log.info(
            "Channel-only cycle: %d channels, %d texts, %d new signals",
            summary.get("channels_processed", 0),
            summary.get("total_texts", 0),
            summary.get("new_signals", 0),
        )
        # Analyze any new signals from channels
        await process_pending(max_batch=50)
    except Exception as exc:
        log.error("Channel-only collection failed: %s", exc, exc_info=True)


async def run_daily_pdf_export() -> None:
    """每日自动导出 PDF 报告（受开关控制）。"""
    try:
        from empire.store.app import _pdf_auto_export_enabled, _pdf_last_export_date
        if not _pdf_auto_export_enabled:
            return
        from datetime import datetime as _dt
        today = _dt.now().strftime("%Y-%m-%d")
        if _pdf_last_export_date == today:
            return  # 今天已导出过
        from empire.store.pdf_report import generate_report_sync
        file_path = generate_report_sync()
        import empire.store.app as _app
        _app._pdf_last_export_date = today
        log.info("每日 PDF 报告已自动生成: %s", file_path)
    except Exception as exc:
        log.error("每日 PDF 导出失败: %s", exc, exc_info=True)


def setup_intel_scheduler(scheduler: AsyncIOScheduler) -> None:
    """Register intelligence jobs on an existing scheduler."""
    # Full collection every 30 minutes
    scheduler.add_job(
        run_collection,
        IntervalTrigger(minutes=30),
        id="intel_collect",
        name="Collect + analyze + score",
        replace_existing=True,
    )
    # Light analysis-only sweep every 10 minutes
    scheduler.add_job(
        run_analysis_only,
        IntervalTrigger(minutes=10),
        id="intel_analyze",
        name="Analyze pending signals",
        replace_existing=True,
    )
    # Channel-based collection every 15 minutes
    scheduler.add_job(
        run_channel_only,
        IntervalTrigger(minutes=15),
        id="channel_collect",
        name="Channel UGC collection",
        replace_existing=True,
    )
    # Daily PDF auto-export check (every 1 hour, but only exports once per day)
    scheduler.add_job(
        run_daily_pdf_export,
        IntervalTrigger(hours=1),
        id="daily_pdf_export",
        name="Daily PDF report auto-export",
        replace_existing=True,
    )
    log.info("Intelligence scheduler registered: collect@30m, analyze@10m, channels@15m, pdf@1h")
