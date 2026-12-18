"""V5.0 决策知识库 — 案例存储 + 相似检索 + 决策辅助。

核心功能：
1. 从 DecisionLoop 自动生成知识案例（闭环完成后）
2. 基于嵌入向量的相似案例检索
3. 决策置信度计算（参考相似案例的结果）
4. 案例质量评估

架构：
- 存储：SQLite + 嵌入向量 JSON 字段
- 检索：全量加载 + 余弦相似度计算（MVP 阶段，数据量小够用）
- 未来可无缝切换到 Qdrant/Chroma/Milvus 等向量数据库
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, desc, func

from empire.common.db import (
    SessionLocal,
    KnowledgeCase,
    CaseStatus,
    DecisionLoop,
    Product,
)

log = logging.getLogger("empire.moat.knowledge_base")


def generate_case_id() -> str:
    """生成案例 ID: KC-YYYYMMDD-XXXXXX"""
    date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
    suffix = uuid.uuid4().hex[:6].upper()
    return f"KC-{date_str}-{suffix}"


# ------------------------------------------------------------------
# 案例创建与管理
# ------------------------------------------------------------------

async def create_case_from_loop(loop_id: str) -> KnowledgeCase | None:
    """从一个完成的 DecisionLoop 创建知识案例。

    当闭环有足够结果数据时（如交付了多个订单、有明确的成功/失败结论），
    调用此函数将闭环的经验沉淀为知识库案例。
    """
    async with SessionLocal() as session:
        # 获取 loop
        result = await session.execute(
            select(DecisionLoop).where(DecisionLoop.loop_id == loop_id)
        )
        loop = result.scalars().first()
        if not loop:
            log.warning("create_case_from_loop: loop %s not found", loop_id)
            return None

        # 检查是否已存在案例
        existing = await session.execute(
            select(KnowledgeCase).where(KnowledgeCase.loop_id == loop_id)
        )
        if existing.scalars().first():
            log.info("Case already exists for loop %s", loop_id)
            return existing.scalars().first()

        # 构建案例文本（用于嵌入向量）
        case_text = _build_case_text(loop)

        # 计算质量分
        quality_score = _calculate_quality_score(loop)

        # 确定成功等级
        success_level = _determine_success_level(loop)

        case = KnowledgeCase(
            case_id=generate_case_id(),
            scenario=loop.pain_signal or {},
            decision=loop.decision or {},
            outcome={
                "success_level": success_level,
                "revenue_total": (loop.result or {}).get("revenue_total", 0),
                "order_count": (loop.result or {}).get("order_count", 0),
                "lessons_learned": "",
            },
            loop_id=loop.loop_id,
            product_id=loop.product_id,
            cluster_id=loop.cluster_id,
            case_text=case_text,
            embedding="",  # 延迟生成，调用 embed_case 后填充
            status=CaseStatus.DRAFT.value,
            quality_score=quality_score,
        )
        session.add(case)
        await session.commit()
        await session.refresh(case)

        log.info(
            "Created knowledge case %s from loop %s (quality=%.1f, level=%s)",
            case.case_id, loop_id, quality_score, success_level
        )
        return case


async def embed_case(case_id: str) -> bool:
    """为案例生成嵌入向量。

    异步执行，不阻塞主流程。如果 embedding API 不可用，跳过即可。
    """
    try:
        from empire.common.llm import embed

        async with SessionLocal() as session:
            case = await session.get(KnowledgeCase, case_id)
            if not case or not case.case_text:
                return False

            vector = await embed(case.case_text)
            if vector:
                case.embedding = json.dumps(vector)
                await session.commit()
                log.info("Embedded case %s (dim=%d)", case.case_id, len(vector))
                return True
            return False
    except Exception as e:
        log.warning("Failed to embed case %s: %s", case_id, e)
        return False


async def update_case_outcome(loop_id: str) -> None:
    """当闭环有新结果时，更新对应案例的结果数据。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(KnowledgeCase).where(KnowledgeCase.loop_id == loop_id)
        )
        case = result.scalars().first()
        if not case:
            return

        loop_result = await session.execute(
            select(DecisionLoop).where(DecisionLoop.loop_id == loop_id)
        )
        loop = loop_result.scalars().first()
        if not loop:
            return

        # 更新结果
        outcome = case.outcome or {}
        loop_result_data = loop.result or {}
        outcome["revenue_total"] = loop_result_data.get("revenue_total", 0)
        outcome["order_count"] = loop_result_data.get("order_count", 0)
        outcome["success_level"] = _determine_success_level(loop)
        case.outcome = outcome

        # 更新质量分
        case.quality_score = _calculate_quality_score(loop)

        # 更新案例文本（结果数据更新了，重新生成）
        case.case_text = _build_case_text(loop)

        await session.commit()
        log.info("Updated case outcome for loop %s", loop_id)


# ------------------------------------------------------------------
# 相似案例检索
# ------------------------------------------------------------------

async def search_similar_cases(
    query_text: str,
    *,
    limit: int = 5,
    min_similarity: float = 0.7,
    category: str = "",
) -> list[dict[str, Any]]:
    """搜索相似案例。

    优先使用向量检索，如果没有嵌入向量则降级为关键词匹配。

    Args:
        query_text: 查询文本（痛点描述、需求描述等）
        limit: 返回结果数量
        min_similarity: 最小相似度（0-1）
        category: 可选的品类过滤

    Returns:
        相似案例列表，按相似度降序排列
        [{case_id, similarity, scenario, decision, outcome, quality_score, ...}]
    """
    async with SessionLocal() as session:
        # 加载所有有嵌入向量的 verified 案例
        query = select(KnowledgeCase).where(
            KnowledgeCase.embedding != "",
            KnowledgeCase.embedding != "[]",
            KnowledgeCase.status == CaseStatus.VERIFIED.value,
        )
        result = await session.execute(query)
        cases = result.scalars().all()

        if not cases:
            # 没有嵌入向量的案例，返回最新的几个
            fallback = await session.execute(
                select(KnowledgeCase)
                .where(KnowledgeCase.status == CaseStatus.VERIFIED.value)
                .order_by(desc(KnowledgeCase.quality_score))
                .limit(limit)
            )
            return [_case_to_dict(c, 0.0) for c in fallback.scalars().all()]

        # 生成查询向量
        try:
            from empire.common.llm import embed
            query_vec = await embed(query_text)
        except Exception:
            query_vec = []

        if not query_vec:
            # 嵌入失败，返回按质量分排序的
            return [_case_to_dict(c, 0.0) for c in cases[:limit]]

        # 计算余弦相似度
        results = []
        for case in cases:
            try:
                case_vec = json.loads(case.embedding)
                sim = _cosine_similarity(query_vec, case_vec)
                if sim >= min_similarity:
                    results.append((case, sim))
            except Exception:
                continue

        # 按相似度排序
        results.sort(key=lambda x: x[1], reverse=True)
        top = results[:limit]

        return [_case_to_dict(case, sim) for case, sim in top]


async def get_case(case_id: str) -> KnowledgeCase | None:
    """获取单个案例详情。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(KnowledgeCase).where(KnowledgeCase.case_id == case_id)
        )
        return result.scalars().first()


async def list_cases(
    status: str = "",
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[KnowledgeCase], int]:
    """列出案例，支持状态筛选。"""
    async with SessionLocal() as session:
        query = select(KnowledgeCase)
        if status:
            query = query.where(KnowledgeCase.status == status)

        count_q = select(func.count(KnowledgeCase.id))
        if status:
            count_q = count_q.where(KnowledgeCase.status == status)
        total = await session.scalar(count_q) or 0

        query = query.order_by(desc(KnowledgeCase.created_at)).limit(limit).offset(offset)
        result = await session.execute(query)
        cases = result.scalars().all()
        return list(cases), total


# ------------------------------------------------------------------
# 决策置信度计算
# ------------------------------------------------------------------

async def calculate_decision_confidence(
    pain_summary: str,
    product_type: str,
    category: str = "",
) -> dict[str, Any]:
    """基于相似案例计算决策置信度。

    当系统要做一个新产品决策时，调用此函数：
    1. 检索相似案例
    2. 根据相似案例的成功率计算置信度
    3. 返回置信度 + 参考案例 + 建议

    Returns:
        {
            "confidence_score": 0.0-1.0,
            "confidence_level": "high|medium|low",
            "similar_cases": [...],
            "success_rate": 0.0-1.0,
            "avg_revenue": 0,
            "recommendation": "建议/风险提示",
        }
    """
    # 构造查询文本
    query_text = f"{category} {product_type} {pain_summary}"

    # 搜索相似案例
    similar = await search_similar_cases(
        query_text,
        limit=5,
        min_similarity=0.65,
        category=category,
    )

    if not similar:
        return {
            "confidence_score": 0.5,
            "confidence_level": "medium",
            "similar_cases": [],
            "success_rate": 0.0,
            "avg_revenue": 0,
            "recommendation": "暂无相似历史案例，建议小步验证，快速测试市场反应",
        }

    # 计算统计
    hit_count = sum(1 for c in similar if c.get("outcome", {}).get("success_level") == "hit")
    moderate_count = sum(1 for c in similar if c.get("outcome", {}).get("success_level") == "moderate")
    total_revenue = sum(c.get("outcome", {}).get("revenue_total", 0) for c in similar)
    avg_similarity = sum(c.get("similarity", 0) for c in similar) / len(similar)

    success_rate = (hit_count + moderate_count * 0.5) / len(similar)
    avg_revenue = total_revenue / len(similar) if similar else 0

    # 置信度 = 相似度加权 × 成功率
    confidence_score = min(0.95, avg_similarity * 0.5 + success_rate * 0.5)

    if confidence_score >= 0.75:
        level = "high"
        recommendation = "历史相似案例表现良好，建议推进，可参考成功案例的策略"
    elif confidence_score >= 0.5:
        level = "medium"
        recommendation = "有一定参考价值，建议推进但保持谨慎，做好快速验证"
    else:
        level = "low"
        recommendation = "历史案例表现不佳或相似度不够，建议深入分析后再决策"

    return {
        "confidence_score": round(confidence_score, 3),
        "confidence_level": level,
        "similar_cases": similar,
        "success_rate": round(success_rate, 3),
        "avg_revenue": int(avg_revenue),
        "recommendation": recommendation,
    }


# ------------------------------------------------------------------
# 辅助函数
# ------------------------------------------------------------------

def _build_case_text(loop: DecisionLoop) -> str:
    """将闭环数据浓缩成一段文本，用于生成嵌入向量。"""
    parts = []

    # 场景
    pain = loop.pain_signal or {}
    if pain.get("analyzed_summary"):
        parts.append(f"痛点：{pain['analyzed_summary']}")
    if pain.get("detected_category"):
        parts.append(f"品类：{pain['detected_category']}")

    # 决策
    dec = loop.decision or {}
    if dec.get("selected_product_type"):
        parts.append(f"产品类型：{dec['selected_product_type']}")
    if dec.get("decision_reasoning"):
        reason = dec["decision_reasoning"][:200]
        parts.append(f"决策理由：{reason}")

    # 结果
    res = loop.result or {}
    if res.get("order_count", 0) > 0:
        parts.append(f"订单数：{res['order_count']}")
    if res.get("revenue_total", 0) > 0:
        parts.append(f"收入：{res['revenue_total']}")

    return "；".join(parts)


def _calculate_quality_score(loop: DecisionLoop) -> float:
    """计算案例的质量分（0-100）。

    质量越高，参考价值越大。影响因素：
    - 是否有明确结果（有订单数据）
    - 订单数量（越多越有统计意义）
    - 数据完整性（各阶段数据是否齐全）
    """
    score = 0.0

    result_data = loop.result or {}
    order_count = result_data.get("order_count", 0)
    revenue = result_data.get("revenue_total", 0)

    # 有结果数据 +20
    if order_count > 0:
        score += 20

    # 订单数量（最多 +30）
    score += min(30, order_count * 5)

    # 有收入数据 +20
    if revenue > 0:
        score += 20

    # 完整的决策数据 +15
    if loop.decision and loop.decision.get("decision_reasoning"):
        score += 15

    # 完整的痛点数据 +15
    if loop.pain_signal and loop.pain_signal.get("analyzed_summary"):
        score += 15

    return min(100.0, score)


def _determine_success_level(loop: DecisionLoop) -> str:
    """判断闭环的成功等级。"""
    result_data = loop.result or {}
    revenue = result_data.get("revenue_total", 0)
    order_count = result_data.get("order_count", 0)

    if revenue >= 100000 or order_count >= 50:  # 1000元或50单
        return "hit"       # 爆款/大成功
    elif revenue >= 10000 or order_count >= 5:  # 100元或5单
        return "moderate"  # 中等成功
    elif order_count > 0:
        return "mild"       # 小有成果
    else:
        return "miss"       # 未达预期


def _cosine_similarity(v1: list[float], v2: list[float]) -> float:
    """计算两个向量的余弦相似度。"""
    if not v1 or not v2 or len(v1) != len(v2):
        return 0.0

    dot = sum(a * b for a, b in zip(v1, v2))
    norm1 = sum(a * a for a in v1) ** 0.5
    norm2 = sum(b * b for b in v2) ** 0.5

    if norm1 == 0 or norm2 == 0:
        return 0.0

    return dot / (norm1 * norm2)


def _case_to_dict(case: KnowledgeCase, similarity: float = 0.0) -> dict[str, Any]:
    """将 KnowledgeCase 转为 dict（用于 API 返回）。"""
    return {
        "case_id": case.case_id,
        "similarity": round(similarity, 4),
        "scenario": case.scenario,
        "decision": case.decision,
        "outcome": case.outcome,
        "quality_score": case.quality_score,
        "status": case.status,
        "loop_id": case.loop_id,
        "product_id": case.product_id,
        "created_at": case.created_at.isoformat() if case.created_at else None,
    }
