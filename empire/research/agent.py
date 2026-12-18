"""R&D Pipeline agent — converts demand clusters into production work orders.

The agent is an LLM with tool-use capabilities:
  - search_github_repo(query)    -> find the relevant open-source repo
  - read_repo_file(owner, repo, path) -> read README / requirements / Dockerfile
  - decide_product_type(dev_card) -> match to A/B/C/D product type
  - generate_work_order(...)      -> produce the full JSON build plan

Subscribes to `product.dev.queue`, produces `product.build.start`.
"""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx
from sqlalchemy import select

from config.settings import settings
from empire.common import events, llm
from empire.common.db import BuildStatus, DemandCluster, PainItem, ProductType, SessionLocal, WorkOrder

log = logging.getLogger("empire.research")

# ------------------------------------------------------------------ tools
async def search_github_repo(query: str) -> dict:
    """Search GitHub for the top repo matching a query."""
    headers = {"Accept": "application/vnd.github+json"}
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    async with httpx.AsyncClient(timeout=20) as c:
        resp = await c.get(
            "https://api.github.com/search/repositories",
            headers=headers,
            params={"q": query, "sort": "stars", "order": "desc", "per_page": 3},
        )
        if resp.status_code != 200:
            return {"error": f"GitHub search {resp.status_code}"}
        items = resp.json().get("items", [])
        if not items:
            return {"error": "no repos found"}
        top = items[0]
        return {
            "full_name": top["full_name"],
            "html_url": top["html_url"],
            "stars": top["stargazers_count"],
            "description": top.get("description", ""),
            "default_branch": top.get("default_branch", "main"),
            "language": top.get("language", ""),
        }


async def read_repo_file(owner: str, repo: str, path: str) -> str:
    """Read a file from a GitHub repo (raw content)."""
    url = f"https://raw.githubusercontent.com/{owner}/{repo}/HEAD/{path}"
    async with httpx.AsyncClient(timeout=20) as c:
        resp = await c.get(url)
        if resp.status_code == 200:
            return resp.text[:3000]
        return f"[not found: {path}]"


async def read_repo_tree(owner: str, repo: str) -> list[str]:
    """Get the top-level file list of a repo."""
    headers = {"Accept": "application/vnd.github+json"}
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    url = f"https://api.github.com/repos/{owner}/{repo}/contents/"
    async with httpx.AsyncClient(timeout=20) as c:
        resp = await c.get(url, headers=headers)
        if resp.status_code == 200:
            return [item["name"] for item in resp.json()]
        return []


# ------------------------------------------------------------------ planning
PLAN_SYSTEM = """You are a senior product engineer designing digital products.
Given a market demand (pain point), decide the best product type and create a \
detailed production work order.

Product types:
  A) launcher_pack  — Docker-based one-click installer for complex open-source tools
  B) template_pack  — collection of templates / prompt sets
  C) info_guide     — a researched PDF guide / comparison report
  D) mini_web_app   — a lightweight static web tool

Respond ONLY with JSON:
{
  "product_type": "launcher_pack|template_pack|info_guide|mini_web_app",
  "product_name": "a catchy, SEO-friendly product name (Chinese if demand is CN)",
  "source_repo": "full GitHub URL or null",
  "build_plan": ["step 1", "step 2", ...],
  "dockerfile_strategy": "base image + key instructions, or null",
  "launcher_config": {"title": "...", "button_text": "...", "intro": "..."},
  "test_scenario": "how to verify the product works",
  "marketing_points": ["selling point 1", "selling point 2", ...],
  "faq_preview": ["Q1", "Q2"]
}"""


async def plan_product(dev_card: dict) -> dict:
    """Run the R&D agent on a dev card. Returns a work-order dict."""
    target_tool = dev_card.get("target_tool", "")
    pain_summary = dev_card.get("pain_summary", "")
    sol_type = dev_card.get("desired_solution_type", "")

    # Gather context: search GitHub for the target tool
    repo_info: dict[str, Any] = {}
    repo_files: dict[str, str] = {}
    if target_tool:
        try:
            repo_info = await search_github_repo(target_tool)
            if "full_name" in repo_info:
                owner_repo = repo_info["full_name"]
                # Read key files for context
                for fpath in ["README.md", "requirements.txt", "environment.yml", "Dockerfile", "docker-compose.yml", "package.json"]:
                    try:
                        content = await read_repo_file(*owner_repo.split("/"), fpath)
                        if not content.startswith("[not found"):
                            repo_files[fpath] = content[:1500]
                    except Exception as exc:
                        log.warning("R&D: failed to read %s from %s: %s", fpath, owner_repo, exc)
                try:
                    tree = await read_repo_tree(*owner_repo.split("/"))
                    repo_info["file_tree"] = tree[:30]
                except Exception as exc:
                    log.warning("R&D: failed to read tree for %s: %s", owner_repo, exc)
        except Exception as exc:
            log.warning("R&D: GitHub search failed for '%s': %s", target_tool, exc)

    # Ask the LLM to generate the work order
    context = json.dumps({
        "demand": dev_card,
        "repo_info": repo_info,
        "repo_files": repo_files,
    }, ensure_ascii=False, indent=2)[:6000]

    result = await llm.chat_json(
        messages=[
            {"role": "system", "content": PLAN_SYSTEM},
            {"role": "user", "content": f"Design a product for this demand + repo context:\n\n{context}"},
        ],
        model=settings.llm_strong_model,
        temperature=0.4,
    )
    return result


# ------------------------------------------------------------------ fallback
def _fallback_plan(dev_card: dict) -> dict:
    """Generate a basic work order without an LLM (for offline/no-API-key mode).

    Uses simple heuristics to decide the product type and generate a basic plan.
    """
    tool = dev_card.get("target_tool", "Unknown Tool")
    sol_type = dev_card.get("desired_solution_type", "").lower()
    summary = dev_card.get("pain_summary", "")
    price = dev_card.get("suggested_price", 39)

    # Decide product type based on solution type keywords
    if any(kw in sol_type for kw in ["installer", "docker", "one-click", "一键"]):
        ptype = "launcher_pack"
        plan = [
            f"Clone the {tool} repository",
            "Generate a Dockerfile with Python base image and all dependencies",
            "Create a one-click launcher script that checks for Docker and runs the container",
            "Package launcher + Dockerfile + instructions into a ZIP",
        ]
        dockerfile_strategy = f"python:3.10-slim base, install {tool} dependencies, expose web UI port"
    elif any(kw in sol_type for kw in ["template", "模板", "prompt"]):
        ptype = "template_pack"
        plan = [f"Generate 50 curated templates/prompts for {tool}", "Package as JSON + README"]
        dockerfile_strategy = None
    elif any(kw in sol_type for kw in ["guide", "report", "对比", "教程", "pdf"]):
        ptype = "info_guide"
        plan = [f"Research {tool} installation and usage best practices", "Write a comprehensive guide in Markdown", "Convert to PDF"]
        dockerfile_strategy = None
    else:
        ptype = "launcher_pack"
        plan = [f"Clone the {tool} repository", "Generate Dockerfile", "Create one-click launcher", "Package into ZIP"]
        dockerfile_strategy = f"python:3.10-slim base, install {tool} dependencies"

    return {
        "product_type": ptype,
        "product_name": f"{tool} 一键懒人包" if ptype == "launcher_pack" else f"{tool} 精选模板包" if ptype == "template_pack" else f"{tool} 完全指南",
        "source_repo": None,
        "build_plan": plan,
        "dockerfile_strategy": dockerfile_strategy,
        "launcher_config": {
            "title": f"{tool} Launcher",
            "button_text": "启动",
            "intro": f"双击即可启动 {tool}，无需配置 Python 环境。",
        },
        "test_scenario": f"Run the launcher on a clean Windows machine and verify {tool} web UI is accessible.",
        "marketing_points": [
            f"告别 {tool} 复杂的安装配置",
            "一键启动，双击即用",
            "内置中文使用引导",
            f"支持 Windows/macOS",
        ],
        "faq_preview": [
            f"需要安装 Python 吗？",
            "支持哪些操作系统？",
            "如何更新到新版本？",
        ],
        "suggested_price": price,
    }


# ------------------------------------------------------------------ orchestration
async def process_dev_queue(max_items: int = 5) -> int:
    """Pick top dev cards and generate work orders for them."""
    created = 0

    # Step 1: Fetch queued clusters in a short-lived session
    async with SessionLocal() as session:
        stmt = (
            select(DemandCluster)
            .where(DemandCluster.status == "queued")
            .order_by(DemandCluster.final_score.desc())
            .limit(max_items)
        )
        result = await session.execute(stmt)
        clusters = result.scalars().all()

        # Collect dev card data
        dev_cards = []
        for cluster in clusters:
            dev_card = {
                "cluster_id": cluster.id,
                "target_tool": cluster.target_tool,
                "pain_summary": cluster.representative_summary,
                "desired_solution_type": "",
                "final_score": cluster.final_score,
                "suggested_price": cluster.suggested_price,
            }
            pain_stmt = select(PainItem).where(PainItem.cluster_id == cluster.id).limit(1)
            pain_res = await session.execute(pain_stmt)
            pain = pain_res.scalars().first()
            if pain:
                dev_card["desired_solution_type"] = pain.desired_solution_type
            dev_cards.append(dev_card)

    # Step 2: Plan products outside of DB session (LLM calls can be slow)
    plans = []
    for dev_card in dev_cards:
        log.info("R&D: planning product for cluster #%d '%s'", dev_card["cluster_id"], dev_card["target_tool"])
        try:
            wo_dict = await plan_product(dev_card)
        except Exception as exc:
            log.error("R&D: plan_product crashed for cluster #%d: %s", dev_card["cluster_id"], exc)
            wo_dict = {}

        if not wo_dict or "product_type" not in wo_dict:
            log.warning("R&D: agent returned empty plan for cluster #%d, using fallback", dev_card["cluster_id"])
            wo_dict = _fallback_plan(dev_card)

        plans.append((dev_card, wo_dict))

    # Step 3: Write work orders in a short-lived session
    import asyncio as _aio
    for dev_card, wo_dict in plans:
        for db_attempt in range(5):
            try:
                async with SessionLocal() as session:
                    cluster = await session.get(DemandCluster, dev_card["cluster_id"])
                    if not cluster or cluster.status != "queued":
                        break

                    try:
                        ptype = ProductType(wo_dict["product_type"])
                    except (ValueError, KeyError):
                        ptype = ProductType.LAUNCHER_PACK

                    wo = WorkOrder(
                        cluster_id=cluster.id,
                        product_type=ptype,
                        product_name=wo_dict.get("product_name", cluster.target_tool or "Unnamed Product"),
                        plan=wo_dict,
                        test_scenario=wo_dict.get("test_scenario", ""),
                        marketing_points=wo_dict.get("marketing_points", []),
                        status=BuildStatus.QUEUED,
                    )
                    session.add(wo)
                    await session.flush()
                    cluster.status = "dev"
                    created += 1

                    await session.commit()

                    # Publish event AFTER commit
                    try:
                        await events.publish(events.TOPIC_DEV_QUEUE, {
                            "work_order_id": wo.id,
                            "cluster_id": cluster.id,
                            "product_name": wo.product_name,
                            "product_type": wo.product_type.value,
                        })
                    except Exception as e:
                        log.warning("Failed to publish dev queue event: %s", e)

                break
            except Exception as exc:
                if "locked" in str(exc).lower() and db_attempt < 4:
                    await _aio.sleep(1.0 * (db_attempt + 1))
                    continue
                log.error("R&D: failed to create work order for cluster #%d: %s", dev_card["cluster_id"], exc)
                break

    log.info("R&D pipeline: generated %d work orders", created)
    return created


async def _on_dev_card(payload: dict) -> None:
    """Event handler for product.dev.queue."""
    await process_dev_queue(max_items=1)
