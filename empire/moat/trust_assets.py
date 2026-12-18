"""V5.0 信任资产管理 — 从客户反馈自动生成信任资产。

信任资产类型：
- 客户证言（Testimonial）：从好评反馈中自动提取
- 成功案例（Case Study）：从成功的 DecisionLoop 中自动生成
- 社交证明（Social Proof）：销量、好评率等数据
- 专家背书（Expert Endorsement）：人工添加
- 保障承诺（Guarantee）：人工添加

核心流程：
1. 客户提交好评（rating >= 4）→ 自动生成证言草稿
2. 客户授权公开（consent_public=True）→ 状态变为 approved
3. 可用于产品页、营销素材等场景
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, desc, func

from empire.common.db import (
    SessionLocal,
    TrustAsset,
    TrustAssetType,
    TrustAssetStatus,
    CustomerFeedback,
    FeedbackStatus,
    DecisionLoop,
    Product,
)

log = logging.getLogger("empire.moat.trust_assets")


def generate_asset_id() -> str:
    """生成信任资产 ID: TA-YYYYMMDD-XXXXXX"""
    date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
    suffix = uuid.uuid4().hex[:6].upper()
    return f"TA-{date_str}-{suffix}"


# ------------------------------------------------------------------
# 从反馈自动生成证言
# ------------------------------------------------------------------

async def create_testimonial_from_feedback(feedback_id: int) -> TrustAsset | None:
    """从客户反馈中创建证言资产。

    条件：
    - rating >= 4 星
    - 有 testimonial_text 或 positive_points 内容
    - 客户授权公开 (consent_public=True) 时直接 approved，否则 pending
    """
    async with SessionLocal() as session:
        fb = await session.get(CustomerFeedback, feedback_id)
        if not fb:
            log.warning("create_testimonial_from_feedback: feedback %d not found", feedback_id)
            return None

        # 检查是否已生成过
        existing = await session.execute(
            select(TrustAsset).where(TrustAsset.feedback_id == feedback_id)
        )
        if existing.scalars().first():
            log.info("Testimonial already exists for feedback %d", feedback_id)
            return existing.scalars().first()

        # 评分条件
        if fb.rating < 4:
            log.info("Feedback %d rating=%d too low for testimonial", feedback_id, fb.rating)
            return None

        # 内容条件
        testimonial_text = fb.testimonial_text or fb.positive_points or ""
        if not testimonial_text or len(testimonial_text) < 10:
            log.info("Feedback %d has insufficient content for testimonial", feedback_id)
            return None

        # 提取客户名（从邮箱中提取）
        author_name = _extract_name_from_email(fb.customer_email)

        # 状态：有授权则直接批准
        status = TrustAssetStatus.APPROVED.value if fb.consent_public else TrustAssetStatus.PENDING.value

        asset = TrustAsset(
            asset_id=generate_asset_id(),
            asset_type=TrustAssetType.TESTIMONIAL.value,
            title=f"{author_name} 的使用评价",
            content=testimonial_text,
            author_name=author_name,
            author_role="客户",
            rating=fb.rating,
            product_id=fb.product_id,
            loop_id=fb.loop_id,
            feedback_id=fb.id,
            source="feedback",
            status=status,
            is_public=fb.consent_public,
        )
        session.add(asset)

        # 更新反馈状态
        fb.status = FeedbackStatus.CONVERTED.value

        await session.commit()
        await session.refresh(asset)

        log.info(
            "Created testimonial %s from feedback %d (rating=%d, status=%s)",
            asset.asset_id, feedback_id, fb.rating, status
        )
        return asset


# ------------------------------------------------------------------
# 从成功闭环生成案例研究
# ------------------------------------------------------------------

async def create_case_study_from_loop(loop_id: str) -> TrustAsset | None:
    """从成功的 DecisionLoop 创建案例研究资产。

    条件：
    - 闭环状态为 marketing 或 completed
    - 收入 > 0
    """
    async with SessionLocal() as session:
        result = await session.execute(
            select(DecisionLoop).where(DecisionLoop.loop_id == loop_id)
        )
        loop = result.scalars().first()
        if not loop:
            return None

        # 检查是否已存在
        existing = await session.execute(
            select(TrustAsset).where(
                TrustAsset.loop_id == loop_id,
                TrustAsset.asset_type == TrustAssetType.CASE_STUDY.value,
            )
        )
        if existing.scalars().first():
            return existing.scalars().first()

        result_data = loop.result or {}
        revenue = result_data.get("revenue_total", 0)
        if revenue <= 0:
            return None

        # 获取产品名
        product_name = ""
        if loop.product_id:
            product = await session.get(Product, loop.product_id)
            if product:
                product_name = product.name

        # 生成案例研究内容
        pain_summary = (loop.pain_signal or {}).get("analyzed_summary", "")
        content = _generate_case_study_content(loop, product_name, pain_summary)

        asset = TrustAsset(
            asset_id=generate_asset_id(),
            asset_type=TrustAssetType.CASE_STUDY.value,
            title=f"案例：{product_name or '产品'} 成功实践",
            content=content,
            author_name="帝国数据",
            author_role="数据分析",
            rating=0,
            product_id=loop.product_id,
            loop_id=loop.loop_id,
            source="auto_generated",
            status=TrustAssetStatus.PENDING.value,  # 案例研究需要人工审核
            is_public=False,
            extra={
                "revenue": revenue,
                "order_count": result_data.get("order_count", 0),
                "product_name": product_name,
            },
        )
        session.add(asset)
        await session.commit()
        await session.refresh(asset)

        log.info("Created case study %s from loop %s", asset.asset_id, loop_id)
        return asset


# ------------------------------------------------------------------
# 社交证明数据更新
# ------------------------------------------------------------------

async def update_social_proof_for_product(product_id: int) -> TrustAsset | None:
    """更新或创建某个产品的社交证明资产（累计销量、好评率等）。"""
    async with SessionLocal() as session:
        product = await session.get(Product, product_id)
        if not product:
            return None

        # 统计销量
        from empire.common.db import Order, OrderStatus
        total_orders = await session.scalar(
            select(func.count(Order.id)).where(Order.product_id == product_id)
        ) or 0

        delivered_orders = await session.scalar(
            select(func.count(Order.id)).where(
                Order.product_id == product_id,
                Order.status == OrderStatus.DELIVERED,
            )
        ) or 0

        # 统计好评率
        good_feedback = await session.scalar(
            select(func.count(CustomerFeedback.id)).where(
                CustomerFeedback.product_id == product_id,
                CustomerFeedback.rating >= 4,
            )
        ) or 0
        total_feedback = await session.scalar(
            select(func.count(CustomerFeedback.id)).where(
                CustomerFeedback.product_id == product_id,
                CustomerFeedback.rating > 0,
            )
        ) or 0
        good_rate = round(good_feedback / total_feedback * 100, 1) if total_feedback > 0 else 0

        # 查找已有 social proof 资产
        existing = await session.execute(
            select(TrustAsset).where(
                TrustAsset.product_id == product_id,
                TrustAsset.asset_type == TrustAssetType.SOCIAL_PROOF.value,
            )
        )
        asset = existing.scalars().first()

        content = f"已有 {delivered_orders} 位客户选择，好评率 {good_rate}%"
        title = f"{product.name} · 用户口碑"

        if asset:
            asset.title = title
            asset.content = content
            asset.extra = {
                "total_orders": total_orders,
                "delivered_orders": delivered_orders,
                "good_rate": good_rate,
                "total_feedback": total_feedback,
            }
            await session.commit()
            log.info("Updated social proof for product %d", product_id)
        else:
            asset = TrustAsset(
                asset_id=generate_asset_id(),
                asset_type=TrustAssetType.SOCIAL_PROOF.value,
                title=title,
                content=content,
                author_name="平台数据",
                author_role="官方统计",
                product_id=product_id,
                source="auto_generated",
                status=TrustAssetStatus.APPROVED.value,
                is_public=True,
                extra={
                    "total_orders": total_orders,
                    "delivered_orders": delivered_orders,
                    "good_rate": good_rate,
                    "total_feedback": total_feedback,
                },
            )
            session.add(asset)
            await session.commit()
            await session.refresh(asset)
            log.info("Created social proof for product %d", product_id)

        return asset


# ------------------------------------------------------------------
# 查询与管理
# ------------------------------------------------------------------

async def list_trust_assets(
    asset_type: str = "",
    status: str = "",
    product_id: int | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[TrustAsset], int]:
    """列出信任资产，支持类型/状态/产品筛选。"""
    async with SessionLocal() as session:
        query = select(TrustAsset)
        if asset_type:
            query = query.where(TrustAsset.asset_type == asset_type)
        if status:
            query = query.where(TrustAsset.status == status)
        if product_id:
            query = query.where(TrustAsset.product_id == product_id)

        count_q = select(func.count(TrustAsset.id))
        if asset_type:
            count_q = count_q.where(TrustAsset.asset_type == asset_type)
        if status:
            count_q = count_q.where(TrustAsset.status == status)
        if product_id:
            count_q = count_q.where(TrustAsset.product_id == product_id)
        total = await session.scalar(count_q) or 0

        query = query.order_by(desc(TrustAsset.created_at)).limit(limit).offset(offset)
        result = await session.execute(query)
        assets = result.scalars().all()
        return list(assets), total


async def get_asset(asset_id: str) -> TrustAsset | None:
    """获取单个信任资产详情。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(TrustAsset).where(TrustAsset.asset_id == asset_id)
        )
        return result.scalars().first()


async def approve_asset(asset_id: str) -> bool:
    """批准信任资产（可以公开使用）。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(TrustAsset).where(TrustAsset.asset_id == asset_id)
        )
        asset = result.scalars().first()
        if not asset:
            return False
        asset.status = TrustAssetStatus.APPROVED.value
        asset.is_public = True
        await session.commit()
        return True


async def get_public_assets_for_product(product_id: int, limit: int = 10) -> list[TrustAsset]:
    """获取某个产品的公开信任资产（用于产品页展示）。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(TrustAsset).where(
                TrustAsset.product_id == product_id,
                TrustAsset.status == TrustAssetStatus.APPROVED.value,
                TrustAsset.is_public == True,  # noqa: E712
            ).order_by(desc(TrustAsset.rating), desc(TrustAsset.created_at)).limit(limit)
        )
        return list(result.scalars().all())


# ------------------------------------------------------------------
# 辅助函数
# ------------------------------------------------------------------

def _extract_name_from_email(email: str) -> str:
    """从邮箱地址提取显示名。"""
    if not email:
        return "匿名用户"
    try:
        username = email.split("@")[0]
        # 用首字母 + *** 隐藏部分内容
        if len(username) > 2:
            return username[0] + "***" + username[-1]
        return username[0] + "***"
    except Exception:
        return "匿名用户"


def _generate_case_study_content(loop: DecisionLoop, product_name: str, pain_summary: str) -> str:
    """生成案例研究文本内容。"""
    result_data = loop.result or {}
    revenue = result_data.get("revenue_total", 0)
    order_count = result_data.get("order_count", 0)

    lines = []

    if product_name:
        lines.append(f"## {product_name}")

    if pain_summary:
        lines.append("")
        lines.append("### 市场痛点")
        lines.append(pain_summary)

    lines.append("")
    lines.append("### 产品方案")
    decision = loop.decision or {}
    if decision.get("selected_product_type"):
        lines.append(f"- 产品类型：{decision['selected_product_type']}")
    if decision.get("decision_reasoning"):
        lines.append(f"- 设计思路：{decision['decision_reasoning'][:200]}")

    lines.append("")
    lines.append("### 成果数据")
    lines.append(f"- 累计收入：¥{revenue / 100:.2f}")
    lines.append(f"- 订单数量：{order_count} 单")

    return "\n".join(lines)
