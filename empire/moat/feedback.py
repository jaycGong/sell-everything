"""V5.0 客户反馈收集 — 交付后自动询问 + 反馈页面。

Phase 1 MVP:
  - 在订单交付后，自动生成反馈记录（状态 pending）
  - 提供一个公开的反馈提交页面（URL 中带 feedback_id）
  - 反馈数据存入 CustomerFeedback 表，为信任资产库做准备

未来扩展（Phase 2）:
  - 自动发送反馈询问邮件
  - 自动将高评分反馈转化为信任资产
  - 反馈 NLP 分析（提取关键词、情感分析）
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from empire.common.db import (
    CustomerFeedback,
    FeedbackStatus,
    Order,
    Product,
    SessionLocal,
)

log = logging.getLogger("empire.moat.feedback")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def create_feedback_for_order(order_id: int) -> CustomerFeedback | None:
    """为某个订单创建客户反馈记录（交付后调用）。

    在订单交付完成后，自动创建一条 pending 状态的反馈记录。
    后续可以通过邮件/私信等方式发送反馈链接给客户。

    Args:
        order_id: 订单 ID

    Returns:
        创建的 CustomerFeedback 对象，失败返回 None
    """
    async with SessionLocal() as session:
        order = await session.get(Order, order_id)
        if not order:
            log.warning("create_feedback_for_order: order %d not found", order_id)
            return None

        # 检查是否已存在反馈记录
        existing = await session.execute(
            select(CustomerFeedback).where(CustomerFeedback.order_id == order_id)
        )
        if existing.scalars().first():
            log.info("Feedback already exists for order %d", order_id)
            return existing.scalars().first()

        # 获取产品信息
        product = await session.get(Product, order.product_id)

        # 尝试获取关联的 loop_id（通过 product -> decision_loop）
        loop_id = ""
        if product:
            from empire.moat.decision_loop import find_loop_for_product
            loop = await find_loop_for_product(product.id)
            if loop:
                loop_id = loop.loop_id

        feedback = CustomerFeedback(
            order_id=order.id,
            product_id=order.product_id,
            loop_id=loop_id,
            customer_email=order.customer_email,
            status=FeedbackStatus.PENDING.value,
            sent_at=_utcnow(),
        )
        session.add(feedback)
        await session.commit()
        await session.refresh(feedback)

        log.info(
            "Created feedback request for order %d (product: %s, feedback_id: %d)",
            order_id,
            product.name if product else "unknown",
            feedback.id,
        )
        return feedback


def generate_feedback_url(feedback_id: int, base_url: str = "") -> str:
    """生成客户反馈页面的 URL。

    Args:
        feedback_id: 反馈记录 ID
        base_url: 站点基础 URL（如 https://yourdomain.com）

    Returns:
        完整的反馈链接
    """
    path = f"/feedback/{feedback_id}"
    return f"{base_url}{path}" if base_url else path


async def get_feedback(feedback_id: int) -> CustomerFeedback | None:
    """获取反馈记录详情。"""
    async with SessionLocal() as session:
        return await session.get(CustomerFeedback, feedback_id)


async def submit_feedback(
    feedback_id: int,
    rating: int,
    nps_score: int = 0,
    positive_points: str = "",
    negative_points: str = "",
    suggestions: str = "",
    testimonial_text: str = "",
    consent_public: bool = False,
) -> CustomerFeedback | None:
    """提交客户反馈。

    Args:
        feedback_id: 反馈记录 ID
        rating: 评分（1-5星）
        nps_score: NPS 评分（0-10）
        positive_points: 觉得好的地方
        negative_points: 觉得不好的地方
        suggestions: 改进建议
        testimonial_text: 客户证言
        consent_public: 是否同意公开使用

    Returns:
        更新后的 CustomerFeedback 对象
    """
    async with SessionLocal() as session:
        fb = await session.get(CustomerFeedback, feedback_id)
        if not fb:
            log.warning("submit_feedback: feedback %d not found", feedback_id)
            return None

        fb.rating = max(0, min(5, int(rating)))
        fb.nps_score = max(0, min(10, int(nps_score)))
        fb.positive_points = positive_points
        fb.negative_points = negative_points
        fb.suggestions = suggestions
        fb.testimonial_text = testimonial_text
        fb.consent_public = consent_public
        fb.status = FeedbackStatus.RECEIVED.value
        fb.received_at = _utcnow()

        await session.commit()
        await session.refresh(fb)

        log.info(
            "Feedback %d submitted: rating=%d, nps=%d, consent_public=%s",
            feedback_id,
            fb.rating,
            fb.nps_score,
            fb.consent_public,
        )

        # 如果评分≥4且有证言内容，自动生成信任资产（证言）
        if fb.rating >= 4 and (fb.testimonial_text or fb.positive_points):
            try:
                from empire.moat.trust_assets import create_testimonial_from_feedback
                asset = await create_testimonial_from_feedback(fb.id)
                if asset:
                    log.info(
                        "Auto-created testimonial %s from feedback %d",
                        asset.asset_id, fb.id,
                    )

                    # 更新社交证明数据
                    if fb.product_id:
                        from empire.moat.trust_assets import update_social_proof_for_product
                        await update_social_proof_for_product(fb.product_id)
            except Exception as e:
                log.warning("Failed to create testimonial from feedback %d: %s", fb.id, e)

        return fb


async def get_feedback_stats(days: int = 30) -> dict[str, Any]:
    """获取反馈统计数据。"""
    from datetime import timedelta
    from sqlalchemy import func

    since = _utcnow() - timedelta(days=days)

    async with SessionLocal() as session:
        total = await session.scalar(
            select(func.count(CustomerFeedback.id))
        ) or 0

        received = await session.scalar(
            select(func.count(CustomerFeedback.id)).where(
                CustomerFeedback.status == FeedbackStatus.RECEIVED.value
            )
        ) or 0

        pending = await session.scalar(
            select(func.count(CustomerFeedback.id)).where(
                CustomerFeedback.status == FeedbackStatus.PENDING.value
            )
        ) or 0

        avg_rating = await session.scalar(
            select(func.avg(CustomerFeedback.rating)).where(
                CustomerFeedback.rating > 0
            )
        ) or 0

        avg_nps = await session.scalar(
            select(func.avg(CustomerFeedback.nps_score)).where(
                CustomerFeedback.nps_score > 0
            )
        ) or 0

        response_rate = (received / total * 100) if total > 0 else 0

        return {
            "total": total,
            "pending": pending,
            "received": received,
            "response_rate": round(response_rate, 1),
            "avg_rating": round(float(avg_rating), 1),
            "avg_nps": round(float(avg_nps), 1),
            "period_days": days,
        }
