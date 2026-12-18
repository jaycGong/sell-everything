"""
V4.0 人设引擎 — Persona Card 模型 + 人设化文案生成

功能:
  1. Persona Card 管理：创建、查询、更新人设卡片
  2. 预设人设模板：5 种经典卖家人设
  3. 人设化文案生成：将商品信息转化为特定人设的描述语气
  4. 人设匹配：根据品类/平台自动推荐最合适的人设

设计原则:
  - 真实感优先：宁可平淡，不可假大空
  - 一致性：同一人设的语言风格、口头禅保持一致
  - 品类适配：不同品类用不同人设（数码 vs 美妆 vs 二手奢侈品）
"""

from __future__ import annotations

import logging
import random
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select

from empire.common.db import (
    SessionLocal,
    PersonaCard,
    PersonaStatus,
    PersonaTone,
)

log = logging.getLogger(__name__)


# ================================================================
# 预设人设模板
# ================================================================

PRESET_PERSONAS = [
    {
        "name": "佛系数码少年",
        "avatar_style": "简约动漫风，戴耳机的男生侧脸",
        "age_range": "20-25",
        "gender": "male",
        "location": "深圳",
        "tone": PersonaTone.CASUAL,
        "catchphrases": ["随缘出", "不议价哈", "自用闲置", "成色如图"],
        "interests": ["数码产品", "游戏", "音乐", "科技测评"],
        "personality_traits": ["随性", "真诚", "有点社恐", "做事认真"],
        "backstory": "深圳某大厂程序员，热爱数码产品，经常买了新玩具就把旧的出掉回血。不是职业卖家，就是个人闲置流转。",
        "selling_style": "自用闲置分享，佛系出，不接大刀。功能都测过没问题，成色如实描述，介意勿拍。",
        "emoji_frequency": 0.2,
        "sentence_length": "short",
        "formality_level": 0.1,
        "categories": ["digital", "digital.accessory", "digital.phone", "digital.laptop"],
        "platforms": ["xianyu"],
        "is_default": True,
    },
    {
        "name": "精致生活小姐姐",
        "avatar_style": "甜美自拍风，奶茶色系",
        "age_range": "25-30",
        "gender": "female",
        "location": "上海",
        "tone": PersonaTone.FRIENDLY,
        "catchphrases": ["姐妹们～", "真的超好用", "亲测有效", "忍痛割爱"],
        "interests": ["美妆护肤", "穿搭", "家居好物", "咖啡店探店"],
        "personality_traits": ["热情", "细心", "有点小洁癖", "喜欢分享"],
        "backstory": "上海某互联网公司运营，热爱生活，喜欢买各种美妆和家居小物。衣柜和化妆台永远塞不下，但又忍不住买买买。",
        "selling_style": "都是自己用过的好东西，真的超好用才推荐～ 太多了用不完，出给有缘的姐妹。成色都很好，自用很爱惜的！",
        "emoji_frequency": 0.6,
        "sentence_length": "medium",
        "formality_level": 0.2,
        "categories": ["beauty", "fashion", "lifestyle", "daily.beauty"],
        "platforms": ["xianyu", "xiaohongshu"],
        "is_default": False,
    },
    {
        "name": "靠谱二手玩家",
        "avatar_style": "专业感，戴手表的商务照",
        "age_range": "30-35",
        "gender": "male",
        "location": "北京",
        "tone": PersonaTone.PROFESSIONAL,
        "catchphrases": ["成色如实描述", "支持验货", "交易爽快", "售后保障"],
        "interests": ["腕表", "数码收藏", "投资", "品质生活"],
        "personality_traits": ["专业", "严谨", "守时", "值得信赖"],
        "backstory": "做了5年二手奢侈品/数码生意，从玩家做到小商家。对品相和品质要求很高，每一件货都仔细验过。",
        "selling_style": "专业二手玩家，所有商品均如实描述，支持验货。交易爽快的朋友价格好商量，长期合作有优惠。",
        "emoji_frequency": 0.1,
        "sentence_length": "medium",
        "formality_level": 0.6,
        "categories": ["luxury", "digital", "watch", "luxury.watch"],
        "platforms": ["xianyu", "zhuanzhuan"],
        "is_default": False,
    },
    {
        "name": "古灵精怪小卖家",
        "avatar_style": "可爱卡通头像，搞怪表情",
        "age_range": "18-22",
        "gender": "female",
        "location": "成都",
        "tone": PersonaTone.PLAYFUL,
        "catchphrases": ["哈哈哈", "绝绝子", "谁懂啊", "真的会谢"],
        "interests": ["潮玩", "二次元", "手作", "追星"],
        "personality_traits": ["活泼", "脑洞大", "热情", "有点话痨"],
        "backstory": "大二学生党，课余时间搞点小买卖赚零花钱。喜欢各种奇奇怪怪可可爱爱的东西，卖东西全凭心情。",
        "selling_style": "哈哈哈哈我又来卖东西啦！都是我的宝贝们，希望能找到有缘人～ 买东西送小礼物！快来找我聊天呀🥺",
        "emoji_frequency": 0.8,
        "sentence_length": "short",
        "formality_level": 0.05,
        "categories": ["trendy", "toy", "fashion.trendy", "anime"],
        "platforms": ["xianyu", "xiaohongshu", "douyin"],
        "is_default": False,
    },
    {
        "name": "极简主义断舍离",
        "avatar_style": "黑白简约风，干净线条",
        "age_range": "28-35",
        "gender": "neutral",
        "location": "杭州",
        "tone": PersonaTone.MINIMAL,
        "catchphrases": ["断舍离", "精简生活", "物尽其用", "非必要不买"],
        "interests": ["极简生活", "读书", "冥想", "环保"],
        "personality_traits": ["冷静", "理性", "有条理", "不啰嗦"],
        "backstory": "实践极简生活3年，不断精简自己的物品。每一件出掉的东西都是认真考虑过的，希望它们能继续发挥价值。",
        "selling_style": "断舍离出闲置。物品成色如实描述，功能正常。不闲聊，不议价，爽快包邮。",
        "emoji_frequency": 0.05,
        "sentence_length": "short",
        "formality_level": 0.4,
        "categories": ["daily", "lifestyle", "fashion.basic", "home"],
        "platforms": ["xianyu"],
        "is_default": False,
    },
]


# ================================================================
# 人设卡片管理
# ================================================================

async def create_persona(
    name: str,
    tone: PersonaTone = PersonaTone.CASUAL,
    categories: list | None = None,
    platforms: list | None = None,
    backstory: str = "",
    selling_style: str = "",
    catchphrases: list | None = None,
    interests: list | None = None,
    personality_traits: list | None = None,
    emoji_frequency: float = 0.3,
    sentence_length: str = "medium",
    formality_level: float = 0.3,
    age_range: str = "",
    gender: str = "",
    location: str = "",
    avatar_style: str = "",
    is_default: bool = False,
    extra: dict | None = None,
) -> PersonaCard:
    """创建人设卡片。"""
    async with SessionLocal() as session:
        persona_id = f"PERS-{datetime.now().strftime('%Y%m%d')}-{random.randint(100, 999)}"

        persona = PersonaCard(
            persona_id=persona_id,
            name=name,
            tone=tone,
            categories=categories or [],
            platforms=platforms or [],
            backstory=backstory,
            selling_style=selling_style,
            catchphrases=catchphrases or [],
            interests=interests or [],
            personality_traits=personality_traits or [],
            emoji_frequency=emoji_frequency,
            sentence_length=sentence_length,
            formality_level=formality_level,
            age_range=age_range,
            gender=gender,
            location=location,
            avatar_style=avatar_style,
            is_default=is_default,
            status=PersonaStatus.ACTIVE,
            extra=extra or {},
        )
        session.add(persona)
        await session.flush()
        await session.commit()
        await session.refresh(persona)

        log.info("创建人设卡片: %s (%s)", name, persona_id)
        return persona


async def get_persona(persona_id: str) -> PersonaCard | None:
    """获取人设卡片详情。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(PersonaCard).where(PersonaCard.persona_id == persona_id)
        )
        return result.scalars().first()


async def get_default_persona() -> PersonaCard | None:
    """获取默认人设卡片。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(PersonaCard).where(PersonaCard.is_default == True)
        )
        return result.scalars().first()


async def list_personas(
    status: PersonaStatus | None = None,
    category: str | None = None,
    platform: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[PersonaCard]:
    """列出人设卡片列表。"""
    async with SessionLocal() as session:
        stmt = select(PersonaCard)

        if status:
            stmt = stmt.where(PersonaCard.status == status)
        if category:
            stmt = stmt.where(PersonaCard.categories.contains([category]))
        if platform:
            stmt = stmt.where(PersonaCard.platforms.contains([platform]))

        stmt = stmt.order_by(PersonaCard.is_default.desc(), PersonaCard.created_at.desc())
        stmt = stmt.limit(limit).offset(offset)

        result = await session.execute(stmt)
        return result.scalars().all()


async def update_persona(persona_id: str, **kwargs) -> PersonaCard | None:
    """更新人设卡片。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(PersonaCard).where(PersonaCard.persona_id == persona_id)
        )
        persona = result.scalars().first()
        if not persona:
            return None

        for key, value in kwargs.items():
            if hasattr(persona, key) and value is not None:
                setattr(persona, key, value)

        await session.commit()
        await session.refresh(persona)
        return persona


async def seed_preset_personas() -> int:
    """初始化预设人设卡片。"""
    count = 0
    for preset in PRESET_PERSONAS:
        # 检查是否已存在同名人设
        existing = await _find_persona_by_name(preset["name"])
        if existing:
            continue

        await create_persona(**preset)
        count += 1

    log.info("初始化预设人设: %d 个", count)
    return count


async def _find_persona_by_name(name: str) -> PersonaCard | None:
    """按名称查找人设。"""
    async with SessionLocal() as session:
        result = await session.execute(
            select(PersonaCard).where(PersonaCard.name == name)
        )
        return result.scalars().first()


# ================================================================
# 人设匹配
# ================================================================

async def match_persona_for_product(
    category: str = "",
    platform: str = "xianyu",
    product_type: str = "physical",
) -> PersonaCard | None:
    """为商品匹配最合适的人设。

    匹配规则:
    1. 优先匹配品类和平台都符合的人设
    2. 其次匹配平台符合的人设
    3. 最后返回默认人设
    """
    async with SessionLocal() as session:
        # 尝试精确匹配（品类+平台）
        if category:
            result = await session.execute(
                select(PersonaCard)
                .where(
                    PersonaCard.status == PersonaStatus.ACTIVE,
                    PersonaCard.categories.contains([category]),
                    PersonaCard.platforms.contains([platform]),
                )
                .order_by(PersonaCard.is_default.desc(), PersonaCard.use_count.desc())
                .limit(1)
            )
            persona = result.scalars().first()
            if persona:
                return persona

        # 尝试平台匹配
        result = await session.execute(
            select(PersonaCard)
            .where(
                PersonaCard.status == PersonaStatus.ACTIVE,
                PersonaCard.platforms.contains([platform]),
            )
            .order_by(PersonaCard.is_default.desc(), PersonaCard.use_count.desc())
            .limit(1)
        )
        persona = result.scalars().first()
        if persona:
            return persona

        # 返回默认人设
        result = await session.execute(
            select(PersonaCard).where(PersonaCard.is_default == True)
        )
        return result.scalars().first()


# ================================================================
# 人设化文案生成
# ================================================================

@dataclass
class ProductInfo:
    """商品信息，用于生成人设化描述。"""
    name: str
    price_yuan: float
    condition: str = "99新"  # 全新/99新/95新/9成新/8成新
    category: str = ""
    brand: str = ""
    purchase_date: str = ""  # 购入时间
    reason: str = ""  # 出售原因
    features: list[str] = None  # 商品特点
    flaws: list[str] = None  # 瑕疵说明
    accessories: list[str] = None  # 配件清单
    original_price: float = 0  # 原价


_EMOJI_BY_TONE = {
    PersonaTone.CASUAL: ["👍", "✨", "💯", "🙏", "😅"],
    PersonaTone.PROFESSIONAL: ["✅", "📦", "🔍", "💼", "⚡"],
    PersonaTone.FRIENDLY: ["🥰", "💕", "🌸", "✨", "💗", "🎀"],
    PersonaTone.PLAYFUL: ["😂", "🤣", "💀", "🔥", "💖", "🥺", "✨"],
    PersonaTone.MINIMAL: ["·", "—", "", "", ""],
}


def _add_emojis(text: str, persona: PersonaCard) -> str:
    """根据人设的表情使用频率，在文本中适度添加表情。"""
    if persona.emoji_frequency <= 0.05:
        return text

    emojis = _EMOJI_BY_TONE.get(persona.tone, ["✨"])
    sentences = re.split(r'(?<=[。！？.!?])', text)
    result = []

    for i, sentence in enumerate(sentences):
        sentence = sentence.strip()
        if not sentence:
            continue
        # 根据频率决定是否加表情
        if random.random() < persona.emoji_frequency:
            emoji = random.choice(emojis)
            sentence = sentence + " " + emoji
        result.append(sentence)

    return " ".join(result)


def _adjust_sentence_length(text: str, persona: PersonaCard) -> str:
    """根据人设调整句子长度。"""
    if persona.sentence_length == "long":
        return text  # 长句保持原样

    # 短句：把长句拆成短句
    sentences = re.split(r'[,，;；]', text)
    if persona.sentence_length == "short" and len(sentences) > 1:
        return "。".join(s.strip() for s in sentences if s.strip()) + "。"

    return text


def _apply_tone_vocab(text: str, persona: PersonaCard) -> str:
    """根据人设调性替换常用词汇。"""
    replacements = {}

    if persona.tone == PersonaTone.CASUAL:
        replacements = {
            "非常": "挺",
            "优秀": "不错",
            "购买": "买",
            "出售": "出",
            "商品": "东西",
            "使用": "用",
        }
    elif persona.tone == PersonaTone.FRIENDLY:
        replacements = {
            "你好": "姐妹～",
            "购买": "入的",
            "很好": "超好用的",
            "不错": "绝绝子",
            "出售": "出给有缘的姐妹",
        }
    elif persona.tone == PersonaTone.PROFESSIONAL:
        replacements = {
            "东西": "商品",
            "买的": "采购的",
            "出": "出售",
            "没问题": "功能完好",
            "挺好的": "品质优良",
        }
    elif persona.tone == PersonaTone.PLAYFUL:
        replacements = {
            "很好": "真的绝了",
            "不错": "谁懂啊真的超好",
            "出售": "含泪出",
            "购买": "冲动消费入的",
            "使用": "宠幸过",
        }
    elif persona.tone == PersonaTone.MINIMAL:
        replacements = {
            "非常": "",
            "特别": "",
            "真的": "",
            "超级": "",
        }

    result = text
    for old, new in replacements.items():
        result = result.replace(old, new)

    return result


def _add_catchphrase(text: str, persona: PersonaCard) -> str:
    """在适当位置加入人设的口头禅。"""
    if not persona.catchphrases:
        return text

    # 30% 概率在开头加一句口头禅
    if random.random() < 0.3:
        phrase = random.choice(persona.catchphrases)
        text = f"{phrase}～\n{text}"

    # 50% 概率在结尾加一句
    if random.random() < 0.5:
        phrase = random.choice(persona.catchphrases)
        text = f"{text}\n{phrase}😉" if persona.emoji_frequency > 0.3 else f"{text}\n{phrase}"

    return text


async def generate_persona_description(
    product: ProductInfo,
    persona: PersonaCard | None = None,
    platform: str = "xianyu",
) -> dict:
    """生成人设化的商品描述。

    Args:
        product: 商品信息
        persona: 人设卡片（None 则自动匹配）
        platform: 目标平台

    Returns:
        {
            title: 人设化标题,
            description: 人设化描述,
            persona_id: 使用的人设ID,
            persona_name: 人设名称,
        }
    """
    # 自动匹配人设
    if persona is None:
        persona = await match_persona_for_product(
            category=product.category,
            platform=platform,
        )

    if persona is None:
        # 没有人设时，尝试初始化预设
        await seed_preset_personas()
        persona = await get_default_persona()

    if persona is None:
        # 最后的 fallback：创建一个基础人设
        persona = await create_persona(name="默认卖家", is_default=True)

    # 生成基础描述
    base_desc = _build_base_description(product)

    # 应用人设化处理
    description = base_desc
    description = _apply_tone_vocab(description, persona)
    description = _adjust_sentence_length(description, persona)
    description = _add_emojis(description, persona)
    description = _add_catchphrase(description, persona)

    # 生成人设化标题
    title = _generate_persona_title(product, persona)

    # 增加使用计数
    async with SessionLocal() as session:
        result = await session.execute(
            select(PersonaCard).where(PersonaCard.id == persona.id)
        )
        db_persona = result.scalars().first()
        if db_persona:
            db_persona.use_count += 1
            await session.commit()

    return {
        "title": title,
        "description": description,
        "persona_id": persona.persona_id,
        "persona_name": persona.name,
        "tone": persona.tone.value if hasattr(persona.tone, 'value') else str(persona.tone),
        "platform": platform,
    }


def _build_base_description(product: ProductInfo) -> str:
    """构建基础商品描述。"""
    parts = []

    # 开头：成色 + 商品名
    parts.append(f"{product.condition} {product.name}")

    # 品牌
    if product.brand:
        parts.append(f"品牌：{product.brand}")

    # 购入时间
    if product.purchase_date:
        parts.append(f"购入时间：{product.purchase_date}")

    # 出售原因
    if product.reason:
        parts.append(f"出售原因：{product.reason}")

    # 特点
    if product.features:
        features_text = "、".join(product.features)
        parts.append(f"特点：{features_text}")

    # 瑕疵说明（诚实描述，增加信任）
    if product.flaws:
        flaws_text = "、".join(product.flaws)
        parts.append(f"瑕疵说明：{flaws_text}，介意勿拍")

    # 配件
    if product.accessories:
        acc_text = "、".join(product.accessories)
        parts.append(f"配件：{acc_text}")

    # 价格对比
    if product.original_price > 0 and product.original_price > product.price_yuan:
        discount = (1 - product.price_yuan / product.original_price) * 100
        parts.append(f"原价{product.original_price:.0f}元，现在{product.price_yuan:.0f}元出，相当于{discount:.0f}折")

    # 结尾
    parts.append("功能完好，正常使用痕迹，拍下后48小时内发货")

    return "。".join(parts) + "。"


def _generate_persona_title(product: ProductInfo, persona: PersonaCard) -> str:
    """生成人设化的商品标题。"""
    title_templates = {
        PersonaTone.CASUAL: [
            f"自用 {product.name} {product.condition} 出",
            f"{product.condition} {product.name} 随缘出",
            f"闲置 {product.name} 便宜出",
        ],
        PersonaTone.PROFESSIONAL: [
            f"{product.condition} {product.name} 品质保证",
            f"{product.name} {product.condition} 支持验货",
            f"{product.brand + ' ' if product.brand else ''}{product.name} 专业二手",
        ],
        PersonaTone.FRIENDLY: [
            f"超好用的{product.name}！忍痛出🥺",
            f"姐妹们！{product.condition}{product.name}便宜出",
            f"个人闲置 {product.name} 真的超好用",
        ],
        PersonaTone.PLAYFUL: [
            f"救命！这个{product.name}谁要啊😂",
            f"{product.condition}{product.name} 含泪出",
            f"出个{product.name} 送小礼物！🎁",
        ],
        PersonaTone.MINIMAL: [
            f"{product.name} {product.condition}",
            f"出 {product.name}",
            f"{product.brand + ' ' if product.brand else ''}{product.name}",
        ],
    }

    templates = title_templates.get(persona.tone, title_templates[PersonaTone.CASUAL])
    return random.choice(templates)


# ================================================================
# 人设化程度评估
# ================================================================

def evaluate_human_likeness(text: str) -> dict:
    """评估文案的人味程度。

    评估维度:
    - 口语化程度：是否包含口语化表达
    - 情感表达：是否有情感词和表情
    - 个人化：是否有个人经历/感受
    - 自然度：句子长度变化、标点多样性

    Returns:
        {
            score: 0-100 分,
            dimensions: {...},
            suggestions: [...],
        }
    """
    scores = {}
    suggestions = []

    # 1. 口语化程度
    oral_words = ["我", "自己", "真的", "觉得", "感觉", "就是", "其实", "嘛", "呀", "呢", "哈", "啦"]
    oral_count = sum(1 for w in oral_words if w in text)
    oral_score = min(100, oral_count * 10)
    scores["口语化"] = oral_score
    if oral_score < 30:
        suggestions.append("增加第一人称表述和口语化词汇，让文案更像真人")

    # 2. 情感表达
    emotion_words = ["喜欢", "爱", "超", "绝了", "忍痛", "推荐", "好", "棒", "满意"]
    emotion_count = sum(1 for w in emotion_words if w in text)
    emoji_count = len(re.findall(r'[\U00010000-\U0010ffff]', text))
    emotion_score = min(100, emotion_count * 15 + emoji_count * 10)
    scores["情感表达"] = emotion_score
    if emotion_score < 40:
        suggestions.append("适当加入情感词和表情符号，增加感染力")

    # 3. 个人化
    personal_markers = ["我", "我的", "自用", "个人", "买来", "用了", "闲置"]
    personal_count = sum(1 for w in personal_markers if w in text)
    personal_score = min(100, personal_count * 12)
    scores["个人化"] = personal_score
    if personal_score < 40:
        suggestions.append("加入个人使用经历和感受，增加真实感")

    # 4. 自然度（句子长度方差）
    sentences = re.split(r'[。！？.!?]', text)
    sentences = [s for s in sentences if s.strip()]
    if len(sentences) > 2:
        lengths = [len(s) for s in sentences]
        avg_len = sum(lengths) / len(lengths)
        variance = sum((l - avg_len) ** 2 for l in lengths) / len(lengths)
        # 句子长度有变化更自然
        natural_score = min(100, variance * 2)
    else:
        natural_score = 50
    scores["自然度"] = natural_score
    if natural_score < 30:
        suggestions.append("变化句子长度，避免整齐划一的节奏感")

    # 综合得分
    total_score = round(
        scores["口语化"] * 0.3
        + scores["情感表达"] * 0.3
        + scores["个人化"] * 0.25
        + scores["自然度"] * 0.15,
        1,
    )

    return {
        "score": total_score,
        "grade": "S" if total_score >= 85 else "A" if total_score >= 70 else "B" if total_score >= 50 else "C",
        "dimensions": scores,
        "suggestions": suggestions,
    }
