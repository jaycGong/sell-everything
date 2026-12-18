"""Industry Report Generator — 行业研报自动生成引擎。

基于 AgentKey 全网数据采集 + DeepSeek LLM 整理 + PDF 生成，全自动产出专业行业研报。

生成流水线:
  1. 资料采集：AgentKey 全网搜索 + 网页抓取，收集行业最新数据
  2. LLM 整理：用 DeepSeek 对资料进行结构化整理、分析、撰写
  3. PDF 生成：输出专业排版的行业研报 PDF

Usage:
    from empire.factory.report_generator import generate_industry_report

    result = await generate_industry_report(
        topic="AI Agent 行业发展",
        industry="人工智能",
    )
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config.settings import settings
from empire.common import llm

log = logging.getLogger("empire.factory.report")

# 研报输出目录
REPORT_OUTPUT_DIR = Path(os.environ.get(
    "REPORT_OUTPUT_DIR",
    str(Path(__file__).parent.parent.parent / "data" / "industry_reports"),
))
REPORT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# ------------------------------------------------------------------ LLM Prompts

REPORT_OUTLINE_SYSTEM = """你是一位资深行业研究分析师，擅长撰写专业的行业研究报告。
你的分析必须基于提供的真实数据和资料，不能编造数据和事实。
报告结构要清晰、逻辑要严谨、数据要准确、观点要有深度。"""

REPORT_OUTLINE_TEMPLATE = """请根据以下行业资料，设计一份专业的行业研究报告大纲。

【报告主题】{topic}
【所属行业】{industry}

--- 已收集的资料 ---

{research_material}

---

请设计一份完整的行业研究报告大纲，包含以下部分：
1. 报告摘要（Executive Summary）
2. 行业概述与发展历程
3. 市场规模与增长趋势
4. 产业链分析（上游/中游/下游）
5. 竞争格局与主要玩家
6. 技术发展趋势
7. 政策环境与监管动态
8. 投资机会与风险分析
9. 未来展望与建议
10. 附录（数据来源、参考资料）

请以JSON格式返回，每个章节包含标题和要点（bullet points）：
{{
  "title": "报告标题",
  "executive_summary": "200字以内的报告摘要",
  "chapters": [
    {{
      "chapter_title": "章节标题",
      "key_points": ["要点1", "要点2", "要点3"],
      "data_sources": ["用到的数据来源1"]
    }}
  ],
  "estimated_pages": 预估页数
}}"""


REPORT_CHAPTER_SYSTEM = """你是一位资深行业研究分析师。
请根据提供的资料和大纲，撰写详细的报告章节内容。
要求：
- 内容专业、数据准确、逻辑清晰
- 所有数据和事实必须来源于提供的资料，不能编造
- 适当使用小标题、列表、数据表格等排版元素
- 每个章节不少于800字
- 使用 Markdown 格式撰写"""

REPORT_CHAPTER_TEMPLATE = """请撰写以下章节的详细内容。

【报告主题】{topic}
【章节标题】{chapter_title}
【章节要点】
{key_points}

--- 参考资料 ---
{research_material}

---

请用 Markdown 格式撰写完整章节内容，不少于800字。
内容必须基于参考资料，引用数据时请注明来源。"""


# ------------------------------------------------------------------ 资料采集

async def _collect_research_material(
    topic: str,
    industry: str,
    max_sources: int = 20,
) -> dict:
    """用 AgentKey 采集行业研究资料。

    Returns:
        {
            "web_results": [...],  # 全网搜索结果
            "page_contents": [...],  # 抓取的网页正文
            "social_trends": [...],  # 社交平台趋势
        }
    """
    material = {
        "web_results": [],
        "page_contents": [],
        "social_trends": [],
    }

    if not settings.agentkey_enabled:
        log.warning("AgentKey not enabled, using empty research material")
        return material

    try:
        from empire.common.agentkey_client import agentkey
    except Exception as e:
        log.warning("AgentKey import failed: %s", e)
        return material

    # 1. 全网搜索 — 多角度搜索
    search_queries = [
        f"{topic} 行业分析报告 2026",
        f"{industry} 市场规模 增长趋势",
        f"{topic} 竞争格局 头部企业",
        f"{industry} 技术发展趋势",
    ]

    all_results = []
    for q in search_queries:
        try:
            results = await agentkey.search_web(q, num_results=8)
            all_results.extend(results)
            await asyncio.sleep(0.3)
        except Exception as e:
            log.warning("Search '%s' failed: %s", q[:30], e)

    # 去重
    seen_urls = set()
    unique_results = []
    for r in all_results:
        url = r.get("url", "")
        if url and url not in seen_urls:
            seen_urls.add(url)
            unique_results.append(r)

    material["web_results"] = unique_results[:max_sources]
    log.info("Collected %d unique web results", len(material["web_results"]))

    # 2. 抓取 Top 5 网页正文
    top_urls = [r.get("url", "") for r in unique_results[:5] if r.get("url")]
    for url in top_urls:
        try:
            content = await agentkey.fetch_page(url)
            if content and len(content) > 200:
                # 截取前 3000 字符，避免太长
                material["page_contents"].append({
                    "url": url,
                    "title": next((r.get("title", "") for r in unique_results if r.get("url") == url), ""),
                    "content": content[:3000],
                })
            await asyncio.sleep(0.5)
        except Exception as e:
            log.debug("Fetch page failed: %s", e)

    log.info("Fetched %d page contents", len(material["page_contents"]))

    # 3. 社交平台趋势
    try:
        weibo = await agentkey.get_weibo_hot()
        if weibo:
            # 过滤和行业相关的
            keywords = topic.split() + industry.split()
            for item in weibo:
                title = item.get("title", "")
                if any(kw in title for kw in keywords if kw):
                    material["social_trends"].append({"platform": "weibo", **item})
    except Exception as e:
        log.debug("Weibo hot failed: %s", e)

    return material


def _format_material_for_llm(material: dict) -> str:
    """把采集到的资料格式化为 LLM 能理解的文本。"""
    parts = []

    # 搜索结果
    if material.get("web_results"):
        parts.append("【全网搜索结果】")
        for i, r in enumerate(material["web_results"], 1):
            title = r.get("title", "")
            snippet = r.get("snippet", "")[:200]
            url = r.get("url", "")
            parts.append(f"{i}. {title}")
            parts.append(f"   摘要: {snippet}")
            parts.append(f"   来源: {url}")
            parts.append("")

    # 网页正文
    if material.get("page_contents"):
        parts.append("【深度文章内容】")
        for i, p in enumerate(material["page_contents"], 1):
            title = p.get("title", f"文章{i}")
            content = p.get("content", "")[:1500]
            parts.append(f"--- {title} ---")
            parts.append(content)
            parts.append("")

    # 社交趋势
    if material.get("social_trends"):
        parts.append("【社交平台热议话题】")
        for i, t in enumerate(material["social_trends"][:10], 1):
            parts.append(f"{i}. {t.get('title', '')} ({t.get('hot', '')})")

    if not parts:
        return "（暂未收集到相关资料）"

    return "\n".join(parts)


# ------------------------------------------------------------------ 大纲生成

async def _generate_report_outline(
    topic: str,
    industry: str,
    material: dict,
) -> dict:
    """生成研报大纲。"""
    material_text = _format_material_for_llm(material)

    prompt = REPORT_OUTLINE_TEMPLATE.format(
        topic=topic,
        industry=industry,
        research_material=material_text[:8000],
    )

    result = await llm.chat_json(
        messages=[
            {"role": "system", "content": REPORT_OUTLINE_SYSTEM},
            {"role": "user", "content": prompt},
        ],
        tier="strong",
        temperature=0.5,
        max_tokens=3072,
    )

    return result or {}


# ------------------------------------------------------------------ 章节撰写

async def _write_chapter(
    topic: str,
    chapter_title: str,
    key_points: list[str],
    material: dict,
) -> str:
    """撰写单个章节。"""
    material_text = _format_material_for_llm(material)

    key_points_text = "\n".join(f"- {p}" for p in key_points) if key_points else "（自行发挥）"

    prompt = REPORT_CHAPTER_TEMPLATE.format(
        topic=topic,
        chapter_title=chapter_title,
        key_points=key_points_text,
        research_material=material_text[:8000],
    )

    content = await llm.chat(
        messages=[
            {"role": "system", "content": REPORT_CHAPTER_SYSTEM},
            {"role": "user", "content": prompt},
        ],
        tier="strong",
        temperature=0.6,
        max_tokens=4096,
    )

    return content or ""


# ------------------------------------------------------------------ PDF 生成

def _generate_markdown_report(
    title: str,
    executive_summary: str,
    chapters: list[dict],
    topic: str,
    industry: str,
) -> str:
    """生成 Markdown 格式的完整研报。"""
    now = datetime.now(timezone.utc).strftime("%Y年%m月%d日")

    md = f"""# {title}

> **行业**: {industry}  
> **发布日期**: {now}  
> **数据来源**: 全网公开数据、行业研究报告、社交媒体趋势  

---

## 执行摘要

{executive_summary}

---

"""

    for i, ch in enumerate(chapters, 1):
        ch_title = ch.get("chapter_title", f"第{i}章")
        ch_content = ch.get("content", "")
        md += f"## 第{i}章 {ch_title}\n\n"
        md += ch_content
        md += "\n\n---\n\n"

    md += f"""## 附录

### 数据来源说明

本报告数据来源于公开网络信息、行业研究机构报告、企业公开信息及社交媒体趋势数据。
报告中的分析和观点仅供参考，不构成投资建议。

### 免责声明

本报告由 AI 自动生成，数据和信息均来源于公开渠道。
尽管我们力求准确，但不对信息的完整性和准确性做任何保证。
读者应自行判断并承担相关风险。

---

*报告生成时间: {now}*
*© 行业研报自动生成系统*
"""

    return md


def _markdown_to_pdf(md_content: str, output_path: Path, title: str) -> bool:
    """将 Markdown 转为 PDF。

    优先使用 weasyprint，其次使用 markdown + pdfkit，最后保存为 md 文件。
    """
    # 先保存 Markdown 源文件
    md_path = output_path.with_suffix(".md")
    md_path.write_text(md_content, encoding="utf-8")
    log.info("Markdown saved: %s", md_path)

    # 尝试用 weasyprint 生成 PDF
    try:
        import markdown
        from weasyprint import HTML, CSS

        html_content = markdown.markdown(
            md_content,
            extensions=['tables', 'fenced_code', 'toc', 'sane_lists'],
        )

        # 专业研报样式
        css = CSS(string='''
            @page {
                size: A4;
                margin: 2.5cm 2cm;
                @top-center {
                    content: string(doctitle);
                    font-size: 10px;
                    color: #666;
                }
                @bottom-right {
                    content: "第 " counter(page) " 页";
                    font-size: 9px;
                    color: #999;
                }
            }
            body {
                font-family: "Noto Sans CJK SC", "Microsoft YaHei", "SimSun", sans-serif;
                font-size: 11pt;
                line-height: 1.8;
                color: #333;
            }
            h1 {
                string-set: doctitle content();
                text-align: center;
                font-size: 22pt;
                color: #1a1a2e;
                border-bottom: 3px solid #4a90d9;
                padding-bottom: 20px;
                margin-bottom: 30px;
            }
            h2 {
                font-size: 16pt;
                color: #1a1a2e;
                border-left: 5px solid #4a90d9;
                padding-left: 15px;
                margin-top: 30px;
            }
            h3 {
                font-size: 13pt;
                color: #2c3e50;
                margin-top: 20px;
            }
            blockquote {
                border-left: 4px solid #4a90d9;
                padding: 10px 20px;
                margin: 15px 0;
                background: #f0f7ff;
                color: #555;
            }
            table {
                width: 100%;
                border-collapse: collapse;
                margin: 15px 0;
            }
            th, td {
                border: 1px solid #ddd;
                padding: 8px 12px;
                text-align: left;
            }
            th {
                background: #4a90d9;
                color: white;
            }
            code {
                background: #f5f5f5;
                padding: 2px 6px;
                border-radius: 3px;
                font-family: monospace;
            }
            hr {
                border: none;
                border-top: 1px solid #eee;
                margin: 20px 0;
            }
        ''')

        HTML(string=html_content).write_pdf(
            str(output_path),
            stylesheets=[css],
        )
        log.info("PDF saved: %s", output_path)
        return True
    except ImportError:
        log.warning("weasyprint not available, trying pdfkit...")
    except Exception as e:
        log.warning("weasyprint failed: %s", e)

    # 备选：pdfkit
    try:
        import markdown
        import pdfkit

        html_content = markdown.markdown(
            md_content,
            extensions=['tables', 'fenced_code'],
        )
        pdfkit.from_string(html_content, str(output_path))
        log.info("PDF saved via pdfkit: %s", output_path)
        return True
    except Exception as e:
        log.warning("pdfkit failed: %s", e)

    log.warning("PDF generation failed, Markdown file available at: %s", md_path)
    return False


# ------------------------------------------------------------------ 主入口

async def generate_industry_report(
    topic: str,
    industry: str = "",
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """生成一份完整的行业研报。

    Args:
        topic: 研报主题，如 "AI Agent 行业发展"
        industry: 所属行业，如 "人工智能"
        output_dir: 输出目录，默认使用 REPORT_OUTPUT_DIR

    Returns:
        {
            "success": bool,
            "title": str,
            "topic": str,
            "industry": str,
            "pdf_path": str | None,
            "md_path": str,
            "chapters_count": int,
            "sources_count": int,
            "error": str | None,
        }
    """
    log.info("=" * 60)
    log.info("Generating industry report: %s", topic)
    log.info("=" * 60)

    result = {
        "success": False,
        "title": topic,
        "topic": topic,
        "industry": industry or topic,
        "pdf_path": None,
        "md_path": "",
        "chapters_count": 0,
        "sources_count": 0,
        "error": None,
    }

    try:
        out_dir = output_dir or REPORT_OUTPUT_DIR
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        # Step 1: 资料采集
        log.info("[1/4] Collecting research material...")
        material = await _collect_research_material(topic, industry or topic)
        result["sources_count"] = len(material.get("web_results", []))
        log.info("  Collected %d sources", result["sources_count"])

        # Step 2: 生成大纲
        log.info("[2/4] Generating report outline...")
        outline = await _generate_report_outline(topic, industry or topic, material)
        title = outline.get("title", f"{topic}行业研究报告")
        result["title"] = title
        chapters = outline.get("chapters", [])
        executive_summary = outline.get("executive_summary", "")
        log.info("  Outline: %d chapters planned", len(chapters))

        if not chapters:
            result["error"] = "未能生成报告大纲"
            return result

        # Step 3: 逐章撰写
        log.info("[3/4] Writing chapters...")
        written_chapters = []
        for i, ch in enumerate(chapters, 1):
            ch_title = ch.get("chapter_title", f"第{i}章")
            key_points = ch.get("key_points", [])
            log.info("  Writing chapter %d/%d: %s", i, len(chapters), ch_title)
            content = await _write_chapter(topic, ch_title, key_points, material)
            written_chapters.append({
                "chapter_title": ch_title,
                "content": content,
                "key_points": key_points,
            })
            await asyncio.sleep(0.5)  # 避免速率限制

        result["chapters_count"] = len(written_chapters)

        # Step 4: 生成 PDF
        log.info("[4/4] Generating PDF...")
        # 文件名：日期 + 主题
        date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
        safe_topic = "".join(c for c in topic if c.isalnum() or c in ("-", "_"))[:30]
        base_name = f"{date_str}_{safe_topic}"
        pdf_path = out_dir / f"{base_name}.pdf"
        md_path = out_dir / f"{base_name}.md"

        md_content = _generate_markdown_report(
            title=title,
            executive_summary=executive_summary,
            chapters=written_chapters,
            topic=topic,
            industry=industry or topic,
        )

        # 保存 Markdown
        md_path.write_text(md_content, encoding="utf-8")
        result["md_path"] = str(md_path)

        # 生成 PDF
        pdf_ok = _markdown_to_pdf(md_content, pdf_path, title)
        if pdf_ok:
            result["pdf_path"] = str(pdf_path)

        result["success"] = True
        log.info("Report generated successfully!")
        log.info("  Title: %s", title)
        log.info("  Chapters: %d", len(written_chapters))
        log.info("  Sources: %d", result["sources_count"])
        if pdf_ok:
            log.info("  PDF: %s", pdf_path)
        else:
            log.info("  Markdown: %s", md_path)

    except Exception as e:
        log.error("Report generation failed: %s", e, exc_info=True)
        result["error"] = str(e)

    return result
