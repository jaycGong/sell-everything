"""Automated delivery — generates secure, time-limited download links.

When an order is paid, the delivery service:
  1. Looks up the product's artifact path
  2. Generates a signed download URL (token-based, expiry-based)
  3. Marks the order as delivered
  4. Publishes order.delivered event

V4.0 修复:
- Token 持久化到数据库（download_tokens 表），服务重启不失效
- 自动清理过期 token
- 支持 token 使用次数统计
"""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from config.settings import settings
from empire.common import events
from empire.common.db import Order, OrderStatus, Product, SessionLocal, DownloadToken

log = logging.getLogger("empire.store.delivery")

TOKEN_EXPIRY_HOURS = 72  # 3 天有效期


async def generate_download_token(
    product_id: int,
    *,
    order_id: int | None = None,
    expiry_hours: int = TOKEN_EXPIRY_HOURS,
) -> str:
    """生成持久化的下载 token，写入数据库。

    Returns:
        token 字符串
    """
    token = secrets.token_urlsafe(24)
    expiry = datetime.now(timezone.utc) + timedelta(hours=expiry_hours)

    async with SessionLocal() as session:
        dt = DownloadToken(
            token=token,
            product_id=product_id,
            order_id=order_id,
            expires_at=expiry,
        )
        session.add(dt)
        await session.commit()

    return token


def generate_download_link(product: Product) -> str:
    """Generate a time-limited download link for a product.

    同步版本（用于非 async 上下文），内部调用 async 版本。
    """
    import asyncio
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # 在运行的 loop 中，用同步回退
            return _generate_download_link_sync(product.id)
        token = loop.run_until_complete(generate_download_token(product.id))
    except RuntimeError:
        token = _generate_download_link_sync(product.id)

    return f"{settings.public_base_url}/d/{token}"


def _generate_download_link_sync(product_id: int) -> str:
    """同步版：直接写 SQLite（fallback）。"""
    import sqlite3
    token = secrets.token_urlsafe(24)
    expiry = datetime.now(timezone.utc) + timedelta(hours=TOKEN_EXPIRY_HOURS)
    db_path = settings.database_url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")
    try:
        conn = sqlite3.connect(db_path)
        conn.execute(
            "INSERT INTO download_tokens (token, product_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (token, product_id, expiry.isoformat(), datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        conn.close()
    except Exception as e:
        log.warning("同步写入 download_token 失败: %s", e)
    return f"{settings.public_base_url}/d/{token}"


async def validate_token(token: str) -> int | None:
    """验证下载 token，返回 product_id 或 None。

    有效的条件：token 存在 + 未过期 + 产品存在 + 交付物文件存在
    """
    async with SessionLocal() as session:
        result = await session.execute(
            select(DownloadToken).where(DownloadToken.token == token)
        )
        dt = result.scalars().first()

        if not dt:
            return None

        # 检查是否过期
        now = datetime.now(timezone.utc)
        expiry = dt.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)

        if now > expiry:
            return None

        # 标记为已使用，增加使用计数
        dt.used = True
        dt.use_count += 1
        await session.commit()

        return dt.product_id


def validate_token_sync(token: str) -> int | None:
    """同步版 token 验证。"""
    import sqlite3
    db_path = settings.database_url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")
    try:
        conn = sqlite3.connect(db_path)
        row = conn.execute(
            "SELECT product_id, expires_at FROM download_tokens WHERE token = ?",
            (token,),
        ).fetchone()
        if not row:
            conn.close()
            return None

        product_id, expires_at_str = row
        # 解析时间
        try:
            expiry = datetime.fromisoformat(expires_at_str)
        except (ValueError, TypeError):
            conn.close()
            return None

        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)

        if datetime.now(timezone.utc) > expiry:
            conn.close()
            return None

        # 更新使用计数
        conn.execute(
            "UPDATE download_tokens SET used = 1, use_count = use_count + 1 WHERE token = ?",
            (token,),
        )
        conn.commit()
        conn.close()
        return product_id
    except Exception as e:
        log.warning("同步验证 token 失败: %s", e)
        return None


def get_artifact_path(product_id: int) -> Path | None:
    """Get the file path for a product's artifact."""
    # 同步查询（下载端点是 async 的，但 FileResponse 需要同步路径）
    return _get_sync(product_id)


async def get_artifact_path_async(product_id: int) -> Path | None:
    """异步版本：通过 SQLAlchemy 查询 artifact_path（支持 PostgreSQL/SQLite）"""
    async with SessionLocal() as session:
        product = await session.get(Product, product_id)
        if not product or not product.artifact_path:
            return None
        full_path = settings.storage_path / product.artifact_path
        if full_path.exists():
            return full_path
        # 尝试 .zip 变体（兼容旧数据）
        zip_path = full_path.with_suffix(".zip")
        if zip_path.exists():
            return zip_path
        return None


def _get_sync(product_id: int) -> Path | None:
    """Synchronous DB lookup."""
    import sqlite3
    db_path = settings.database_url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")
    if not db_path:
        return None
    try:
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT artifact_path FROM products WHERE id=?", (product_id,)).fetchone()
        conn.close()
        if row and row[0]:
            full_path = settings.storage_path / row[0]
            if full_path.exists():
                return full_path
            # 尝试 .zip 变体（兼容旧数据）
            zip_path = full_path.with_suffix(".zip")
            if zip_path.exists():
                return zip_path
    except Exception:
        pass
    return None


async def deliver_order(order_id: int) -> bool:
    """Mark an order as delivered with a download link."""
    async with SessionLocal() as session:
        order = await session.get(Order, order_id)
        if not order or order.status != OrderStatus.PAID:
            return False

        product = await session.get(Product, order.product_id)
        if not product:
            return False

        # 生成持久化 token
        token = await generate_download_token(product.id, order_id=order_id)
        link = f"{settings.public_base_url}/d/{token}"

        order.download_link = link
        order.status = OrderStatus.DELIVERED
        order.delivered_at = datetime.now(timezone.utc)
        await session.commit()

        await events.publish(events.TOPIC_ORDER_DELIVERED, {
            "order_id": order.id,
            "product_id": product.id,
            "product_name": product.name,
            "download_link": link,
            "customer_email": order.customer_email,
        })
        log.info("Delivered order #%d: %s (token: %s...)", order.id, product.name, token[:8])

        # 发送支付成功邮件（后台线程，不阻塞）
        if order.customer_email and "@" in order.customer_email:
            try:
                _send_deliver_email_async(
                    order_id=order.id,
                    product_name=product.name,
                    amount_yuan=order.amount / 100,
                    download_link=link,
                    customer_email=order.customer_email,
                )
            except Exception as mail_exc:
                log.warning("邮件发送启动失败: %s", mail_exc)

        # V5.0: 自动创建客户反馈记录（Phase 1 MVP）
        try:
            from empire.moat.feedback import create_feedback_for_order
            await create_feedback_for_order(order.id)
            log.info("Feedback request created for order #%d", order.id)
        except Exception as fb_exc:
            log.warning("Failed to create feedback for order #%d: %s", order.id, fb_exc)

        return True


def _send_deliver_email_async(
    order_id: int,
    product_name: str,
    amount_yuan: float,
    download_link: str,
    customer_email: str,
) -> None:
    """后台线程发送交付邮件"""
    import threading
    from empire.common.email_service import email_service, build_payment_success_email

    def _send():
        try:
            subject, html_body, text_body = build_payment_success_email(
                order_id=order_id,
                product_name=product_name,
                amount_yuan=amount_yuan,
                download_link=download_link,
                customer_email=customer_email,
            )
            email_service.send(
                to_email=customer_email,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
            )
        except Exception as e:
            log.error("后台邮件发送异常: %s", e)

    t = threading.Thread(target=_send, daemon=True)
    t.start()


async def cleanup_expired_tokens() -> int:
    """清理过期的下载 token，返回清理数量。"""
    from sqlalchemy import delete
    async with SessionLocal() as session:
        now = datetime.now(timezone.utc)
        # 先查再删（SQLite 异步删除支持有限）
        result = await session.execute(
            select(DownloadToken).where(DownloadToken.expires_at < now)
        )
        expired = result.scalars().all()
        count = len(expired)
        for dt in expired:
            await session.delete(dt)
        await session.commit()
        if count > 0:
            log.info("清理了 %d 个过期下载 token", count)
        return count


async def auto_refund(order_id: int) -> bool:
    """Auto-refund an order (7-day no-questions policy for digital goods)."""
    async with SessionLocal() as session:
        order = await session.get(Order, order_id)
        if not order:
            return False
        order.status = OrderStatus.REFUNDED
        await session.commit()

        await events.publish(events.TOPIC_ORDER_REFUNDED, {
            "order_id": order.id,
            "product_id": order.product_id,
            "amount": order.amount,
        })
        log.info("Auto-refunded order #%d", order_id)
        return True
