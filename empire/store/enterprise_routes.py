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
from pydantic import BaseModel, Field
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
# LLM 分析 Prompt — 红线：绝对不承诺收益
# =========================================================================
ANALYZE_SYSTEM = """你是企业 AI 转型顾问，基于最多 10 个问题的对话记录，输出一份可执行的 AI 诊断方案。

红线（绝对不能碰）：
- 严禁出现"预计增收 X 万"、"投资回报率"、"节省 X% 成本"、"提升 X% 效率"这类对收益/效果的承诺数字。
- 严禁保证任何商业结果，只能说"XX 岗位的工作时间可从 X 小时缩短到约 X 小时"这类基于时间的客观描述。

输出格式（必须是合法 JSON，外层一个 object）：
{
  "current_situation": "企业现状分析（2-3 句，根据对话内容）",
  "business_pain_points": ["痛点1", "痛点2", "痛点3"],
  "ai_readiness": {
    "score": 50-80 的整数,
    "reason": "评分依据"
  },
  "agent_suggestions": [
    {
      "name": "智能体名称（短，比如 AI 客服、AI 订单助手）",
      "category": "客服/内部知识/流程自动化/数据洞察/其他",
      "solve_what": "解决什么具体问题（1 句）",
      "implementation_steps": ["步骤1", "步骤2", "步骤3"],
      "prerequisites": ["前置条件1（如有）"],
      "estimated_duration": "5-14 天，用 '5-7天' 这种格式",
      "cost_complexity": "基础/中等/复杂 三档之一"
    }
  ]
}

三个智能体建议要覆盖不同类型：比如一个客服、一个内部知识、一个流程自动化。"""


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
# 会话状态机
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

    return {
        "session_id": session_id,
        "total_questions": len(BASE_QUESTIONS),
        "current_question": BASE_QUESTIONS[0],
        "progress": 0,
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
    prompt = f"""企业信息：
- 名称：{d.company_name}
- 行业：{d.industry}
- 规模：{d.company_size}
- 主要业务：{d.main_business}

对话记录（共 {len(answers)} 个问题）：
{qa_text}

请按系统提示的 JSON 格式输出完整诊断方案。"""

    result = await chat_json([
        {"role": "system", "content": ANALYZE_SYSTEM},
        {"role": "user", "content": prompt},
    ])

    if not result or not result.get("agent_suggestions"):
        log.warning("LLM analyze failed — using template fallback")
        result = _template_diagnosis(d.company_name, d.industry)

    # 成本估算
    costs = result.get("agent_suggestions", [])
    cost_range = compute_cost_range([
        {"name": a["name"], "cost_complexity": a.get("cost_complexity", "基础")}
        for a in costs
    ])

    async with SessionLocal() as session:
        async with session.begin():
            r2 = await session.execute(
                select(EnterpriseDiagnosis).where(EnterpriseDiagnosis.session_id == session_id))
            d2 = r2.scalars().first()
            d2.current_situation = {"text": result.get("current_situation", "")}
            d2.business_pain_points = result.get("business_pain_points", [])
            d2.agent_suggestions = result.get("agent_suggestions", [])
            d2.total_cost_range = cost_range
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
        "current_situation": result.get("current_situation", ""),
        "pain_points": result.get("business_pain_points", []),
        "ai_readiness": result.get("ai_readiness", {}),
        "agent_suggestions": result.get("agent_suggestions", []),
        "cost_range": cost_range,
        "total_agents": len(result.get("agent_suggestions", [])),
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
    }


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

    return {
        "session_id": d.session_id,
        "company_name": d.company_name,
        "industry": d.industry,
        "status": d.status,
        "answers_count": len(d.answers or []),
        "current_situation": d.current_situation,
        "pain_points": d.business_pain_points,
        "agent_suggestions": d.agent_suggestions,
        "cost_range": d.total_cost_range,
        "pdf_path": d.pdf_path,
    }


# =========================================================================
# PDF 报告生成
# =========================================================================
PDF_DIR = Path(r"d:\work\硚口经信局\sell-everything\data\reports")
PDF_DIR.mkdir(parents=True, exist_ok=True)

CJK_FONT = "C:/Windows/Fonts/msyh.ttc"


def _gen_pdf(diagnosis: EnterpriseDiagnosis) -> Path:
    """生成企业诊断 PDF 报告，返回文件路径。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    try:
        pdfmetrics.registerFont(TTFont("msyh", CJK_FONT))
        font = "msyh"
    except Exception:
        font = "Helvetica"

    fname = f"diagnosis_{diagnosis.session_id}.pdf"
    fpath = PDF_DIR / fname
    doc = SimpleDocTemplate(str(fpath), pagesize=A4, topMargin=2*cm, bottomMargin=2*cm,
                            leftMargin=2*cm, rightMargin=2*cm)

    styles = getSampleStyleSheet()
    H1 = ParagraphStyle("H1", parent=styles["Heading1"], fontName=font, fontSize=20,
                        leading=28, spaceAfter=12, textColor=colors.HexColor("#1a1a1a"))
    H2 = ParagraphStyle("H2", parent=styles["Heading2"], fontName=font, fontSize=14,
                        leading=20, spaceBefore=14, spaceAfter=8, textColor=colors.HexColor("#c0392b"))
    BODY = ParagraphStyle("BODY", parent=styles["BodyText"], fontName=font, fontSize=11,
                          leading=18, spaceAfter=6)
    CAP = ParagraphStyle("CAP", parent=BODY, fontSize=9, textColor=colors.grey)

    story = []

    # 封面标题
    story.append(Paragraph("企业 AI 转型快速诊断报告", H1))
    story.append(Paragraph(f"企业：{diagnosis.company_name}  |  行业：{diagnosis.industry}", BODY))
    story.append(Paragraph(f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}  |  报告编号：{diagnosis.session_id}", CAP))
    story.append(Spacer(1, 16))

    # 1. 企业现状
    story.append(Paragraph("一、企业现状分析", H2))
    cs = diagnosis.current_situation or {}
    situation_text = cs.get("text", "") if isinstance(cs, dict) else str(cs)
    story.append(Paragraph(situation_text or "（根据对话生成）", BODY))

    # 2. 核心痛点
    story.append(Paragraph("二、核心业务痛点", H2))
    pains = diagnosis.business_pain_points or []
    for i, p in enumerate(pains, 1):
        story.append(Paragraph(f"{i}. {p}", BODY))

    # 3. AI 成熟度
    story.append(Paragraph("三、AI 应用成熟度评估", H2))
    readiness = (diagnosis.current_situation or {}).get("ai_readiness", {}) if isinstance(diagnosis.current_situation, dict) else {}
    score_text = readiness.get("reason", "见上方分析") if readiness else "见上方分析"
    story.append(Paragraph(f"综合评估：{score_text}", BODY))

    # 4. 三个智能体建议
    story.append(Paragraph("四、三个落地智能体建议", H2))
    for i, agent in enumerate(diagnosis.agent_suggestions or [], 1):
        story.append(Paragraph(f"建议 {i}：{agent.get('name', '')}（{agent.get('category', '')}）", H2))
        story.append(Paragraph(f"<b>解决的问题：</b>{agent.get('solve_what', '')}", BODY))
        steps = agent.get("implementation_steps", [])
        for s in steps:
            story.append(Paragraph(f"· {s}", BODY))
        prereq = agent.get("prerequisites", [])
        if prereq:
            story.append(Paragraph(f"<b>前置条件：</b>{'、'.join(prereq)}", BODY))
        story.append(Paragraph(
            f"<b>预估工期：</b>{agent.get('estimated_duration', '')}  |  "
            f"<b>复杂度：</b>{agent.get('cost_complexity', '')}", BODY))

    # 5. 费用估算
    story.append(Paragraph("五、费用区间估算", H2))
    cr = diagnosis.total_cost_range or {}
    if cr:
        # 明细表格
        rows = [["智能体", "复杂度", "开发费", "基础设施", "小计"]]
        for item in cr.get("breakdown", []):
            rows.append([
                item["agent"], item["complexity"],
                f"¥{item['dev_low']}-¥{item['dev_high']}",
                f"¥{item['infra']}",
                f"¥{item['dev_low']+item['infra']}-¥{item['dev_high']+item['infra']}",
            ])
        t = Table(rows, colWidths=[5*cm, 2*cm, 3*cm, 3*cm, 4*cm])
        t.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, -1), font),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f4f4f4")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
            ("ALIGN", (2, 1), (-1, -1), "CENTER"),
        ]))
        story.append(t)
        story.append(Spacer(1, 8))
        story.append(Paragraph(f"<b>合计报价区间：¥{cr.get('low', 0):,} - ¥{cr.get('high', 0):,}</b>", BODY))
        story.append(Spacer(1, 8))
        story.append(Paragraph("<b>报价假设：</b>", BODY))
        for a in cr.get("assumptions", []):
            story.append(Paragraph(f"· {a}", BODY))
    else:
        story.append(Paragraph("（报价估算需要先完成分析步骤）", BODY))

    # 6. 风险提示
    story.append(Paragraph("六、风险与前置条件", H2))
    story.append(Paragraph(
        "智能体实施效果受企业现有数字化基础、业务数据质量和团队配合度影响。"
        "建议实施前先做 2-3 周的 PoC 验证，确认可行性后再全面推广。", BODY))
    story.append(Paragraph(
        "本报告中的报价为估算区间，最终合同价将根据实际集成难度和功能范围确定。"
        "报告中不包含对任何收益或效率提升的承诺数字。", BODY))

    story.append(Spacer(1, 24))
    story.append(Paragraph("—— SAIG 数命 SPU 国际 AI 大赛 · #31 企业 AI 转型快速诊断", CAP))

    doc.build(story)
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

        # 生成
        try:
            fpath = _gen_pdf(d)
            async with session.begin():
                d.pdf_path = str(fpath)
        except Exception as e:
            log.error("PDF generation failed: %s", e)
            traceback.print_exc()
            raise HTTPException(500, f"PDF 生成失败：{e}")

        return FileResponse(str(fpath), media_type="application/pdf",
                            filename=f"AI诊断_{d.company_name}.pdf")


# =========================================================================
# HTML 页面
# =========================================================================

ENTERPRISE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>企业 AI 转型快速诊断</title>
<style>
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
         max-width: 720px; margin: 40px auto; padding: 0 20px; color: #222; }
  h1 { font-size: 22px; }
  .sub { color: #888; margin-bottom: 24px; }
  .step { background: #f4f6f7; padding: 20px; border-radius: 10px; margin-bottom: 16px; }
  .step h3 { margin: 0 0 10px 0; font-size: 16px; }
  input, textarea { width: 100%; padding: 10px; border: 1px solid #ddd;
                    border-radius: 8px; font-size: 15px; box-sizing: border-box; }
  textarea { min-height: 70px; resize: vertical; }
  button { padding: 10px 20px; background: #2980b9; color: white; border: none;
           border-radius: 8px; font-size: 15px; cursor: pointer; margin-top: 10px; }
  button:disabled { background: #aaa; }
  .samp { border: 1px solid #eee; padding: 14px; border-radius: 10px; margin-top: 14px; }
  .samp a { color: #2980b9; text-decoration: none; font-weight: bold; margin-right: 10px; }
  .progress { height: 6px; background: #eee; border-radius: 3px; margin: 12px 0; }
  .progress > div { height: 100%; background: #2980b9; border-radius: 3px; transition: width .3s; }
  .hidden { display: none; }
  .agent { background: white; border: 1px solid #eee; padding: 14px; border-radius: 10px; margin-bottom: 10px; }
  .cost-table { width: 100%; border-collapse: collapse; font-size: 14px; margin: 10px 0; }
  .cost-table td, .cost-table th { border: 1px solid #ddd; padding: 8px; text-align: left; }
  .cost-table th { background: #f4f4f4; }
  .total { font-size: 18px; font-weight: bold; color: #2980b9; }
</style>
</head>
<body>
<h1>🏢 企业 AI 转型快速诊断</h1>
<p class="sub">10 个问题以内 → 20 分钟出报告 → 3 个可落地智能体建议。</p>

<div id="step-intro" class="step">
  <h3>先告诉我你的企业</h3>
  <div style="margin-top:8px;">企业名称：</div>
  <input id="cname" placeholder="例：武汉某某贸易有限公司">
  <div style="margin-top:10px;">所属行业：</div>
  <input id="cind" placeholder="例：贸易、餐饮、制造...">
  <button onclick="start()">开始诊断 →</button>
</div>

<div id="step-q" class="step hidden">
  <h3 id="q-title">问题 1/7</h3>
  <div id="q-text" style="margin-top:8px;"></div>
  <textarea id="q-input" placeholder="请输入您的回答..."></textarea>
  <div class="progress"><div id="prog" style="width:0%"></div></div>
  <button onclick="answer()">下一题 →</button>
</div>

<div id="step-analyze" class="step hidden">
  <h3>🔬 正在分析你的企业...</h3>
  <p id="a-status">AI 正在读你的回答，整理现状、痛点和智能体建议...</p>
</div>

<div id="step-result" class="hidden">
  <div class="step">
    <h3>✅ 诊断完成！</h3>
    <p><b>一、企业现状</b></p>
    <p id="r-situation"></p>
    <p><b>二、核心痛点</b></p>
    <ul id="r-pains"></ul>
  </div>
  <h3>三、三个智能体建议</h3>
  <div id="r-agents"></div>
  <div class="step">
    <h3>四、费用区间估算</h3>
    <table class="cost-table" id="r-cost-table"></table>
    <p class="total" id="r-total"></p>
    <p style="font-size:13px;color:#888;" id="r-assumptions"></p>
  </div>
  <div class="step">
    <h3>📄 下载完整 PDF 报告</h3>
    <a id="pdf-link" href="#" style="color:#2980b9;font-weight:bold;">👉 点我下载 PDF</a>
  </div>
</div>

<div class="samp">
  <h3 style="margin-top:0;">📚 3 份样例报告</h3>
  <div id="sample-list">加载中...</div>
</div>

<script>
let sid = null, qnum = 0, questions = null, totalQuestions = 7;

async function start() {
  const cname = document.getElementById('cname').value || '未命名企业';
  const cind = document.getElementById('cind').value || '未填写';
  const r = await fetch('/api/enterprise/start', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({company_name: cname, industry: cind})
  });
  const d = await r.json();
  sid = d.session_id;
  questions = d.total_questions; totalQuestions = d.total_questions;
  document.getElementById('step-intro').classList.add('hidden');
  document.getElementById('step-q').classList.remove('hidden');
  showQuestion(d.current_question, 0);
}

function showQuestion(q, i) {
  document.getElementById('q-title').textContent = `问题 ${i+1}/${totalQuestions}`;
  document.getElementById('q-text').textContent = q.text;
  document.getElementById('q-input').value = '';
  document.getElementById('prog').style.width = `${(i/totalQuestions)*100}%`;
}

async function answer() {
  const text = document.getElementById('q-input').value.trim();
  if (!text) return;
  const cur_q = document.getElementById('q-text').textContent;
  const all_q = (await fetch(`/api/enterprise/samples`).then(r=>r.json()).catch(()=>[]));
  
  const r = await fetch('/api/enterprise/answer', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({session_id: sid, question_id: `q${qnum+1}`, answer: text})
  });
  const d = await r.json();
  qnum++;
  if (d.done) { analyze(); return; }
  showQuestion(d.current_question, qnum);
}

async function analyze() {
  document.getElementById('step-q').classList.add('hidden');
  document.getElementById('step-analyze').classList.remove('hidden');
  document.getElementById('a-status').textContent = 'AI 正在分析...';
  const t0 = Date.now();
  const r = await fetch(`/api/enterprise/${sid}/analyze`, {method:'POST'});
  const d = await r.json();
  const secs = ((Date.now()-t0)/1000).toFixed(1);
  document.getElementById('step-analyze').classList.add('hidden');
  document.getElementById('step-result').classList.remove('hidden');
  render(d);
}

function render(d) {
  document.getElementById('r-situation').textContent = d.current_situation;
  document.getElementById('r-pains').innerHTML = (d.pain_points||[]).map(p=>`<li>${p}</li>`).join('');
  document.getElementById('r-agents').innerHTML = (d.agent_suggestions||[]).map(a => `
    <div class="agent">
      <h4 style="margin:0 0 4px 0;">${a.name}（${a.category}）</h4>
      <div style="color:#555;font-size:14px;">${a.solve_what}</div>
      <div style="margin-top:6px;font-size:13px;color:#666;">
        <b>实施步骤：</b>${(a.implementation_steps||[]).join(' → ')}<br>
        <b>预估工期：</b>${a.estimated_duration}  |  <b>复杂度：</b>${a.cost_complexity}
      </div>
    </div>`).join('');

  const brk = (d.cost_range?.breakdown||[]);
  document.getElementById('r-cost-table').innerHTML =
    `<tr><th>智能体</th><th>复杂度</th><th>开发费</th><th>基础设施</th><th>小计</th></tr>` +
    brk.map(b => `<tr>
      <td>${b.agent}</td><td>${b.complexity}</td>
      <td>¥${b.dev_low.toLocaleString()}-¥${b.dev_high.toLocaleString()}</td>
      <td>¥${b.infra.toLocaleString()}</td>
      <td>¥${(b.dev_low+b.infra).toLocaleString()}-¥${(b.dev_high+b.infra).toLocaleString()}</td>
    </tr>`).join('');
  const cr = d.cost_range || {};
  document.getElementById('r-total').textContent = `合计报价区间：¥${(cr.low||0).toLocaleString()} - ¥${(cr.high||0).toLocaleString()}`;
  document.getElementById('r-assumptions').textContent =
    '假设：' + (cr.assumptions||[]).join(' ｜ ');

  document.getElementById('pdf-link').href = `/api/enterprise/${sid}/pdf`;
}

async function loadSamples() {
  try {
    const r = await fetch('/api/enterprise/samples');
    const list = await r.json();
    document.getElementById('sample-list').innerHTML = list.map(s =>
      `<span class="samp">
        <a href="#" onclick="loadSample('${s.session_id}');return false;">📄 ${s.company_name}（${s.industry}）</a>
        <a href="/api/enterprise/${s.session_id}/pdf" target="_blank" style="color:#27ae60;">下载PDF</a>
      </span>`).join('');
  } catch(e) { document.getElementById('sample-list').textContent = '（暂无样例）'; }
}
async function loadSample(sid2) {
  const r = await fetch(`/api/enterprise/${sid2}`);
  const d = await r.json();
  sid = sid2;
  if (d.status !== 'analyzed') {
    document.getElementById('sample-list').textContent = '请先跑完整诊断'; return;
  }
  document.getElementById('step-intro').classList.add('hidden');
  document.getElementById('step-q').classList.add('hidden');
  document.getElementById('step-analyze').classList.add('hidden');
  document.getElementById('step-result').classList.remove('hidden');
  d.current_situation = d.current_situation?.text || '';
  render(d);
}

loadSamples();
</script>
</body>
</html>
"""


@router.get("/enterprise", response_class=HTMLResponse)
async def enterprise_page():
    return HTMLResponse(ENTERPRISE_HTML)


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


async def seed_enterprise_samples():
    """写入 3 家样例企业并生成 PDF。"""
    await init_db()
    async with SessionLocal() as session:
        from sqlalchemy import delete
        await session.execute(delete(EnterpriseDiagnosis).where(EnterpriseDiagnosis.status == "sample"))

        for s in SAMPLE_ENTERPRISES:
            sid = uuid.uuid4().hex[:10]
            cr = compute_cost_range([
                {"name": a["name"], "cost_complexity": a["cost_complexity"]}
                for a in s["agents"]
            ])
            d = EnterpriseDiagnosis(
                session_id=sid,
                company_name=s["company_name"], industry=s["industry"],
                company_size=s["company_size"], main_business=s["main_business"],
                answers=s["answers"],
                current_situation={"text": f"{s['company_name']} 是一家{s['industry']}企业，面临 {s['pain_points'][0]} 等典型痛点。"},
                business_pain_points=s["pain_points"],
                agent_suggestions=s["agents"],
                total_cost_range=cr,
                status="sample",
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
        print(f"已写入 {cnt} 份样例企业诊断")


if __name__ == "__main__":
    asyncio.run(seed_enterprise_samples())
