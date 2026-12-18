"""
V4.0 内容工厂 — 人设化生成 + 人味处理

功能:
  1. 多平台内容生成：闲鱼/小红书/抖音/微博等平台文案
  2. 人设化内容生成：基于 Persona Card 生成符合人设的内容
  3. 人味处理：去除 AI 味，增加真实感
  4. 内容变体生成：同一商品生成多个版本，A/B 测试

设计原则:
  - 平台适配：每个平台有不同的内容格式和调性
  - 人味优先：宁可不够华丽，不可不够真实
  - 变体多样：同一商品生成多种角度，增加曝光
"""

from __future__ import annotations

import logging
import random
import re
from dataclasses import dataclass
from typing import Optional

from empire.common.db import PersonaCard, PersonaTone
from empire.arbitrage.persona_engine import (
    generate_persona_description,
    ProductInfo,
    evaluate_human_likeness,
    match_persona_for_product,
)

log = logging.getLogger(__name__)


# ================================================================
# 平台内容配置
# ================================================================

PLATFORM_CONFIG = {
    "xianyu": {
        "name": "闲鱼",
        "max_title_length": 30,
        "max_desc_length": 1000,
        "content_type": "listing",  # listing: 商品上架文案
        "tone_bias": "casual",
        "key_elements": ["title", "description", "price_context", "condition"],
    },
    "xiaohongshu": {
        "name": "小红书",
        "max_title_length": 20,
        "max_desc_length": 1000,
        "content_type": "note",  # note: 笔记/种草
        "tone_bias": "friendly",
        "key_elements": ["title", "body", "tags", "call_to_action"],
    },
    "douyin": {
        "name": "抖音",
        "max_title_length": 55,
        "max_desc_length": 300,
        "content_type": "video_caption",
        "tone_bias": "playful",
        "key_elements": ["title", "description", "hashtags"],
    },
    "weibo": {
        "name": "微博",
        "max_title_length": 0,
        "max_desc_length": 140,
        "content_type": "post",
        "tone_bias": "casual",
        "key_elements": ["content", "hashtags"],
    },
}


# ================================================================
# 人味处理器
# ================================================================

class Humanizer:
    """人味处理器 — 去除 AI 味，增加真实感。

    处理步骤:
    1. 去除模板化表达
    2. 增加口语化连接词
    3. 适度不完美（轻微语病、重复、语气词）
    4. 增加个人化细节
    5. 调整节奏（长短句交替）
    """

    # AI 味重的模板化表达，需要替换成更口语化的
    AI_TEMPLATE_PHRASES = [
        ("综上所述，", "总的来说，"),
        ("因此，", "所以吧，"),
        ("不仅如此，", "而且啊，"),
        ("值得一提的是，", "对了，"),
        ("另外，", "还有哦，"),
        ("首先，", "先说一下，"),
        ("其次，", "然后呢，"),
        ("最后，", "最后啊，"),
        ("总而言之，", "反正就是，"),
        ("由此可见，", "看得出来，"),
        ("众所周知，", "大家都知道哈，"),
    ]

    # 口语化填充词（随机插入，增加人味）
    FILLER_WORDS = [
        "嗯", "那个", "就是说", "怎么说呢", "其实吧",
        "我觉得", "个人感觉", "怎么讲", "反正", "说实话",
        "你懂的", "你知道吧", "对吧", "是吧", "嘛",
    ]

    # 人味语气词
    MOOD_PARTICLES = [
        "呀", "呢", "吧", "哈", "哦",
        "啦", "嘛", "哎", "哟", "喏",
    ]

    @classmethod
    def process(cls, text: str, level: float = 0.5) -> str:
        """执行人味处理。

        Args:
            text: 原始文本
            level: 人味程度 0-1，0=保留原味，1=重度人味化

        Returns:
            处理后的文本
        """
        result = text

        # 1. 替换模板化表达
        result = cls._replace_template_phrases(result)

        # 2. 适度加入语气词（根据 level 决定频率）
        if level > 0.3:
            result = cls._add_mood_particles(result, level)

        # 3. 适度加入填充词
        if level > 0.5:
            result = cls._add_filler_words(result, level * 0.5)

        # 4. 增加一些小的不完美（重复、轻微语病）
        if level > 0.7:
            result = cls._add_imperfections(result, level * 0.3)

        # 5. 调整段落节奏
        result = cls._adjust_paragraph_flow(result)

        return result

    @classmethod
    def _replace_template_phrases(cls, text: str) -> str:
        """替换 AI 模板化表达。"""
        result = text
        for ai_phrase, human_phrase in cls.AI_TEMPLATE_PHRASES:
            result = result.replace(ai_phrase, human_phrase)
        return result

    @classmethod
    def _add_mood_particles(cls, text: str, level: float) -> str:
        """在句尾适度加入语气词。"""
        sentences = re.split(r'(?<=[。！？.!?])', text)
        result = []

        for sentence in sentences:
            sentence = sentence.strip()
            if not sentence:
                continue

            # 约 20% × level 的概率加语气词
            if random.random() < 0.2 * level:
                particle = random.choice(cls.MOOD_PARTICLES)
                # 去掉原句尾的标点，加语气词再加标点
                if sentence and sentence[-1] in "。！？.!?":
                    sentence = sentence[:-1] + particle + sentence[-1]
                else:
                    sentence = sentence + particle

            result.append(sentence)

        return "".join(result)

    @classmethod
    def _add_filler_words(cls, text: str, level: float) -> str:
        """在句子开头适度加入填充词。"""
        sentences = re.split(r'(?<=[。！？\n])', text)
        result = []

        for sentence in sentences:
            if not sentence.strip():
                result.append(sentence)
                continue

            # 约 15% × level 的概率加填充词
            if random.random() < 0.15 * level and len(sentence.strip()) > 5:
                filler = random.choice(cls.FILLER_WORDS)
                sentence = filler + "，" + sentence.lstrip()

            result.append(sentence)

        return "".join(result)

    @classmethod
    def _add_imperfections(cls, text: str, level: float) -> str:
        """增加一些小的不完美，让内容更像人写的。

        包括：
        - 偶尔的重复强调
        - 轻微的口语化省略
        - 思考痕迹（"呃..."、"嗯..."）
        """
        result = text

        # 随机在某处加入思考痕迹
        if random.random() < 0.3 * level:
            positions = [m.start() for m in re.finditer(r'[。，]', result)]
            if positions:
                pos = random.choice(positions)
                thought = random.choice(["嗯...", "那个...", "怎么说呢，"])
                result = result[:pos + 1] + thought + result[pos + 1:]

        return result

    @classmethod
    def _adjust_paragraph_flow(cls, text: str) -> str:
        """调整段落节奏，避免过于工整。"""
        # 如果是一整段，随机拆成两段
        if text.count('\n') == 0 and len(text) > 200:
            # 找一个合适的位置拆段
            sentences = re.split(r'(?<=。)', text)
            if len(sentences) > 4:
                split_idx = len(sentences) // 2
                first_part = "".join(sentences[:split_idx])
                second_part = "".join(sentences[split_idx:])
                result = first_part + "\n\n" + second_part
                return result

        return text


# ================================================================
# 平台内容生成
# ================================================================

@dataclass
class ContentGenerationRequest:
    """内容生成请求。"""
    product_name: str
    price_yuan: float
    category: str = ""
    condition: str = "99新"
    brand: str = ""
    platform: str = "xianyu"
    persona_id: str | None = None  # 指定人设，None 则自动匹配
    humanize_level: float = 0.5  # 人味程度 0-1
    variant_count: int = 1  # 生成几个变体


@dataclass
class GeneratedContent:
    """生成的内容。"""
    platform: str
    title: str
    content: str
    tags: list[str]
    persona_id: str
    persona_name: str
    human_score: float
    variant_id: int


async def generate_platform_content(
    request: ContentGenerationRequest,
) -> list[GeneratedContent]:
    """生成指定平台的内容。

    Args:
        request: 内容生成请求

    Returns:
        生成的内容列表（可能有多个变体）
    """
    from empire.arbitrage.persona_engine import get_persona, seed_preset_personas

    # 获取或匹配人设
    persona = None
    if request.persona_id:
        persona = await get_persona(request.persona_id)

    if persona is None:
        persona = await match_persona_for_product(
            category=request.category,
            platform=request.platform,
        )

    if persona is None:
        await seed_preset_personas()
        persona = await match_persona_for_product(
            category=request.category,
            platform=request.platform,
        )

    # 构建商品信息
    product = ProductInfo(
        name=request.product_name,
        price_yuan=request.price_yuan,
        condition=request.condition,
        category=request.category,
        brand=request.brand,
    )

    results = []
    for i in range(request.variant_count):
        content = await _generate_single_variant(
            product=product,
            persona=persona,
            platform=request.platform,
            variant_id=i + 1,
            humanize_level=request.humanize_level,
        )
        results.append(content)

    return results


async def _generate_single_variant(
    product: ProductInfo,
    persona: PersonaCard,
    platform: str,
    variant_id: int,
    humanize_level: float,
) -> GeneratedContent:
    """生成单个内容变体。"""
    config = PLATFORM_CONFIG.get(platform, PLATFORM_CONFIG["xianyu"])

    # 基础人设化生成
    persona_result = await generate_persona_description(
        product=product,
        persona=persona,
        platform=platform,
    )

    title = persona_result["title"]
    description = persona_result["description"]

    # 平台适配处理
    if platform == "xianyu":
        title, description = _adapt_xianyu(title, description, product)
    elif platform == "xiaohongshu":
        title, description, tags = _adapt_xiaohongshu(title, description, product)
    elif platform == "douyin":
        title, description, tags = _adapt_douyin(title, description, product)
    elif platform == "weibo":
        description, tags = _adapt_weibo(description, product)
    else:
        tags = []

    # 人味处理
    if humanize_level > 0:
        description = Humanizer.process(description, level=humanize_level)
        title = Humanizer.process(title, level=humanize_level * 0.3)

    # 截取长度
    if config["max_title_length"] > 0:
        title = _truncate_text(title, config["max_title_length"])
    description = _truncate_text(description, config["max_desc_length"])

    # 评估人味程度
    human_eval = evaluate_human_likeness(description)

    # 生成标签
    tags = _generate_tags(product, platform, persona)

    return GeneratedContent(
        platform=platform,
        title=title,
        content=description,
        tags=tags,
        persona_id=persona.persona_id,
        persona_name=persona.name,
        human_score=human_eval["score"],
        variant_id=variant_id,
    )


def _adapt_xianyu(title: str, description: str, product: ProductInfo) -> tuple[str, str]:
    """闲鱼平台适配。"""
    # 闲鱼标题要包含关键词，便于搜索
    title = f"{product.condition}{product.name} 自用闲置"

    # 闲鱼描述增加交易相关信息
    extra_info = [
        "\n---",
        f"价格：{product.price_yuan:.0f}元（不议价）",
        "发货时间：拍下后48小时内",
        "售后：非真假问题不退不换",
        "拍前请确认好，避免纠纷",
    ]
    description = description + "\n" + "\n".join(extra_info)

    return title, description


def _adapt_xiaohongshu(title: str, description: str, product: str) -> tuple[str, str, list[str]]:
    """小红书平台适配。"""
    # 小红书标题要吸引眼球，emoji 开头
    title = f"✨ {title}"

    # 正文开头加引导
    description = f"今天给姐妹们分享一个宝藏好物！\n\n{description}"

    # 结尾加互动引导
    description += "\n\n你们觉得怎么样呀？评论区告诉我～\n喜欢的话记得点赞收藏哦💕"

    # 生成标签
    tags = [
        f"#{product.name.replace(' ', '')}",
        "#好物分享",
        "#闲置出",
        "#二手好物",
        "#省钱攻略",
    ]

    return title, description, tags


def _adapt_douyin(title: str, description: str, product: str) -> tuple[str, str, list[str]]:
    """抖音平台适配。"""
    # 抖音标题要短平快，有钩子
    title = f"{product.condition}{product.name} 这个价格绝了！"

    # 描述要简洁有力
    description = f"{description}\n\n感兴趣的评论区见！"

    # 生成话题标签
    tags = [
        f"#{product.name.replace(' ', '')}",
        "#二手好物",
        "#闲置转让",
        "#省钱",
    ]

    return title, description, tags


def _adapt_weibo(description: str, product: str) -> tuple[str, list[str]]:
    """微博平台适配。"""
    # 微博限制 140 字，要精简
    description = f"出个{product.condition}{product.name}，价格私聊～\n{description[:80]}"

    tags = ["#二手闲置#", "#好物推荐#"]

    return description, tags


def _generate_tags(product: ProductInfo, platform: str, persona: PersonaCard) -> list[str]:
    """生成平台标签。"""
    base_tags = []

    # 商品相关标签
    if product.brand:
        base_tags.append(f"#{product.brand}")
    base_tags.append(f"#{product.name.replace(' ', '')}")
    base_tags.append(f"#{product.condition}")

    # 品类相关
    if product.category:
        cat_tag = product.category.split('.')[-1]
        base_tags.append(f"#{cat_tag}")

    # 通用标签
    common_tags = {
        "xianyu": ["#闲鱼", "#闲置", "#二手好物"],
        "xiaohongshu": ["#好物分享", "#闲置出", "#二手好物推荐"],
        "douyin": ["#二手好物", "#闲置转让", "#捡漏"],
        "weibo": ["#二手闲置#", "#好物推荐#"],
    }

    base_tags.extend(common_tags.get(platform, []))

    # 去重并限制数量
    seen = set()
    unique_tags = []
    for tag in base_tags:
        if tag not in seen:
            seen.add(tag)
            unique_tags.append(tag)

    return unique_tags[:8]  # 最多 8 个标签


def _truncate_text(text: str, max_length: int) -> str:
    """截断文本到指定长度。"""
    if len(text) <= max_length:
        return text
    return text[:max_length - 3] + "..."


# ================================================================
# 批量内容生成
# ================================================================

async def generate_multiplatform_content(
    product_name: str,
    price_yuan: float,
    category: str = "",
    condition: str = "99新",
    brand: str = "",
    platforms: list[str] | None = None,
    persona_id: str | None = None,
    humanize_level: float = 0.5,
) -> dict:
    """批量生成多平台内容。

    Args:
        product_name: 商品名称
        price_yuan: 价格（元）
        category: 品类
        condition: 成色
        brand: 品牌
        platforms: 平台列表，None 则生成所有平台
        persona_id: 指定人设ID
        humanize_level: 人味程度

    Returns:
        {
            platform_name: {title, content, tags, human_score, ...},
            ...
        }
    """
    if platforms is None:
        platforms = list(PLATFORM_CONFIG.keys())

    results = {}

    for platform in platforms:
        request = ContentGenerationRequest(
            product_name=product_name,
            price_yuan=price_yuan,
            category=category,
            condition=condition,
            brand=brand,
            platform=platform,
            persona_id=persona_id,
            humanize_level=humanize_level,
            variant_count=1,
        )

        contents = await generate_platform_content(request)
        if contents:
            c = contents[0]
            results[platform] = {
                "title": c.title,
                "content": c.content,
                "tags": c.tags,
                "persona_id": c.persona_id,
                "persona_name": c.persona_name,
                "human_score": c.human_score,
            }

    return results


# ================================================================
# A/B 测试变体生成
# ================================================================

async def generate_ab_variants(
    product_name: str,
    price_yuan: float,
    category: str = "",
    condition: str = "99新",
    platform: str = "xianyu",
    variant_count: int = 3,
) -> list[dict]:
    """生成 A/B 测试用的多版本内容。

    每个版本使用不同的人设或角度，用于测试哪个版本转化率更高。
    """
    from empire.arbitrage.persona_engine import list_personas, PersonaStatus

    # 获取可用人设
    personas = await list_personas(status=PersonaStatus.ACTIVE, limit=variant_count)

    # 如果人设不够，就用同一个人设生成不同变体
    if len(personas) < variant_count:
        # 补充：用不同角度生成变体
        variants = []
        for i in range(variant_count):
            angle = _get_variant_angle(i)
            request = ContentGenerationRequest(
                product_name=product_name,
                price_yuan=price_yuan,
                category=category,
                condition=condition,
                platform=platform,
                persona_id=personas[0].persona_id if personas else None,
                humanize_level=0.3 + i * 0.2,  # 不同的人味程度
                variant_count=1,
            )
            contents = await generate_platform_content(request)
            if contents:
                c = contents[0]
                variants.append({
                    "variant_id": i + 1,
                    "angle": angle,
                    "title": c.title,
                    "content": c.content,
                    "tags": c.tags,
                    "persona_id": c.persona_id,
                    "persona_name": c.persona_name,
                    "human_score": c.human_score,
                })
        return variants

    # 人设足够，每个人设生成一个版本
    variants = []
    for i, persona in enumerate(personas[:variant_count]):
        request = ContentGenerationRequest(
            product_name=product_name,
            price_yuan=price_yuan,
            category=category,
            condition=condition,
            platform=platform,
            persona_id=persona.persona_id,
            humanize_level=0.5,
            variant_count=1,
        )
        contents = await generate_platform_content(request)
        if contents:
            c = contents[0]
            variants.append({
                "variant_id": i + 1,
                "angle": f"人设：{persona.name}",
                "title": c.title,
                "content": c.content,
                "tags": c.tags,
                "persona_id": c.persona_id,
                "persona_name": c.persona_name,
                "human_score": c.human_score,
            })

    return variants


def _get_variant_angle(index: int) -> str:
    """获取变体角度。"""
    angles = [
        "性价比角度",
        "品质角度",
        "故事角度",
        "稀缺角度",
        "实用角度",
    ]
    return angles[index % len(angles)]
