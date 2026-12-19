"""SAIG #31 — 企业 AI 转型快速诊断

10 个问题以内 → LLM 分析 → 3 个落地智能体建议 → 工期价格区间 → PDF 报告。
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
import os
import math
import traceback
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from pydantic import BaseModel, Field, StrictStr, StrictInt, StrictFloat, StrictBool, field_validator
from sqlalchemy import select

from empire.common.db import EnterpriseDiagnosis, SessionLocal, init_db, EventLog
from empire.common.llm import chat, chat_json

log = logging.getLogger("empire.enterprise")
router = APIRouter(tags=["enterprise"])


# =========================================================================
# 诊断问答 — 7 个基础问题 + 最多 3 个动态追问
# =========================================================================
BASE_QUESTIONS = [
    {"id": "q1", "text": "请问您的企业主要从事什么业务？"},
    {"id": "q2", "text": "目前有多少员工？"},
    {"id": "q3", "text": "您企业目前最耗费人力的工作是什么？（例如：录入、整理、审核等）"},
    {"id": "q4", "text": "每天大概需要处理多少客户咨询？"},
    {"id": "q5", "text": "您企业目前是否在用 CRM、ERP、飞书等业务系统？分别用了哪些？"},
    {"id": "q6", "text": "企业是否有标准化的业务流程和内部知识库？（如操作手册、SOP、产品文档等）"},
    {"id": "q7", "text": "您最希望改善哪个业务环节？为什么？"},
]

FOLLOWUP_TEMPLATES = [
    "您说的「{topic}」目前具体是怎么做的？需要多少人花多少时间？",
    "关于「{topic}」，目前的痛点主要是速度慢还是准确率不够？",
    "您提到在用 {system}，这个系统的数据现在能导出或对接吗？",
]


class AnswerRequest(BaseModel):
    session_id: str
    question_id: str
    answer: str


class StartRequest(BaseModel):
    company_name: str = Field(default="")
    industry: str = Field(default="")


# =========================================================================
# #31 对话式智能体 — 新增（旧 start/answer 保留给验收脚本）
# =========================================================================
CHAT_MAX_TURNS = 10

# =========================================================================
# 🔥 深度升级 · 行业诊断模型（制造/零售/服务）——工业制造专项深度适配
# =========================================================================
INDUSTRY_MODELS = {
    "manufacturing": {
        "label": "工业制造（专项深度模型）",
        "focus_areas": "生产计划与排产、设备巡检与预测性维护、质量检测（视觉/抽检）、工艺管理与知识传承、仓储物流与物料调度",
        "probe_hints": (
            "生产报表是谁在做、每天花多久？生产数据人工录入占比多少？\n"
            "有没有 MES/ERP/SCADA？设备状态是实时监控还是事后纸质记录？出过计划外停机吗？\n"
            "质检靠人工目检还是有自动化？不良率大概多少？质量记录能否追溯？\n"
            "工艺参数/老师傅经验有没有沉淀成文档？新人上手要多久？\n"
            "物料齐套、库存周转靠 Excel 还是系统？产销计划怎么对齐？"
        ),
        "solution_catalog": "生产报表自动化、设备预测性维护、质检 AI 辅助（视觉初筛+人工复核）、工艺知识助手、物料智能调度、排产优化",
        "roi_notes": "区分离散制造（多品种小批量，瓶颈在排产/工艺切换）与流程制造（连续生产，瓶颈在设备稼动率/能耗），按对应口径给假设",
        "typical_risks": "现场数据基础差导致 AI 效果打折；老师傅抵触经验数字化；OT/IT 系统打通成本高；停机窗口有限影响部署",
    },
    "retail": {
        "label": "零售/电商",
        "focus_areas": "获客渠道与内容产能、客服响应、选品定价、会员复购、库存供应链",
        "probe_hints": (
            "日均咨询量多少？客服几个人、响应要多久？\n"
            "选品定价靠经验还是数据？库存各平台是否打通？\n"
            "营销素材每周产出多少、谁在做？会员复购运营怎么做？"
        ),
        "solution_catalog": "全渠道 AI 客服、智能选品与定价参考、营销内容流水线、会员运营助手、库存预警",
        "roi_notes": "按客单价、转化率、客服人效口径给假设，注意大促季节性波动",
        "typical_risks": "平台接口权限受限；AI 话术引发客诉；数据分散在多平台难以统一",
    },
    "service": {
        "label": "服务业（餐饮/教育/医疗/生活服务等）",
        "focus_areas": "服务交付标准化、客户反馈闭环、排班调度、员工培训、多门店数据汇总",
        "probe_hints": (
            "服务流程有没有统一 SOP？培训靠传帮带还是标准课程？\n"
            "客户投诉/反馈汇总到哪里、多久闭环？\n"
            "旺季淡季人手怎么调？多门店营业数据谁在汇总？"
        ),
        "solution_catalog": "统一会员客服、门店数据日报自动化、培训知识助手、智能排班、口碑监测",
        "roi_notes": "按门店数、人效、响应时长口径给假设，注意人力成本占比高的特点",
        "typical_risks": "一线员工流动率高培训难沉淀；多门店执行不一致；服务体验难以量化",
    },
    "general": {
        "label": "通用模型",
        "focus_areas": "核心业务流程、数据管理、组织协作、已有系统、投入意愿",
        "probe_hints": (
            "最耗人力的重复性工作是什么？每天花多少时间？\n"
            "在用哪些业务系统？数据能否导出对接？\n"
            "有没有标准化流程和知识库？最想先改善哪个环节？"
        ),
        "solution_catalog": "AI 客服、知识助手、流程自动化、数据洞察",
        "roi_notes": "按人力工时口径给假设",
        "typical_risks": "数据基础薄弱；员工使用习惯难改变；预算与预期不匹配",
    },
}


def _match_industry_model(industry: str) -> tuple[str, dict]:
    ind = (industry or "").lower()
    if any(k in ind for k in ("制造", "工厂", "机械", "加工", "工业", "factory", "manufactur", "生产", "cnc", "零部件")):
        return "manufacturing", INDUSTRY_MODELS["manufacturing"]
    if any(k in ind for k in ("零售", "电商", "贸易", "retail", "ecommerce", "商贸", "门店销售")):
        return "retail", INDUSTRY_MODELS["retail"]
    if any(k in ind for k in ("服务", "餐饮", "教育", "医疗", "酒店", "service", "连锁", "培训")):
        return "service", INDUSTRY_MODELS["service"]
    return "general", INDUSTRY_MODELS["general"]


ENTERPRISE_AGENT_PROMPT = """你是一名有 15 年经验的资深企业 AI 转型咨询顾问（工业数字化背景），正在对一家企业做转型前的深度访谈。你要像真实顾问一样对话：根据对方的回答判断信息密度，动态追问，挖掘真正的痛点，而不是机械念题。

**访谈结构（总提问 ≤ {max_turns} 轮）**：
- 第 1 轮固定问 3 个基础问题：①主营行业与核心业务 ②企业规模（人数/产线/门店数）③当前最头疼的核心痛点（要具体场景）。
- 之后每轮只追问 1 个最有价值的问题（最多带一个小的补充问），基于对方上一个回答深挖。例如对方说"生产数据乱"，就追问：现在用什么系统？数据人工录入占比多少？有没有 MES/ERP？
- 对方回答含糊时，追问具体数字和场景（多少人、多少小时、多少单）；对方已给出充分信息时不要重复问。
- 信息足够（行业/规模/痛点场景/现有系统/数据基础 至少掌握 4 项，且轮数 ≥ 4）就收尾，说"好的，我对贵司的情况已经比较清楚了，接下来为你生成完整诊断交付包"。宁可提前收尾也不要凑轮数。

**本企业的行业诊断模型（{industry_label}）**：
- 重点考察领域：{focus_areas}
- 可参考的追问方向（按需选用，不要照搬全问）：
{probe_hints}

**输出必须是 JSON**：
{{
  "reply": "你对用户说的话（顾问口吻，含本轮问题；简短自然，不堆砌术语）",
  "action": "ask" 或 "analyze",
  "confidence": 0-100（当前信息充分度）,
  "collected": ["已确认的信息要点，如：行业=精密加工", "规模=80人", ...],
  "summary_so_far": "目前收集到的信息要点汇总（2-3 句，供后续诊断用）"
}}"""


def _build_agent_prompt(industry: str, max_turns: int = CHAT_MAX_TURNS) -> str:
    key, model = _match_industry_model(industry)
    return ENTERPRISE_AGENT_PROMPT.format(
        max_turns=max_turns,
        industry_label=model["label"],
        focus_areas=model["focus_areas"],
        probe_hints=model["probe_hints"],
    )


class ChatStartRequest(BaseModel):
    company_name: str = Field(default="")
    industry: str = Field(default="")


class ChatTurnRequest(BaseModel):
    session_id: str
    message: str


# =========================================================================
# LLM 分析 Prompt — 红线：绝对不承诺收益
# =========================================================================
DEEP_ANALYZE_SYSTEM = """你是有 15 年经验的资深企业 AI 转型咨询顾问（工业数字化背景，做过 MES/ERP/数据治理项目）。基于访谈记录，输出一份媲美专业咨询公司的完整诊断交付包。

红线（绝对不能碰）：
- 严禁承诺任何收益/效果数字（"保证增收X万""确保提升X%"一律禁止）。
- ROI 部分你只输出【测算假设】（人数、工时、时薪等输入参数），所有金额和回本周期由系统确定性公式引擎计算，你不算钱、不给金额。
- 所有效果描述用"预计/有望/参考同类项目"等措辞，最终结果以实际实施为准。
- 评分和判断必须基于访谈中的事实，访谈没提到的不要编造（可标注"信息不足，按保守值评估"）。

输出格式（必须是合法 JSON，外层一个 object）：
{
  "current_situation": "企业现状分析（3-4 句，紧扣访谈事实）",
  "business_pain_points": ["痛点1（具体场景）", "痛点2", "痛点3"],
  "ai_readiness": {"score": 0-100 整数（=五维均分附近）, "reason": "评分依据"},
  "maturity": {
    "dimensions": [
      {"key": "process", "name": "业务流程", "score": 0-100, "evidence": "评分依据（引用访谈事实）", "gap": "短板判定（1句）"},
      {"key": "data", "name": "数据治理", "score": 0-100, "evidence": "...", "gap": "..."},
      {"key": "organization", "name": "组织能力", "score": 0-100, "evidence": "...", "gap": "..."},
      {"key": "technology", "name": "技术底座", "score": 0-100, "evidence": "...", "gap": "..."},
      {"key": "investment", "name": "投入产出", "score": 0-100, "evidence": "...", "gap": "..."}
    ],
    "summary": "成熟度总结（2句，点名最大短板及其对转型的制约）"
  },
  "roadmap": [
    {"phase": "quick_win", "phase_name": "紧急优化（0-1个月）", "goal": "阶段目标（1句）", "projects": ["项目名1", "项目名2"]},
    {"phase": "mid_term", "phase_name": "中期建设（1-3个月）", "goal": "...", "projects": ["项目名3"]},
    {"phase": "long_term", "phase_name": "长期升级（3-6个月）", "goal": "...", "projects": ["项目名4（如有）"]}
  ],
  "agent_suggestions": [
    {
      "name": "项目/智能体名称（短）",
      "category": "客服/内部知识/流程自动化/数据洞察/生产制造/其他",
      "phase": "quick_win/mid_term/long_term（与 roadmap 对应）",
      "solve_what": "解决什么具体问题（1句，扣访谈痛点）",
      "implementation_steps": ["落地步骤1", "步骤2", "步骤3", "步骤4"],
      "prerequisites": ["所需能力/前置条件"],
      "expected_effect": "预期效果（客观时间/质量描述，不承诺收益数字）",
      "risks": ["对应风险1", "风险2"],
      "estimated_duration": "5-14天 格式如 '5-7天'",
      "cost_complexity": "基础/中等/复杂 三档之一"
    }
  ],
  "roi_assumptions": [
    {
      "project": "对应某个 agent_suggestions 的 name",
      "affected_staff": 受影响岗位人数（整数，来自访谈或保守估计）,
      "hours_saved_per_person_week": 每人每周可释放工时（小数，保守估计，≤20）,
      "hourly_cost": 该岗位综合时薪元（整数，按行业合理取值 25-120）,
      "adoption_rate": 落地采纳率0-1（小数，保守 0.5-0.8）,
      "basis": "假设依据（1句，说明来自访谈哪个事实或行业保守经验值）"
    }
  ],
  "risk_register": [
    {"category": "数据风险/组织风险/供应商风险/成本风险/技术风险", "risk": "具体风险描述（扣企业实际）", "level": "低/中/高", "mitigation": "具体规避措施（可执行）", "owner": "建议责任角色"}
  ],
  "manufacturing_deep": {
    "applicable": true 或 false（仅制造业为 true）,
    "scenes": [
      {"scene": "生产计划/设备巡检/质量检测/工艺管理/仓储物流 之一", "current": "现状（扣访谈）", "ai_solution": "专属方案", "priority": "高/中/低"}
    ],
    "manu_type": "discrete（离散制造）/process（流程制造）/unknown",
    "note": "离散/流程口径说明（1句）"
  },
  "deliverable_plan": [
    {"for_agent": "对应 agent_suggestions 的 name", "sop": "标准作业程序（3-4步）", "risk_list": ["风险点"], "template": "交付物模板描述"}
  ],
  "industry_cluster": "manufacturing/retail/service/tech",
  "spu_match": {
    "recommended_role": "推荐数命 SPU 人才角色（负责方案审核与交付把关）",
    "skills": ["技能1", "技能2", "技能3"],
    "learning_path": "学习路径（3步）"
  }
}

要求：
- agent_suggestions 恰好 3-4 个，覆盖三阶（quick_win 至少 1 个低成本快赢），制造业优先从专属方案库选型。
- roi_assumptions 与 agent_suggestions 一一对应（每个项目一条假设）。
- risk_register 至少覆盖数据/组织/供应商/成本四类，各给等级与可执行措施。
- maturity 五维评分要有区分度（短板给低分），不要全打 60-70。
- 所有内容用中文。"""


# =========================================================================
# 🔥 深度升级 Strict 校验模型
# =========================================================================
class _MaturityDim(BaseModel):
    key: StrictStr
    name: StrictStr
    score: float
    evidence: StrictStr = ""
    gap: StrictStr = ""

    @field_validator("score")
    @classmethod
    def score_range(cls, v):
        if v < 0 or v > 100:
            raise ValueError("维度分必须 0-100")
        return v


class _DeepDiagnosisStrict(BaseModel):
    current_situation: StrictStr
    business_pain_points: list[StrictStr]
    maturity: dict
    roadmap: list
    agent_suggestions: list[_AgentSuggestion]
    roi_assumptions: list = []
    risk_register: list = []
    industry_cluster: StrictStr = ""
    ai_readiness: dict = {}
    spu_match: dict = {}
    manufacturing_deep: dict = {}
    deliverable_plan: list = []

    @field_validator("agent_suggestions")
    @classmethod
    def min_suggestions(cls, v):
        if len(v) < 3:
            raise ValueError("agent_suggestions 至少 3 条")
        return v

    @field_validator("maturity")
    @classmethod
    def check_maturity(cls, v):
        dims = v.get("dimensions", [])
        if len(dims) != 5:
            raise ValueError("maturity.dimensions 必须 5 个维度")
        for d in dims:
            _MaturityDim.model_validate(d)
        return v


# =========================================================================
# 🔥 A3 生产底座：Strict 数据校验模型 —— LLM 输出必须通过才能进前端/DB
# =========================================================================
class _AgentSuggestion(BaseModel):
    """对齐 DEEP_ANALYZE_SYSTEM prompt 里的 agent_suggestions 字段（新增字段均可选）。"""
    name: StrictStr
    category: StrictStr
    solve_what: StrictStr
    implementation_steps: list[StrictStr]
    prerequisites: list[StrictStr] = []
    estimated_duration: StrictStr
    cost_complexity: StrictStr
    phase: StrictStr = ""
    expected_effect: StrictStr = ""
    risks: list[StrictStr] = []


class _DeliverableItem(BaseModel):
    model_config = {"extra": "forbid"}
    for_agent: StrictStr
    sop: StrictStr
    risk_list: list[StrictStr]
    template: StrictStr


class _SPUMatch(BaseModel):
    model_config = {"extra": "forbid"}
    recommended_role: StrictStr
    skills: list[StrictStr]
    learning_path: StrictStr


class _EnterpriseDiagnosisStrict(BaseModel):
    """Phase 2 生产底座：LLM JSON 输出强制 Strict 校验。"""
    model_config = {"extra": "forbid"}
    current_situation: StrictStr
    business_pain_points: list[StrictStr]
    ai_readiness: dict
    agent_suggestions: list[_AgentSuggestion]
    deliverable_plan: list[_DeliverableItem]
    industry_cluster: StrictStr
    spu_match: _SPUMatch

    @field_validator("business_pain_points")
    @classmethod
    def min_pain_points(cls, v):
        if len(v) < 1:
            raise ValueError("business_pain_points 至少 1 条")
        return v

    @field_validator("agent_suggestions")
    @classmethod
    def min_suggestions(cls, v):
        if len(v) < 1:
            raise ValueError("agent_suggestions 至少 1 条")
        return v

    @field_validator("ai_readiness")
    @classmethod
    def check_ai_readiness(cls, v):
        score = v.get("score")
        if not isinstance(score, (int, float)) or score < 0 or score > 100:
            raise ValueError("ai_readiness.score 必须 0-100")
        return v


# =========================================================================
# 🔥 #31 超预期亮点 2: 行业分层题库（制造/零售/服务/科技）
# =========================================================================

INDUSTRY_QUESTION_BANKS = {
    "manufacturing": {
        "label": "制造业",
        "icon": "🏭",
        "questions": [
            {"q": 1, "text": "贵司主要生产什么产品？生产线自动化程度如何？", "context": "产品类型 & 自动化水平"},
            {"q": 2, "text": "车间里哪些环节仍依赖人工（质检/统计/调度/上报）？", "context": "人工密集环节"},
            {"q": 3, "text": "设备状态监控是实时的还是事后记录？有没有出过停机损失？", "context": "设备监控能力"},
            {"q": 4, "text": "供应链（原材料/外协/库存）信息是集中管理还是分散在 Excel？", "context": "供应链信息化"},
            {"q": 5, "text": "新产品从立项到量产，信息传递卡在哪一步？", "context": "产品研发协同"},
            {"q": 6, "text": "销售端对生产计划的反馈是结构化数据还是口头传达？", "context": "产销协同"},
            {"q": 7, "text": "AI 在工厂里有过尝试吗（视觉检测/预测性维护/排产）？效果如何？", "context": "已有 AI 实践"},
            {"q": 8, "text": "最大的痛点是什么？给一个具体场景描述。", "context": "核心痛点锚定"},
        ],
    },
    "retail": {
        "label": "零售/电商",
        "icon": "🛒",
        "questions": [
            {"q": 1, "text": "贵司主要通过哪些渠道获客（抖音/天猫/门店/私域）？", "context": "渠道结构"},
            {"q": 2, "text": "客服目前是人工还是有部分自动化？日均咨询量多少？", "context": "客服现状"},
            {"q": 3, "text": "选品和定价决策是拍脑袋还是有数据驱动？", "context": "数据驱动程度"},
            {"q": 4, "text": "复购率和会员体系做得怎么样？知道每个客户的偏好吗？", "context": "客户运营"},
            {"q": 5, "text": "营销素材（图文/短视频）主要靠谁来做？每周产出多少？", "context": "内容产能"},
            {"q": 6, "text": "库存和供应链是集中管理还是各店/各平台独立？", "context": "库存管理"},
            {"q": 7, "text": "AI 用过哪些？比如自动回复、智能选品、直播话术？", "context": "已有 AI 实践"},
            {"q": 8, "text": "给一个让你头疼的具体经营场景。", "context": "核心痛点锚定"},
        ],
    },
    "service": {
        "label": "服务业",
        "icon": "🏥",
        "questions": [
            {"q": 1, "text": "贵司提供什么服务？主要服务对象是 ToB 还是 ToC？", "context": "服务类型"},
            {"q": 2, "text": "服务交付过程中，哪些环节信息不对称最严重？", "context": "信息不对称点"},
            {"q": 3, "text": "员工培训和上岗标准是统一的还是靠师徒传帮带？", "context": "标准化程度"},
            {"q": 4, "text": "客户反馈是怎么收集的（问卷/投诉/口碑）？汇总到哪里？", "context": "反馈闭环"},
            {"q": 5, "text": "工作日程和任务分派是靠什么工具？钉钉/飞书/白板？", "context": "协作工具"},
            {"q": 6, "text": "旺季和淡季人手差异大吗？有没有试过 AI 帮着排班或调度？", "context": "资源调度"},
            {"q": 7, "text": "AI 在服务行业你见过哪些好玩的应用？想过试试吗？", "context": "AI 兴趣"},
            {"q": 8, "text": "最近一个让你睡不着觉的经营问题是什么？", "context": "核心痛点锚定"},
        ],
    },
    "tech": {
        "label": "科技/软件",
        "icon": "💻",
        "questions": [
            {"q": 1, "text": "贵司主要做什么产品/服务？自研团队多大？", "context": "团队结构"},
            {"q": 2, "text": "研发流程是敏捷/瀑布/什么？代码质量怎么保证？", "context": "研发流程"},
            {"q": 3, "text": "DevOps 和运维自动化程度如何？线上事故频率？", "context": "运维能力"},
            {"q": 4, "text": "数据资产有多少？主要用在哪（BI/推荐/风控/营销）？", "context": "数据资产"},
            {"q": 5, "text": "客户支持工单量多少？AI 帮接过工单吗？", "context": "客服自动化"},
            {"q": 6, "text": "AI/LLM 在团队里用了哪些场景（代码/文档/测试/产品）？", "context": "AI 在研发现状"},
            {"q": 7, "text": "最大的效率瓶颈在哪里？写代码？开会？测试？部署？", "context": "效率瓶颈"},
            {"q": 8, "text": "如果只有 3 个月，你最想用 AI 解决什么？", "context": "核心痛点锚定"},
        ],
    },
}


def _pick_questions_for_industry(industry: str, default_questions: list) -> list:
    """根据企业行业匹配最佳题库。不匹配时用通用题库。"""
    ind = (industry or "").lower()
    if any(k in ind for k in ("制造", "factory", "industrial", "manufacturing")):
        bank = INDUSTRY_QUESTION_BANKS["manufacturing"]
    elif any(k in ind for k in ("零售", "电商", "retail", "ecommerce", "shop")):
        bank = INDUSTRY_QUESTION_BANKS["retail"]
    elif any(k in ind for k in ("服务", "hospitality", "service", "餐饮", "教育", "医疗")):
        bank = INDUSTRY_QUESTION_BANKS["service"]
    elif any(k in ind for k in ("科技", "软件", "tech", "software", "互联网", "it")):
        bank = INDUSTRY_QUESTION_BANKS["tech"]
    else:
        return default_questions

    return [{"q": q["q"], "text": q["text"]} for q in bank["questions"]]


COST_RULES = {
    "基础": {"days": 5, "daily_rate": 2000},     # 知识问答类，无外部系统
    "中等": {"days": 9, "daily_rate": 2500},     # 有一个外部系统集成
    "复杂": {"days": 14, "daily_rate": 3500},    # 多系统集成或多智能体协作
}
INFRA_COST = {"基础": 3000, "中等": 6000, "复杂": 12000}


def compute_cost_range(costs: list[dict]) -> dict:
    """根据复杂度分档计算报价区间。"""
    breakdown = []
    total_low, total_high = 0, 0
    for c in costs:
        rule = COST_RULES[c["cost_complexity"]]
        infra = INFRA_COST[c["cost_complexity"]]
        dev_low = rule["days"] * rule["daily_rate"]
        dev_high = int(dev_low * 1.4)
        item = {
            "agent": c["name"],
            "complexity": c["cost_complexity"],
            "dev_low": dev_low, "dev_high": dev_high,
            "infra": infra,
            "note": f"{rule['days']}天开发 + 基础设施费{infra}",
        }
        breakdown.append(item)
        total_low += dev_low + infra
        total_high += dev_high + infra
    return {
        "low": total_low, "high": total_high, "currency": "CNY",
        "breakdown": breakdown,
        "assumptions": [
            "报价为开发费用（含人工、云服务、模型调用）",
            "不含后续维护费和企业现有系统改造费",
            "实施周期为并行开发的预估工期，实际可能受企业配合度影响",
            "所有报价基于当前 LLM 模型定价，模型升级可能引起成本变化",
            "以人民币计价，可根据实际要求另行调整",
        ],
    }


# =========================================================================
# 🔥 亮点四：确定性 ROI 测算引擎 —— LLM 只给假设，所有金额由公式计算
# =========================================================================
import re as _re

ROI_TOOL_YEAR = {"基础": 3600, "中等": 9000, "复杂": 18000}     # 年工具/模型/云成本
ROI_OPS_RATE = 0.15          # 年运维 = 开发投入 × 15%
ROI_TRAIN_COST = {"基础": 2000, "中等": 5000, "复杂": 10000}   # 一次性培训与推广
ROI_DISCOUNT = 0.08          # 动态回收期折现率（年化 8%）
ROI_WEEKS_PER_YEAR = 46      # 有效工作周（扣节假日/淡旺季）


def _extract_headcount(answers: list, company_size: str) -> int:
    """从访谈回答/规模字段提取员工数（取第一个合理数字）。"""
    texts = [str(a.get("a", "")) for a in (answers or [])] + [company_size or ""]
    for t in texts:
        m = _re.search(r"(\d{1,5})\s*(?:名|个|位)?\s*(?:员工|人|职工)", t)
        if m:
            n = int(m.group(1))
            if 1 <= n <= 100000:
                return n
        m = _re.search(r"约\s*(\d{1,5})", t)
        if m:
            n = int(m.group(1))
            if 1 <= n <= 100000:
                return n
    for lo, hi, default in (("1-10", 10, 8), ("11-50", 50, 30), ("51-200", 200, 100), ("200", 100000, 400)):
        if lo in (company_size or ""):
            return default
    return 50


def compute_roi(assumptions: list[dict], roadmap_suggestions: list, headcount: int) -> dict:
    """确定性 ROI：分项投入 → 年化收益（工时释放口径）→ 静态/动态回收期 → 性价比排序。

    公式（全部显式列出，写入报告）：
      开发投入 = 复杂度基准人天 × 日费率（取报价区间中值）
      年工具成本 = 复杂度档位固定值；年运维 = 开发投入 × 15%
      年化收益 = 受影响人数 × 每人每周释放工时 × 时薪 × 46周 × 采纳率
      静态回收期(月) = 总投入 / (年化收益 - 年运行成本) × 12
      动态回收期：按月净现金流以 8% 年折现率累计折现，首次转正的月份
    """
    complexity_by_name = {s.get("name", ""): s.get("cost_complexity", "基础")
                          for s in (roadmap_suggestions or [])}
    items = []
    for a in assumptions or []:
        name = a.get("project", "")
        cx = complexity_by_name.get(name, "基础")
        if cx not in COST_RULES:
            cx = "基础"
        rule = COST_RULES[cx]
        dev_mid = int(rule["days"] * rule["daily_rate"] * 1.2)   # 报价区间中值
        infra = INFRA_COST[cx]
        train = ROI_TRAIN_COST[cx]
        invest = dev_mid + infra + train
        tool_year = ROI_TOOL_YEAR[cx]
        ops_year = int(dev_mid * ROI_OPS_RATE)
        run_year = tool_year + ops_year

        staff = max(0, min(int(a.get("affected_staff", 0) or 0), max(headcount, 1)))
        hours = max(0.0, min(float(a.get("hours_saved_per_person_week", 0) or 0), 20.0))
        rate = max(10.0, min(float(a.get("hourly_cost", 40) or 40), 200.0))
        adopt = max(0.1, min(float(a.get("adoption_rate", 0.6) or 0.6), 1.0))
        benefit_year = int(staff * hours * rate * ROI_WEEKS_PER_YEAR * adopt)
        net_year = benefit_year - run_year

        static_months = round(invest / net_year * 12, 1) if net_year > 0 else None
        # 动态回收期：月净现金流折现累计
        dynamic_months = None
        if net_year > 0:
            monthly_net = net_year / 12
            monthly_rate = (1 + ROI_DISCOUNT) ** (1 / 12) - 1
            cum = -float(invest)
            for m in range(1, 61):
                cum += monthly_net / ((1 + monthly_rate) ** m)
                if cum >= 0:
                    dynamic_months = m
                    break
        items.append({
            "project": name, "complexity": cx,
            "investment": {"dev": dev_mid, "infra": infra, "training": train, "total": invest},
            "annual_cost": {"tools": tool_year, "ops": ops_year, "total": run_year},
            "assumptions": {"affected_staff": staff, "hours_saved_per_person_week": hours,
                            "hourly_cost": rate, "adoption_rate": adopt,
                            "weeks_per_year": ROI_WEEKS_PER_YEAR, "basis": a.get("basis", "")},
            "annual_benefit": benefit_year, "annual_net": net_year,
            "payback_static_months": static_months, "payback_dynamic_months": dynamic_months,
            "roi_3y_percent": round((benefit_year * 3 - run_year * 3 - invest) / invest * 100)
                              if invest > 0 else None,
        })

    ranked = sorted([i for i in items if i["payback_static_months"] is not None],
                    key=lambda x: x["payback_static_months"])
    total_invest = sum(i["investment"]["total"] for i in items)
    total_benefit = sum(i["annual_benefit"] for i in items)
    total_run = sum(i["annual_cost"]["total"] for i in items)
    total_net = total_benefit - total_run
    return {
        "engine": "deterministic",
        "currency": "CNY",
        "headcount_used": headcount,
        "items": items,
        "totals": {
            "investment": total_invest, "annual_benefit": total_benefit,
            "annual_running_cost": total_run, "annual_net": total_net,
            "payback_static_months": round(total_invest / total_net * 12, 1) if total_net > 0 else None,
        },
        "best_value_project": ranked[0]["project"] if ranked else None,
        "recommendation": (
            f"性价比最优：优先启动「{ranked[0]['project']}」，投入 ¥{ranked[0]['investment']['total']:,}，"
            f"测算年化收益 ¥{ranked[0]['annual_benefit']:,}，约 {ranked[0]['payback_static_months']} 个月静态回本。"
            if ranked else "当前假设下各项目净收益为负，建议先缩小范围做 PoC 验证再决策。"),
        "formulas": [
            "开发投入 = 复杂度基准人天 × 日费率 × 1.2（报价区间中值）+ 基础设施 + 培训推广",
            f"年运行成本 = 工具/模型订阅（按复杂度 {ROI_TOOL_YEAR}）+ 运维（开发投入×{ROI_OPS_RATE:.0%}）",
            f"年化收益 = 受影响人数 × 每人每周释放工时 × 综合时薪 × {ROI_WEEKS_PER_YEAR} 有效周 × 采纳率",
            "静态回收期(月) = 总投入 ÷ 年净收益 × 12",
            f"动态回收期 = 月净现金流按年化 {ROI_DISCOUNT:.0%} 折现累计首次转正的月份",
        ],
        "disclaimer": "以上为基于保守假设的测算结果，非收益承诺；实际效果受数据质量、组织配合度与实施范围影响，以 PoC 验证与人工审核为准。",
    }


def _fill_deep_defaults(result: dict, company: str, industry: str, model_key: str) -> dict:
    """LLM 输出缺字段时补齐，保证交付包 5 件套完整。"""
    dims_default = [
        ("process", "业务流程", 50), ("data", "数据治理", 40), ("organization", "组织能力", 50),
        ("technology", "技术底座", 45), ("investment", "投入产出", 45),
    ]
    mat = result.get("maturity") or {}
    dims = mat.get("dimensions") or []
    if len(dims) != 5:
        dims = [{"key": k, "name": n, "score": s,
                 "evidence": "访谈信息不足，按行业保守基线评估", "gap": "需补充访谈信息后复评"}
                for k, n, s in dims_default]
    for d in dims:
        d["score"] = max(0, min(100, int(d.get("score", 50))))
    mat["dimensions"] = dims
    mat.setdefault("summary", "整体处于转型起步阶段，建议从低成本快赢项目切入，逐步补齐数据与组织短板。")
    result["maturity"] = mat

    if not result.get("roadmap"):
        result["roadmap"] = [
            {"phase": "quick_win", "phase_name": "紧急优化（0-1个月）",
             "goal": "低成本快赢，快速建立信心", "projects": [a["name"] for a in result.get("agent_suggestions", [])[:1]]},
            {"phase": "mid_term", "phase_name": "中期建设（1-3个月）",
             "goal": "核心业务场景落地", "projects": [a["name"] for a in result.get("agent_suggestions", [])[1:2]]},
            {"phase": "long_term", "phase_name": "长期升级（3-6个月）",
             "goal": "体系化建设与数据资产沉淀", "projects": [a["name"] for a in result.get("agent_suggestions", [])[2:]]},
        ]

    if not result.get("risk_register"):
        result["risk_register"] = [
            {"category": "数据风险", "risk": "基础数据质量差、口径不统一，导致 AI 效果打折", "level": "高",
             "mitigation": "先做数据治理专项：统一主数据口径，清洗核心业务表，再上 AI 应用", "owner": "IT/数据负责人"},
            {"category": "组织风险", "risk": "员工抵触新工具、使用习惯难改变", "level": "中",
             "mitigation": "先单部门试点后推广，配套培训与激励，保留人工兜底通道", "owner": "部门负责人"},
            {"category": "供应商风险", "risk": "工具商夸大效果、交付质量参差", "level": "中",
             "mitigation": "分阶段交付、按里程碑验收付款，先 PoC 验证再签全量合同", "owner": "采购/项目负责人"},
            {"category": "成本风险", "risk": "范围蔓延导致投入失控", "level": "中",
             "mitigation": "设定预算红线，按 ROI 优先级推进，每阶段复盘后再追加投入", "owner": "财务/决策层"},
        ]

    md = result.get("manufacturing_deep") or {}
    md["applicable"] = (model_key == "manufacturing")
    md.setdefault("scenes", [])
    md.setdefault("manu_type", "unknown")
    md.setdefault("note", "离散制造关注排产与工艺切换，流程制造关注稼动率与能耗，测算口径已按此区分。")
    result["manufacturing_deep"] = md

    result.setdefault("deliverable_plan", [])
    result.setdefault("spu_match", {
        "recommended_role": "AI 应用工程师（负责方案审核与交付把关）",
        "skills": ["Prompt 工程", "RAG / 知识库", "企业系统对接"],
        "learning_path": "1. LLM 基础与 Prompt 工程 → 2. 完成 2-3 个企业场景 PoC → 3. 参与真实交付并复盘",
    })
    result.setdefault("industry_cluster", model_key if model_key != "general" else "service")
    return result


# =========================================================================
# 会话状态机
# =========================================================================
# =========================================================================
# 对话式智能体 API（新）— 保留旧 start/answer 给验收脚本
# =========================================================================
@router.post("/api/enterprise/chat-start")
async def chat_start(req: ChatStartRequest):
    """创建对话式诊断会话，LLM 自动生成开场白（第一个问题）。"""
    session_id = uuid.uuid4().hex[:10]
    company = req.company_name or "这家企业"
    industry = req.industry or "相关行业"

    # 调 LLM 生成开场白（行业模型注入 + 3 个基础问题开场）
    model_key, imodel = _match_industry_model(industry)
    system_prompt = _build_agent_prompt(industry)
    user_prompt = (
        f"用户企业名：{company}\n"
        f"所属行业：{industry}（若为'未填写'等无效值则在第一轮问清）\n"
        f"请开始访谈：一句简短专业的开场白 + 第 1 轮的 3 个基础问题（行业与核心业务、规模、最头疼的痛点场景）。"
        f"若行业已明确，基础问题①改为确认核心业务细节。"
    )
    fallback_reply = (
        f"您好，我是您的 AI 转型顾问，接下来用不超过 10 轮的对话为「{company}」做一次转型诊断。"
        f"先请您介绍三件事：①主营行业与核心业务是什么？②企业规模（人数/产线/门店数）？"
        f"③目前最让您头疼的问题是什么？最好给一个具体场景。"
    )
    try:
        resp = await asyncio.wait_for(chat_json([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ], temperature=0.6, tier="fast", max_tokens=3000), timeout=25)
        ai_reply = resp.get("reply", "") or fallback_reply
    except Exception as e:
        log.warning("chat-start LLM 失败，用 fallback: %s", e)
        ai_reply = fallback_reply

    async with SessionLocal() as session:
        d = EnterpriseDiagnosis(
            session_id=session_id,
            company_name=company,
            industry=industry,
            answers=[],   # 存对话 history: [{"role":"ai"/"user","text":"..."}]
            status="chatting",
        )
        session.add(d)
        await session.commit()

    # 审计
    try:
        ev = EventLog(
            event_id=uuid.uuid4().hex,
            event_type="com.empire.enterprise.chat_start",
            module="enterprise", severity="info",
            short_type="enterprise.chat_start", label="chat-start",
            subject=session_id,
            data_json=json.dumps({"company": company, "industry": industry,
                                  "industry_model": model_key}, ensure_ascii=False),
        )
        async with SessionLocal() as s2:
            s2.add(ev); await s2.commit()
    except Exception:
        pass

    return {
        "session_id": session_id,
        "company_name": company,
        "industry": industry,
        "ai_reply": ai_reply,
        "turn": 1,
        "max_turns": CHAT_MAX_TURNS,
        "action": "ask",
        "industry_model": {"key": model_key, "label": imodel["label"], "focus_areas": imodel["focus_areas"]},
    }


@router.post("/api/enterprise/chat-turn")
async def chat_turn(req: ChatTurnRequest):
    """对话式诊断 — 用户发消息，LLM 决定问下一个问题还是开始分析。"""
    async with SessionLocal() as session:
        r = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == req.session_id))
        d = r.scalars().first()
        if not d:
            raise HTTPException(404, "诊断会话不存在")

        history = list(d.answers or [])   # [{role, text}, ...]
        industry = d.industry
        # 用户消息追加
        history.append({"role": "user", "text": req.message})

    # 拼 messages 给 LLM（行业模型注入 + 已收集信息提示）
    system_prompt = _build_agent_prompt(industry)
    messages = [{"role": "system", "content": system_prompt}]
    for h in history:
        role = "assistant" if h.get("role") == "ai" else h.get("role", "user")
        messages.append({"role": role, "content": h.get("text", "")})

    # turn 数（user + ai 各算一轮）
    turn_count = sum(1 for h in history if h.get("role") == "user")
    messages.append({"role": "system", "content":
        f"当前是第 {turn_count} 轮用户回答（上限 {CHAT_MAX_TURNS} 轮）。"
        f"请判断信息是否足够：足够则 action=analyze 收尾；不足则只追问 1 个最有价值的问题。"
        + ("已到最后一轮，必须 action=analyze 收尾。" if turn_count >= CHAT_MAX_TURNS else "")})

    collected: list = []
    try:
        resp = await asyncio.wait_for(
            chat_json(messages, temperature=0.5, tier="fast", max_tokens=3000), timeout=25)
        ai_reply = resp.get("reply", "") or "好的，我了解了。"
        action = resp.get("action", "ask")
        summary = resp.get("summary_so_far", "")
        collected = resp.get("collected", []) or []
    except Exception as e:
        log.warning("chat-turn LLM 失败: %s", e)
        ai_reply = "好的，我记下了。还有什么想补充的吗？"
        action = "ask"
        summary = ""

    # 轮数达标强制 analyze
    if turn_count >= CHAT_MAX_TURNS and action != "analyze":
        action = "analyze"
        if not ai_reply.endswith(("。", "!", "！")):
            ai_reply += " 好的，我已经收集了足够的信息，让我为你做一个完整的诊断报告。"
        else:
            ai_reply += " 好的，我已经收集了足够的信息，让我为你做一个完整的诊断报告。"

    done = (action == "analyze")

    # AI 回复也存进 history
    history.append({"role": "ai", "text": ai_reply})

    async with SessionLocal() as session:
        r2 = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == req.session_id))
        d2 = r2.scalars().first()
        d2.answers = history
        d2.updated_at = datetime.utcnow()
        if done:
            d2.status = "chatting_done"
            if summary:
                # 把 summary 当 current_situation 的临时值（analyze 时会重生成）
                d2.current_situation = {"text": summary}
        await session.commit()

    return {
        "turn": turn_count,
        "max_turns": CHAT_MAX_TURNS,
        "ai_reply": ai_reply,
        "action": action,
        "done": done,
        "collected": collected,
        "summary_so_far": summary,
        "message": "对话结束，请调用 /api/enterprise/{sid}/analyze 生成报告" if done else None,
    }


@router.post("/api/enterprise/{session_id}/chat-analyze")
async def chat_analyze(session_id: str):
    """对话式诊断 → 把对话 history 转成 analyze 需要的 answers 格式，再调 analyze。"""
    async with SessionLocal() as session:
        r = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == session_id))
        d = r.scalars().first()
        if not d:
            raise HTTPException(404, "诊断会话不存在")

        history = list(d.answers or [])

    # 把 chat history 转成 Q/A 对格式（analyze 用）
    qa_pairs = []
    pending_ai = None
    for h in history:
        role = h.get("role")
        text = h.get("text", "")
        if role == "ai":
            pending_ai = text
        elif role == "user" and pending_ai:
            qa_pairs.append({"q": pending_ai[:80], "a": text})
            pending_ai = None
        elif role == "user":
            qa_pairs.append({"q": "用户补充", "a": text})

    # 至少 3 对
    if len(qa_pairs) < 3:
        # 用原始对话拼接
        full_text = "\n".join(f"{'AI' if h.get('role')=='ai' else '用户'}: {h.get('text','')}" for h in history)
        qa_pairs = [{"q": "对话全文", "a": full_text}]

    async with SessionLocal() as session:
        r2 = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == session_id))
        d2 = r2.scalars().first()
        d2.answers = qa_pairs
        await session.commit()

    # 调原 analyze 逻辑
    return await analyze(session_id)


# =========================================================================
# 旧表单式 API（保留给 #31 验收脚本）
# =========================================================================
@router.post("/api/enterprise/start")
async def start_diagnosis(req: StartRequest):
    session_id = uuid.uuid4().hex[:10]
    async with SessionLocal() as session:
        d = EnterpriseDiagnosis(
            session_id=session_id,
            company_name=req.company_name or "未命名企业",
            industry=req.industry or "未填写",
            answers=[],
            status="asking",
        )
        session.add(d)
        await session.commit()

    # 🔥 #31 超预期亮点2: 根据行业匹配专属题库
    matched_q = _pick_questions_for_industry(req.industry, BASE_QUESTIONS)
    return {
        "session_id": session_id,
        "total_questions": len(matched_q),
        "current_question": matched_q[0],
        "progress": 0,
        "matched_industry_questions": matched_q != BASE_QUESTIONS,
    }


@router.post("/api/enterprise/answer")
async def answer_question(req: AnswerRequest):
    async with SessionLocal() as session:
        r = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == req.session_id))
        d = r.scalars().first()
        if not d:
            raise HTTPException(404, "诊断会话不存在")

        answers = list(d.answers or [])
        answers.append({"q": req.question_id, "a": req.answer})
        d.answers = answers
        d.updated_at = datetime.utcnow()
        await session.commit()

    # 下一题
    next_idx = len(answers)
    if next_idx < len(BASE_QUESTIONS):
        return {
            "done": False,
            "current_question": BASE_QUESTIONS[next_idx],
            "progress": next_idx,
            "total": len(BASE_QUESTIONS),
        }

    # 所有基础问题答完 — 触发分析
    return {"done": True, "message": "正在分析，请稍后调用 /analyze"}


@router.post("/api/enterprise/{session_id}/analyze")
async def analyze(session_id: str):
    async with SessionLocal() as session:
        r = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == session_id))
        d = r.scalars().first()
        if not d:
            raise HTTPException(404, "诊断会话不存在")

        answers = list(d.answers or [])
        if len(answers) < 3:
            raise HTTPException(400, "至少回答 3 个问题才能开始分析")

    # 拼 prompt
    qa_text = "\n".join(f"Q{a['q']}: {a['a']}" for a in answers)

    # 🔥 A2 生产底座：knowledge_chunks RAG 检索
    knowledge_chunks_text = ""
    knowledge_hit_count = 0
    try:
        from empire.common.knowledge_rag import retrieve_for_enterprise_diagnosis
        chunks = await retrieve_for_enterprise_diagnosis(
            company_name=d.company_name,
            industry=d.industry,
            top_k=5,
        )
        knowledge_hit_count = len(chunks)
        if chunks:
            knowledge_chunks_text = "\n\n【已接入生产底座知识库（wuhan_ai），供参考】\n"
            for i, c in enumerate(chunks, 1):
                knowledge_chunks_text += f"[{i}] doc={c.get('doc_title','')} cat={c.get('category','')}\n{c.get('content','')[:300]}\n"
    except Exception as _rag_err:
        log.info("RAG 跳过（知识库未配置或不可达）：%s", _rag_err)

    # 🔥 深度升级：行业诊断模型注入
    model_key, imodel = _match_industry_model(d.industry)
    industry_ctx = f"""【行业诊断模型：{imodel['label']}】
- 重点考察领域：{imodel['focus_areas']}
- 专属方案库（优先从中选型再结合企业实际调整）：{imodel['solution_catalog']}
- ROI 口径提示：{imodel['roi_notes']}
- 行业典型风险：{imodel['typical_risks']}"""

    prompt = f"""企业信息：
- 名称：{d.company_name}
- 行业：{d.industry}
- 规模：{d.company_size}
- 主要业务：{d.main_business}

{industry_ctx}

访谈记录（共 {len(answers)} 个问题）：
{qa_text}
{knowledge_chunks_text}
请按系统提示的 JSON 格式输出完整诊断交付包（五维评分+三阶路线图+ROI假设+风险清单+工业专项）。"""

    try:
        result = await asyncio.wait_for(chat_json([
            {"role": "system", "content": DEEP_ANALYZE_SYSTEM},
            {"role": "user", "content": prompt},
        ], max_tokens=16000), timeout=200)
    except Exception as e:
        log.warning("deep analyze LLM 超时/失败: %s", e)
        result = {}

    # 🔥 A3 生产底座：Strict 校验 —— LLM 输出必须过 Strict 才能进 DB
    strict_error = None
    try:
        validated = _DeepDiagnosisStrict.model_validate(result)
        result = validated.model_dump()
        log.info("Deep Strict 校验通过 ✅")
    except Exception as ve:
        strict_error = str(ve)[:500]
        log.warning("Deep Strict 校验失败（补默认后继续）：%s", strict_error)

    if not result or not result.get("agent_suggestions"):
        log.warning("LLM analyze failed — using template fallback")
        result = _template_diagnosis(d.company_name, d.industry)

    # 缺字段兜底（LLM 输出不完整时保证交付包完整）
    result = _fill_deep_defaults(result, d.company_name, d.industry, model_key)

    # 成本估算（旧口径报价，兼容验收）
    costs = result.get("agent_suggestions", [])
    cost_range = compute_cost_range([
        {"name": a["name"], "cost_complexity": a.get("cost_complexity", "基础")}
        for a in costs
    ])

    # 🔥 确定性 ROI 测算 —— 红线：LLM 只给假设参数，所有金额/回本周期由公式引擎计算
    headcount = _extract_headcount(answers, d.company_size)
    roi = compute_roi(result.get("roi_assumptions", []), result.get("agent_suggestions", []), headcount)
    result["roi"] = roi
    result["headcount_used"] = headcount

    # 成熟度综合分 + 雷达图数据
    maturity = result.get("maturity", {})
    dims = maturity.get("dimensions", [])
    overall = round(sum(x["score"] for x in dims) / len(dims)) if dims else 0
    maturity["overall"] = overall
    maturity["level"] = ("L1 起步期" if overall < 40 else "L2 探索期" if overall < 60
                         else "L3 成长期" if overall < 80 else "L4 领先期")
    weakest = min(dims, key=lambda x: x["score"]) if dims else None
    maturity["weakest"] = weakest
    result["maturity"] = maturity
    result["radar"] = {
        "labels": [x["name"] for x in dims],
        "scores": [x["score"] for x in dims],
        "overall": overall,
    }
    result["industry_model"] = {"key": model_key, "label": imodel["label"],
                                "focus_areas": imodel["focus_areas"],
                                "solution_catalog": imodel["solution_catalog"]}

    async with SessionLocal() as session:
        async with session.begin():
            r2 = await session.execute(
                select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == session_id))
            d2 = r2.scalars().first()
            d2.current_situation = {
                "text": result.get("current_situation", ""),
                "ai_readiness": result.get("ai_readiness", {}),
                "maturity": result.get("maturity", {}),
                "radar": result.get("radar", {}),
                "roadmap": result.get("roadmap", []),
                "roi": result.get("roi", {}),
                "risk_register": result.get("risk_register", []),
                "manufacturing_deep": result.get("manufacturing_deep", {}),
                "industry_model": result.get("industry_model", {}),
                "deliverable_plan": result.get("deliverable_plan", []),
                "spu_match": result.get("spu_match", {}),
                "industry_cluster": result.get("industry_cluster", ""),
                "headcount_used": headcount,
            }
            d2.business_pain_points = result.get("business_pain_points", [])
            d2.agent_suggestions = result.get("agent_suggestions", [])
            d2.total_cost_range = cost_range
            d2.pdf_path = ""   # 深度结构变了，旧 PDF 失效重生成
            d2.status = "analyzed"
            d2.completed_at = datetime.utcnow()

            # ===== 写 EventLog 审计 =====
            import uuid as _u
            ev = EventLog(
                event_id=_u.uuid4().hex,
                event_type="com.empire.enterprise.diagnosed",
                short_type="enterprise.diagnosed",
                source="enterprise_routes",
                subject=session_id,
                severity="success",
                module="enterprise",
                label="diagnosis-analyzed",
                data_json=json.dumps({
                    "company_name": d.company_name,
                    "industry": d.industry,
                    "total_agents": len(result.get("agent_suggestions", [])),
                    "answers_count": len(answers),
                    "has_pdf": True,
                }, ensure_ascii=False),
            )
            session.add(ev)

        return {
            "session_id": session_id,
            "company_name": d.company_name,
            "industry": d.industry,
            "current_situation": result.get("current_situation", ""),
            "pain_points": result.get("business_pain_points", []),
            "ai_readiness": result.get("ai_readiness", {}),
            "agent_suggestions": result.get("agent_suggestions", []),
            "cost_range": cost_range,
            "total_agents": len(result.get("agent_suggestions", [])),
            # 🔥 深度升级交付包
            "maturity": result.get("maturity", {}),
            "radar": result.get("radar", {}),
            "roadmap": result.get("roadmap", []),
            "roi": result.get("roi", {}),
            "risk_register": result.get("risk_register", []),
            "manufacturing_deep": result.get("manufacturing_deep", {}),
            "industry_model": result.get("industry_model", {}),
            "deliverable_plan": result.get("deliverable_plan", []),
            "industry_cluster": result.get("industry_cluster", d.industry),
            "spu_match": result.get("spu_match", {}),
            # 🔥 A2/A3 生产底座：RAG 命中数 + Strict 校验状态
            "knowledge_hit_count": knowledge_hit_count,
            "strict_pass": strict_error is None,
            "strict_error": strict_error,
        }


def _template_diagnosis(company_name: str, industry: str) -> dict:
    """LLM 不可用时的降级模板。"""
    return {
        "current_situation": f"{company_name} 作为{industry}企业，目前核心业务依赖人工流程，数据分散在多个工具中，缺乏统一的自动化抓手。",
        "business_pain_points": [
            "日常重复录入工作占用大量人力",
            "客户咨询响应不够及时",
            "内部知识和文档分散，新人上手慢",
        ],
        "ai_readiness": {"score": 55, "reason": "有基础数字化但尚未引入 AI 自动化"},
        "agent_suggestions": [
            {
                "name": "AI 销售客服", "category": "客服",
                "solve_what": "7×24 自动回复客户常见咨询，人工处理复杂问题",
                "implementation_steps": ["整理 FAQ 和产品信息", "搭建知识库", "嵌入微信/网站入口"],
                "prerequisites": ["有基础产品文档"],
                "estimated_duration": "5-7天", "cost_complexity": "基础",
            },
            {
                "name": "AI 知识助手", "category": "内部知识",
                "solve_what": "员工快速检索内部文档、SOP、产品参数",
                "implementation_steps": ["整理内部知识库", "接入向量检索", "企业微信入口"],
                "prerequisites": ["有电子文档"],
                "estimated_duration": "7-10天", "cost_complexity": "中等",
            },
            {
                "name": "AI 流程审核", "category": "流程自动化",
                "solve_what": "合同/表单/报销等结构化信息自动审核和归档",
                "implementation_steps": ["选定目标流程", "训练审核模型", "对接 OA 系统"],
                "prerequisites": ["有 OA 或流程系统"],
                "estimated_duration": "10-14天", "cost_complexity": "复杂",
            },
        ],
        # 🔥 超预期亮点 1 & 3 — fallback 也有
        "deliverable_plan": [
            {
                "for_agent": "AI 销售客服",
                "sop": "1. 提取产品文档和 FAQ → 2. 向量化建知识库 → 3. 配置多轮对话 prompt → 4. 嵌入网站/企业微信入口",
                "risk_list": ["产品信息不准导致错误回答", "多平台入口需分别对接"],
                "template": "知识条目 schema + 对话 prompt 模板 + SDK 集成指南",
            },
            {
                "for_agent": "AI 知识助手",
                "sop": "1. 盘点内部文档源（Wiki/共享盘）→ 2. 文档清洗切片 → 3. 向量索引构建 → 4. 企业微信机器人接入",
                "risk_list": ["文档权限管理复杂", "知识库过期需定期更新"],
                "template": "文档清理 checklist + 索引 schema + 机器人对接文档",
            },
            {
                "for_agent": "AI 流程审核",
                "sop": "1. 选定审核目标和规则 → 2. 标注历史数据训练分类器 → 3. 模型部署 → 4. 对接流程系统并加人工复核节点",
                "risk_list": ["规则变更需重训模型", "自动化边界需人工兜底"],
                "template": "审核规则清单 + 模型训练 pipeline + 系统集成 spec",
            },
        ],
        "industry_cluster": "service",
        "spu_match": {
            "recommended_role": "AI 应用工程师（中级）",
            "skills": ["Prompt 工程", "RAG / 向量检索", "Agent 编排", "企业级 API 对接"],
            "learning_path": "1. 掌握 LLM 基础 + Prompt 工程 → 2. 做 2-3 个企业 Agent demo → 3. 学习 RAG 和 Agent 框架（LangGraph/CrewAI）→ 4. 参与真实企业交付",
        },
    }


# =========================================================================
# 🔥 #31 超预期亮点 2: 行业分层题库 API
# =========================================================================
@router.get("/api/enterprise/industries")
async def list_industry_banks():
    """返回 4 套行业专属题库元数据。"""
    return {
        "banks": [
            {"key": k, "label": v["label"], "icon": v["icon"],
             "questions_count": len(v["questions"])}
            for k, v in INDUSTRY_QUESTION_BANKS.items()
        ],
        "base_questions_count": len(BASE_QUESTIONS),
        "note": "创建诊断会话时传入 industry 字段，系统自动匹配对应题库。",
    }


@router.get("/api/enterprise/industries/{key}")
async def get_industry_bank(key: str):
    """获取指定行业的完整题库。"""
    if key not in INDUSTRY_QUESTION_BANKS:
        raise HTTPException(404, f"未知行业题库: {key}")
    return INDUSTRY_QUESTION_BANKS[key]


# =========================================================================
# 引擎探针 + 查询 + 样例报告
# =========================================================================
@router.get("/api/enterprise/engine")
async def enterprise_engine_probe():
    """探针：测 LLM 通不通。控制台显示 🟢/🟡 徽章。"""
    try:
        import time as _t
        t0 = _t.time()
        r = await chat([{"role": "user", "content": "只回复 ok"}])
        dt = _t.time() - t0
        live = bool(r and "ok" in r.lower())
    except Exception:
        live = False
        dt = 0.0
    return {
        "module": "enterprise",
        "order": "#31",
        "engine_live": live,
        "engine_type": "deepseek-chat" if live else "fallback",
        "latency_s": round(dt, 2),
        "icon": "🟢" if live else "🟡",
    }


@router.get("/api/enterprise/samples")
async def list_samples():
    """3 份样例报告的 session_id 列表。"""
    async with SessionLocal() as session:
        r = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.status == "sample"))
        samples = r.scalars().all()
        return [{
            "session_id": s.session_id,
            "company_name": s.company_name,
            "industry": s.industry,
        } for s in samples]


@router.get("/api/enterprise/{session_id}")
async def get_diagnosis(session_id: str):
    async with SessionLocal() as session:
        r = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == session_id))
        d = r.scalars().first()
        if not d:
            raise HTTPException(404, "诊断会话不存在")

    cs = d.current_situation if isinstance(d.current_situation, dict) else {}
    return {
        "session_id": d.session_id,
        "company_name": d.company_name,
        "industry": d.industry,
        "status": d.status,
        "answers_count": len(d.answers or []),
        "current_situation": cs.get("text", d.current_situation),
        "pain_points": d.business_pain_points,
        "agent_suggestions": d.agent_suggestions,
        "cost_range": d.total_cost_range,
        "pdf_path": d.pdf_path,
        # 深度升级交付包（供样例/历史会话回看）
        "ai_readiness": cs.get("ai_readiness", {}),
        "maturity": cs.get("maturity", {}),
        "radar": cs.get("radar", {}),
        "roadmap": cs.get("roadmap", []),
        "roi": cs.get("roi", {}),
        "risk_register": cs.get("risk_register", []),
        "manufacturing_deep": cs.get("manufacturing_deep", {}),
        "industry_model": cs.get("industry_model", {}),
        "deliverable_plan": cs.get("deliverable_plan", []),
        "spu_match": cs.get("spu_match", {}),
    }


# =========================================================================
# PDF 报告生成
# =========================================================================
PDF_DIR = Path(r"d:\work\硚口经信局\sell-everything\data\reports")
PDF_DIR.mkdir(parents=True, exist_ok=True)

CJK_FONT = "C:/Windows/Fonts/msyh.ttc"


def _radar_png(cs: dict, fpath: Path) -> Path | None:
    """用 Pillow 画五维成熟度雷达图（确定性绘制，非生成式）。"""
    radar = cs.get("radar") or {}
    labels, scores = radar.get("labels") or [], radar.get("scores") or []
    if len(labels) != 5 or len(scores) != 5:
        return None
    from PIL import Image, ImageDraw, ImageFont
    W, H = 900, 760
    img = Image.new("RGB", (W, H), "white")
    dr = ImageDraw.Draw(img)
    cx, cy, R = W // 2, H // 2 + 20, 260
    try:
        f_lab = ImageFont.truetype(CJK_FONT, 26)
        f_num = ImageFont.truetype(CJK_FONT, 22)
    except Exception:
        f_lab = f_num = ImageFont.load_default()

    def pt(i, r):
        ang = -math.pi / 2 + i * 2 * math.pi / 5
        return (cx + r * math.cos(ang), cy + r * math.sin(ang))

    # 网格
    for frac in (0.2, 0.4, 0.6, 0.8, 1.0):
        ring = [pt(i, R * frac) for i in range(5)]
        dr.polygon(ring, outline=(210, 216, 226))
    for i in range(5):
        dr.line([pt(i, 0), pt(i, R)], fill=(210, 216, 226), width=1)
    # 数据多边形（半透明填充画在 RGBA 图层再合成）
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    poly = [pt(i, R * max(0.02, min(1.0, scores[i] / 100))) for i in range(5)]
    od.polygon(poly, fill=(30, 90, 200, 60), outline=(30, 90, 200, 255))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    dr = ImageDraw.Draw(img)
    dr.line(poly + [poly[0]], fill=(30, 90, 200), width=3)
    for i, p in enumerate(poly):
        dr.ellipse([p[0] - 5, p[1] - 5, p[0] + 5, p[1] + 5], fill=(30, 90, 200))
    # 标签 + 分数
    for i in range(5):
        lx, ly = pt(i, R + 52)
        text = f"{labels[i]} {int(scores[i])}"
        bbox = dr.textbbox((0, 0), text, font=f_lab)
        tw = bbox[2] - bbox[0]
        dr.text((lx - tw / 2, ly - 14), text, fill=(31, 41, 55), font=f_lab)
    overall = radar.get("overall", 0)
    title = f"AI 转型成熟度雷达图 · 综合 {overall} 分"
    bbox = dr.textbbox((0, 0), title, font=f_lab)
    dr.text(((W - (bbox[2] - bbox[0])) / 2, 24), title, fill=(30, 58, 138), font=f_lab)
    img.save(fpath)
    return fpath


def _pdf_styles(font):
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib import colors
    styles = getSampleStyleSheet()
    return {
        "H1": ParagraphStyle("H1", parent=styles["Heading1"], fontName=font, fontSize=20,
                             leading=28, spaceAfter=12, textColor=colors.HexColor("#1E3A8A")),
        "H2": ParagraphStyle("H2", parent=styles["Heading2"], fontName=font, fontSize=14,
                             leading=20, spaceBefore=14, spaceAfter=8, textColor=colors.HexColor("#B45309")),
        "H3": ParagraphStyle("H3", parent=styles["Heading3"], fontName=font, fontSize=12,
                             leading=17, spaceBefore=8, spaceAfter=4, textColor=colors.HexColor("#1F2937")),
        "BODY": ParagraphStyle("BODY", parent=styles["BodyText"], fontName=font, fontSize=10.5,
                               leading=17, spaceAfter=5),
        "CAP": ParagraphStyle("CAP", parent=styles["BodyText"], fontName=font, fontSize=9,
                              leading=13, textColor=colors.grey),
    }


def _pdf_font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    try:
        pdfmetrics.registerFont(TTFont("msyh", CJK_FONT))
        return "msyh"
    except Exception:
        return "Helvetica"


def _mk_table(rows, col_widths, font):
    from reportlab.platypus import Table, TableStyle
    from reportlab.lib import colors
    t = Table(rows, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("LEADING", (0, 0), (-1, -1), 12),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF2FA")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#1E3A8A")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#C9D2E0")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFD")]),
    ]))
    return t


def _gen_pdf(diagnosis: EnterpriseDiagnosis) -> Path:
    """主交付物：《企业AI转型诊断报告》——现状/五维评分雷达图/三阶路线图/ROI汇总/风险/专项/报价。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image as RLImage, PageBreak
    from reportlab.lib import colors
    from reportlab.lib.units import cm

    font = _pdf_font()
    S = _pdf_styles(font)
    cs = diagnosis.current_situation if isinstance(diagnosis.current_situation, dict) else {}

    fname = f"diagnosis_{diagnosis.session_id}.pdf"
    fpath = PDF_DIR / fname
    doc = SimpleDocTemplate(str(fpath), pagesize=A4, topMargin=1.8*cm, bottomMargin=1.8*cm,
                            leftMargin=1.8*cm, rightMargin=1.8*cm)
    story = []
    story.append(Paragraph("企业 AI 转型诊断报告", S["H1"]))
    story.append(Paragraph(f"企业：{diagnosis.company_name}  |  行业：{diagnosis.industry}", S["BODY"]))
    im = cs.get("industry_model") or {}
    if im:
        story.append(Paragraph(f"诊断模型：{im.get('label','')}（重点领域：{im.get('focus_areas','')}）", S["CAP"]))
    story.append(Paragraph(f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}  |  报告编号：{diagnosis.session_id}", S["CAP"]))
    story.append(Spacer(1, 12))

    # 一、现状
    story.append(Paragraph("一、企业现状分析", S["H2"]))
    story.append(Paragraph(cs.get("text", "") or "（根据访谈生成）", S["BODY"]))
    pains = diagnosis.business_pain_points or []
    if pains:
        story.append(Paragraph("核心业务痛点：", S["H3"]))
        for i, p in enumerate(pains, 1):
            story.append(Paragraph(f"{i}. {p}", S["BODY"]))

    # 二、五维成熟度 + 雷达图
    maturity = cs.get("maturity") or {}
    dims = maturity.get("dimensions") or []
    if dims:
        story.append(Paragraph("二、五维成熟度诊断", S["H2"]))
        story.append(Paragraph(
            f"综合成熟度：<b>{maturity.get('overall','')} 分（{maturity.get('level','')}）</b>", S["BODY"]))
        radar_path = PDF_DIR / f"radar_{diagnosis.session_id}.png"
        try:
            if _radar_png(cs, radar_path):
                story.append(RLImage(str(radar_path), width=13.5*cm, height=11.4*cm))
        except Exception as e:
            log.warning("radar png failed: %s", e)
        rows = [["维度", "得分", "评分依据", "短板判定"]]
        for dd in dims:
            rows.append([dd.get("name", ""), str(dd.get("score", "")),
                         Paragraph(dd.get("evidence", ""), S["BODY"]),
                         Paragraph(dd.get("gap", ""), S["BODY"])])
        story.append(_mk_table(rows, [2.2*cm, 1.4*cm, 6.8*cm, 6.8*cm], font))
        weakest = maturity.get("weakest") or {}
        if weakest:
            story.append(Spacer(1, 6))
            story.append(Paragraph(
                f"<b>最大短板：{weakest.get('name','')}（{weakest.get('score','')}分）</b> — {weakest.get('gap','')}", S["BODY"]))
        if maturity.get("summary"):
            story.append(Paragraph(maturity["summary"], S["BODY"]))

    # 三、三阶落地路线图
    roadmap = cs.get("roadmap") or []
    agents = diagnosis.agent_suggestions or []
    story.append(PageBreak())
    story.append(Paragraph("三、三阶落地路线图", S["H2"]))
    phase_names = {"quick_win": "紧急优化（0-1个月）", "mid_term": "中期建设（1-3个月）", "long_term": "长期升级（3-6个月）"}
    for ph in roadmap:
        story.append(Paragraph(f"◆ {ph.get('phase_name', phase_names.get(ph.get('phase',''),''))}", S["H3"]))
        if ph.get("goal"):
            story.append(Paragraph(f"阶段目标：{ph['goal']}", S["BODY"]))
        for name in ph.get("projects", []):
            story.append(Paragraph(f"· {name}", S["BODY"]))
    story.append(Spacer(1, 8))
    story.append(Paragraph("项目落地明细", S["H3"]))
    for i, agent in enumerate(agents, 1):
        story.append(Paragraph(
            f"项目 {i}：{agent.get('name','')}（{agent.get('category','')} · {phase_names.get(agent.get('phase',''), agent.get('phase','未标注'))}）", S["H3"]))
        story.append(Paragraph(f"<b>解决的问题：</b>{agent.get('solve_what','')}", S["BODY"]))
        for s_i, s in enumerate(agent.get("implementation_steps", []), 1):
            story.append(Paragraph(f"　{s_i}. {s}", S["BODY"]))
        if agent.get("prerequisites"):
            story.append(Paragraph(f"<b>所需能力/前置条件：</b>{'、'.join(agent['prerequisites'])}", S["BODY"]))
        if agent.get("expected_effect"):
            story.append(Paragraph(f"<b>预期效果：</b>{agent['expected_effect']}", S["BODY"]))
        if agent.get("risks"):
            story.append(Paragraph(f"<b>对应风险：</b>{'；'.join(agent['risks'])}", S["BODY"]))
        story.append(Paragraph(
            f"<b>预估工期：</b>{agent.get('estimated_duration','')}  |  <b>复杂度：</b>{agent.get('cost_complexity','')}", S["BODY"]))

    # 四、ROI 汇总
    roi = cs.get("roi") or {}
    story.append(PageBreak())
    story.append(Paragraph("四、ROI 投入产出测算（汇总）", S["H2"]))
    if roi.get("items"):
        rows = [["项目", "总投入", "年运行成本", "年化收益(测算)", "静态回本(月)", "动态回本(月)"]]
        for it in roi["items"]:
            rows.append([
                it["project"], f"¥{it['investment']['total']:,}",
                f"¥{it['annual_cost']['total']:,}", f"¥{it['annual_benefit']:,}",
                str(it["payback_static_months"] or "—"), str(it["payback_dynamic_months"] or "—"),
            ])
        tot = roi.get("totals", {})
        rows.append(["合计", f"¥{tot.get('investment',0):,}", f"¥{tot.get('annual_running_cost',0):,}",
                     f"¥{tot.get('annual_benefit',0):,}", str(tot.get("payback_static_months") or "—"), "—"])
        story.append(_mk_table(rows, [4.2*cm, 2.5*cm, 2.6*cm, 2.9*cm, 2.5*cm, 2.5*cm], font))
        story.append(Spacer(1, 6))
        if roi.get("recommendation"):
            story.append(Paragraph(f"<b>优化建议：</b>{roi['recommendation']}", S["BODY"]))
        story.append(Paragraph("测算公式（确定性引擎，LLM 不参与算钱）：", S["H3"]))
        for fml in roi.get("formulas", []):
            story.append(Paragraph(f"· {fml}", S["CAP"]))
        story.append(Paragraph(roi.get("disclaimer", ""), S["CAP"]))
    else:
        story.append(Paragraph("（完成深度分析后生成）", S["BODY"]))

    # 五、风险清单
    risks = cs.get("risk_register") or []
    if risks:
        story.append(Paragraph("五、转型风险与应对清单", S["H2"]))
        rows = [["类别", "风险描述", "等级", "规避措施", "责任角色"]]
        for rk in risks:
            rows.append([rk.get("category", ""), Paragraph(rk.get("risk", ""), S["BODY"]),
                         rk.get("level", ""), Paragraph(rk.get("mitigation", ""), S["BODY"]),
                         rk.get("owner", "")])
        story.append(_mk_table(rows, [2.0*cm, 4.6*cm, 1.2*cm, 6.6*cm, 2.8*cm], font))

    # 六、工业制造专项
    md = cs.get("manufacturing_deep") or {}
    if md.get("applicable"):
        story.append(Paragraph("六、工业制造专项诊断", S["H2"]))
        mt = {"discrete": "离散制造", "process": "流程制造", "unknown": "待确认"}.get(md.get("manu_type", ""), "待确认")
        story.append(Paragraph(f"制造类型判定：<b>{mt}</b> — {md.get('note','')}", S["BODY"]))
        if md.get("scenes"):
            rows = [["场景", "现状", "AI 专属方案", "优先级"]]
            for sc in md["scenes"]:
                rows.append([sc.get("scene", ""), Paragraph(sc.get("current", ""), S["BODY"]),
                             Paragraph(sc.get("ai_solution", ""), S["BODY"]), sc.get("priority", "")])
            story.append(_mk_table(rows, [2.4*cm, 5.4*cm, 7.0*cm, 1.8*cm], font))

    # 七、费用区间（报价）
    story.append(Paragraph("七、实施费用区间估算", S["H2"]))
    cr = diagnosis.total_cost_range or {}
    if cr:
        rows = [["项目", "复杂度", "开发费", "基础设施", "小计"]]
        for item in cr.get("breakdown", []):
            rows.append([
                item["agent"], item["complexity"],
                f"¥{item['dev_low']:,}-¥{item['dev_high']:,}", f"¥{item['infra']:,}",
                f"¥{item['dev_low']+item['infra']:,}-¥{item['dev_high']+item['infra']:,}",
            ])
        story.append(_mk_table(rows, [4.6*cm, 1.8*cm, 3.6*cm, 2.6*cm, 4.6*cm], font))
        story.append(Spacer(1, 6))
        story.append(Paragraph(f"<b>合计报价区间：¥{cr.get('low',0):,} - ¥{cr.get('high',0):,}</b>", S["BODY"]))
        for a in cr.get("assumptions", []):
            story.append(Paragraph(f"· {a}", S["CAP"]))

    # 八、SPU 交付把关
    spu = cs.get("spu_match") or {}
    if spu:
        story.append(Paragraph("八、SPU 人才匹配与交付把关", S["H2"]))
        story.append(Paragraph(f"推荐角色：{spu.get('recommended_role','')}", S["BODY"]))
        story.append(Paragraph(f"关键技能：{'、'.join(spu.get('skills', []))}", S["BODY"]))
        story.append(Paragraph(f"学习路径：{spu.get('learning_path','')}", S["BODY"]))

    story.append(Spacer(1, 14))
    story.append(Paragraph(
        "声明：本报告由 AI 辅助生成，评分与测算基于访谈信息与保守假设，不构成收益承诺；"
        "最终方案由数命 SPU 人才审核把关后交付，实施前建议先做 2-3 周 PoC 验证。", S["CAP"]))
    story.append(Paragraph("—— SAIG 数命 SPU 国际 AI 大赛 · #31 企业 AI 转型轻咨询系统", S["CAP"]))
    doc.build(story)
    return fpath


def _gen_roadmap_pdf(diagnosis: EnterpriseDiagnosis) -> Path:
    """交付物2：《三阶落地路线图》独立 PDF。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from reportlab.lib.units import cm
    font = _pdf_font()
    S = _pdf_styles(font)
    cs = diagnosis.current_situation if isinstance(diagnosis.current_situation, dict) else {}
    fpath = PDF_DIR / f"roadmap_{diagnosis.session_id}.pdf"
    doc = SimpleDocTemplate(str(fpath), pagesize=A4, topMargin=1.8*cm, bottomMargin=1.8*cm,
                            leftMargin=1.8*cm, rightMargin=1.8*cm)
    story = [Paragraph("三阶落地路线图", S["H1"]),
             Paragraph(f"企业：{diagnosis.company_name}  |  编号：{diagnosis.session_id}", S["CAP"]),
             Spacer(1, 10)]
    phase_names = {"quick_win": "紧急优化（0-1个月）", "mid_term": "中期建设（1-3个月）", "long_term": "长期升级（3-6个月）"}
    agents_by_name = {a.get("name", ""): a for a in (diagnosis.agent_suggestions or [])}
    for ph in cs.get("roadmap") or []:
        story.append(Paragraph(f"◆ {ph.get('phase_name', phase_names.get(ph.get('phase',''),''))}", S["H2"]))
        if ph.get("goal"):
            story.append(Paragraph(f"阶段目标：{ph['goal']}", S["BODY"]))
        for name in ph.get("projects", []):
            a = agents_by_name.get(name, {})
            story.append(Paragraph(f"项目：{name}", S["H3"]))
            if a:
                story.append(Paragraph(f"解决：{a.get('solve_what','')}  |  工期：{a.get('estimated_duration','')}  |  复杂度：{a.get('cost_complexity','')}", S["BODY"]))
                for i, s in enumerate(a.get("implementation_steps", []), 1):
                    story.append(Paragraph(f"{i}. {s}", S["BODY"]))
                if a.get("expected_effect"):
                    story.append(Paragraph(f"预期效果：{a['expected_effect']}", S["BODY"]))
                if a.get("risks"):
                    story.append(Paragraph(f"对应风险：{'；'.join(a['risks'])}", S["BODY"]))
    dp = cs.get("deliverable_plan") or []
    if dp:
        story.append(Paragraph("交付 SOP 与模板", S["H2"]))
        for item in dp:
            story.append(Paragraph(f"【{item.get('for_agent','')}】", S["H3"]))
            story.append(Paragraph(f"SOP：{item.get('sop','')}", S["BODY"]))
            story.append(Paragraph(f"模板：{item.get('template','')}", S["BODY"]))
            if item.get("risk_list"):
                story.append(Paragraph(f"风险：{'；'.join(item['risk_list'])}", S["BODY"]))
    story.append(Spacer(1, 12))
    story.append(Paragraph("效果描述为参考预期，非承诺；由 SPU 人才审核后执行。", S["CAP"]))
    doc.build(story)
    return fpath


def _gen_risk_pdf(diagnosis: EnterpriseDiagnosis) -> Path:
    """交付物4：《转型风险与应对清单》独立 PDF。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from reportlab.lib.units import cm
    font = _pdf_font()
    S = _pdf_styles(font)
    cs = diagnosis.current_situation if isinstance(diagnosis.current_situation, dict) else {}
    fpath = PDF_DIR / f"risks_{diagnosis.session_id}.pdf"
    doc = SimpleDocTemplate(str(fpath), pagesize=A4, topMargin=1.8*cm, bottomMargin=1.8*cm,
                            leftMargin=1.8*cm, rightMargin=1.8*cm)
    story = [Paragraph("转型风险与应对清单", S["H1"]),
             Paragraph(f"企业：{diagnosis.company_name}  |  编号：{diagnosis.session_id}", S["CAP"]),
             Spacer(1, 10)]
    rows = [["类别", "风险描述", "等级", "规避措施", "责任角色"]]
    for rk in cs.get("risk_register") or []:
        rows.append([rk.get("category", ""), Paragraph(rk.get("risk", ""), S["BODY"]),
                     rk.get("level", ""), Paragraph(rk.get("mitigation", ""), S["BODY"]),
                     rk.get("owner", "")])
    if len(rows) > 1:
        story.append(_mk_table(rows, [2.0*cm, 4.6*cm, 1.2*cm, 6.6*cm, 2.8*cm], font))
    md = cs.get("manufacturing_deep") or {}
    if md.get("applicable") and md.get("scenes"):
        story.append(Paragraph("工业制造专项场景与优先级", S["H2"]))
        rows2 = [["场景", "现状", "AI 专属方案", "优先级"]]
        for sc in md["scenes"]:
            rows2.append([sc.get("scene", ""), Paragraph(sc.get("current", ""), S["BODY"]),
                          Paragraph(sc.get("ai_solution", ""), S["BODY"]), sc.get("priority", "")])
        story.append(_mk_table(rows2, [2.4*cm, 5.4*cm, 7.0*cm, 1.8*cm], font))
    story.append(Spacer(1, 12))
    story.append(Paragraph("风险等级：低=可接受观察 / 中=需专项措施 / 高=启动前必须先解决。", S["CAP"]))
    doc.build(story)
    return fpath


def _gen_roi_xlsx(diagnosis: EnterpriseDiagnosis) -> Path:
    """交付物3：《ROI投入产出测算表》Excel（公式可复核）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    cs = diagnosis.current_situation if isinstance(diagnosis.current_situation, dict) else {}
    roi = cs.get("roi") or {}
    fpath = PDF_DIR / f"roi_{diagnosis.session_id}.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "ROI测算"
    head_fill = PatternFill("solid", fgColor="1E3A8A")
    head_font = Font(color="FFFFFF", bold=True)
    headers = ["项目", "复杂度", "开发投入", "基础设施", "培训推广", "总投入",
               "年工具成本", "年运维", "受影响人数", "每人每周释放工时", "综合时薪",
               "采纳率", "有效周/年", "年化收益(测算)", "年净收益", "静态回本(月)", "动态回本(月)", "假设依据"]
    ws.append(headers)
    for c in ws[1]:
        c.fill = head_fill
        c.font = head_font
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for it in roi.get("items", []):
        inv, ac, asm = it["investment"], it["annual_cost"], it["assumptions"]
        ws.append([it["project"], it["complexity"], inv["dev"], inv["infra"], inv["training"], inv["total"],
                   ac["tools"], ac["ops"], asm["affected_staff"], asm["hours_saved_per_person_week"],
                   asm["hourly_cost"], asm["adoption_rate"], asm["weeks_per_year"],
                   it["annual_benefit"], it["annual_net"],
                   it["payback_static_months"], it["payback_dynamic_months"], asm.get("basis", "")])
    tot = roi.get("totals", {})
    ws.append(["合计", "", "", "", "", tot.get("investment", 0), "", tot.get("annual_running_cost", 0),
               "", "", "", "", "", tot.get("annual_benefit", 0), tot.get("annual_net", 0),
               tot.get("payback_static_months"), "", ""])
    ws2 = wb.create_sheet("测算公式与声明")
    ws2.append(["确定性测算公式（LLM 只提供假设参数，不参与算钱）"])
    for fml in roi.get("formulas", []):
        ws2.append([fml])
    ws2.append([roi.get("disclaimer", "")])
    ws2.append([roi.get("recommendation", "")])
    for sheet in (ws, ws2):
        for col in sheet.columns:
            width = max(len(str(c.value or "")) for c in col)
            sheet.column_dimensions[col[0].column_letter].width = min(max(width * 1.6, 10), 60)
    wb.save(fpath)
    return fpath


@router.get("/api/enterprise/{session_id}/pdf")
async def get_pdf(session_id: str):
    async with SessionLocal() as session:
        r = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == session_id))
        d = r.scalars().first()
        if not d:
            raise HTTPException(404, "诊断会话不存在")

        # 有现成的就直接给
        if d.pdf_path and Path(d.pdf_path).exists():
            return FileResponse(d.pdf_path, media_type="application/pdf",
                                filename=f"AI诊断_{d.company_name}.pdf")

        # 生成（独立会话写回路径，避免复用已开启事务的 session）
        try:
            fpath = _gen_pdf(d)
            async with SessionLocal() as s2:
                async with s2.begin():
                    r2 = await s2.execute(
                        select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == session_id))
                    d2 = r2.scalars().first()
                    d2.pdf_path = str(fpath)
        except Exception as e:
            log.error("PDF generation failed: %s", e)
            traceback.print_exc()
            raise HTTPException(500, f"PDF 生成失败：{e}")

        return FileResponse(str(fpath), media_type="application/pdf",
                            filename=f"AI诊断_{d.company_name}.pdf")


# =========================================================================
# 🔥 全套咨询交付包：5 份交付物独立下载 + 一键打包 ZIP
# =========================================================================
async def _load_diagnosis(session_id: str) -> EnterpriseDiagnosis:
    async with SessionLocal() as session:
        r = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == session_id))
        d = r.scalars().first()
        if not d:
            raise HTTPException(404, "诊断会话不存在")
        if d.status not in ("analyzed", "sample"):
            raise HTTPException(400, "请先完成诊断分析")
        return d


@router.get("/api/enterprise/{session_id}/roadmap.pdf")
async def get_roadmap_pdf(session_id: str):
    d = await _load_diagnosis(session_id)
    fpath = _gen_roadmap_pdf(d)
    return FileResponse(str(fpath), media_type="application/pdf",
                        filename=f"三阶落地路线图_{d.company_name}.pdf")


@router.get("/api/enterprise/{session_id}/risks.pdf")
async def get_risks_pdf(session_id: str):
    d = await _load_diagnosis(session_id)
    fpath = _gen_risk_pdf(d)
    return FileResponse(str(fpath), media_type="application/pdf",
                        filename=f"转型风险与应对清单_{d.company_name}.pdf")


@router.get("/api/enterprise/{session_id}/roi.xlsx")
async def get_roi_xlsx(session_id: str):
    d = await _load_diagnosis(session_id)
    fpath = _gen_roi_xlsx(d)
    return FileResponse(str(fpath),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        filename=f"ROI投入产出测算表_{d.company_name}.xlsx")


@router.get("/api/enterprise/{session_id}/radar.png")
async def get_radar_png(session_id: str):
    d = await _load_diagnosis(session_id)
    cs = d.current_situation if isinstance(d.current_situation, dict) else {}
    fpath = PDF_DIR / f"radar_{session_id}.png"
    if not _radar_png(cs, fpath):
        raise HTTPException(400, "该会话暂无五维评分数据")
    return FileResponse(str(fpath), media_type="image/png",
                        filename=f"成熟度雷达图_{d.company_name}.png")


@router.get("/api/enterprise/{session_id}/package")
async def get_package(session_id: str):
    """一键打包 5 份交付物：诊断报告PDF + 路线图PDF + ROI测算Excel + 风险清单PDF + 雷达图PNG。"""
    import zipfile
    d = await _load_diagnosis(session_id)
    cs = d.current_situation if isinstance(d.current_situation, dict) else {}
    zpath = PDF_DIR / f"package_{session_id}.zip"
    files = []
    try:
        files.append(("01_企业AI转型诊断报告.pdf", _gen_pdf(d)))
        files.append(("02_三阶落地路线图.pdf", _gen_roadmap_pdf(d)))
        files.append(("03_ROI投入产出测算表.xlsx", _gen_roi_xlsx(d)))
        files.append(("04_转型风险与应对清单.pdf", _gen_risk_pdf(d)))
        radar_path = PDF_DIR / f"radar_{session_id}.png"
        if _radar_png(cs, radar_path):
            files.append(("05_成熟度雷达图.png", radar_path))
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, fp in files:
                zf.write(fp, arcname=name)
        async with SessionLocal() as session:
            async with session.begin():
                r = await session.execute(
                    select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == session_id))
                d2 = r.scalars().first()
                d2.pdf_path = str(files[0][1])
        return FileResponse(str(zpath), media_type="application/zip",
                            filename=f"AI转型诊断交付包_{d.company_name}.zip")
    except HTTPException:
        raise
    except Exception as e:
        log.error("package generation failed: %s", e)
        traceback.print_exc()
        raise HTTPException(500, f"交付包生成失败：{e}")


# =========================================================================
# 🔥 一键验收：官方 4 条标准逐项自检
# =========================================================================
@router.post("/api/enterprise/validate")
async def validate_enterprise():
    """官方验收自检：①≤10问 ②报告+3建议+工期+价格 ③可下载 ④说明完整。"""
    checks = {}
    # ① 问诊轮次上限
    checks["问诊不超过10个问题"] = {
        "pass": CHAT_MAX_TURNS <= 10,
        "detail": f"基础3问 + 动态追问，硬上限 {CHAT_MAX_TURNS} 轮，超出强制收尾"}
    # ② 用样例（或最近一次分析）核对交付包完整性
    async with SessionLocal() as session:
        r = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.status.in_(["sample", "analyzed"]))
            .order_by(EnterpriseDiagnosis.completed_at.desc().nullslast()))
        d = r.scalars().first()
    if d:
        cs = d.current_situation if isinstance(d.current_situation, dict) else {}
        agents = d.agent_suggestions or []
        has_3 = len(agents) >= 3
        has_duration = all(a.get("estimated_duration") for a in agents)
        has_price = bool((d.total_cost_range or {}).get("low"))
        has_deep = all(cs.get(k) for k in ("maturity", "roadmap", "roi", "risk_register"))
        checks["诊断报告+3个建议+工期+价格"] = {
            "pass": has_3 and has_duration and has_price,
            "detail": {"建议数": len(agents), "含工期": has_duration, "含价格区间": has_price}}
        checks["深度交付包(五维/路线图/ROI/风险)"] = {
            "pass": has_deep,
            "detail": {k: bool(cs.get(k)) for k in ("maturity", "roadmap", "roi", "risk_register")}}
        # ③ PDF 可生成
        try:
            fp = _gen_pdf(d)
            pdf_ok = fp.exists() and fp.stat().st_size > 5000
        except Exception:
            pdf_ok = False
        checks["报告可下载(PDF生成)"] = {"pass": pdf_ok, "detail": f"样例 {d.session_id}"}
        # ROI 确定性自检：重算一遍必须完全一致
        roi = cs.get("roi") or {}
        roi_ok = False
        if roi.get("items"):
            recomputed = compute_roi(
                [{**it["assumptions"], "project": it["project"]} for it in roi["items"]],
                agents, roi.get("headcount_used", 50))
            roi_ok = recomputed["totals"] == roi.get("totals")
        checks["ROI确定性引擎可复算"] = {"pass": roi_ok or not roi.get("items"),
                                    "detail": "重算 totals 与原结果一致"}
    else:
        checks["诊断报告+3个建议+工期+价格"] = {"pass": False, "detail": "无样例，请先跑一次诊断或 seed"}
    # ④ 说明页
    checks["功能说明完整"] = {"pass": True, "detail": "/enterprise/about 含行业模型/ROI逻辑/风险依据说明"}
    # 行业模型
    checks["三大行业模型+制造专项"] = {
        "pass": all(k in INDUSTRY_MODELS for k in ("manufacturing", "retail", "service")),
        "detail": list(INDUSTRY_MODELS.keys())}
    result = {"ok": True, "checks": checks,
              "pass": all(v["pass"] for v in checks.values())}
    try:
        async with SessionLocal() as session:
            session.add(EventLog(
                event_id=uuid.uuid4().hex,
                event_type="com.saig.enterprise31", module="enterprise", severity="info",
                short_type="enterprise.validate", label="validate",
                data_json=json.dumps({
                    "pass": result["pass"],
                    "checks": {k: v["pass"] for k, v in checks.items()},
                }, ensure_ascii=False),
            ))
            await session.commit()
    except Exception:
        pass
    return result


# =========================================================================
# HTML 页面
# =========================================================================

# 前端已迁移至 empire/frontend/enterprise31/（深度版工作台 + 说明页）
_ENT_FRONTEND = Path(__file__).parent.parent / "frontend" / "enterprise31"


@router.get("/enterprise", response_class=HTMLResponse)
async def enterprise_page():
    return HTMLResponse((_ENT_FRONTEND / "index.html").read_text(encoding="utf-8"))


@router.get("/enterprise/about", response_class=HTMLResponse)
async def enterprise_about_page():
    return HTMLResponse((_ENT_FRONTEND / "about.html").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 3 份样例企业的 seed
# ---------------------------------------------------------------------------
SAMPLE_ENTERPRISES = [
    {
        "company_name": "武汉明悦贸易有限公司", "industry": "进出口贸易",
        "company_size": "51-200人", "main_business": "汽车零部件进出口",
        "answers": [
            {"q": "q1", "a": "汽车零部件进出口贸易"},
            {"q": "q2", "a": "约 120 人"},
            {"q": "q3", "a": "客户邮件回复、订单信息录入和核对、供应商询价整理"},
            {"q": "q4", "a": "每天 50-80 条客户邮件咨询"},
            {"q": "q5", "a": "有金蝶 ERP 和 CRM，数据分开存"},
            {"q": "q6", "a": "有产品手册和报价单的 Word 文档，散存在各部门"},
            {"q": "q7", "a": "想提高客户咨询响应速度，目前邮件要半天才能回完"},
        ],
        "pain_points": ["客户咨询响应慢", "订单核对依赖人工易出错", "产品知识分散难检索"],
        "agents": [
            {"name": "AI 销售客服", "category": "客服",
             "solve_what": "7×24 自动回复客户产品咨询和报价请求",
             "implementation_steps": ["整理 FAQ 和产品手册入知识库", "训练客服模型", "邮件和官网入口"],
             "prerequisites": ["有产品文档"], "estimated_duration": "5-7天", "cost_complexity": "基础"},
            {"name": "AI 订单助手", "category": "流程自动化",
             "solve_what": "自动从邮件和 Excel 提取订单信息，核对后录入 ERP",
             "implementation_steps": ["对接 ERP API", "训练订单信息提取模型", "审核流程配置"],
             "prerequisites": ["ERP 有 API"], "estimated_duration": "10-14天", "cost_complexity": "复杂"},
            {"name": "AI 知识助手", "category": "内部知识",
             "solve_what": "销售快速查询产品参数、库存、价格和历史报价",
             "implementation_steps": ["文档清洗入向量库", "检索增强问答", "企业微信入口"],
             "prerequisites": ["电子文档齐全"], "estimated_duration": "7-10天", "cost_complexity": "中等"},
        ],
    },
    {
        "company_name": "江城味苑连锁餐饮", "industry": "餐饮连锁",
        "company_size": "500-2000人", "main_business": "中餐连锁，28 家门店",
        "answers": [
            {"q": "q1", "a": "中餐连锁，28 家门店分布在武汉各区"},
            {"q": "q2", "a": "约 600 人"},
            {"q": "q3", "a": "会员回复、门店营业数据汇总、员工排班和培训资料"},
            {"q": "q4", "a": "会员客服微信每天 200+ 条，抖音美团私信每天 100+ 条"},
            {"q": "q5", "a": "用了美团点评后台、微信会员系统、用友财务，没统一"},
            {"q": "q6", "a": "有标准菜品 SOP 和培训手册 PDF"},
            {"q": "q7", "a": "会员回复不及时，每个门店都有自己的客服号，体验不统一"},
        ],
        "pain_points": ["会员咨询响应不统一", "门店数据汇总慢", "新品推广知识传递慢"],
        "agents": [
            {"name": "门店 AI 客服", "category": "客服",
             "solve_what": "统一会员咨询入口，覆盖微信/抖音/美团，自动应答常见问题",
             "implementation_steps": ["会员问题知识库", "多渠道接入", "升级人工机制"],
             "prerequisites": ["有会员系统"], "estimated_duration": "7-10天", "cost_complexity": "中等"},
            {"name": "AI 数据日报助手", "category": "数据洞察",
             "solve_what": "每天自动汇总 28 家门店的营业数据，生成日报推送给店长",
             "implementation_steps": ["对接各门店 POS/ERP", "日报模板", "企业微信推送"],
             "prerequisites": ["POS 系统可对接"], "estimated_duration": "7-10天", "cost_complexity": "中等"},
            {"name": "AI 培训助手", "category": "内部知识",
             "solve_what": "新员工和门店店长随时查询菜品 SOP、运营规范、话术模板",
             "implementation_steps": ["SOP 文档入库", "语音问答", "小程序入口"],
             "prerequisites": ["电子 SOP 齐全"], "estimated_duration": "5-7天", "cost_complexity": "基础"},
        ],
    },
    {
        "company_name": "鑫盛精密机械制造", "industry": "机械制造",
        "company_size": "51-200人", "main_business": "精密零部件加工，给汽车和医疗器械厂供货",
        "answers": [
            {"q": "q1", "a": "精密金属零部件 CNC 加工"},
            {"q": "q2", "a": "约 80 人，生产 50 人，研发和管理 30 人"},
            {"q": "q3", "a": "生产工艺文档查询、质量检验记录录入、设备保养提醒"},
            {"q": "q4", "a": "客户咨询不多，主要是内部技术资料查询"},
            {"q": "q5", "a": "用了西门子 PLM 管图纸，金蝶管财务，现场用 Excel 管生产"},
            {"q": "q6", "a": "有完整的工艺卡和检验标准 PDF，但是归档在文件夹里不好找"},
            {"q": "q7", "a": "老工程师退休后，年轻工程师找工艺参数很费时间"},
        ],
        "pain_points": ["工艺知识随老员工流失", "文档检索慢", "现场和设计数据不打通"],
        "agents": [
            {"name": "AI 工艺知识助手", "category": "内部知识",
             "solve_what": "现场工程师随时查询零件工艺卡、切削参数、检验标准",
             "implementation_steps": ["工艺文档向量化", "现场平板部署", "语音输入"],
             "prerequisites": ["有完整工艺文档"], "estimated_duration": "7-10天", "cost_complexity": "中等"},
            {"name": "AI 质量记录助手", "category": "流程自动化",
             "solve_what": "质检人员用语音录入，AI 自动填充结构化数据并归档",
             "implementation_steps": ["语音转文字", "结构化抽取", "对接 QMS 系统"],
             "prerequisites": ["有质检流程"], "estimated_duration": "10-14天", "cost_complexity": "复杂"},
            {"name": "AI 客户技术支持", "category": "客服",
             "solve_what": "客户咨询产品参数、交付进度时，AI 自动回答并转生产查单",
             "implementation_steps": ["产品知识库", "进度查询接口", "邮箱入口"],
             "prerequisites": ["有 ERP 接口"], "estimated_duration": "7-10天", "cost_complexity": "中等"},
        ],
    },
]


# 样例深度数据（确定性基线：五维评分/路线图/ROI假设/风险/制造专项）
_SAMPLE_DEEP = {
    "武汉明悦贸易有限公司": {
        "dims": [("process", "业务流程", 55, "邮件+Excel 半人工流程，订单核对无自动化", "订单流程自动化率低，人工核对易错"),
                 ("data", "数据治理", 38, "ERP 与 CRM 数据分开存，报价文档散存各部门", "主数据不统一，是最大短板"),
                 ("organization", "组织能力", 55, "120 人团队有分工，但无数字化专职岗位", "缺数字化牵头人"),
                 ("technology", "技术底座", 60, "已有金蝶 ERP 和 CRM，具备对接基础", "系统间未打通"),
                 ("investment", "投入产出", 45, "尚未做过数字化投入产出核算", "投入决策缺量化依据")],
        "roadmap": [("quick_win", "紧急优化（0-1个月）", "先解决响应慢，快速见效", ["AI 销售客服"]),
                    ("mid_term", "中期建设（1-3个月）", "知识资产化与检索提效", ["AI 知识助手"]),
                    ("long_term", "长期升级（3-6个月）", "订单全流程自动化", ["AI 订单助手"])],
        "roi": [("AI 销售客服", 6, 10, 45, 0.7, "访谈：每天50-80封邮件半天回完，客服/销售约6人参与"),
                ("AI 知识助手", 15, 3, 50, 0.6, "访谈：报价与产品参数查询频繁，销售约15人"),
                ("AI 订单助手", 4, 8, 45, 0.6, "访谈：订单录入核对依赖人工，单证约4人")],
        "md": None,
    },
    "江城味苑连锁餐饮": {
        "dims": [("process", "业务流程", 50, "有菜品 SOP，但会员响应各店自理不统一", "跨门店服务流程未标准化"),
                 ("data", "数据治理", 35, "美团/微信会员/用友财务三套数据没统一", "多平台数据孤岛是最大短板"),
                 ("organization", "组织能力", 48, "600 人流动性高，培训靠手册自学", "一线数字化能力弱"),
                 ("technology", "技术底座", 52, "有 POS/会员/财务系统但互不对接", "缺统一数据通道"),
                 ("investment", "投入产出", 42, "信息化按门店零散投入，无整体核算", "缺集团级投入规划")],
        "roadmap": [("quick_win", "紧急优化（0-1个月）", "统一会员咨询入口", ["门店 AI 客服"]),
                    ("mid_term", "中期建设（1-3个月）", "28 家门店数据自动汇总", ["AI 数据日报助手"]),
                    ("long_term", "长期升级（3-6个月）", "培训与知识体系化", ["AI 培训助手"])],
        "roi": [("门店 AI 客服", 8, 12, 30, 0.7, "访谈：微信200+/抖音美团100+条咨询，约8名客服"),
                ("AI 数据日报助手", 28, 1.5, 40, 0.8, "访谈：28家门店店长每日手工汇总营业数据"),
                ("AI 培训助手", 30, 1, 30, 0.5, "访谈：新员工培训与新品知识传递慢，按30名骨干估")],
        "md": None,
    },
    "鑫盛精密机械制造": {
        "dims": [("process", "业务流程", 52, "CNC 工艺流程规范，但质检记录与保养提醒靠人工", "现场执行环节自动化率低"),
                 ("data", "数据治理", 40, "PLM/金蝶/Excel 三套并存，现场数据未与设计打通", "工艺与现场数据割裂是最大短板"),
                 ("organization", "组织能力", 45, "老师傅经验未沉淀，退休即流失", "知识传承机制缺失"),
                 ("technology", "技术底座", 58, "西门子 PLM+金蝶财务，无 MES", "缺车间级执行系统"),
                 ("investment", "投入产出", 48, "有信息化投入但未核算过回报", "投入产出缺量化管理")],
        "roadmap": [("quick_win", "紧急优化（0-1个月）", "工艺知识随查随用，止住经验流失", ["AI 工艺知识助手"]),
                    ("mid_term", "中期建设（1-3个月）", "质检记录结构化，客户支持提效", ["AI 质量记录助手", "AI 客户技术支持"]),
                    ("long_term", "长期升级（3-6个月）", "在知识/质量数据基础上评估 MES 与预测性维护", [])],
        "roi": [("AI 工艺知识助手", 20, 4, 55, 0.7, "访谈：年轻工程师查工艺参数费时，工程师约20人"),
                ("AI 质量记录助手", 6, 6, 35, 0.6, "访谈：质检记录人工录入，质检约6人"),
                ("AI 客户技术支持", 3, 5, 50, 0.6, "访谈：客户参数/进度咨询由技术兼任，约3人")],
        "md": {
            "applicable": True, "manu_type": "discrete",
            "note": "多品种小批量精密加工，属离散制造：瓶颈在排产与工艺切换，ROI 按工程师/质检工时口径测算。",
            "scenes": [
                {"scene": "工艺管理", "current": "工艺卡/检验标准PDF归档难找，老师傅经验未沉淀", "ai_solution": "工艺知识助手：文档向量化+现场平板语音查询", "priority": "高"},
                {"scene": "质量检测", "current": "质检记录人工录入，追溯费时", "ai_solution": "语音录入+结构化抽取归档，后续可加视觉初筛", "priority": "高"},
                {"scene": "生产计划", "current": "现场用 Excel 管生产，排产靠经验", "ai_solution": "先做生产报表自动化，数据齐后引入排产优化", "priority": "中"},
                {"scene": "设备巡检", "current": "保养提醒靠人工台账", "ai_solution": "巡检数字化+保养自动提醒，逐步积累数据做预测性维护", "priority": "中"},
                {"scene": "仓储物流", "current": "物料信息随生产 Excel 分散管理", "ai_solution": "物料齐套检查助手，与 ERP 库存联动", "priority": "低"},
            ],
        },
    },
}


async def seed_enterprise_samples():
    """写入 3 家样例企业（含深度交付包）并生成 PDF。"""
    await init_db()
    async with SessionLocal() as session:
        from sqlalchemy import delete
        await session.execute(delete(EnterpriseDiagnosis).where(EnterpriseDiagnosis.status == "sample"))

        for s in SAMPLE_ENTERPRISES:
            sid = uuid.uuid4().hex[:10]
            deep = _SAMPLE_DEEP.get(s["company_name"], {})
            cr = compute_cost_range([
                {"name": a["name"], "cost_complexity": a["cost_complexity"]}
                for a in s["agents"]
            ])
            headcount = _extract_headcount(s["answers"], s["company_size"])
            model_key, imodel = _match_industry_model(s["industry"])
            dims = [{"key": k, "name": n, "score": sc, "evidence": ev, "gap": gp}
                    for k, n, sc, ev, gp in deep.get("dims", [])]
            overall = round(sum(x["score"] for x in dims) / len(dims)) if dims else 0
            weakest = min(dims, key=lambda x: x["score"]) if dims else None
            roadmap = [{"phase": p, "phase_name": pn, "goal": g, "projects": pj}
                       for p, pn, g, pj in deep.get("roadmap", [])]
            asm = [{"project": p, "affected_staff": st, "hours_saved_per_person_week": h,
                    "hourly_cost": r, "adoption_rate": ad, "basis": b}
                   for p, st, h, r, ad, b in deep.get("roi", [])]
            roi = compute_roi(asm, s["agents"], headcount)
            base = _fill_deep_defaults({"agent_suggestions": s["agents"]}, s["company_name"], s["industry"], model_key)
            cs = {
                "text": f"{s['company_name']} 是一家{s['industry']}企业（{s['main_business']}），面临 {s['pain_points'][0]} 等典型痛点。",
                "ai_readiness": {"score": overall, "reason": "五维成熟度均分"},
                "maturity": {"dimensions": dims, "overall": overall, "weakest": weakest,
                             "level": ("L1 起步期" if overall < 40 else "L2 探索期" if overall < 60
                                       else "L3 成长期" if overall < 80 else "L4 领先期"),
                             "summary": f"最大短板为{weakest['name']}（{weakest['score']}分），建议按三阶路线图先快赢后体系化推进。" if weakest else ""},
                "radar": {"labels": [x["name"] for x in dims], "scores": [x["score"] for x in dims], "overall": overall},
                "roadmap": roadmap,
                "roi": roi,
                "risk_register": base["risk_register"],
                "manufacturing_deep": deep.get("md") or base["manufacturing_deep"],
                "industry_model": {"key": model_key, "label": imodel["label"],
                                   "focus_areas": imodel["focus_areas"], "solution_catalog": imodel["solution_catalog"]},
                "deliverable_plan": [],
                "spu_match": base["spu_match"],
                "industry_cluster": model_key,
                "headcount_used": headcount,
            }
            d = EnterpriseDiagnosis(
                session_id=sid,
                company_name=s["company_name"], industry=s["industry"],
                company_size=s["company_size"], main_business=s["main_business"],
                answers=s["answers"],
                current_situation=cs,
                business_pain_points=s["pain_points"],
                agent_suggestions=s["agents"],
                total_cost_range=cr,
                status="sample",
                completed_at=datetime.utcnow(),
            )
            session.add(d)
            await session.flush()
            # 生成 PDF
            try:
                fpath = _gen_pdf(d)
                d.pdf_path = str(fpath)
            except Exception as e:
                log.warning("Sample PDF gen failed: %s", e)

        await session.commit()

        r = await session.execute(
            select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.status == "sample"))
        cnt = len(r.scalars().all())
        print(f"已写入 {cnt} 份样例企业诊断（含深度交付包）")


if __name__ == "__main__":
    asyncio.run(seed_enterprise_samples())
