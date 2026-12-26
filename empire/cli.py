"""CLI entry point — empire <command>.

Commands:
  serve          Start the full server (storefront + schedulers)
  collect        Run one intelligence collection cycle
  analyze        Process pending raw signals through the analyzer
  score          Re-cluster and score pain items
  dev            Process the dev queue (generate work orders)
  build          Process the build queue (produce products)
  dashboard      Show a quick console summary
  monitor        Show real-time pipeline monitor (--watch for auto-refresh)
  seed           Inject a manual pain point for testing
"""
from __future__ import annotations

import asyncio
import json
import sys

import click
from rich.console import Console
from rich.table import Table
from rich.panel import Panel

from empire.common.db import init_db

console = Console()


@click.group()
def main():
    """Digital Empire — automated pain-point-to-product pipeline."""
    pass


@main.command()
@click.option("--host", default="0.0.0.0")
@click.option("--port", default=8000)
def serve(host, port):
    """Start the full server."""
    from empire.server import run
    run(host=host, port=port)


@main.command()
def collect():
    """Run one intelligence collection cycle."""
    from empire.intelligence.scheduler import run_collection
    asyncio.run(_run_with_db(run_collection))


@main.command()
def analyze():
    """Process pending raw signals."""
    from empire.intelligence.analyzer import process_pending
    asyncio.run(_run_with_db(lambda: process_pending(max_batch=100)))


@main.command()
def score():
    """Re-cluster and score pain items."""
    from empire.intelligence.scorer import cluster_and_score
    asyncio.run(_run_with_db(lambda: cluster_and_score()))


@main.command()
def dev():
    """Process the dev queue."""
    from empire.research.agent import process_dev_queue
    asyncio.run(_run_with_db(lambda: process_dev_queue(max_items=5)))


@main.command()
def build():
    """Process the build queue."""
    from empire.factory.builder import process_build_queue
    asyncio.run(_run_with_db(lambda: process_build_queue(max_items=3)))


@main.command()
@click.argument("tool")
@click.argument("pain_summary")
@click.option("--solution-type", default="one-click installer")
def seed(tool, pain_summary, solution_type):
    """Inject a manual pain point for testing."""
    asyncio.run(_seed_pain(tool, pain_summary, solution_type))


@main.command()
def dashboard():
    """Show a console dashboard summary."""
    asyncio.run(_dashboard())


@main.command()
@click.option("--watch", is_flag=True, help="Auto-refresh every 5 seconds")
def monitor(watch):
    """Show real-time pipeline monitor."""
    if watch:
        import time
        try:
            while True:
                asyncio.run(_monitor_display())
                time.sleep(5)
        except KeyboardInterrupt:
            console.print("\n[dim]Monitor stopped.[/dim]")
    else:
        asyncio.run(_monitor_display())


async def _run_with_db(coro_func):
    await init_db()
    await coro_func()


async def _seed_pain(tool: str, summary: str, sol_type: str):
    from empire.common.db import PainItem, SessionLocal
    await init_db()
    async with SessionLocal() as session:
        pain = PainItem(
            platform="manual",
            target_tool=tool,
            pain_summary=summary,
            tool_category="Installation",
            desired_solution_type=sol_type,
            sentiment_intensity=4,
            language="en",
        )
        session.add(pain)
        await session.commit()
        console.print(f"[green]✓ Seeded pain point #{pain.id}: {summary}[/green]")


async def _dashboard():
    from empire.common.db import (
        BuildStatus, DemandCluster, Order, OrderStatus, PainItem, Product, RawSignal, SessionLocal, WorkOrder,
    )
    from sqlalchemy import func, select
    await init_db()
    async with SessionLocal() as session:
        raw = await session.scalar(select(func.count()).select_from(RawSignal)) or 0
        pain = await session.scalar(select(func.count()).select_from(PainItem)) or 0
        clusters = await session.scalar(select(func.count()).select_from(DemandCluster)) or 0
        queued = await session.scalar(select(func.count()).select_from(WorkOrder).where(WorkOrder.status == BuildStatus.QUEUED)) or 0
        building = await session.scalar(select(func.count()).select_from(WorkOrder).where(WorkOrder.status == BuildStatus.BUILDING)) or 0
        success = await session.scalar(select(func.count()).select_from(WorkOrder).where(WorkOrder.status == BuildStatus.SUCCESS)) or 0
        failed = await session.scalar(select(func.count()).select_from(WorkOrder).where(WorkOrder.status == BuildStatus.FAILED)) or 0
        products = await session.scalar(select(func.count()).select_from(Product)) or 0
        orders = await session.scalar(select(func.count()).select_from(Order)) or 0
        revenue = await session.scalar(select(func.coalesce(func.sum(Order.amount), 0)).where(Order.status == OrderStatus.DELIVERED)) or 0

    table = Table(title="Digital Empire Dashboard", style="bold cyan")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green", justify="right")
    for label, val in [
        ("Raw Signals", raw), ("Pain Items", pain), ("Demand Clusters", clusters),
        ("Queued Builds", queued), ("Building", building), ("Build Success", success),
        ("Build Failed", failed), ("Products", products), ("Orders", orders),
        ("Revenue (fen)", revenue),
    ]:
        table.add_row(label, str(val))
    console.print(table)


async def _monitor_display():
    """Real-time pipeline monitor display."""
    from empire.common.monitor import monitor as mon
    from empire.common.db import (
        BuildStatus, DemandCluster, Order, OrderStatus, PainItem, Product, RawSignal, SessionLocal, WorkOrder,
    )
    from sqlalchemy import func, select
    import os

    await init_db()
    console.clear()

    # System info
    uptime = mon.uptime_seconds
    h, m, s = int(uptime // 3600), int((uptime % 3600) // 60), int(uptime % 60)
    console.print(Panel.fit(
        f"[bold green]Digital Empire Monitor[/bold green]  |  "
        f"Uptime: {h}h {m}m {s}s  |  "
        f"Events: {sum(mon._topic_counts.values())}  |  "
        f"Heartbeat: {mon.last_heartbeat.strftime('%H:%M:%S')}",
        style="cyan",
    ))

    # Pipeline stages
    stages_table = Table(title="Pipeline Stages", show_header=True, header_style="bold magenta")
    stages_table.add_column("Stage", style="cyan")
    stages_table.add_column("Entered", justify="right")
    stages_table.add_column("Completed", justify="right", style="green")
    stages_table.add_column("Failed", justify="right", style="red")
    stages_table.add_column("In Flight", justify="right", style="yellow")
    stages_table.add_column("Success Rate", justify="right")
    stages_table.add_column("Last Activity", style="dim")

    from datetime import datetime
    for name, stage in mon._stages.items():
        last = stage.last_activity.strftime("%H:%M:%S") if stage.last_activity else "--"
        rate = f"{stage.success_rate:.1%}" if (stage.completed + stage.failed) > 0 else "--"
        stages_table.add_row(
            stage.name, str(stage.entered), str(stage.completed),
            str(stage.failed), str(stage.in_flight), rate, last,
        )
    console.print(stages_table)

    # Build stats
    bs = mon.get_summary()["build_stats"]
    console.print(f"\n[bold]Build Stats[/bold]: {bs['success']}/{bs['total']} success "
                  f"({bs['success_rate']:.1%}) | Avg time: {bs['avg_build_time_sec']:.0f}s | "
                  f"Heal attempts: {bs['total_heal_attempts']}")

    # Recent events
    events_table = Table(title="Recent Events (last 10)", show_header=True, header_style="bold blue")
    events_table.add_column("Time", style="dim", width=10)
    events_table.add_column("Topic", style="cyan", width=30)
    events_table.add_column("Summary", style="white")
    for e in list(mon._event_history)[-10:]:
        events_table.add_row(
            e.timestamp.strftime("%H:%M:%S"),
            e.topic,
            e.payload_summary[:80],
        )
    console.print(events_table)

    # Alerts
    if mon._alerts:
        alerts_table = Table(title="Recent Alerts", show_header=True, header_style="bold red")
        alerts_table.add_column("Level", width=8)
        alerts_table.add_column("Message")
        alerts_table.add_column("Time", style="dim", width=10)
        for a in list(mon._alerts)[-5:]:
            color = "red" if a["level"] == "error" else "yellow"
            alerts_table.add_row(f"[{color}]{a['level'].upper()}[/{color}]", a["message"][:70],
                                 a["timestamp"].split("T")[1][:8] if "T" in a["timestamp"] else "--")
        console.print(alerts_table)

    console.print(f"\n[dim]Refresh: 5s | Press Ctrl+C to stop | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}[/dim]")


if __name__ == "__main__":
    main()
