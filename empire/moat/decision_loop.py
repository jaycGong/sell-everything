"""V5.0 商业决策闭环管理 — DecisionLoop 的创建、更新、查询。

DecisionLoop 是 V5.0 护城河的核心数据结构，将"痛点→决策→产品→结果"
的完整轨迹串联成一条可检索、可复用的商业实验记录。

每个 DecisionLoop 通过 loop_id 与事件总线中的事件关联，
使得全链路每一个环节的时间戳都可以被追溯和分析。
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, desc, func

from empire.common.db import (
    DecisionLoop,
    DecisionLoopStatus,
    PainItem,
    DemandCluster,
    Product,
    Order,
    SessionLocal,
)

log = logging.getLogger("empire.moat.decision_loop")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def generate_loop_id() -> str:
    """生成唯一的闭环 ID。

    格式: DL-YYYYMMDD-XXXXXX (6位随机十六进制，避免碰撞)
    使用 uuid4 的前6位十六进制，确保唯一性。
    """
    from datetime import datetime, timezone
    import uuid

    date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
    suffix = uuid.uuid4().hex[:6].upper()
    return f"DL-{date_str}-{suffix}"


async def create_loop_from_pain(
    pain_item: PainItem | int,
    cluster: DemandCluster | int | None = None,
    extra: dict[str, Any] | None = None,
) -> DecisionLoop:
    """从一个痛点条目创建 DecisionLoop。

    这是每个商业闭环的起点：当系统检测到一个有价值的痛点时，
    创建一条 DecisionLoop 记录，后续所有环节都关联到这个 loop_id。

    Args:
        pain_item: PainItem 对象或其 ID
        cluster: 关联的需求聚类（可选）
        extra: 额外的信号层数据

    Returns:
        创建的 DecisionLoop 对象
    """
    async with SessionLocal() as session:
        # 获取 pain_item
        if isinstance(pain_item, int):
            pi = await session.get(PainItem, pain_item)
            if not pi:
                raise ValueError(f"PainItem {pain_item} not found")
        else:
            pi = pain_item

        # 生成 loop_id
        loop_id = generate_loop_id()

        # 构建 pain_signal 数据
        pain_signal = {
            "source": getattr(pi, "platform", "unknown"),
            "original_text": getattr(pi, "pain_summary", ""),
            "analyzed_summary": getattr(pi, "pain_summary", ""),
            "intent_score": getattr(pi, "sentiment_intensity", 3) / 5.0,
            "detected_category": getattr(pi, "tool_category", ""),
            "detected_at": _utcnow().isoformat(),
            "pain_item_id": pi.id,
        }
        if extra:
            pain_signal.update(extra)

        # 获取 cluster_id
        cluster_id = None
        if cluster:
            if isinstance(cluster, int):
                cluster_id = cluster
            else:
                cluster_id = cluster.id
        elif hasattr(pi, "cluster_id") and pi.cluster_id:
            cluster_id = pi.cluster_id

        loop = DecisionLoop(
            loop_id=loop_id,
            pain_signal=pain_signal,
            cluster_id=cluster_id,
            status=DecisionLoopStatus.SIGNAL_DETECTED.value,
            detected_at=_utcnow(),
        )
        session.add(loop)
        await session.commit()
        await session.refresh(loop)

        log.info("Created decision loop %s from pain item %d", loop_id, pi.id)
        return loop


async def update_loop_status(
    loop_id: str,
    status: DecisionLoopStatus | str,
    data: dict[str, Any] | None = None,
) -> DecisionLoop | None:
    """更新 DecisionLoop 的状态和相关数据。

    Args:
        loop_id: 闭环 ID
        status: 新状态
        data: 要更新的字段数据（decision / execution / result 等）

    Returns:
        更新后的 DecisionLoop，找不到返回 None
    """
    async with SessionLocal() as session:
        result = await session.execute(
            select(DecisionLoop).where(DecisionLoop.loop_id == loop_id)
        )
        loop = result.scalars().first()
        if not loop:
            log.warning("update_loop_status: loop %s not found", loop_id)
            return None

        status_val = status.value if isinstance(status, DecisionLoopStatus) else status
        loop.status = status_val

        # 更新对应时间戳
        now = _utcnow()
        if status_val == DecisionLoopStatus.ANALYZING.value:
            pass  # 分析中，无特殊时间戳
        elif status_val == DecisionLoopStatus.DECISION_PENDING.value:
            pass
        elif status_val == DecisionLoopStatus.APPROVED.value:
            loop.decided_at = now
        elif status_val == DecisionLoopStatus.BUILDING.value:
            loop.build_started_at = now
        elif status_val == DecisionLoopStatus.LISTED.value:
            loop.listed_at = now
        elif status_val == DecisionLoopStatus.FIRST_ORDER.value:
            loop.first_order_at = now
        elif status_val == DecisionLoopStatus.COMPLETED.value:
            loop.completed_at = now
        elif status_val == DecisionLoopStatus.FAILED.value:
            loop.completed_at = now

        # 更新数据字段
        if data:
            if "decision" in data and data["decision"] is not None:
                # 合并 decision 字段
                existing = loop.decision or {}
                existing.update(data["decision"])
                loop.decision = existing
            if "execution" in data and data["execution"] is not None:
                existing = loop.execution or {}
                existing.update(data["execution"])
                loop.execution = existing
            if "result" in data and data["result"] is not None:
                existing = loop.result or {}
                existing.update(data["result"])
                loop.result = existing
            if "product_id" in data:
                loop.product_id = data["product_id"]
            if "cluster_id" in data:
                loop.cluster_id = data["cluster_id"]

        await session.commit()
        await session.refresh(loop)

        log.info("Updated loop %s status to %s", loop_id, status_val)
        return loop


async def get_loop_by_id(loop_id: str) -> DecisionLoop | None:
    """根据 loop_id 获取 DecisionLoop。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(DecisionLoop).where(DecisionLoop.loop_id == loop_id)
        )
        return result.scalars().first()


async def list_loops(
    status: str = "",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[DecisionLoop], int]:
    """列出 DecisionLoop，支持按状态筛选。

    Returns:
        (loops列表, 总数)
    """
    async with SessionLocal() as session:
        query = select(DecisionLoop)
        if status:
            query = query.where(DecisionLoop.status == status)

        # count (用 func.count 直接计数，避免加载所有ID)
        count_q = select(func.count(DecisionLoop.id))
        if status:
            count_q = count_q.where(DecisionLoop.status == status)
        total = await session.scalar(count_q) or 0

        # paginated result
        query = query.order_by(desc(DecisionLoop.created_at)).limit(limit).offset(offset)
        result = await session.execute(query)
        loops = result.scalars().all()

        return list(loops), total


async def find_loop_for_product(product_id: int) -> DecisionLoop | None:
    """查找与某个产品关联的 DecisionLoop。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(DecisionLoop).where(DecisionLoop.product_id == product_id)
        )
        return result.scalars().first()


async def find_loop_for_order(order_id: int) -> DecisionLoop | None:
    """查找与某个订单关联的 DecisionLoop（通过 product_id 间接关联）。"""
    async with SessionLocal() as session:
        order = await session.get(Order, order_id)
        if not order:
            return None
        return await find_loop_for_product(order.product_id)
