"""品类知识图谱 — 全品类套利知识库。

提供:
  - INITIAL_CATEGORIES: 初始品类树数据 (五大品类 / 多级层级)
  - ARBITRAGE_MODES: 六大套利模式元数据
  - seed_categories(): 将品类树写入数据库
  - get_category_tree(): 读取完整层级树
  - find_category_by_keyword(): 关键词文本匹配品类
  - get_category_by_code(): 按 code 精确获取品类

品类树结构:
  virtual      虚拟数字商品 (软件工具/数字内容/账号服务/AI生成商品)
  daily        实物-日常消费品 (美妆个护/家居日用/食品饮料/母婴用品)
  luxury       实物-高价值非标品 (二手奢侈品/二手车/古董艺术品/高端电子产品)
  trendy       实物-潮流收藏品 (潮玩手办/球鞋/球星卡牌/文玩手串/纪念币邮票)
  service      服务类 (本地生活服务/技能服务/代购跑腿)
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from empire.common.db import Category, SessionLocal

log = logging.getLogger("empire.arbitrage.category_graph")


# ======================================================================
# 六大套利模式定义
# ======================================================================
ARBITRAGE_MODES: list[dict[str, Any]] = [
    {
        "code": "info_gap",
        "name_cn": "信息差套利",
        "description": (
            "利用买卖双方信息不对称，在信息流通较差的渠道低价获取，"
            "在信息充分的渠道高价售出。典型场景：小众软件资源、行业内部资料、"
            "冷门特产、二手奢侈品鉴定信息等。"
        ),
        "suitable_categories": [
            "virtual.software",
            "virtual.content",
            "luxury.luxury_goods",
            "trendy.figure",
            "service.skill",
        ],
        "core_logic": "信息源不对称 → 低价获取 → 高价触达信息匮乏方",
    },
    {
        "code": "platform_gap",
        "name_cn": "平台差套利",
        "description": (
            "同一商品在不同平台存在价格差，通过跨平台搬运获利。"
            "典型场景：闲鱼低价收、淘宝/小红书高价出，"
            "或海外平台与国内平台的价差搬运。"
        ),
        "suitable_categories": [
            "daily.beauty",
            "daily.home",
            "virtual.account",
            "luxury.electronics",
            "trendy.sneakers",
        ],
        "core_logic": "平台A低价采购 → 平台B高价售出 → 价差即利润",
    },
    {
        "code": "region_gap",
        "name_cn": "地域差套利",
        "description": (
            "利用不同地域的供需失衡和价格差异进行跨地区搬运。"
            "典型场景：产地直采异地高价销售、海外代购回国、"
            "一线城市低价收下沉市场高价出。"
        ),
        "suitable_categories": [
            "daily.food",
            "daily.maternity",
            "luxury.car",
            "service.local",
            "service.purchasing",
        ],
        "core_logic": "低价地域采购 → 高价地域售出 → 物流成本 < 地域价差",
    },
    {
        "code": "time_gap",
        "name_cn": "时间差套利",
        "description": (
            "利用商品价格随时间波动的规律，在低价时囤入、高价时抛出。"
            "典型场景：限量潮玩发售日低价入手后溢价出、节日礼品节前囤货节后清仓、"
            "纪念币长期持有等。"
        ),
        "suitable_categories": [
            "trendy.figure",
            "trendy.sneakers",
            "trendy.cards",
            "trendy.coins_stamps",
            "luxury.antique",
        ],
        "core_logic": "低价时段囤入 → 高价时段抛出 → 时间窗口即利润空间",
    },
    {
        "code": "service_gap",
        "name_cn": "服务差套利",
        "description": (
            "通过将零散需求聚合、标准化，或以专业技能替代用户自行操作来赚取服务溢价。"
            "典型场景：代办业务、代设计代写、代预约代排队等。"
        ),
        "suitable_categories": [
            "service.local",
            "service.skill",
            "service.purchasing",
            "virtual.ai_gen",
        ],
        "core_logic": "用户时间/技能缺口 → 标准化服务填补 → 服务费即利润",
    },
    {
        "code": "content_gap",
        "name_cn": "内容差套利",
        "description": (
            "将原始信息/素材加工为高附加值内容产品后出售。"
            "典型场景：公开资料整理成付费指南、免费素材二次创作后售卖、"
            "AI生成内容包装出售等。"
        ),
        "suitable_categories": [
            "virtual.content",
            "virtual.ai_gen",
            "luxury.luxury_goods.jewelry",
            "trendy.cards",
            "trendy.beads",
        ],
        "core_logic": "零散原始内容 → 加工聚合增值 → 内容溢价即利润",
    },
]


# ======================================================================
# 辅助函数: 构建品类元数据
# ======================================================================
def _meta(
    arbitrage_modes: list[str],
    profit_range: list[int],
    transaction_cycle: str,
    auth_difficulty: str,
    logistics: str,
    risk: str,
    keywords: list[list[str]],
    platforms: list[str],
) -> dict[str, Any]:
    """构建标准品类元数据字典。"""
    return {
        "typical_arbitrage_modes": arbitrage_modes,
        "profit_range": profit_range,
        "transaction_cycle": transaction_cycle,
        "authentication_difficulty": auth_difficulty,
        "logistics_complexity": logistics,
        "risk_level": risk,
        "monitor_keywords": keywords,
        "recommended_platforms": platforms,
    }


# ======================================================================
# 初始品类树数据
# ======================================================================
INITIAL_CATEGORIES: list[dict[str, Any]] = [
    # ------------------------------------------------------------------ 虚拟数字商品
    {
        "code": "virtual",
        "name": "虚拟数字商品",
        "meta": _meta(
            arbitrage_modes=["info_gap", "content_gap", "platform_gap"],
            profit_range=[10, 2000],
            transaction_cycle="fast",
            auth_difficulty="low",
            logistics="low",
            risk="low",
            keywords=[["软件", "工具", "资源"], ["教程", "课程", "资料"], ["账号", "会员", "VIP"]],
            platforms=["xianyu", "taobao", "xiaohongshu", "wechat"],
        ),
        "children": [
            {
                "code": "virtual.software",
                "name": "软件工具",
                "meta": _meta(
                    arbitrage_modes=["info_gap", "platform_gap"],
                    profit_range=[20, 500],
                    transaction_cycle="fast",
                    auth_difficulty="low",
                    logistics="low",
                    risk="medium",
                    keywords=[["软件", "工具", "安装包"], ["破解版", "绿色版", "便携版"], ["激活码", "序列号", "license"]],
                    platforms=["xianyu", "taobao", "wechat"],
                ),
            },
            {
                "code": "virtual.content",
                "name": "数字内容",
                "meta": _meta(
                    arbitrage_modes=["info_gap", "content_gap"],
                    profit_range=[5, 300],
                    transaction_cycle="fast",
                    auth_difficulty="low",
                    logistics="low",
                    risk="low",
                    keywords=[["教程", "课程", "网课"], ["电子书", "PDF", "资料"], ["模板", "素材", "预设"]],
                    platforms=["xianyu", "taobao", "xiaohongshu", "bilibili"],
                ),
            },
            {
                "code": "virtual.account",
                "name": "账号服务",
                "meta": _meta(
                    arbitrage_modes=["platform_gap", "info_gap"],
                    profit_range=[10, 1000],
                    transaction_cycle="fast",
                    auth_difficulty="medium",
                    logistics="low",
                    risk="medium",
                    keywords=[["会员", "VIP", "订阅"], ["账号", "共享", "独享"], ["代充", "代开通", "低价"]],
                    platforms=["xianyu", "taobao", "wechat"],
                ),
            },
            {
                "code": "virtual.ai_gen",
                "name": "AI生成商品",
                "meta": _meta(
                    arbitrage_modes=["content_gap", "service_gap"],
                    profit_range=[10, 2000],
                    transaction_cycle="fast",
                    auth_difficulty="low",
                    logistics="low",
                    risk="low",
                    keywords=[["AI绘画", "AI生成", "Midjourney"], ["AI头像", "AI写真", "AI设计"], ["ChatGPT", "AI代写", "AI工具"]],
                    platforms=["xianyu", "taobao", "xiaohongshu", "douyin"],
                ),
            },
        ],
    },
    # ------------------------------------------------------------------ 实物-日常消费品
    {
        "code": "daily",
        "name": "实物-日常消费品",
        "meta": _meta(
            arbitrage_modes=["platform_gap", "region_gap"],
            profit_range=[5, 200],
            transaction_cycle="fast",
            auth_difficulty="low",
            logistics="medium",
            risk="low",
            keywords=[["低价", "清仓", "捡漏"], ["求购", "哪里买", "便宜"], ["闲置", "转让", "出"]],
            platforms=["xianyu", "taobao", "pinduoduo", "xiaohongshu"],
        ),
        "children": [
            {
                "code": "daily.beauty",
                "name": "美妆个护",
                "meta": _meta(
                    arbitrage_modes=["platform_gap", "region_gap"],
                    profit_range=[10, 300],
                    transaction_cycle="fast",
                    auth_difficulty="medium",
                    logistics="medium",
                    risk="medium",
                    keywords=[["口红", "粉底", "护肤"], ["小样", "正装", "免税"], ["临期", "清仓", "低价"]],
                    platforms=["xianyu", "taobao", "xiaohongshu", "douyin"],
                ),
            },
            {
                "code": "daily.home",
                "name": "家居日用",
                "meta": _meta(
                    arbitrage_modes=["platform_gap", "info_gap"],
                    profit_range=[5, 150],
                    transaction_cycle="fast",
                    auth_difficulty="low",
                    logistics="medium",
                    risk="low",
                    keywords=[["收纳", "家居", "日用"], ["清仓", "低价", "工厂"], ["同款", "平替", "替代"]],
                    platforms=["xianyu", "taobao", "pinduoduo", "xiaohongshu"],
                ),
            },
            {
                "code": "daily.food",
                "name": "食品饮料",
                "meta": _meta(
                    arbitrage_modes=["region_gap", "time_gap"],
                    profit_range=[5, 100],
                    transaction_cycle="fast",
                    auth_difficulty="low",
                    logistics="medium",
                    risk="medium",
                    keywords=[["特产", "美食", "零食"], ["临期", "低价", "清仓"], ["代购", "哪里买", "求购"]],
                    platforms=["xianyu", "taobao", "pinduoduo", "douyin"],
                ),
            },
            {
                "code": "daily.maternity",
                "name": "母婴用品",
                "meta": _meta(
                    arbitrage_modes=["platform_gap", "region_gap"],
                    profit_range=[10, 300],
                    transaction_cycle="fast",
                    auth_difficulty="medium",
                    logistics="medium",
                    risk="medium",
                    keywords=[["奶粉", "纸尿裤", "母婴"], ["闲置", "出", "低价"], ["求购", "哪里买", "便宜"]],
                    platforms=["xianyu", "taobao", "xiaohongshu"],
                ),
            },
        ],
    },
    # ------------------------------------------------------------------ 实物-高价值非标品
    {
        "code": "luxury",
        "name": "实物-高价值非标品",
        "meta": _meta(
            arbitrage_modes=["info_gap", "platform_gap", "region_gap"],
            profit_range=[500, 50000],
            transaction_cycle="long_tail",
            auth_difficulty="high",
            logistics="high",
            risk="high",
            keywords=[["奢侈品", "LV", "Gucci"], ["二手", "闲置", "出"], ["鉴定", "真伪", "保真"]],
            platforms=["xianyu", "xiaohongshu", "zhuanzhuan", "douyin"],
        ),
        "children": [
            {
                "code": "luxury.luxury_goods",
                "name": "二手奢侈品",
                "meta": _meta(
                    arbitrage_modes=["info_gap", "platform_gap", "region_gap"],
                    profit_range=[500, 30000],
                    transaction_cycle="long_tail",
                    auth_difficulty="high",
                    logistics="medium",
                    risk="high",
                    keywords=[["奢侈品", "名牌", "大牌"], ["闲置", "出", "低价"], ["鉴定", "保真", "验货"]],
                    platforms=["xianyu", "xiaohongshu", "zhuanzhuan"],
                ),
                "children": [
                    {
                        "code": "luxury.luxury_goods.bag",
                        "name": "包袋",
                        "meta": _meta(
                            arbitrage_modes=["info_gap", "platform_gap", "region_gap"],
                            profit_range=[1000, 30000],
                            transaction_cycle="long_tail",
                            auth_difficulty="high",
                            logistics="low",
                            risk="high",
                            keywords=[["LV", "香奈儿", "爱马仕", "Gucci"], ["包", "手袋", "背包"], ["闲置", "出", "求购"]],
                            platforms=["xianyu", "xiaohongshu", "zhuanzhuan"],
                        ),
                    },
                    {
                        "code": "luxury.luxury_goods.watch",
                        "name": "腕表",
                        "meta": _meta(
                            arbitrage_modes=["info_gap", "platform_gap"],
                            profit_range=[2000, 50000],
                            transaction_cycle="long_tail",
                            auth_difficulty="high",
                            logistics="low",
                            risk="high",
                            keywords=[["劳力士", "欧米茄", "百达翡丽", "浪琴"], ["手表", "腕表", "机械表"], ["闲置", "回收", "求购"]],
                            platforms=["xianyu", "xiaohongshu", "zhuanzhuan"],
                        ),
                    },
                    {
                        "code": "luxury.luxury_goods.jewelry",
                        "name": "珠宝",
                        "meta": _meta(
                            arbitrage_modes=["info_gap", "platform_gap", "content_gap"],
                            profit_range=[500, 20000],
                            transaction_cycle="long_tail",
                            auth_difficulty="high",
                            logistics="low",
                            risk="high",
                            keywords=[["钻戒", "项链", "黄金", "翡翠"], ["珠宝", "首饰", "饰品"], ["闲置", "回收", "鉴定"]],
                            platforms=["xianyu", "xiaohongshu", "zhuanzhuan"],
                        ),
                    },
                ],
            },
            {
                "code": "luxury.car",
                "name": "二手车",
                "meta": _meta(
                    arbitrage_modes=["info_gap", "region_gap", "service_gap"],
                    profit_range=[5000, 50000],
                    transaction_cycle="long_tail",
                    auth_difficulty="high",
                    logistics="high",
                    risk="high",
                    keywords=[["二手车", "转让", "出售"], ["事故车", "泡水车", "低价"], ["过户", "验车", "检测"]],
                    platforms=["xianyu", "guazi", "dongchedi"],
                ),
            },
            {
                "code": "luxury.antique",
                "name": "古董艺术品",
                "meta": _meta(
                    arbitrage_modes=["info_gap", "content_gap", "time_gap"],
                    profit_range=[1000, 100000],
                    transaction_cycle="long_tail",
                    auth_difficulty="high",
                    logistics="high",
                    risk="high",
                    keywords=[["古董", "古玩", "收藏"], ["字画", "瓷器", "玉器"], ["鉴定", "拍卖", "出手"]],
                    platforms=["xianyu", "xiaohongshu", "kongbai"],
                ),
            },
            {
                "code": "luxury.electronics",
                "name": "高端电子产品",
                "meta": _meta(
                    arbitrage_modes=["info_gap", "platform_gap", "time_gap"],
                    profit_range=[500, 10000],
                    transaction_cycle="fast",
                    auth_difficulty="medium",
                    logistics="medium",
                    risk="medium",
                    keywords=[["iPhone", "MacBook", "iPad", "华为"], ["二手", "闲置", "出"], ["低价", "捡漏", "求购"]],
                    platforms=["xianyu", "zhuanzhuan", "taobao"],
                ),
            },
        ],
    },
    # ------------------------------------------------------------------ 实物-潮流收藏品
    {
        "code": "trendy",
        "name": "实物-潮流收藏品",
        "meta": _meta(
            arbitrage_modes=["info_gap", "time_gap", "platform_gap"],
            profit_range=[50, 10000],
            transaction_cycle="fast",
            auth_difficulty="medium",
            logistics="low",
            risk="medium",
            keywords=[["潮玩", "手办", "盲盒"], ["联名", "限量", "限定"], ["求购", "出", "闲置"]],
            platforms=["xianyu", "xiaohongshu", "douyin", "deyw"],
        ),
        "children": [
            {
                "code": "trendy.figure",
                "name": "潮玩手办",
                "meta": _meta(
                    arbitrage_modes=["info_gap", "time_gap", "platform_gap"],
                    profit_range=[50, 5000],
                    transaction_cycle="fast",
                    auth_difficulty="medium",
                    logistics="low",
                    risk="medium",
                    keywords=[["潮玩", "手办", "盲盒"], ["泡泡玛特", "Bearbrick", "KAWS"], ["求购", "出", "闲置"]],
                    platforms=["xianyu", "xiaohongshu", "douyin"],
                ),
                "children": [
                    {
                        "code": "trendy.figure.blind_box",
                        "name": "盲盒",
                        "meta": _meta(
                            arbitrage_modes=["info_gap", "time_gap"],
                            profit_range=[10, 500],
                            transaction_cycle="fast",
                            auth_difficulty="low",
                            logistics="low",
                            risk="low",
                            keywords=[["盲盒", "泡泡玛特", "SKULLPANDA"], ["隐藏款", "热门款", "端盒"], ["求购", "出", "闲置"]],
                            platforms=["xianyu", "xiaohongshu", "douyin"],
                        ),
                    },
                    {
                        "code": "trendy.figure.bearbrick",
                        "name": "Bearbrick",
                        "meta": _meta(
                            arbitrage_modes=["info_gap", "time_gap", "platform_gap"],
                            profit_range=[200, 5000],
                            transaction_cycle="fast",
                            auth_difficulty="medium",
                            logistics="low",
                            risk="medium",
                            keywords=[["Bearbrick", "积木熊", "BE@RBRICK"], ["限定", "联名", "1000%"], ["求购", "出", "闲置"]],
                            platforms=["xianyu", "xiaohongshu", "douyin"],
                        ),
                    },
                    {
                        "code": "trendy.figure.kaws",
                        "name": "KAWS",
                        "meta": _meta(
                            arbitrage_modes=["info_gap", "time_gap", "platform_gap"],
                            profit_range=[300, 8000],
                            transaction_cycle="fast",
                            auth_difficulty="medium",
                            logistics="low",
                            risk="medium",
                            keywords=[["KAWS", "companion", "BFF"], ["联名", "限定", "公仔"], ["求购", "出", "闲置"]],
                            platforms=["xianyu", "xiaohongshu", "douyin"],
                        ),
                    },
                ],
            },
            {
                "code": "trendy.sneakers",
                "name": "球鞋",
                "meta": _meta(
                    arbitrage_modes=["info_gap", "time_gap", "platform_gap"],
                    profit_range=[100, 5000],
                    transaction_cycle="fast",
                    auth_difficulty="medium",
                    logistics="medium",
                    risk="medium",
                    keywords=[["AJ", "Nike", "Yeezy", "dunk"], ["球鞋", "潮鞋", "限量"], ["求购", "出", "闲置"]],
                    platforms=["xianyu", "deyw", "xiaohongshu", "douyin"],
                ),
            },
            {
                "code": "trendy.cards",
                "name": "球星卡牌",
                "meta": _meta(
                    arbitrage_modes=["info_gap", "time_gap", "content_gap"],
                    profit_range=[50, 10000],
                    transaction_cycle="long_tail",
                    auth_difficulty="medium",
                    logistics="low",
                    risk="medium",
                    keywords=[["球星卡", "宝可梦卡", "游戏王"], ["稀有", "限量", "绝版"], ["求购", "出", "闲置"]],
                    platforms=["xianyu", "xiaohongshu", "douyin"],
                ),
            },
            {
                "code": "trendy.beads",
                "name": "文玩手串",
                "meta": _meta(
                    arbitrage_modes=["info_gap", "content_gap", "time_gap"],
                    profit_range=[50, 5000],
                    transaction_cycle="long_tail",
                    auth_difficulty="high",
                    logistics="low",
                    risk="medium",
                    keywords=[["手串", "菩提", "核桃", "橄榄核"], ["文玩", "盘玩", "包浆"], ["求购", "出", "闲置"]],
                    platforms=["xianyu", "xiaohongshu", "douyin"],
                ),
            },
            {
                "code": "trendy.coins_stamps",
                "name": "纪念币邮票",
                "meta": _meta(
                    arbitrage_modes=["info_gap", "time_gap", "content_gap"],
                    profit_range=[20, 5000],
                    transaction_cycle="long_tail",
                    auth_difficulty="medium",
                    logistics="low",
                    risk="low",
                    keywords=[["纪念币", "邮票", "钱币"], ["生肖币", "金银币", "老票"], ["求购", "出", "闲置"]],
                    platforms=["xianyu", "xiaohongshu", "douyin"],
                ),
            },
        ],
    },
    # ------------------------------------------------------------------ 服务类
    {
        "code": "service",
        "name": "服务类",
        "meta": _meta(
            arbitrage_modes=["service_gap", "info_gap", "region_gap"],
            profit_range=[20, 2000],
            transaction_cycle="fast",
            auth_difficulty="low",
            logistics="low",
            risk="low",
            keywords=[["代办", "代做", "代写"], ["服务", "定制", "预约"], ["求推荐", "哪里找", "便宜"]],
            platforms=["xianyu", "taobao", "xiaohongshu", "wechat"],
        ),
        "children": [
            {
                "code": "service.local",
                "name": "本地生活服务",
                "meta": _meta(
                    arbitrage_modes=["region_gap", "service_gap"],
                    profit_range=[20, 500],
                    transaction_cycle="fast",
                    auth_difficulty="low",
                    logistics="low",
                    risk="low",
                    keywords=[["代排", "代约", "代办"], ["美食", "餐厅", "探店"], ["低价", "折扣", "转让"]],
                    platforms=["xianyu", "xiaohongshu", "douyin", "meituan"],
                ),
            },
            {
                "code": "service.skill",
                "name": "技能服务",
                "meta": _meta(
                    arbitrage_modes=["service_gap", "info_gap", "content_gap"],
                    profit_range=[50, 2000],
                    transaction_cycle="fast",
                    auth_difficulty="low",
                    logistics="low",
                    risk="low",
                    keywords=[["代做", "代写", "代设计"], ["PPT", "论文", "设计", "代码"], ["接单", "服务", "定制"]],
                    platforms=["xianyu", "taobao", "xiaohongshu", "wechat"],
                ),
            },
            {
                "code": "service.purchasing",
                "name": "代购跑腿",
                "meta": _meta(
                    arbitrage_modes=["region_gap", "service_gap", "info_gap"],
                    profit_range=[20, 500],
                    transaction_cycle="fast",
                    auth_difficulty="low",
                    logistics="medium",
                    risk="low",
                    keywords=[["代购", "跑腿", "代买"], ["海外", "免税", "直邮"], ["求推荐", "哪里找", "便宜"]],
                    platforms=["xianyu", "taobao", "xiaohongshu", "wechat"],
                ),
            },
        ],
    },
]


# ======================================================================
# 内部辅助函数
# ======================================================================
def _flatten_keyword_pool() -> dict[str, list[str]]:
    """从 INITIAL_CATEGORIES 提取所有品类的关键词，返回 {code: [keywords]} 映射。"""
    pool: dict[str, list[str]] = {}

    def _walk(nodes: list[dict[str, Any]]) -> None:
        for node in nodes:
            meta = node.get("meta", {})
            kws: list[str] = []
            for group in meta.get("monitor_keywords", []):
                kws.extend(group)
            pool[node["code"]] = kws
            _walk(node.get("children", []))

    _walk(INITIAL_CATEGORIES)
    return pool


# 预构建关键词池 (模块加载时计算一次)
_KEYWORD_POOL: dict[str, list[str]] = _flatten_keyword_pool()


def _get_all_keywords_flat() -> list[tuple[str, str]]:
    """返回 [(keyword, category_code), ...] 的扁平列表，用于快速匹配。"""
    result: list[tuple[str, str]] = []
    for code, keywords in _KEYWORD_POOL.items():
        for kw in keywords:
            result.append((kw, code))
    # 按关键词长度降序排列，优先匹配长词
    result.sort(key=lambda x: len(x[0]), reverse=True)
    return result


# ======================================================================
# 数据库操作函数
# ======================================================================
async def seed_categories() -> int:
    """将初始品类树写入数据库 (幂等操作，已存在的 code 会被跳过)。

    Returns:
        新插入的品类节点数量。
    """
    inserted = 0

    async with SessionLocal() as session:
        # 查询已存在的 code 集合
        result = await session.execute(select(Category.code))
        existing_codes: set[str] = {row[0] for row in result.all()}

        # 递归插入品类节点
        async def _insert_node(
            node: dict[str, Any],
            parent_id: int | None,
            level: int,
        ) -> None:
            nonlocal inserted
            code = node["code"]
            if code in existing_codes:
                log.debug("品类 %s 已存在，跳过", code)
                return

            cat = Category(
                parent_id=parent_id,
                code=code,
                name=node["name"],
                level=level,
                meta=node.get("meta", {}),
                is_active=True,
                item_count=0,
            )
            session.add(cat)
            await session.flush()  # 获取自增 id
            inserted += 1
            log.info("插入品类 [%s] %s (level=%d)", code, node["name"], level)

            # 递归插入子节点
            for child in node.get("children", []):
                await _insert_node(child, cat.id, level + 1)

        for top_node in INITIAL_CATEGORIES:
            await _insert_node(top_node, None, 1)

        await session.commit()

    log.info("品类树写入完成，新增 %d 个节点", inserted)
    return inserted


async def get_category_tree() -> list[dict[str, Any]]:
    """获取完整品类树 (层级嵌套结构)。

    Returns:
        品类树列表，每个节点包含 id/code/name/level/meta/children 等字段。
    """
    async with SessionLocal() as session:
        result = await session.execute(
            select(Category).order_by(Category.level, Category.code)
        )
        all_cats: list[Category] = list(result.scalars().all())

    if not all_cats:
        return []

    # 构建 id -> 节点字典 映射
    node_map: dict[int, dict[str, Any]] = {}
    for cat in all_cats:
        node_map[cat.id] = {
            "id": cat.id,
            "parent_id": cat.parent_id,
            "code": cat.code,
            "name": cat.name,
            "level": cat.level,
            "meta": cat.meta or {},
            "is_active": cat.is_active,
            "item_count": cat.item_count,
            "children": [],
        }

    # 组装层级树
    roots: list[dict[str, Any]] = []
    for cat in all_cats:
        node = node_map[cat.id]
        if cat.parent_id is not None and cat.parent_id in node_map:
            node_map[cat.parent_id]["children"].append(node)
        else:
            roots.append(node)

    return roots


async def get_category_by_code(code: str) -> dict[str, Any] | None:
    """按 code 获取单个品类信息。

    Args:
        code: 品类编码，如 "virtual.software" 或 "trendy.figure.blind_box"。

    Returns:
        品类信息字典，不存在则返回 None。
    """
    async with SessionLocal() as session:
        result = await session.execute(
            select(Category).where(Category.code == code)
        )
        cat = result.scalars().first()

    if cat is None:
        return None

    return {
        "id": cat.id,
        "parent_id": cat.parent_id,
        "code": cat.code,
        "name": cat.name,
        "level": cat.level,
        "meta": cat.meta or {},
        "is_active": cat.is_active,
        "item_count": cat.item_count,
        "created_at": cat.created_at.isoformat() if cat.created_at else None,
    }


async def find_category_by_keyword(text: str) -> list[dict[str, Any]]:
    """通过关键词文本匹配品类。

    遍历所有品类的 monitor_keywords，检查是否出现在输入文本中。
    返回按匹配关键词数量降序排列的品类列表。

    Args:
        text: 待匹配的文本 (如帖子标题、商品描述等)。

    Returns:
        匹配的品类列表，每项包含品类信息和匹配到的关键词。
        无匹配时返回空列表。
    """
    if not text:
        return []

    text_lower = text.lower()

    async with SessionLocal() as session:
        result = await session.execute(
            select(Category).where(Category.is_active == True)  # noqa: E712
        )
        all_cats: list[Category] = list(result.scalars().all())

    if not all_cats:
        return []

    matches: list[dict[str, Any]] = []
    for cat in all_cats:
        meta = cat.meta or {}
        monitor_keywords: list[list[str]] = meta.get("monitor_keywords", [])
        if not monitor_keywords:
            continue

        matched_keywords: list[str] = []
        for group in monitor_keywords:
            for kw in group:
                if kw and kw.lower() in text_lower:
                    matched_keywords.append(kw)

        if matched_keywords:
            matches.append({
                "id": cat.id,
                "code": cat.code,
                "name": cat.name,
                "level": cat.level,
                "parent_id": cat.parent_id,
                "meta": meta,
                "matched_keywords": matched_keywords,
                "match_count": len(matched_keywords),
            })

    # 按匹配数量降序、层级升序 (更具体的品类优先) 排序
    matches.sort(key=lambda x: (-x["match_count"], x["level"]))
    return matches


def get_arbitrage_mode(code: str) -> dict[str, Any] | None:
    """按 code 获取套利模式定义 (同步函数)。

    Args:
        code: 套利模式编码，如 "info_gap"。

    Returns:
        套利模式字典，不存在则返回 None。
    """
    for mode in ARBITRAGE_MODES:
        if mode["code"] == code:
            return mode
    return None


def get_all_keyword_pairs() -> list[tuple[str, str]]:
    """获取所有 (关键词, 品类code) 对，供热点引擎使用。

    Returns:
        [(keyword, category_code), ...] 列表，按关键词长度降序排列。
    """
    return _get_all_keywords_flat()


def get_categories_by_arbitrage_mode(mode_code: str) -> list[str]:
    """获取适合某套利模式的所有品类 code 列表 (同步函数)。

    Args:
        mode_code: 套利模式编码。

    Returns:
        适合该模式的品类 code 列表。
    """
    mode = get_arbitrage_mode(mode_code)
    if mode is None:
        return []
    return list(mode.get("suitable_categories", []))


async def create_candidate_category(
    keyword: str,
    source_text: str = "",
    detected_platforms: list[str] | None = None,
) -> dict[str, Any] | None:
    """创建候选品类节点 — 当热点关键词无法映射到现有品类时自动调用。

    在品类树的"候选品类"分区下创建新节点，标记为 is_active=False (待审核)。
    收集关键词、来源文本、检测到的平台等信息，供运营者审核后正式加入图谱。

    Args:
        keyword: 无法映射的热点关键词。
        source_text: 触发该关键词的来源文本 (截取前500字符)。
        detected_platforms: 检测到该关键词的平台列表。

    Returns:
        新创建的品类节点信息，如果已存在则返回已有节点。失败返回 None。
    """
    if not keyword:
        return None

    # Note: cannot use backslash in f-string expression, so build in two steps
    _safe_kw = re.sub(r'[^a-zA-Z0-9\u4e00-\u9fff]', '_', keyword)[:30]
    candidate_code = f"candidate.{_safe_kw}"

    async with SessionLocal() as session:
        # 检查是否已存在相同候选品类
        result = await session.execute(
            select(Category).where(Category.code == candidate_code)
        )
        existing = result.scalars().first()
        if existing:
            # 更新出现次数和最近出现时间
            meta = existing.meta or {}
            meta["occurrence_count"] = meta.get("occurrence_count", 0) + 1
            meta["last_seen"] = datetime.now(timezone.utc).isoformat()
            if detected_platforms:
                seen_platforms = set(meta.get("detected_platforms", []))
                seen_platforms.update(detected_platforms)
                meta["detected_platforms"] = list(seen_platforms)
            existing.meta = meta
            await session.commit()
            log.info("候选品类已存在，更新出现次数: %s (count=%d)", candidate_code, meta["occurrence_count"])
            return {
                "id": existing.id,
                "code": existing.code,
                "name": existing.name,
                "is_candidate": True,
                "occurrence_count": meta["occurrence_count"],
            }

        # 确保候选根节点存在
        root_result = await session.execute(
            select(Category).where(Category.code == "candidate")
        )
        root = root_result.scalars().first()
        if root is None:
            root = Category(
                parent_id=None,
                code="candidate",
                name="候选品类 (待审核)",
                level=1,
                meta={
                    "typical_arbitrage_modes": ["info_gap", "platform_gap"],
                    "profit_range": [0, 0],
                    "transaction_cycle": "unknown",
                    "authentication_difficulty": "unknown",
                    "logistics_complexity": "unknown",
                    "risk_level": "unknown",
                    "monitor_keywords": [],
                    "recommended_platforms": detected_platforms or [],
                    "is_candidate_root": True,
                },
                is_active=False,
                item_count=0,
            )
            session.add(root)
            await session.flush()

        # 创建候选品类节点
        meta = {
            "typical_arbitrage_modes": [],  # 待运营者填写
            "profit_range": [0, 0],
            "transaction_cycle": "unknown",
            "authentication_difficulty": "unknown",
            "logistics_complexity": "unknown",
            "risk_level": "unknown",
            "monitor_keywords": [[keyword]],
            "recommended_platforms": detected_platforms or [],
            "is_candidate": True,
            "occurrence_count": 1,
            "first_seen": datetime.now(timezone.utc).isoformat(),
            "source_text_sample": source_text[:500] if source_text else "",
        }

        cat = Category(
            parent_id=root.id,
            code=candidate_code,
            name=f"候选: {keyword}",
            level=2,
            meta=meta,
            is_active=False,  # 候选品类默认不活跃
            item_count=0,
        )
        session.add(cat)
        await session.commit()

        log.info("创建候选品类节点: [%s] %s (keyword=%s)", candidate_code, cat.name, keyword)
        return {
            "id": cat.id,
            "code": cat.code,
            "name": cat.name,
            "is_candidate": True,
            "occurrence_count": 1,
        }
