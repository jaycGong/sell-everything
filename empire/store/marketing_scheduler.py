"""营销定时任务调度器 — 基于 APScheduler 的定时营销发布系统。

功能：
- 从数据库加载定时任务配置
- 注册到 APScheduler 中按 cron 表达式执行
- 执行营销发布任务（调用 marketing_publisher）
- 记录执行日志和统计
"""
from __future__ import annotations

import json
import logging
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from empire.common.db import (
    ScheduleTask,
    ScheduleTaskLog,
    ScheduleTaskStatus,
    ScheduleTaskType,
    SessionLocal,
    Product,
)

log = logging.getLogger("empire.marketing_scheduler")

_scheduler: AsyncIOScheduler | None = None
_job_prefix = "marketing_publish_"


# ------------------------------------------------------------------ core scheduler setup
def setup_marketing_scheduler(scheduler: AsyncIOScheduler) -> int:
    """从数据库加载所有活跃的定时任务并注册到调度器。

    注意：此函数在非async上下文中调用（如startup事件中），
    会尝试获取当前事件循环执行；若已在async中，请调用 async_setup_marketing_scheduler。

    Returns:
        注册的任务数量
    """
    global _scheduler
    _scheduler = scheduler
    import asyncio
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # Already running — schedule as a task, return 0 for now (will register later)
            asyncio.ensure_future(_load_and_register_tasks())
            log.info("Marketing scheduler setup deferred (event loop already running)")
            return 0
        else:
            count = loop.run_until_complete(_load_and_register_tasks())
            log.info("Marketing scheduler setup complete: %d tasks registered", count)
            return count
    except RuntimeError:
        # No event loop — create one
        count = asyncio.run(_load_and_register_tasks())
        log.info("Marketing scheduler setup complete: %d tasks registered", count)
        return count


async def async_setup_marketing_scheduler(scheduler: AsyncIOScheduler) -> int:
    """异步版本 — 从async上下文调用。"""
    global _scheduler
    _scheduler = scheduler
    count = await _load_and_register_tasks()
    log.info("Marketing scheduler setup complete: %d tasks registered", count)
    return count


async def _load_and_register_tasks() -> int:
    """加载所有活跃任务并注册到调度器。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(ScheduleTask).where(ScheduleTask.status == ScheduleTaskStatus.ACTIVE.value)
        )
        tasks = result.scalars().all()

    registered = 0
    for task in tasks:
        if _register_task(task):
            registered += 1
            # 更新下次运行时间
            await _update_next_run_time(task.id)

    return registered


def _register_task(task: ScheduleTask) -> bool:
    """将单个任务注册到 APScheduler。"""
    if not _scheduler:
        log.warning("Scheduler not initialized, cannot register task %s", task.name)
        return False

    job_id = f"{_job_prefix}{task.id}"
    try:
        trigger = CronTrigger.from_crontab(task.cron_expression, timezone=task.timezone)
        _scheduler.add_job(
            _execute_task,
            trigger=trigger,
            id=job_id,
            name=task.name,
            args=[task.id],
            replace_existing=True,
            misfire_grace_time=300,  # 5分钟容错窗口
            coalesce=True,
            max_instances=1,
        )
        log.info("Registered schedule task: %s (cron: %s, tz: %s)", task.name, task.cron_expression, task.timezone)
        return True
    except Exception as exc:
        log.error("Failed to register task %s: %s", task.name, exc)
        return False


def _unregister_task(task_id: int) -> None:
    """从调度器中移除任务。"""
    if not _scheduler:
        return
    job_id = f"{_job_prefix}{task_id}"
    try:
        _scheduler.remove_job(job_id)
        log.info("Unregistered schedule task #%d", task_id)
    except Exception as exc:
        log.debug("Failed to remove job %s: %s", job_id, exc)


# ------------------------------------------------------------------ task execution
async def _execute_task(task_id: int) -> None:
    """执行定时任务的入口函数。"""
    log.info("Executing scheduled task #%d", task_id)
    log_id: int | None = None
    start_time = datetime.now(timezone.utc)

    try:
        # 在后台线程中读取任务信息并创建日志
        import asyncio as _aio
        import sqlite3 as _sqlite3
        from config.settings import settings as _settings
        db_path = _settings.database_url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")

        def _init_task():
            conn = _sqlite3.connect(db_path, timeout=30)
            conn.execute("PRAGMA busy_timeout=30000")
            cur = conn.cursor()
            cur.execute("SELECT id, name, status, task_type, config FROM schedule_tasks WHERE id=?", (task_id,))
            row = cur.fetchone()
            if not row or row[2] != ScheduleTaskStatus.ACTIVE.value:
                conn.close()
                return None
            cur.execute(
                "INSERT INTO schedule_task_logs "
                "(task_id, task_name, status, started_at, created_at, duration_seconds, details, error_message, completed_at) "
                "VALUES (?, ?, 'running', ?, ?, 0.0, '{}', '', NULL)",
                (task_id, row[1], start_time, start_time),
            )
            lid = cur.lastrowid
            conn.commit()
            conn.close()
            return row, lid

        result_init = await _aio.to_thread(_init_task)
        if result_init is None:
            log.warning("Task #%d not found or not active, skipping", task_id)
            return
        task_row, log_id = result_init

        # 构造一个简单的task对象传递给_run_task_logic
        class _TaskStub:
            def __init__(self, row):
                self.id = row[0]
                self.name = row[1]
                self.task_type = row[3]
                self.config = row[4] if isinstance(row[4], dict) else json.loads(row[4] or "{}")

        result = await _run_task_logic(_TaskStub(task_row))

        # 更新任务统计和日志
        await _update_task_after_run(task_id, log_id, "success", result, start_time)

    except Exception as exc:
        log.error("Scheduled task #%d failed: %s", task_id, exc, exc_info=True)
        if log_id:
            await _update_task_after_run(task_id, log_id, "failed", {"error": str(exc)}, start_time)


async def _run_task_logic(task: ScheduleTask) -> dict:
    """执行具体的任务逻辑。

    根据 task_type 分派到不同的执行器。
    """
    if task.task_type == ScheduleTaskType.MARKETING_PUBLISH.value:
        return await _run_marketing_publish(task)
    else:
        raise ValueError(f"Unknown task type: {task.task_type}")


async def _run_marketing_publish(task: ScheduleTask) -> dict:
    """执行营销发布任务。"""
    from empire.store.marketing_publisher import publish_product_all_platforms

    config = task.config or {}
    platforms = config.get("platforms") or ["xiaohongshu", "douyin", "weibo", "zhihu", "bilibili"]
    product_scope = config.get("product_scope", "random")  # all|random|specific
    product_ids = config.get("product_ids", [])
    count = config.get("count", 1)

    # 选择要发布的产品
    async with SessionLocal() as session:
        if product_scope == "specific" and product_ids:
            result = await session.execute(
                select(Product).where(
                    Product.id.in_(product_ids),
                    Product.is_active == True,
                    Product.enriched == True,
                )
            )
            products = result.scalars().all()
        elif product_scope == "all":
            result = await session.execute(
                select(Product).where(
                    Product.is_active == True,
                    Product.enriched == True,
                )
            )
            products = result.scalars().all()
        else:  # random
            result = await session.execute(
                select(Product).where(
                    Product.is_active == True,
                    Product.enriched == True,
                )
            )
            products = result.scalars().all()
            if products and count < len(products):
                products = random.sample(products, count)

    if not products:
        log.warning("No eligible products found for marketing publish task #%d", task.id)
        return {"total": 0, "success": 0, "failed": 0, "results": [], "note": "no eligible products"}

    all_results = []
    success = 0
    failed = 0

    for product in products:
        try:
            result = await publish_product_all_platforms(product.id, headless=True)
            plat_success = sum(1 for r in result.get("results", []) if r.get("success"))
            plat_failed = sum(1 for r in result.get("results", []) if not r.get("success"))
            success += plat_success
            failed += plat_failed
            all_results.append({
                "product_id": product.id,
                "product_name": product.name,
                "platform_results": result.get("results", []),
                "total_platforms": len(result.get("results", [])),
                "platform_success": plat_success,
                "platform_failed": plat_failed,
            })
        except Exception as exc:
            failed += len(platforms)
            all_results.append({
                "product_id": product.id,
                "product_name": product.name,
                "error": str(exc),
            })

    return {
        "total_products": len(products),
        "total_platform_publishes": success + failed,
        "success": success,
        "failed": failed,
        "results": all_results,
    }


async def _update_task_after_run(
    task_id: int,
    log_id: int | None,
    status: str,
    result: dict,
    start_time: datetime,
) -> None:
    """更新任务统计和执行日志 — 使用JSON文件绕过SQLite锁问题，同时尽力更新DB。"""
    end_time = datetime.now(timezone.utc)
    duration = (end_time - start_time).total_seconds()
    summary = _summarize_result(result) if status == "success" else result.get("error", str(result))[:500]
    error_msg = result.get("error", "")[:1000] if status == "failed" else ""
    result_json = json.dumps(result, ensure_ascii=False, default=str)

    # 1. 先写JSON文件（保证状态不丢失）
    prev_status = _load_task_status_json(task_id) or {}
    total_runs = prev_status.get("total_runs", 0) + 1
    success_count = prev_status.get("success_count", 0) + (1 if status == "success" else 0)
    failed_count = prev_status.get("failed_count", 0) + (1 if status != "success" else 0)
    _save_task_status_json(task_id, {
        "last_run_at": end_time.isoformat(),
        "last_run_status": status,
        "last_run_result": summary,
        "log_id": log_id,
        "duration_seconds": duration,
        "details": result,
        "error_message": error_msg,
        "total_runs": total_runs,
        "success_count": success_count,
        "failed_count": failed_count,
        "updated_at": end_time.isoformat(),
    })
    log.info("Task #%d status saved to JSON: %s, %s", task_id, status, summary)

    # 2. 尽力更新数据库（失败也不影响）
    import asyncio as _aio
    import sqlite3 as _sqlite3
    from config.settings import settings as _settings
    db_path = _settings.database_url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")

    def _do_db_update():
        conn = _sqlite3.connect(db_path, timeout=10)
        conn.execute("PRAGMA busy_timeout=10000")
        cur = conn.cursor()
        cur.execute(
            "UPDATE schedule_tasks SET last_run_at=?, last_run_status=?, "
            "last_run_result=?, total_runs=total_runs+1, "
            "success_count=success_count+?, failed_count=failed_count+?, "
            "updated_at=? WHERE id=?",
            (end_time, status, summary,
             1 if status == "success" else 0,
             1 if status != "success" else 0,
             end_time, task_id),
        )
        if log_id:
            cur.execute(
                "UPDATE schedule_task_logs SET status=?, completed_at=?, "
                "duration_seconds=?, details=?, error_message=? WHERE id=?",
                (status, end_time, duration, result_json, error_msg, log_id),
            )
        conn.commit()
        conn.close()

    try:
        await _aio.to_thread(_do_db_update)
        log.info("Task #%d DB update success", task_id)
    except Exception as exc:
        log.warning("Task #%d DB update skipped (non-fatal): %s", task_id, exc)

    await _update_next_run_time(task_id)


# JSON状态文件路径
_STATUS_FILE = Path(__file__).parent.parent.parent / "data" / "task_status.json"


def _save_task_status_json(task_id: int, status_data: dict) -> None:
    """保存任务状态到JSON文件。"""
    _STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    all_status = {}
    if _STATUS_FILE.exists():
        try:
            all_status = json.loads(_STATUS_FILE.read_text(encoding="utf-8"))
        except Exception:
            all_status = {}
    all_status[str(task_id)] = status_data
    _STATUS_FILE.write_text(json.dumps(all_status, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_task_status_json(task_id: int) -> dict | None:
    """从JSON文件加载任务状态。"""
    if not _STATUS_FILE.exists():
        return None
    try:
        all_status = json.loads(_STATUS_FILE.read_text(encoding="utf-8"))
        return all_status.get(str(task_id))
    except Exception:
        return None


def _summarize_result(result: dict) -> str:
    """生成结果摘要文本。"""
    if "total_platform_publishes" in result:
        return (
            f"发布 {result.get('total_products', 0)} 个产品, "
            f"成功 {result.get('success', 0)} 个平台, "
            f"失败 {result.get('failed', 0)} 个平台"
        )
    return str(result)[:200]


# ==================== Daily Post Limit / Anti-Ban Rate Limiting ====================

_DAILY_LOG_FILE = Path(__file__).parent.parent.parent / "data" / "daily_post_log.json"

# Platform-specific daily limits (conservative to avoid bans)
PLATFORM_DAILY_LIMITS = {
    "xiaohongshu": 2,   # 小红书最严格，每天最多2篇
    "douyin": 3,        # 抖音每天3篇
    "weibo": 5,         # 微博相对宽松
    "zhihu": 3,         # 知乎每天3篇
    "bilibili": 3,      # B站每天3篇
}


def _get_today_str() -> str:
    """Get today's date string in Asia/Shanghai timezone."""
    from datetime import datetime, timedelta, timezone
    # Asia/Shanghai is UTC+8
    shanghai_tz = timezone(timedelta(hours=8))
    return datetime.now(shanghai_tz).strftime("%Y-%m-%d")


def _load_daily_post_log() -> dict:
    """Load daily post log from JSON file."""
    if not _DAILY_LOG_FILE.exists():
        return {}
    try:
        return json.loads(_DAILY_LOG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_daily_post_log(log_data: dict) -> None:
    """Save daily post log to JSON file."""
    _DAILY_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    _DAILY_LOG_FILE.write_text(json.dumps(log_data, ensure_ascii=False, indent=2), encoding="utf-8")


def _can_publish_today(platform: str) -> tuple[bool, int]:
    """
    Check if we can still publish to this platform today.
    Returns (can_publish, remaining_count).
    """
    today = _get_today_str()
    log_data = _load_daily_post_log()
    today_data = log_data.get(today, {})
    current_count = today_data.get(platform, 0)
    limit = PLATFORM_DAILY_LIMITS.get(platform, 3)
    remaining = max(0, limit - current_count)
    return remaining > 0, remaining


def _record_publish(platform: str, success: bool) -> None:
    """Record a publish attempt for daily tracking."""
    if not success:
        return  # Only count successful publishes
    today = _get_today_str()
    log_data = _load_daily_post_log()
    if today not in log_data:
        # Clean up old entries (keep only last 7 days)
        from datetime import datetime, timedelta, timezone
        shanghai_tz = timezone(timedelta(hours=8))
        cutoff = (datetime.now(shanghai_tz) - timedelta(days=7)).strftime("%Y-%m-%d")
        log_data = {k: v for k, v in log_data.items() if k >= cutoff}
        log_data[today] = {}
    today_data = log_data.get(today, {})
    today_data[platform] = today_data.get(platform, 0) + 1
    log_data[today] = today_data
    _save_daily_post_log(log_data)


# ------------------------------------------------------------------ next run time calculation
async def _update_next_run_time(task_id: int, session=None) -> None:
    """更新任务的下次运行时间。"""
    if not _scheduler:
        return

    job_id = f"{_job_prefix}{task_id}"
    try:
        job = _scheduler.get_job(job_id)
    except Exception:
        return
    if not job:
        return

    # 获取下次运行时间（兼容不同APScheduler版本）
    next_run = None
    # APScheduler 3.x
    if hasattr(job, 'next_run_time') and job.next_run_time:
        next_run = job.next_run_time
    # APScheduler 4.x - try computed properties
    elif hasattr(job, 'next_fire_time') and job.next_fire_time:
        next_run = job.next_fire_time
    elif hasattr(job, '_get_run_times'):
        try:
            run_times = job._get_run_times(1)
            if run_times:
                next_run = run_times[0]
        except Exception:
            pass
    # Trigger-based fallback
    if not next_run and hasattr(job, 'trigger'):
        try:
            from datetime import datetime as _dt
            now = _dt.now(timezone.utc)
            if hasattr(job.trigger, 'get_next_fire_time'):
                next_run = job.trigger.get_next_fire_time(None, now)
        except Exception:
            pass

    if not next_run:
        return

    # 转换为 UTC datetime 存储
    try:
        if hasattr(next_run, 'tzinfo') and next_run.tzinfo:
            if hasattr(next_run, 'astimezone'):
                next_run_utc = next_run.astimezone(timezone.utc).replace(tzinfo=None)
            else:
                next_run_utc = next_run.replace(tzinfo=None)
        else:
            next_run_utc = next_run
    except Exception:
        return

    from sqlalchemy import text as sa_text

    try:
        if session:
            await session.execute(
                sa_text("UPDATE schedule_tasks SET next_run_at = :nxt WHERE id = :id"),
                {"nxt": next_run_utc, "id": task_id},
            )
        else:
            async with SessionLocal() as s:
                await s.execute(
                    sa_text("UPDATE schedule_tasks SET next_run_at = :nxt WHERE id = :id"),
                    {"nxt": next_run_utc, "id": task_id},
                )
                await s.commit()
    except Exception as exc:
        log.debug("Failed to update next_run_time for task %d: %s", task_id, exc)


# ------------------------------------------------------------------ public API for CRUD operations
async def create_task(data: dict) -> ScheduleTask:
    """创建新的定时任务。"""
    async with SessionLocal() as session:
        task = ScheduleTask(
            name=data["name"],
            task_type=data.get("task_type", ScheduleTaskType.MARKETING_PUBLISH.value),
            cron_expression=data.get("cron_expression", "0 7 * * *"),
            timezone=data.get("timezone", "Asia/Shanghai"),
            config=data.get("config", {}),
            status=data.get("status", ScheduleTaskStatus.ACTIVE.value),
            description=data.get("description", ""),
        )
        session.add(task)
        await session.flush()
        task_id = task.id
        await session.commit()

        # 刷新获取完整对象
        await session.refresh(task)

        # 如果是活跃状态，注册到调度器
        if task.status == ScheduleTaskStatus.ACTIVE.value and _scheduler:
            _register_task(task)
            await _update_next_run_time(task_id, session=session)
            await session.commit()

        return task


async def update_task(task_id: int, data: dict) -> ScheduleTask | None:
    """更新定时任务配置。"""
    async with SessionLocal() as session:
        task = await session.get(ScheduleTask, task_id)
        if not task:
            return None

        old_status = task.status

        # 更新字段
        if "name" in data:
            task.name = data["name"]
        if "cron_expression" in data:
            task.cron_expression = data["cron_expression"]
        if "timezone" in data:
            task.timezone = data["timezone"]
        if "config" in data:
            task.config = data["config"]
        if "status" in data:
            task.status = data["status"]
        if "description" in data:
            task.description = data["description"]

        await session.commit()
        await session.refresh(task)

        # 处理调度器状态变化
        if old_status != task.status or "cron_expression" in data or "timezone" in data:
            if task.status == ScheduleTaskStatus.ACTIVE.value and _scheduler:
                # 重新注册（覆盖旧的）
                _register_task(task)
                await _update_next_run_time(task_id, session=session)
            else:
                # 移除调度
                _unregister_task(task_id)

        await session.commit()
        return task


async def delete_task(task_id: int) -> bool:
    """删除定时任务。"""
    async with SessionLocal() as session:
        task = await session.get(ScheduleTask, task_id)
        if not task:
            return False

        # 先从调度器移除
        _unregister_task(task_id)

        # 删除关联日志（可选，保留历史）
        # await session.execute(
        #     select(ScheduleTaskLog).where(ScheduleTaskLog.task_id == task_id)
        # )

        await session.delete(task)
        await session.commit()
        return True


async def toggle_task(task_id: int, enabled: bool) -> ScheduleTask | None:
    """启用/禁用定时任务。"""
    status = ScheduleTaskStatus.ACTIVE.value if enabled else ScheduleTaskStatus.PAUSED.value
    return await update_task(task_id, {"status": status})


async def run_task_now(task_id: int) -> dict:
    """立即手动触发任务执行。"""
    async with SessionLocal() as session:
        task = await session.get(ScheduleTask, task_id)
        if not task:
            return {"success": False, "error": "Task not found"}

    # 异步执行，不阻塞请求
    import asyncio
    asyncio.create_task(_execute_task(task_id))

    return {"success": True, "message": "Task triggered"}


async def list_tasks() -> list[dict]:
    """列出所有定时任务 — 合并数据库和JSON文件状态。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(ScheduleTask).order_by(ScheduleTask.id)
        )
        tasks = result.scalars().all()
        task_list = [_task_to_dict(t) for t in tasks]
    # 合并JSON状态
    for task_dict in task_list:
        json_status = _load_task_status_json(task_dict["id"])
        if json_status:
            if json_status.get("last_run_at"):
                task_dict["last_run_at"] = json_status["last_run_at"]
            if json_status.get("last_run_status"):
                task_dict["last_run_status"] = json_status["last_run_status"]
            if json_status.get("last_run_result"):
                task_dict["last_run_result"] = json_status["last_run_result"]
            if "total_runs" in json_status:
                task_dict["total_runs"] = json_status["total_runs"]
            if "success_count" in json_status:
                task_dict["success_count"] = json_status["success_count"]
            if "failed_count" in json_status:
                task_dict["failed_count"] = json_status["failed_count"]
    return task_list


async def get_task(task_id: int) -> dict | None:
    """获取单个任务详情 — 合并数据库和JSON文件状态。"""
    async with SessionLocal() as session:
        task = await session.get(ScheduleTask, task_id)
        if not task:
            return None
        task_dict = _task_to_dict(task)
    # 合并JSON状态
    json_status = _load_task_status_json(task_id)
    if json_status:
        if json_status.get("last_run_at"):
            task_dict["last_run_at"] = json_status["last_run_at"]
        if json_status.get("last_run_status"):
            task_dict["last_run_status"] = json_status["last_run_status"]
        if json_status.get("last_run_result"):
            task_dict["last_run_result"] = json_status["last_run_result"]
        if "total_runs" in json_status:
            task_dict["total_runs"] = json_status["total_runs"]
        if "success_count" in json_status:
            task_dict["success_count"] = json_status["success_count"]
        if "failed_count" in json_status:
            task_dict["failed_count"] = json_status["failed_count"]
    return task_dict


async def get_task_logs(task_id: int, limit: int = 20) -> list[dict]:
    """获取任务执行日志。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(ScheduleTaskLog)
            .where(ScheduleTaskLog.task_id == task_id)
            .order_by(ScheduleTaskLog.id.desc())
            .limit(limit)
        )
        logs = result.scalars().all()
        return [_log_to_dict(l) for l in logs]


def _task_to_dict(task: ScheduleTask) -> dict:
    return {
        "id": task.id,
        "name": task.name,
        "task_type": task.task_type,
        "cron_expression": task.cron_expression,
        "timezone": task.timezone,
        "config": task.config,
        "status": task.status,
        "last_run_at": task.last_run_at.isoformat() if task.last_run_at else None,
        "last_run_status": task.last_run_status,
        "last_run_result": task.last_run_result,
        "total_runs": task.total_runs,
        "success_count": task.success_count,
        "failed_count": task.failed_count,
        "next_run_at": task.next_run_at.isoformat() if task.next_run_at else None,
        "description": task.description,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
    }


def _log_to_dict(log_entry: ScheduleTaskLog) -> dict:
    return {
        "id": log_entry.id,
        "task_id": log_entry.task_id,
        "task_name": log_entry.task_name,
        "status": log_entry.status,
        "started_at": log_entry.started_at.isoformat() if log_entry.started_at else None,
        "completed_at": log_entry.completed_at.isoformat() if log_entry.completed_at else None,
        "duration_seconds": log_entry.duration_seconds,
        "details": log_entry.details,
        "error_message": log_entry.error_message,
        "created_at": log_entry.created_at.isoformat() if log_entry.created_at else None,
    }


# ------------------------------------------------------------------ seed default tasks
async def seed_default_tasks() -> int:
    """初始化默认的三个时间段定时任务（早7点、午11:40、晚6:30）。

    如果表中已有任务则跳过。
    """
    async with SessionLocal() as session:
        result = await session.execute(select(ScheduleTask).limit(1))
        existing = result.scalars().first()
        if existing:
            log.info("Default schedule tasks already exist, skipping seed")
            return 0

    default_tasks = [
        {
            "name": "早间营销发布",
            "cron_expression": "0 7 * * *",
            "description": "每日早上7点自动发布产品营销内容到所有平台",
            "config": {
                "platforms": ["xiaohongshu", "douyin", "weibo", "zhihu", "bilibili"],
                "product_scope": "random",
                "count": 1,
            },
        },
        {
            "name": "午间营销发布",
            "cron_expression": "40 11 * * *",
            "description": "每日中午11:40自动发布产品营销内容到所有平台",
            "config": {
                "platforms": ["xiaohongshu", "douyin", "weibo", "zhihu", "bilibili"],
                "product_scope": "random",
                "count": 1,
            },
        },
        {
            "name": "晚间营销发布",
            "cron_expression": "30 18 * * *",
            "description": "每日晚上6:30自动发布产品营销内容到所有平台",
            "config": {
                "platforms": ["xiaohongshu", "douyin", "weibo", "zhihu", "bilibili"],
                "product_scope": "random",
                "count": 1,
            },
        },
    ]

    created = 0
    for task_data in default_tasks:
        try:
            await create_task(task_data)
            created += 1
        except Exception as exc:
            log.error("Failed to create default task %s: %s", task_data["name"], exc)

    log.info("Seeded %d default schedule tasks", created)
    return created
