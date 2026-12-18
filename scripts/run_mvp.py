"""MVP demo runner — seeds test data and walks through the full pipeline.

Usage:
  python scripts/run_mvp.py

This script:
  1. Initializes the database
  2. Seeds a few realistic pain points (simulating collected intelligence)
  3. Runs the analyzer to extract structured pain items
  4. Runs the scorer to cluster and rank demands
  5. Runs the R&D agent to generate work orders
  6. Runs the factory to build products
  7. Prints the dashboard summary

Note: Steps 3-6 require OPENAI_API_KEY in .env for full functionality.
Without it, the system will degrade gracefully (heuristic-only analysis).
"""
import asyncio
import logging
import sys
from pathlib import Path

# Ensure project root is on the path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from empire.common.db import init_db, PainItem, SessionLocal
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

console = Console()
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s", datefmt="%H:%M:%S")


SEED_PAINS = [
    {
        "tool": "Stable Diffusion WebUI",
        "summary": "Windows users struggle to install Stable Diffusion WebUI due to complex Python dependency errors and CUDA configuration issues",
        "category": "Installation",
        "solution": "one-click installer",
        "intensity": 5,
    },
    {
        "tool": "AutoGPT",
        "summary": "Users fail to configure AutoGPT because of Python environment conflicts and unclear API key setup on Windows",
        "category": "Installation",
        "solution": "one-click installer",
        "intensity": 4,
    },
    {
        "tool": "ComfyUI",
        "summary": "ComfyUI installation is a nightmare with custom node dependencies breaking on update",
        "category": "Installation",
        "solution": "one-click installer",
        "intensity": 5,
    },
    {
        "tool": "Ollama",
        "summary": "Users want a simple way to run local LLMs but struggle with Ollama setup and model management",
        "category": "Configuration",
        "solution": "one-click installer",
        "intensity": 3,
    },
    {
        "tool": "Whisper",
        "summary": "OpenAI Whisper requires complex ffmpeg and torch setup that fails on most Windows machines",
        "category": "Installation",
        "solution": "one-click installer",
        "intensity": 4,
    },
]


async def seed_pains():
    """Inject seed pain points into the database."""
    async with SessionLocal() as session:
        for p in SEED_PAINS:
            pain = PainItem(
                platform="seed",
                target_tool=p["tool"],
                pain_summary=p["summary"],
                tool_category=p["category"],
                desired_solution_type=p["solution"],
                sentiment_intensity=p["intensity"],
                language="en",
            )
            session.add(pain)
        await session.commit()
    console.print(f"[green]✓ Seeded {len(SEED_PAINS)} pain points[/green]")


async def run_mvp():
    console.print(Panel.fit("🏰 Digital Empire — MVP Pipeline Demo", style="bold magenta"))

    # 1. Init DB
    console.print("\n[bold cyan]Step 1: Initialize database[/bold cyan]")
    await init_db()
    console.print("[green]✓ Database ready[/green]")

    # 2. Seed pains
    console.print("\n[bold cyan]Step 2: Seed pain points[/bold cyan]")
    await seed_pains()

    # 3. Score (cluster + rank)
    console.print("\n[bold cyan]Step 3: Cluster & score demands[/bold cyan]")
    from empire.intelligence.scorer import cluster_and_score, top_demands
    n = await cluster_and_score(min_cluster_size=1)
    console.print(f"[green]✓ Created {n} demand clusters[/green]")

    demands = await top_demands(limit=10)
    if demands:
        table = Table(title="Top Demand Clusters")
        table.add_column("#", style="dim")
        table.add_column("Tool", style="cyan")
        table.add_column("Score", style="green")
        table.add_column("Price", style="yellow")
        for i, d in enumerate(demands, 1):
            table.add_row(str(i), d["target_tool"] or "?", f"{d['score']:.3f}", f"¥{d['suggested_price']}")
        console.print(table)

    # 4. R&D pipeline
    console.print("\n[bold cyan]Step 4: R&D — generate work orders[/bold cyan]")
    from empire.research.agent import process_dev_queue
    n_wo = await process_dev_queue(max_items=3)
    console.print(f"[green]✓ Generated {n_wo} work orders[/green]")

    # 5. Factory
    console.print("\n[bold cyan]Step 5: Factory — build products[/bold cyan]")
    from empire.factory.builder import process_build_queue
    n_prod = await process_build_queue(max_items=2)
    console.print(f"[green]✓ Built {n_prod} products[/green]")

    # 6. Summary
    console.print("\n[bold cyan]Step 6: Dashboard[/bold cyan]")
    from empire.cli import _dashboard
    await _dashboard()

    console.print("\n[bold magenta]✅ MVP pipeline complete![/bold magenta]")
    console.print("[dim]Run 'empire serve' to start the storefront at http://localhost:8000[/dim]")


if __name__ == "__main__":
    asyncio.run(run_mvp())
