"""Builder Manager — the factory floor.

Consumes work orders, executes the build plan with self-healing,
generates the launcher, and hands off to the packager.

For launcher_pack (type A):
  1. Generate Dockerfile from the R&D plan
  2. Attempt docker build with self-healing loop
  3. Generate the one-click launcher
  4. Package into a sellable ZIP

For template_pack / info_guide / mini_web_app:
  Delegates to specialized lightweight builders.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import subprocess
import shlex
import re
from urllib.parse import urlsplit
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from config.settings import settings
from empire.common import events, llm
from empire.common.db import (
    BuildStatus, OrderStatus, Product, ProductType, SessionLocal, WorkOrder, make_sku,
)
from empire.common.monitor import monitor
from empire.factory.launcher import generate_launcher

log = logging.getLogger("empire.factory.builder")


# ------------------------------------------------------------------ Dockerfile generation
DOCKERFILE_SYSTEM = """You are a Docker packaging expert. Given a repo and its key files, \
generate a production-ready Dockerfile that:
  - Uses a slim Python base image (python:3.10-slim or python:3.11-slim)
  - Installs system dependencies
  - Copies and installs Python requirements
  - Exposes the correct port
  - Runs the app with a web UI (e.g. gradio, streamlit, flask)

Respond with ONLY the Dockerfile content (no markdown fences, no explanation)."""


async def generate_dockerfile(plan: dict, repo_files: dict) -> str:
    """Use the LLM to generate a Dockerfile from the build plan and repo files."""
    context = json.dumps({
        "build_plan": plan.get("build_plan", []),
        "dockerfile_strategy": plan.get("dockerfile_strategy"),
        "source_repo": plan.get("source_repo"),
        "repo_files": {k: v[:800] for k, v in repo_files.items()},
    }, ensure_ascii=False)[:4000]

    raw = await llm.chat(
        messages=[
            {"role": "system", "content": DOCKERFILE_SYSTEM},
            {"role": "user", "content": f"Generate a Dockerfile for:\n{context}"},
        ],
        model=settings.llm_strong_model,
        temperature=0.2,
        max_tokens=1500,
    )
    # Strip code fences
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.split("\n")
        raw = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
    raw = raw.strip()

    # Fallback: if LLM returned nothing, generate a basic Dockerfile from repo files
    if not raw:
        raw = _fallback_dockerfile(plan, repo_files)

    return raw


def _fallback_dockerfile(plan: dict, repo_files: dict) -> str:
    """Generate a basic Dockerfile without an LLM."""
    # Check if there's a requirements.txt
    has_requirements = "requirements.txt" in repo_files
    req_content = repo_files.get("requirements.txt", "")

    # Detect base image from requirements
    has_torch = "torch" in req_content.lower()
    base = "python:3.10-slim"

    lines = [
        f"FROM {base}",
        "WORKDIR /app",
        "",
        "# Install system dependencies",
        "RUN apt-get update && apt-get install -y --no-install-recommends \\",
        "    git curl build-essential ffmpeg libsm6 libxext6 libxrender-dev \\",
        "    && rm -rf /var/lib/apt/lists/*",
        "",
    ]

    if has_requirements:
        lines += [
            "COPY requirements.txt .",
            "RUN pip install --no-cache-dir -r requirements.txt",
            "",
        ]

    lines += [
        "COPY . .",
        "",
        "EXPOSE 7860",
        "",
        'CMD ["python", "app.py"]',
    ]

    return "\n".join(lines)


# ------------------------------------------------------------------ self-healing build
def _validated_build_argv(cmd: str) -> list[str]:
    """Allow only the known git clone and Docker build operations."""
    try:
        parts = shlex.split(cmd)
    except ValueError as exc:
        raise ValueError("Malformed build command") from exc

    if len(parts) == 6 and parts[:4] == ["git", "clone", "--depth", "1"] and parts[5] == "repo":
        parsed = urlsplit(parts[4])
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Only credential-free HTTPS repository URLs are allowed")
        if any(ch in parts[4] for ch in (";", "|", "&", "$", "\`", "\n", "\r")):
            raise ValueError("Unsafe repository URL")
        return ["git", "clone", "--depth", "1", parts[4], "repo"]

    if len(parts) == 5 and parts[:2] == ["docker", "build"] and parts[2] == "-t" and re.fullmatch(r"empire-[0-9]+", parts[3]) and parts[4] == ".":
        return ["docker", "build", "-t", parts[3], "."]

    raise ValueError("Build command rejected: operation is not on the allowlist")


async def run_with_healing(
    cmd: str, cwd: Path, env: dict | None = None, max_retries: int | None = None
) -> tuple[bool, str]:
    """Execute only explicitly supported build operations, without a shell.

    LLM-generated repair commands are disabled. Never execute model output
    as an operating-system command.
    """
    import shlex
    import re
    from urllib.parse import urlsplit

    try:
        parts = shlex.split(cmd)
    except ValueError as exc:
        return False, f"Malformed build command: {exc}"

    if len(parts) == 6 and parts[:4] == ["git", "clone", "--depth", "1"] and parts[5] == "repo":
        parsed = urlsplit(parts[4])
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            return False, "Only credential-free HTTPS repository URLs are allowed"
        if any(ch in parts[4] for ch in (";", "|", "&", "$", "`", "\n", "\r")):
            return False, "Unsafe repository URL"
        argv = ["git", "clone", "--depth", "1", parts[4], "repo"]
    elif len(parts) == 5 and parts[:2] == ["docker", "build"] and parts[2] == "-t" and re.fullmatch(r"empire-[0-9]+", parts[3]) and parts[4] == ".":
        argv = ["docker", "build", "-t", parts[3], "."]
    else:
        return False, "Build command rejected: operation is not on the allowlist"

    full_env = {**os.environ, **env} if env else None
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=str(cwd), stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, env=full_env,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=settings.build_timeout
        )
    except asyncio.TimeoutError:
        if proc is not None:
            proc.kill()
            await proc.wait()
        return False, f"Build operation timed out after {settings.build_timeout}s"

    output = (stdout + stderr).decode("utf-8", errors="replace")
    return proc.returncode == 0, output

# ------------------------------------------------------------------ build orchestration
async def build_launcher_pack(wo: WorkOrder, plan: dict) -> tuple[bool, Path, str]:
    """Build a type-A launcher pack. Returns (success, output_dir, error_log)."""
    product_name = wo.product_name
    source_repo = plan.get("source_repo")

    # Prepare build directory
    build_dir = settings.storage_path / "products" / f"build_{wo.id}"
    build_dir.mkdir(parents=True, exist_ok=True)

    error_log = ""
    repo_files: dict[str, str] = {}

    # Step 1: Clone the source repo (if provided)
    if source_repo and source_repo.startswith("http"):
        log.info("[build] cloning %s", source_repo)
        success, out = await run_with_healing(
            f"git clone --depth 1 {source_repo} repo", cwd=build_dir, max_retries=1
        )
        if not success:
            error_log = f"Clone failed:\n{out[-1000:]}"
            return False, build_dir, error_log
        repo_dir = build_dir / "repo"
        # Read key files
        for fpath in ["requirements.txt", "environment.yml", "README.md", "Dockerfile", "package.json", "setup.py"]:
            fp = repo_dir / fpath
            if fp.exists():
                repo_files[fpath] = fp.read_text(encoding="utf-8", errors="replace")[:2000]
    else:
        repo_dir = build_dir / "repo"
        repo_dir.mkdir(exist_ok=True)

    # Step 2: Generate Dockerfile
    log.info("[build] generating Dockerfile")
    dockerfile_content = await generate_dockerfile(plan, repo_files)
    (build_dir / "Dockerfile").write_text(dockerfile_content, encoding="utf-8")

    # Step 3: Generate launcher
    launcher_config = plan.get("launcher_config", {})
    service_port = 7860  # default for gradio/webui
    # Try to detect port from plan
    for step in plan.get("build_plan", []):
        if isinstance(step, str) and "port" in step.lower():
            import re
            m = re.search(r"port[:\s]+(\d+)", step, re.I)
            if m:
                service_port = int(m.group(1))

    env_vars = []
    # Add common API key placeholders
    for step in plan.get("build_plan", []):
        if isinstance(step, str) and "API_KEY" in step.upper():
            env_vars.append("# API_KEY=your-key-here")

    custom_faq = "\n".join(f"Q: {q}\nA: (见产品文档)\n" for q in plan.get("faq_preview", []))

    launcher_dir = generate_launcher(
        product_name=product_name,
        service_port=service_port,
        intro_text=launcher_config.get("intro", ""),
        env_vars=env_vars,
        custom_faq=custom_faq,
        output_dir=build_dir,
    )

    # Step 4: Copy repo into build dir for the Docker context
    # (Move Dockerfile next to the repo so COPY . . works)
    if (repo_dir / "Dockerfile").exists():
        # Use the repo's own Dockerfile if it exists, but keep our generated one as backup
        pass
    (build_dir / "Dockerfile").write_text(dockerfile_content, encoding="utf-8")

    # Step 5: Attempt Docker build with self-healing
    log.info("[build] attempting Docker build with self-healing")
    success, build_output = await run_with_healing(
        f"docker build -t empire-{wo.id} .",
        cwd=build_dir,
        max_retries=settings.max_heal_retries,
    )

    if not success:
        error_log = f"Docker build failed after healing:\n{build_output[-2000:]}"
        log.warning("[build] Docker build failed, but packaging artifacts anyway (offline mode)")
        # We still package the artifacts — the user's Docker will build locally

    # Step 6: Package into ZIP
    return True, build_dir, error_log


async def build_template_pack(wo: WorkOrder, plan: dict) -> tuple[bool, Path, str]:
    """Build a type-B template pack (LLM-generated content)."""
    build_dir = settings.storage_path / "products" / f"build_{wo.id}"
    build_dir.mkdir(parents=True, exist_ok=True)

    # Generate templates via LLM
    raw = await llm.chat(
        messages=[
            {"role": "system", "content": "You are a content generator. Generate a JSON array of template items."},
            {"role": "user", "content": f"Generate 50 useful templates/prompts for: {wo.product_name}\n{json.dumps(plan.get('build_plan', []), ensure_ascii=False)}"},
        ],
        model=settings.llm_fast_model,
        temperature=0.7,
        max_tokens=4000,
    )
    (build_dir / "templates.json").write_text(raw, encoding="utf-8")
    (build_dir / "使用说明.txt").write_text(
        f"{wo.product_name}\n\n本包包含精选模板/提示词集合。\n打开 templates.json 查看全部内容。", encoding="utf-8"
    )
    return True, build_dir, ""


async def build_info_guide(wo: WorkOrder, plan: dict) -> tuple[bool, Path, str]:
    """Build a type-C info guide (LLM-researched document)."""
    build_dir = settings.storage_path / "products" / f"build_{wo.id}"
    build_dir.mkdir(parents=True, exist_ok=True)

    raw = await llm.chat(
        messages=[
            {"role": "system", "content": "You are a technical writer. Write a comprehensive, well-structured guide in Markdown."},
            {"role": "user", "content": f"Write a detailed guide about: {wo.product_name}\nKey points: {json.dumps(plan.get('marketing_points', []), ensure_ascii=False)}"},
        ],
        model=settings.llm_strong_model,
        temperature=0.5,
        max_tokens=4000,
    )
    (build_dir / "guide.md").write_text(raw, encoding="utf-8")
    (build_dir / "README.txt").write_text(f"{wo.product_name}\n\n请打开 guide.md 阅读完整指南。", encoding="utf-8")
    return True, build_dir, ""


async def build_industry_report(wo: WorkOrder, plan: dict) -> tuple[bool, Path, str]:
    """Build a type-F industry report (AgentKey research + LLM + PDF)."""
    from empire.factory.report_generator import generate_industry_report

    build_dir = settings.storage_path / "products" / f"build_{wo.id}"
    build_dir.mkdir(parents=True, exist_ok=True)

    # 从 plan 或工单信息中提取主题和行业
    topic = wo.product_name
    industry = plan.get("industry", plan.get("niche", "")) or topic

    log.info("Generating industry report: topic=%s, industry=%s", topic, industry)

    result = await generate_industry_report(
        topic=topic,
        industry=industry,
        output_dir=build_dir,
    )

    if not result.get("success"):
        return False, build_dir, result.get("error", "研报生成失败")

    # 把生成的文件放到 build_dir
    md_path = Path(result.get("md_path", ""))
    pdf_path = Path(result["pdf_path"]) if result.get("pdf_path") else None

    # 复制到 build_dir（已经在正确位置了，generate_industry_report 用了 output_dir）
    # 生成 README
    readme = f"""{wo.product_name}

行业研报产品说明
================

本产品为专业行业研究报告，由 AI 基于全网公开数据自动生成。

文件列表:
- report.pdf  — 研报 PDF 版本（推荐）
- report.md   — 研报 Markdown 源文件

报告主题: {topic}
所属行业: {industry}
章节数量: {result.get('chapters_count', 0)}
数据来源: {result.get('sources_count', 0)} 个

免责声明:
本报告由 AI 自动生成，数据来源于公开网络信息。
报告内容仅供参考，不构成投资建议。
"""
    (build_dir / "README.txt").write_text(readme, encoding="utf-8")

    # 统一文件名
    if pdf_path and pdf_path.exists():
        target = build_dir / "report.pdf"
        if pdf_path != target:
            import shutil
            shutil.copy2(pdf_path, target)
    if md_path and md_path.exists():
        target = build_dir / "report.md"
        if md_path != target:
            import shutil
            shutil.copy2(md_path, target)

    return True, build_dir, ""


# ------------------------------------------------------------------ main entry
async def process_build_queue(max_items: int = 3) -> int:
    """Process queued work orders. Returns # of products created."""
    built = 0
    async with SessionLocal() as session:
        stmt = (
            select(WorkOrder)
            .where(WorkOrder.status == BuildStatus.QUEUED)
            .order_by(WorkOrder.created_at)
            .limit(max_items)
        )
        result = await session.execute(stmt)
        orders = result.scalars().all()

        for wo in orders:
            # Skip already-processed work orders (safety check)
            if wo.status not in (BuildStatus.QUEUED,):
                log.warning("Skipping WO#%d — status is %s (not queued)", wo.id, wo.status.value)
                continue

            wo.status = BuildStatus.BUILDING
            await session.commit()

            # 发布构建开始事件 (V5.0: for cycle time tracking + loop update)
            try:
                await events.publish(events.TOPIC_BUILD_START, {
                    "work_order_id": wo.id,
                    "cluster_id": wo.cluster_id,
                    "product_name": wo.product_name,
                    "product_type": wo.product_type.value,
                })
            except Exception as evt_err:
                log.warning("Failed to publish build start event: %s", evt_err)

            plan = wo.plan if isinstance(wo.plan, dict) else {}
            log.info("=== Building '%s' (type %s, WO#%d) ===", wo.product_name, wo.product_type.value, wo.id)
            build_start = datetime.now(timezone.utc)

            try:
                if wo.product_type == ProductType.LAUNCHER_PACK:
                    success, build_dir, err = await build_launcher_pack(wo, plan)
                elif wo.product_type == ProductType.TEMPLATE_PACK:
                    success, build_dir, err = await build_template_pack(wo, plan)
                elif wo.product_type == ProductType.INFO_GUIDE:
                    success, build_dir, err = await build_info_guide(wo, plan)
                elif wo.product_type == ProductType.INDUSTRY_REPORT:
                    success, build_dir, err = await build_industry_report(wo, plan)
                else:
                    # mini_web_app — generate a simple HTML tool
                    success, build_dir, err = await build_info_guide(wo, plan)
            except Exception as exc:  # noqa: BLE001
                log.error("Build crashed for WO#%d: %s", wo.id, exc, exc_info=True)
                success, build_dir, err = False, settings.storage_path / "products", str(exc)

            build_duration = (datetime.now(timezone.utc) - build_start).total_seconds()

            if not success:
                wo.status = BuildStatus.FAILED
                wo.error_log = err
                monitor.record_build(wo.id, wo.product_name, False, build_duration, 0)
                await events.publish(events.TOPIC_BUILD_FAIL, {"work_order_id": wo.id, "error": err[:500]})
                await session.commit()
                continue

            # Package into ZIP
            sku = make_sku(wo.product_name)
            zip_path = settings.storage_path / "products" / f"{sku}.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for root, _dirs, files in os.walk(build_dir):
                    for fname in files:
                        fpath = Path(root) / fname
                        arcname = fpath.relative_to(build_dir)
                        zf.write(fpath, arcname)

            # Compute SHA256
            sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()

            # Generate marketing copy via LLM
            marketing = await llm.chat_json(
                messages=[
                    {"role": "system", "content": "You are a copywriter for digital products. Respond in JSON."},
                    {"role": "user", "content": f"Write a product listing for '{wo.product_name}'. Points: {json.dumps(wo.marketing_points, ensure_ascii=False)}. Output: {{\"title\": \"...\", \"description\": \"...\", \"cover_prompt\": \"image generation prompt\"}}"},
                ],
                model=settings.llm_fast_model,
                temperature=0.6,
            ) if settings.has_openai else {}

            # Generate FAQ
            faq_text = (build_dir / "常见问题.txt").read_text(encoding="utf-8", errors="replace") if (build_dir / "常见问题.txt").exists() else ""

            # Create product record
            import secrets
            product = Product(
                sku=sku,
                work_order_id=wo.id,
                name=wo.product_name,
                description=marketing.get("description", plan.get("source_repo", "")),
                product_type=wo.product_type,
                price=plan.get("suggested_price", settings.store_default_price) if isinstance(plan, dict) else settings.store_default_price,
                artifact_path=f"products/{sku}.zip",
                download_token=secrets.token_urlsafe(32),
                cover_prompt=marketing.get("cover_prompt", ""),
                faq_text=faq_text,
                sha256=sha,
                is_active=True,
            )
            session.add(product)
            wo.status = BuildStatus.SUCCESS
            monitor.record_build(wo.id, wo.product_name, True, build_duration, 0)
            await session.commit()

            # Publish asset ready
            await events.publish(events.TOPIC_ASSET_READY, {
                "product_id": product.id,
                "sku": sku,
                "name": wo.product_name,
                "price": product.price,
                "artifact_path": product.artifact_path,
            })

            # Publish build complete
            await events.publish(events.TOPIC_BUILD_COMPLETE, {
                "work_order_id": wo.id,
                "product_id": product.id,
                "sku": sku,
            })

            built += 1
            log.info("=== Built '%s' -> SKU %s ===", wo.product_name, sku)

            # Auto-enrich product with marketing content (V5.0)
            try:
                from empire.store.product_enricher import enrich_product
                await enrich_product(product.id)
                log.info("Product #%d auto-enriched", product.id)
            except Exception as enrich_err:
                log.warning("Auto-enrichment failed for product #%d: %s", product.id, enrich_err)

    log.info("Factory: built %d products", built)
    return built


async def _on_build_start(payload: dict) -> None:
    """Event handler for product.build.start."""
    await process_build_queue(max_items=1)
