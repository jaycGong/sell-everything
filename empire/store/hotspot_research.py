"""Hotspot Research — 基于 AgentKey 的热点调研。

在营销文案生成前，先调研当前行业热点，让文案融入热点话题，提升传播效果。

功能:
  1. 根据产品名称/关键词搜索当前全网热点
  2. 抓取相关热点话题的核心观点和讨论
  3. 生成热点分析报告，供文案生成使用

Usage:
    from empire.store.hotspot_research import research_hotspots_for_product

    hotspots = await research_hotspots_for_product(product_name="AI效率工具", industry="AI工具")
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from config.settings import settings
from empire.common import llm

log = logging.getLogger("empire.store.hotspot")


# ------------------------------------------------------------------ LLM Prompts

HOTSPOT_ANALYSIS_SYSTEM = """你是一位资深的行业趋势分析师和营销热点研究员。
你的任务是从搜索结果和社交热点数据中，提炼出与产品相关的最新行业热点和话题趋势。
所有分析必须基于提供的真实数据，不能编造。"""

HOTSPOT_ANALYSIS_TEMPLATE = """请分析以下热点数据，为产品营销提供热点话题参考。

产品名称: {product_name}
产品描述: {description}
行业/关键词: {industry}

--- 当前热点数据 ---

【全网搜索结果】
{web_results}

【社交平台热点】
{social_hotspots}

---

请从以上数据中，提炼出：

1. **相关热点话题**（3-5个）：当前与本产品行业相关的热门话题、事件、趋势
2. **热点关键词**（5-8个）：可以融入文案的高热度关键词
3. **营销切入点**（2-3个）：如何把产品与热点话题结合起来的创意角度
4. **注意事项**：哪些热点不能蹭、有什么风险

请以JSON格式返回：
{{
  "hot_topics": [
    {{"topic": "话题名称", "heat": "热度描述", "angle": "结合角度"}}
  ],
  "hot_keywords": ["关键词1", "关键词2"],
  "marketing_angles": ["切入点1", "切入点2"],
  "caveats": ["注意事项1"]
}}
"""


async def research_hotspots_for_product(
    product_name: str,
    description: str = "",
    industry_keywords: list[str] | None = None,
) -> dict:
    """为指定产品做热点调研。

    Args:
        product_name: 产品名称
        description: 产品描述
        industry_keywords: 行业关键词列表，用于扩大搜索范围

    Returns:
        热点分析结果 dict，包含 hot_topics, hot_keywords, marketing_angles, caveats
        如果 AgentKey 未启用或调研失败，返回空结构
    """
    if not settings.agentkey_enabled:
        log.debug("AgentKey not enabled, skipping hotspot research")
        return _empty_result()

    try:
        from empire.common.agentkey_client import agentkey
    except Exception as e:
        log.warning("AgentKey client import failed: %s", e)
        return _empty_result()

    log.info("Researching hotspots for product: %s", product_name)

    # 1. 全网搜索
    search_query = f"{product_name} 行业趋势 2026"
    web_results = []
    try:
        web_results = await agentkey.search_web(search_query, num_results=8)
        log.debug("Web search got %d results", len(web_results))
    except Exception as e:
        log.warning("Web search failed: %s", e)

    # 如果有关键词，追加搜索
    if industry_keywords:
        for kw in industry_keywords[:2]:  # 最多加2个关键词搜索
            try:
                extra = await agentkey.search_web(f"{kw} 最新趋势", num_results=5)
                web_results.extend(extra)
            except Exception as e:
                log.warning("Extra search for '%s' failed: %s", kw, e)

    # 2. 社交热点
    social_hotspots = []
    try:
        # 微博热搜
        weibo = await agentkey.get_weibo_hot()
        if weibo:
            social_hotspots.extend([{"platform": "weibo", "title": h.get("title", ""), "hot": h.get("hot", "")} for h in weibo[:15]])
    except Exception as e:
        log.debug("Weibo hot failed: %s", e)

    try:
        # 知乎热榜
        zhihu = await agentkey.get_zhihu_hot()
        if zhihu:
            social_hotspots.extend([{"platform": "zhihu", "title": h.get("title", ""), "hot": h.get("hot", "")} for h in zhihu[:15]])
    except Exception as e:
        log.debug("Zhihu hot failed: %s", e)

    # 3. 如果数据太少，直接返回空
    if not web_results and not social_hotspots:
        log.info("No hotspot data collected, returning empty")
        return _empty_result()

    # 4. 用 LLM 做热点分析
    web_text = _format_web_results(web_results)
    social_text = _format_social_hotspots(social_hotspots)

    industry = ", ".join(industry_keywords) if industry_keywords else product_name

    prompt = HOTSPOT_ANALYSIS_TEMPLATE.format(
        product_name=product_name,
        description=description[:200] if description else "（无）",
        industry=industry,
        web_results=web_text,
        social_hotspots=social_text,
    )

    try:
        result = await llm.chat_json(
            messages=[
                {"role": "system", "content": HOTSPOT_ANALYSIS_SYSTEM},
                {"role": "user", "content": prompt},
            ],
            tier="fast",
            temperature=0.7,
            max_tokens=2048,
        )
        if result and isinstance(result, dict):
            # 确保字段完整
            result.setdefault("hot_topics", [])
            result.setdefault("hot_keywords", [])
            result.setdefault("marketing_angles", [])
            result.setdefault("caveats", [])
            log.info("Hotspot research done: %d topics, %d keywords",
                     len(result["hot_topics"]), len(result["hot_keywords"]))
            return result
    except Exception as e:
        log.error("Hotspot analysis LLM call failed: %s", e)

    return _empty_result()


def _empty_result() -> dict:
    return {
        "hot_topics": [],
        "hot_keywords": [],
        "marketing_angles": [],
        "caveats": [],
    }


def _format_web_results(results: list[dict]) -> str:
    """格式化搜索结果为文本。"""
    if not results:
        return "（无搜索结果）"
    lines = []
    for i, r in enumerate(results[:15], 1):
        title = r.get("title", "")
        snippet = r.get("snippet", "")[:150]
        lines.append(f"{i}. {title}\n   {snippet}")
    return "\n".join(lines)


def _format_social_hotspots(hotspots: list[dict]) -> str:
    """格式化社交热点为文本。"""
    if not hotspots:
        return "（无社交热点数据）"
    lines = []
    for i, h in enumerate(hotspots[:30], 1):
        plat = h.get("platform", "")
        title = h.get("title", "")
        hot = h.get("hot", "")
        hot_str = f" [{hot}]" if hot else ""
        lines.append(f"{i}. [{plat}] {title}{hot_str}")
    return "\n".join(lines)


def inject_hotspots_into_prompt(base_prompt: str, hotspot_result: dict) -> str:
    """把热点调研结果注入到文案生成 prompt 中。

    在原有 prompt 基础上追加热点上下文，让 LLM 在生成文案时参考。
    """
    if not hotspot_result or not hotspot_result.get("hot_topics"):
        return base_prompt

    topics = hotspot_result.get("hot_topics", [])
    keywords = hotspot_result.get("hot_keywords", [])
    angles = hotspot_result.get("marketing_angles", [])

    hotspot_section = "\n\n--- 【热点调研结果】请在文案中巧妙融入以下热点话题 ---\n"

    if topics:
        hotspot_section += "\n【相关热点话题】\n"
        for t in topics:
            if isinstance(t, dict):
                topic = t.get("topic", "")
                angle = t.get("angle", "")
                hotspot_section += f"- {topic}"
                if angle:
                    hotspot_section += f"（结合角度：{angle}）"
                hotspot_section += "\n"
            else:
                hotspot_section += f"- {t}\n"

    if keywords:
        hotspot_section += f"\n【热点关键词】{', '.join(keywords[:8])}\n"

    if angles:
        hotspot_section += "\n【营销切入点建议】\n"
        for a in angles:
            hotspot_section += f"- {a}\n"

    hotspot_section += """
【使用说明】
1. 自然融入：不要生硬堆砌热点词，要和产品卖点有机结合
2. 时效性：可以在文案开头或标题中体现"最近"、"火了"等时效感
3. 话题标签：在小红书/微博文案中，适当添加热点话题标签
4. 注意分寸：避免蹭敏感热点，确保产品与话题有真实关联
---

"""

    return base_prompt + hotspot_section
