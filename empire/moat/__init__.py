"""V5.0 护城河模块 — 商业判断知识库 + 闭环速度监控 + IP信任资产 + 决策日志

Phase 1 已实现:
  - DecisionLoop 数据模型（商业决策闭环）
  - CycleTimeAnalyzer（闭环速度监控与瓶颈识别）
  - CustomerFeedback（客户反馈收集 MVP）

Phase 2 已实现:
  - LoopManager（事件驱动的闭环自动追踪）
  - 历史数据回填

Phase 3 已实现:
  - KnowledgeBase（决策知识库 + 相似案例检索 + 置信度计算）
  - TrustAssets（信任资产管理 + 自动从反馈/闭环生成）
"""
from empire.moat.decision_loop import (
    create_loop_from_pain,
    update_loop_status,
    get_loop_by_id,
    list_loops,
    generate_loop_id,
)
from empire.moat.cycle_time import (
    CycleTimeAnalyzer,
    get_cycle_time_stats,
    get_bottleneck_analysis,
    get_loop_timeline,
)
from empire.moat.feedback import (
    create_feedback_for_order,
    submit_feedback,
    get_feedback,
    get_feedback_stats,
    generate_feedback_url,
)
from empire.moat.knowledge_base import (
    create_case_from_loop,
    embed_case,
    search_similar_cases,
    get_case,
    list_cases,
    calculate_decision_confidence,
    update_case_outcome,
)
from empire.moat.trust_assets import (
    create_testimonial_from_feedback,
    create_case_study_from_loop,
    update_social_proof_for_product,
    list_trust_assets,
    get_asset,
    approve_asset,
    get_public_assets_for_product,
)

__all__ = [
    # DecisionLoop
    "create_loop_from_pain",
    "update_loop_status",
    "get_loop_by_id",
    "list_loops",
    "generate_loop_id",
    # CycleTime
    "CycleTimeAnalyzer",
    "get_cycle_time_stats",
    "get_bottleneck_analysis",
    "get_loop_timeline",
    # Feedback
    "create_feedback_for_order",
    "submit_feedback",
    "get_feedback",
    "get_feedback_stats",
    "generate_feedback_url",
    # Knowledge Base
    "create_case_from_loop",
    "embed_case",
    "search_similar_cases",
    "get_case",
    "list_cases",
    "calculate_decision_confidence",
    "update_case_outcome",
    # Trust Assets
    "create_testimonial_from_feedback",
    "create_case_study_from_loop",
    "update_social_proof_for_product",
    "list_trust_assets",
    "get_asset",
    "approve_asset",
    "get_public_assets_for_product",
]
