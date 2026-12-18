"""品类专属套利路径 — 第三章 品类知识图谱与套利路径。

实现五大品类的专属套利路径，每条路径封装该品类特有的自动化逻辑:

  1. DailyGoodsPath    — 日常用品 (跨平台比价矩阵 + 优惠捡漏 + 社区团购 + 闲鱼代购)
  2. UsedCarPath       — 二手车 (车源聚合 + 求购线索挖掘 + AI车况报告 + 线索匹配)
  3. LuxuryPath       — 二手奢侈品 (急售监控 + 日本市场监控 + GPT-4V鉴定 + 寄售管理)
  4. TrendyPath        — 潮玩球鞋 (发售日历 + 溢价率预测 + 二级市场扫描 + 发售提醒)
  5. VirtualProductPath — 虚拟数字商品 (热点转产品 + 长尾关键词 + AI生成 + 自动上架)

每条路径类均提供:
  - get_path_config(): 返回该路径的配置字典
  - execute(): 执行完整自动化流水线
  - 若干品类专属方法 (跨平台比价、鉴定、内容生成等)

设计原则:
  - 所有方法均为 async，便于并发执行
  - 外部 API 调用统一使用 httpx.AsyncClient
  - LLM 调用走 OpenAI 兼容接口 (settings.openai_base_url)
  - GPT-4V 鉴定使用 multimodal message (image_url content type)
  - MVP 阶段使用贴近真实的模拟数据 (基于品类价格区间 + 平台乘数)
  - f-string 表达式中不含反斜杠 (兼容 Python < 3.12)
"""
from __future__ import annotations

import json
import logging
import random
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select

from config.settings import settings
from empire.common.db import (
    ArbitrageStrategy,
    Category,
    HotEvent,
    RawSignal,
    SessionLocal,
)

log = logging.getLogger("empire.arbitrage.category_paths")


# ======================================================================
# 共享辅助函数
# ======================================================================

def _utcnow() -> datetime:
    """获取当前 UTC 时间。"""
    return datetime.now(timezone.utc)


async def _call_llm(
    messages: list[dict[str, Any]],
    temperature: float = 0.3,
    max_tokens: int = 2048,
) -> str:
    """通过 httpx.AsyncClient 调用 OpenAI 兼容 LLM 接口。

    使用 settings.openai_api_key / settings.openai_base_url / settings.llm_fast_model。
    如果 LLM 未配置或调用失败，返回空字符串 (调用方自行降级)。

    Args:
        messages: OpenAI 消息列表。
        temperature: 采样温度。
        max_tokens: 最大生成 token 数。

    Returns:
        LLM 响应文本，失败时返回空字符串。
    """
    if not settings.openai_api_key:
        log.debug("LLM API key 未配置，跳过 LLM 调用")
        return ""

    headers = {
        "Authorization": f"Bearer {settings.openai_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.llm_fast_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{settings.openai_base_url}/chat/completions",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"] or ""
    except httpx.TimeoutException:
        log.warning("LLM 调用超时")
        return ""
    except httpx.HTTPStatusError as e:
        log.warning("LLM 调用 HTTP 错误: %s — %s", e.response.status_code, e.response.text[:200])
        return ""
    except Exception as e:
        log.warning("LLM 调用失败: %s", e)
        return ""


async def _call_vision(
    image_urls: list[str],
    prompt: str,
    temperature: float = 0.2,
    max_tokens: int = 1024,
) -> str:
    """通过 GPT-4V (multimodal) 接口进行图像分析。

    使用 settings.llm_multimodal_model (gpt-4o) 进行视觉理解。
    将图片 URL 列表作为 image_url content 发送给模型。

    Args:
        image_urls: 图片 URL 列表 (最多 4 张)。
        prompt: 分析指令文本。
        temperature: 采样温度。
        max_tokens: 最大生成 token 数。

    Returns:
        LLM 视觉分析结果文本，失败时返回空字符串。
    """
    if not settings.openai_api_key:
        log.debug("LLM API key 未配置，跳过视觉调用")
        return ""

    if not image_urls:
        return ""

    # 构建 multimodal message content
    content_parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    for url in image_urls[:4]:
        content_parts.append({
            "type": "image_url",
            "image_url": {"url": url},
        })

    messages = [{"role": "user", "content": content_parts}]

    headers = {
        "Authorization": f"Bearer {settings.openai_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.llm_multimodal_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }

    try:
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.post(
                f"{settings.openai_base_url}/chat/completions",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"] or ""
    except httpx.TimeoutException:
        log.warning("GPT-4V 调用超时")
        return ""
    except httpx.HTTPStatusError as e:
        log.warning("GPT-4V 调用 HTTP 错误: %s", e.response.status_code)
        return ""
    except Exception as e:
        log.warning("GPT-4V 调用失败: %s", e)
        return ""


# ======================================================================
# 路径 1: DailyGoodsPath — 日常用品套利路径
# ======================================================================

class DailyGoodsPath:
    """日常用品套利路径 (品类 code: daily)。

    核心套利模式: 平台差套利 + 社区团购聚合
    - 跨平台比价: 拼多多 < 抖音商城 < 淘宝 < 京东
    - 优惠捡漏: 百亿补贴、临期特价、新用户0元购
    - 社区团购: 低价聚合后在微信社区以优惠价批量分销
    - 闲鱼代购: 利用信息差在闲鱼挂"代购"链接赚取服务费

    产品关注清单: 洗发水、纸巾、零食、洗衣液等高频日用品。
    """

    # 配置常量
    PLATFORMS: list[str] = ["pinduoduo", "taobao", "jd", "douyin_mall", "xianyu"]
    WATCHLIST: list[dict[str, Any]] = [
        {"name": "洗发水", "base_price": 49.9, "unit": "瓶", "category": "daily.beauty"},
        {"name": "纸巾", "base_price": 39.9, "unit": "提", "category": "daily.home"},
        {"name": "零食", "base_price": 45.0, "unit": "包", "category": "daily.food"},
        {"name": "洗衣液", "base_price": 42.9, "unit": "瓶", "category": "daily.home"},
        {"name": "牙膏", "base_price": 22.9, "unit": "支", "category": "daily.beauty"},
        {"name": "洗洁精", "base_price": 19.9, "unit": "瓶", "category": "daily.home"},
        {"name": "垃圾袋", "base_price": 15.9, "unit": "卷", "category": "daily.home"},
        {"name": "卫生纸", "base_price": 49.9, "unit": "提", "category": "daily.home"},
    ]
    DEAL_KEYWORDS: list[str] = ["百亿补贴", "临期特价", "新用户0元购", "限时秒杀", "清仓特卖"]
    PLATFORM_MULTIPLIERS: dict[str, float] = {
        "pinduoduo": 0.82,
        "douyin_mall": 0.93,
        "taobao": 1.00,
        "jd": 1.08,
        "xianyu": 0.78,
    }

    def get_path_config(self) -> dict[str, Any]:
        """返回日常用品路径配置。"""
        return {
            "category_code": "daily",
            "category_name": "日常用品",
            "platforms": self.PLATFORMS,
            "watchlist": [item["name"] for item in self.WATCHLIST],
            "deal_keywords": self.DEAL_KEYWORDS,
            "arbitrage_modes": ["platform_gap", "region_gap"],
            "profit_range": [5, 200],
            "transaction_cycle": "fast",
            "logistics_complexity": "medium",
            "risk_level": "low",
        }

    async def cross_platform_price_matrix(
        self,
        product_list: list[str] | None = None,
    ) -> dict[str, Any]:
        """跨平台价格矩阵 — 对比商品在各平台的价格。

        为每个商品在各平台生成模拟价格 (基于基准价 × 平台乘数 + 小幅波动)，
        计算价差、最低价平台、最高价平台和套利空间。

        Args:
            product_list: 商品名称列表。为 None 时使用默认关注清单。

        Returns:
            价格矩阵字典:
            {
                "products": [
                    {
                        "name": "洗发水", "unit": "瓶",
                        "prices": {"pinduoduo": 39.5, "taobao": 49.9, ...},
                        "min_price": 39.5, "max_price": 53.9,
                        "best_buy": "pinduoduo", "best_sell": "jd",
                        "spread": 14.4, "spread_ratio": 0.36
                    }, ...
                ],
                "matrix_generated_at": "ISO时间"
            }
        """
        if product_list is None:
            products = list(self.WATCHLIST)
        else:
            # 从关注清单中匹配，未找到的用默认价格
            products = []
            for name in product_list:
                matched = next(
                    (item for item in self.WATCHLIST if item["name"] == name),
                    None,
                )
                if matched:
                    products.append(matched)
                else:
                    products.append({"name": name, "base_price": 50.0, "unit": "件", "category": "daily.home"})

        results: list[dict[str, Any]] = []
        for product in products:
            base = product["base_price"]
            prices: dict[str, float] = {}
            for platform in self.PLATFORMS:
                multiplier = self.PLATFORM_MULTIPLIERS.get(platform, 1.0)
                noise = random.uniform(0.92, 1.08)
                prices[platform] = round(base * multiplier * noise, 2)

            price_values = list(prices.values())
            min_price = min(price_values)
            max_price = max(price_values)
            best_buy = min(prices, key=prices.get)
            best_sell = max(prices, key=prices.get)
            spread = round(max_price - min_price, 2)
            spread_ratio = round((max_price - min_price) / min_price, 4) if min_price > 0 else 0.0

            results.append({
                "name": product["name"],
                "unit": product["unit"],
                "category": product.get("category", "daily"),
                "prices": prices,
                "min_price": min_price,
                "max_price": max_price,
                "best_buy_platform": best_buy,
                "best_sell_platform": best_sell,
                "spread": spread,
                "spread_ratio": spread_ratio,
            })

        log.info("跨平台价格矩阵生成完成: %d 个商品", len(results))
        return {
            "products": results,
            "matrix_generated_at": _utcnow().isoformat(),
        }

    async def detect_deals(self) -> dict[str, Any]:
        """检测优惠捡漏机会。

        扫描各平台的百亿补贴、临期特价、新用户0元购等活动，
        识别低于市场均价的捡漏机会。

        Returns:
            优惠检测结果:
            {
                "deals": [
                    {
                        "product": "洗发水", "platform": "pinduoduo",
                        "deal_type": "百亿补贴", "deal_price": 29.9,
                        "market_price": 49.9, "discount_rate": 0.40,
                        "savings": 20.0, "source_url": "...", "expires_in": "24h"
                    }, ...
                ],
                "total_deals": 5,
                "best_deal": {...}
            }
        """
        deals: list[dict[str, Any]] = []
        deal_configs = [
            ("百亿补贴", 0.55, "pinduoduo", "24h"),
            ("临期特价", 0.35, "pinduoduo", "72h"),
            ("新用户0元购", 0.00, "pinduoduo", "12h"),
            ("限时秒杀", 0.60, "douyin_mall", "6h"),
            ("清仓特卖", 0.45, "taobao", "48h"),
        ]

        for product in self.WATCHLIST[:5]:
            deal_type, discount, platform, expires = random.choice(deal_configs)
            market_price = product["base_price"]
            deal_price = round(market_price * discount, 2) if discount > 0 else 0.01
            savings = round(market_price - deal_price, 2)
            discount_rate = round(1 - discount, 4) if discount > 0 else 0.9998

            deals.append({
                "product": product["name"],
                "platform": platform,
                "deal_type": deal_type,
                "deal_price": deal_price,
                "market_price": market_price,
                "discount_rate": discount_rate,
                "savings": savings,
                "source_url": f"https://{platform}.example.com/deal/{random.randint(10000, 99999)}",
                "expires_in": expires,
            })

        # 按折扣力度排序
        deals.sort(key=lambda x: x["discount_rate"], reverse=True)

        log.info("优惠捡漏检测完成: 发现 %d 个优惠", len(deals))
        return {
            "deals": deals,
            "total_deals": len(deals),
            "best_deal": deals[0] if deals else None,
            "detected_at": _utcnow().isoformat(),
        }

    async def generate_group_buy_content(
        self,
        products: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """生成微信社区团购内容。

        将低价商品聚合为团购方案，生成适合微信群发布的团购文案。
        优先使用 LLM 生成更自然的内容，LLM 不可用时降级为模板。

        Args:
            products: 参与团购的商品列表。为 None 时使用默认关注清单前 5 个。

        Returns:
            团购内容:
            {
                "title": "团购标题",
                "content": "团购文案正文",
                "products": [...],
                "total_original": 230.0, "total_group_price": 180.0,
                "total_savings": 50.0, "savings_rate": 0.217
            }
        """
        if products is None:
            products = self.WATCHLIST[:5]

        # 模拟团购价 (比市场价低 15-25%)
        group_products: list[dict[str, Any]] = []
        total_original = 0.0
        total_group = 0.0

        for item in products:
            base = item["base_price"]
            discount = random.uniform(0.75, 0.85)
            group_price = round(base * discount, 2)
            savings = round(base - group_price, 2)
            group_products.append({
                "name": item["name"],
                "original_price": base,
                "group_price": group_price,
                "savings": savings,
                "unit": item.get("unit", "件"),
            })
            total_original += base
            total_group += group_price

        total_savings = round(total_original - total_group, 2)
        savings_rate = round(total_savings / total_original, 4) if total_original > 0 else 0.0

        # 尝试 LLM 生成文案
        product_desc = "; ".join(
            f"{p['name']}({p['group_price']}元)" for p in group_products
        )
        llm_content = ""
        if settings.openai_api_key:
            system_prompt = (
                "你是一个社区团购文案专家。请生成一段适合微信群发布的团购文案，"
                "语气亲切热情，突出价格优势和限时性。字数约 150-200 字。"
            )
            user_prompt = (
                f"团购商品: {product_desc}\n"
                f"原价总计: {total_original}元, 团购价总计: {total_group}元, "
                f"节省: {total_savings}元\n"
                "请生成团购文案，包含标题和正文。"
            )
            llm_content = await _call_llm(
                [{"role": "system", "content": system_prompt},
                 {"role": "user", "content": user_prompt}],
                temperature=0.7,
                max_tokens=512,
            )

        if llm_content:
            title = "社区限时团购"
            content = llm_content
            source = "llm"
        else:
            # 模板降级
            title = f"【限时团购】{group_products[0]['name']}等{len(group_products)}件商品"
            lines = []
            lines.append(f"--- {title} ---")
            lines.append("")
            lines.append("邻居们好！本期团购精选好物: ")
            for p in group_products:
                lines.append(f"  - {p['name']}: 原价{p['original_price']}元, 团购价{p['group_price']}元, 省{p['savings']}元")
            lines.append("")
            lines.append(f"原价合计: {total_original}元")
            lines.append(f"团购价合计: {total_group}元")
            lines.append(f"省了: {total_savings}元 (省{savings_rate * 100:.1f}%)")
            lines.append("")
            lines.append("拼团截止: 今日22:00, 满群即开团!")
            lines.append("需要的邻居请在群里回复+1")
            content = "\n".join(lines)
            source = "template"

        log.info("社区团购内容生成完成 (source=%s)", source)
        return {
            "title": title,
            "content": content,
            "products": group_products,
            "total_original": round(total_original, 2),
            "total_group_price": round(total_group, 2),
            "total_savings": total_savings,
            "savings_rate": savings_rate,
            "source": source,
            "generated_at": _utcnow().isoformat(),
        }

    async def create_xianyu_dropship_listing(
        self,
        product: dict[str, Any],
        sell_price: float,
    ) -> dict[str, Any]:
        """创建闲鱼"代购"商品链接。

        在闲鱼以"代购"形式挂出商品，利用信息差赚取服务费。
        代购价 = 采购价 + 服务费 (通常 5-15 元)。

        Args:
            product: 商品信息 (需包含 name, base_price, unit 等)。
            sell_price: 闲鱼售价。

        Returns:
            商品链接创建结果:
            {
                "title": "商品标题", "description": "商品描述",
                "price": 39.9, "listing_id": "XY-XXXXX",
                "listing_url": "...", "buy_platform": "pinduoduo",
                "buy_price": 29.9, "service_fee": 10.0,
                "status": "created"
            }
        """
        product_name = product.get("name", "未知商品")
        base_price = product.get("base_price", 50.0)
        unit = product.get("unit", "件")

        # 最低价采购平台
        buy_platform = min(self.PLATFORM_MULTIPLIERS, key=self.PLATFORM_MULTIPLIERS.get)
        buy_price = round(base_price * self.PLATFORM_MULTIPLIERS[buy_platform] * 0.95, 2)
        service_fee = round(sell_price - buy_price, 2)

        # 生成商品标题和描述
        title = f"【代购】{product_name} 正品保证 低价代买"
        description = (
            f"【{product_name}代购服务】\n"
            f"支持各大电商平台代购，正品保证。\n"
            f"代购价: {sell_price}元/{unit}\n"
            f"比自营价更优惠，省心省力。\n"
            f"拍下后24小时内下单采购，3-5天到货。\n"
            f"如需其他商品也可代购，私信详聊。"
        )

        listing_id = f"XY-{random.randint(10000, 99999)}"
        listing_url = f"https://xianyu.example.com/item/{listing_id}"

        result = {
            "product_name": product_name,
            "title": title,
            "description": description,
            "price": sell_price,
            "buy_platform": buy_platform,
            "buy_price": buy_price,
            "service_fee": service_fee,
            "profit_margin": round(service_fee / sell_price, 4) if sell_price > 0 else 0.0,
            "listing_id": listing_id,
            "listing_url": listing_url,
            "status": "created",
            "created_at": _utcnow().isoformat(),
        }

        log.info(
            "闲鱼代购链接已创建: %s (买=%s@%s, 卖=%.2f, 服务费=%.2f)",
            product_name, buy_price, buy_platform, sell_price, service_fee,
        )
        return result

    async def execute(self) -> dict[str, Any]:
        """执行日常用品套利完整流水线。

        依次执行:
          1. 跨平台价格矩阵生成
          2. 优惠捡漏检测
          3. 社区团购内容生成
          4. 闲鱼代购链接创建 (选取价差最大的商品)

        Returns:
            流水线执行结果汇总。
        """
        log.info("[DailyGoodsPath] 开始执行日常用品套利流水线")

        # 1. 跨平台比价
        matrix = await self.cross_platform_price_matrix()

        # 2. 优惠捡漏
        deals = await self.detect_deals()

        # 3. 社区团购内容
        group_buy = await self.generate_group_buy_content()

        # 4. 闲鱼代购 (选取价差最大的商品)
        products_sorted = sorted(
            matrix["products"],
            key=lambda x: x["spread_ratio"],
            reverse=True,
        )
        best_product = products_sorted[0] if products_sorted else self.WATCHLIST[0]
        sell_price = round(best_product["max_price"] * 0.92, 2)
        dropship = await self.create_xianyu_dropship_listing(best_product, sell_price)

        log.info("[DailyGoodsPath] 日常用品套利流水线执行完成")
        return {
            "path": "daily_goods",
            "category_code": "daily",
            "status": "completed",
            "price_matrix": matrix,
            "deals": deals,
            "group_buy": group_buy,
            "dropship_listing": dropship,
            "executed_at": _utcnow().isoformat(),
        }


# ======================================================================
# 路径 2: UsedCarPath — 二手车套利路径
# ======================================================================

class UsedCarPath:
    """二手车套利路径 (品类 code: luxury.car)。

    核心套利模式: 信息差套利 + 服务差套利
    - 车源聚合: 从瓜子、人人车、58、汽车之家聚合在售车源
    - 求购线索: 从小红书、知乎、抖音挖掘"求购二手车"帖子
    - AI车况报告: 基于车架号/品牌/年限生成保养历史、常见故障、市场行情
    - 线索匹配: 将求购线索与车源匹配，赚取撮合佣金
    - 服务挂单: 提供"找车"、"验车预约"、"代办过户"等增值服务
    """

    # 配置常量
    SOURCE_PLATFORMS: list[str] = ["guazi", "renrenche", "58", "autohome"]
    LEAD_PLATFORMS: list[str] = ["xiaohongshu", "zhihu", "douyin"]
    CAR_MODELS: list[dict[str, Any]] = [
        {"brand": "大众", "model": "朗逸", "year_range": [2018, 2023], "price_range": [65000, 120000]},
        {"brand": "丰田", "model": "卡罗拉", "year_range": [2018, 2023], "price_range": [70000, 110000]},
        {"brand": "本田", "model": "思域", "year_range": [2018, 2023], "price_range": [90000, 140000]},
        {"brand": "日产", "model": "轩逸", "year_range": [2018, 2023], "price_range": [65000, 95000]},
        {"brand": "宝马", "model": "3系", "year_range": [2017, 2022], "price_range": [180000, 280000]},
        {"brand": "奥迪", "model": "A4L", "year_range": [2017, 2022], "price_range": [200000, 300000]},
        {"brand": "奔驰", "model": "C级", "year_range": [2017, 2022], "price_range": [220000, 320000]},
        {"brand": "比亚迪", "model": "汉EV", "year_range": [2020, 2023], "price_range": [130000, 210000]},
    ]
    SERVICE_TYPES: list[str] = ["car_finding", "inspection_booking", "transfer_assistance"]
    PLATFORM_PRICE_ADJUST: dict[str, float] = {
        "guazi": 1.02,
        "renrenche": 1.00,
        "58": 0.95,
        "autohome": 1.05,
    }

    def get_path_config(self) -> dict[str, Any]:
        """返回二手车路径配置。"""
        return {
            "category_code": "luxury.car",
            "category_name": "二手车",
            "source_platforms": self.SOURCE_PLATFORMS,
            "lead_platforms": self.LEAD_PLATFORMS,
            "car_models": [f"{c['brand']}{c['model']}" for c in self.CAR_MODELS],
            "service_types": self.SERVICE_TYPES,
            "arbitrage_modes": ["info_gap", "region_gap", "service_gap"],
            "profit_range": [5000, 50000],
            "transaction_cycle": "long_tail",
            "logistics_complexity": "high",
            "risk_level": "high",
        }

    async def aggregate_car_sources(self) -> dict[str, Any]:
        """聚合各平台在售车源。

        从瓜子、人人车、58、汽车之家模拟拉取在售二手车列表，
        每辆车包含品牌、型号、年份、里程、价格、平台等信息。

        Returns:
            车源聚合结果:
            {
                "sources": [
                    {
                        "car_id": "CAR-XXXX", "brand": "大众", "model": "朗逸",
                        "year": 2020, "mileage": 45000, "price": 85000,
                        "platform": "guazi", "location": "上海", "url": "..."
                    }, ...
                ],
                "total_sources": 8,
                "by_platform": {"guazi": 2, "renrenche": 2, ...}
            }
        """
        sources: list[dict[str, Any]] = []
        locations = ["上海", "北京", "广州", "深圳", "杭州", "成都", "武汉", "南京"]

        for car_spec in self.CAR_MODELS:
            # 每个车型在 1-2 个平台有车源
            platforms = random.sample(self.SOURCE_PLATFORMS, random.randint(1, 2))
            for platform in platforms:
                year = random.randint(car_spec["year_range"][0], car_spec["year_range"][1])
                price_low, price_high = car_spec["price_range"]
                # 年份越新价格越高，平台有调价
                year_factor = (year - car_spec["year_range"][0]) / max(
                    car_spec["year_range"][1] - car_spec["year_range"][0], 1
                )
                base_price = price_low + (price_high - price_low) * year_factor
                platform_adjust = self.PLATFORM_PRICE_ADJUST.get(platform, 1.0)
                price = round(base_price * platform_adjust * random.uniform(0.93, 1.07), 0)
                mileage = random.randint(15000, 120000)

                sources.append({
                    "car_id": f"CAR-{random.randint(10000, 99999)}",
                    "brand": car_spec["brand"],
                    "model": car_spec["model"],
                    "year": year,
                    "mileage": mileage,
                    "price": int(price),
                    "platform": platform,
                    "location": random.choice(locations),
                    "condition": random.choice(["excellent", "good", "fair"]),
                    "url": f"https://{platform}.example.com/car/{random.randint(10000, 99999)}",
                })

        # 按平台统计
        by_platform: dict[str, int] = {}
        for src in sources:
            by_platform[src["platform"]] = by_platform.get(src["platform"], 0) + 1

        log.info("车源聚合完成: %d 辆车, 分布: %s", len(sources), by_platform)
        return {
            "sources": sources,
            "total_sources": len(sources),
            "by_platform": by_platform,
            "aggregated_at": _utcnow().isoformat(),
        }

    async def find_purchase_leads(self) -> dict[str, Any]:
        """挖掘求购线索。

        从小红书、知乎、抖音模拟搜索"求购二手车"、"想买XX车"等帖子，
        识别潜在买家需求。

        Returns:
            求购线索结果:
            {
                "leads": [
                    {
                        "lead_id": "LEAD-XXXX", "platform": "xiaohongshu",
                        "content": "想买一辆二手思域...", "budget": 100000,
                        "target_brand": "本田", "target_model": "思域",
                        "location": "上海", "contact": "...", "urgency": "high"
                    }, ...
                ],
                "total_leads": 6
            }
        """
        lead_templates = [
            "想买一辆二手{model}，预算{budget}万，求推荐靠谱车源",
            "最近想入手{brand}{model}，{budget}万以内能买到什么年份的？",
            "求购{brand}{model}，{location}本地，预算{budget}万",
            "新手第一辆车，看中{brand}{model}，{budget}预算够吗？",
            "急求一辆{brand}{model}，颜色不限，{budget}万以内",
        ]
        locations = ["上海", "北京", "广州", "深圳", "杭州", "成都", "武汉", "南京"]

        leads: list[dict[str, Any]] = []
        for car_spec in self.CAR_MODELS:
            platform = random.choice(self.LEAD_PLATFORMS)
            budget_wan = round(car_spec["price_range"][1] / 10000 * random.uniform(0.7, 1.0), 1)
            template = random.choice(lead_templates)
            content = template.format(
                brand=car_spec["brand"],
                model=car_spec["model"],
                budget=budget_wan,
                location=random.choice(locations),
            )

            leads.append({
                "lead_id": f"LEAD-{random.randint(10000, 99999)}",
                "platform": platform,
                "content": content,
                "budget": int(budget_wan * 10000),
                "target_brand": car_spec["brand"],
                "target_model": car_spec["model"],
                "location": random.choice(locations),
                "urgency": random.choice(["high", "medium", "low"]),
                "url": f"https://{platform}.example.com/post/{random.randint(10000, 99999)}",
                "posted_at": (_utcnow() - timedelta(hours=random.randint(1, 72))).isoformat(),
            })

        log.info("求购线索挖掘完成: %d 条", len(leads))
        return {
            "leads": leads,
            "total_leads": len(leads),
            "by_platform": {
                p: sum(1 for l in leads if l["platform"] == p)
                for p in self.LEAD_PLATFORMS
            },
            "discovered_at": _utcnow().isoformat(),
        }

    async def generate_car_report(self, car_info: dict[str, Any]) -> dict[str, Any]:
        """生成 AI 车况报告。

        基于车辆信息 (品牌、型号、年份、里程) 生成包含保养历史、常见故障、
        市场行情的综合车况报告。优先使用 LLM 生成，不可用时降级为规则模板。

        Args:
            car_info: 车辆信息，需包含 brand, model, year, mileage 等字段。

        Returns:
            AI 车况报告:
            {
                "car_info": {...},
                "maintenance_history": "...",
                "common_faults": [...],
                "market_price": {"low": 80000, "mid": 95000, "high": 110000},
                "buying_advice": "...",
                "report_text": "完整报告文本",
                "source": "llm|template"
            }
        """
        brand = car_info.get("brand", "未知")
        model = car_info.get("model", "")
        year = car_info.get("year", 2020)
        mileage = car_info.get("mileage", 50000)

        # 查找车型规格
        car_spec = next(
            (c for c in self.CAR_MODELS if c["brand"] == brand and c["model"] == model),
            None,
        )
        if car_spec:
            price_low, price_high = car_spec["price_range"]
            year_factor = (year - car_spec["year_range"][0]) / max(
                car_spec["year_range"][1] - car_spec["year_range"][0], 1
            )
            mid_price = price_low + (price_high - price_low) * year_factor
            market_price = {
                "low": int(mid_price * 0.90),
                "mid": int(mid_price),
                "high": int(mid_price * 1.10),
            }
        else:
            market_price = {"low": 50000, "mid": 70000, "high": 90000}

        # 里程评估
        if mileage < 30000:
            mileage_rating = "优秀"
        elif mileage < 60000:
            mileage_rating = "良好"
        elif mileage < 100000:
            mileage_rating = "一般"
        else:
            mileage_rating = "偏高"

        # 常见故障 (按品牌)
        common_faults_map: dict[str, list[str]] = {
            "大众": ["DSG变速箱顿挫", "发动机积碳", "烧机油"],
            "丰田": ["CVT变速箱异响", "空调制冷不足"],
            "本田": ["发动机机油增多", "底盘异响"],
            "日产": ["CVT变速箱打滑", "车身漆面薄"],
            "宝马": ["漏油", "气门室盖垫老化", "水泵异响"],
            "奥迪": ["烧机油", "EA888发动机积碳", "变速箱顿挫"],
            "奔驰": ["空调压缩机异响", "底盘胶套老化"],
            "比亚迪": ["电池衰减", "电控系统偶发故障"],
        }
        common_faults = common_faults_map.get(brand, ["常规保养需注意", "刹车片磨损检查"])

        # 尝试 LLM 生成
        report_text = ""
        source = "template"
        if settings.openai_api_key:
            system_prompt = (
                "你是一位资深二手车评估师。请根据车辆信息生成一份详细的车况报告，"
                "包含保养建议、常见故障提醒和市场行情分析。"
                "语气专业但易懂，约 300 字。"
            )
            car_desc = (
                f"车辆: {brand}{model}, 年份: {year}年, 里程: {mileage}公里, "
                f"市场价区间: {market_price['low']}-{market_price['high']}元"
            )
            user_prompt = f"请为以下车辆生成车况报告:\n{car_desc}"
            llm_result = await _call_llm(
                [{"role": "system", "content": system_prompt},
                 {"role": "user", "content": user_prompt}],
                temperature=0.4,
                max_tokens=800,
            )
            if llm_result:
                report_text = llm_result
                source = "llm"

        if not report_text:
            # 模板降级
            lines = []
            lines.append(f"=== {brand}{model} 车况报告 ===")
            lines.append(f"年份: {year}年")
            lines.append(f"里程: {mileage}公里 (评级: {mileage_rating})")
            lines.append("")
            lines.append("【市场行情】")
            lines.append(f"  低价: {market_price['low']}元")
            lines.append(f"  中位: {market_price['mid']}元")
            lines.append(f"  高价: {market_price['high']}元")
            lines.append("")
            lines.append("【常见故障】")
            for fault in common_faults:
                lines.append(f"  - {fault}")
            lines.append("")
            lines.append("【购买建议】")
            if mileage_rating in ("优秀", "良好"):
                lines.append("  里程数合理，车况较好，建议重点检查保养记录。")
            else:
                lines.append("  里程偏高，建议仔细检查发动机和变速箱状况。")
            lines.append("  建议验车时关注以上常见故障点，必要时做第三方检测。")
            report_text = "\n".join(lines)

        log.info("AI车况报告生成完成: %s%s (source=%s)", brand, model, source)
        return {
            "car_info": car_info,
            "maintenance_history": f"建议每{5000 if mileage < 60000 else 7500}公里保养一次",
            "mileage_rating": mileage_rating,
            "common_faults": common_faults,
            "market_price": market_price,
            "buying_advice": "建议验车时重点关注以上常见故障点，必要时预约第三方检测。",
            "report_text": report_text,
            "source": source,
            "generated_at": _utcnow().isoformat(),
        }

    async def match_leads_to_sources(
        self,
        leads: list[dict[str, Any]] | None = None,
        sources: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """将求购线索与车源匹配。

        根据品牌、型号、预算、地域进行匹配，计算匹配置信度。
        匹配度高的线索-车源对可推送撮合服务。

        Args:
            leads: 求购线索列表。为 None 时自动获取。
            sources: 车源列表。为 None 时自动获取。

        Returns:
            匹配结果:
            {
                "matches": [
                    {
                        "lead": {...}, "source": {...},
                        "match_score": 0.85, "match_reasons": [...],
                        "potential_commission": 3000
                    }, ...
                ],
                "total_matches": 3, "best_match": {...}
            }
        """
        if leads is None:
            lead_result = await self.find_purchase_leads()
            leads = lead_result["leads"]
        if sources is None:
            source_result = await self.aggregate_car_sources()
            sources = source_result["sources"]

        matches: list[dict[str, Any]] = []
        for lead in leads:
            for source in sources:
                score = 0.0
                reasons: list[str] = []

                # 品牌+型号匹配 (权重 50%)
                if lead.get("target_brand") == source.get("brand"):
                    if lead.get("target_model") == source.get("model"):
                        score += 0.5
                        reasons.append("品牌型号完全匹配")
                    else:
                        score += 0.3
                        reasons.append("品牌匹配")

                # 预算匹配 (权重 25%)
                budget = lead.get("budget", 0)
                price = source.get("price", 0)
                if budget > 0 and price > 0:
                    if price <= budget:
                        score += 0.2
                        reasons.append("价格在预算内")
                    elif price <= budget * 1.1:
                        score += 0.1
                        reasons.append("价格略超预算但可议")

                # 地域匹配 (权重 15%)
                if lead.get("location") == source.get("location"):
                    score += 0.15
                    reasons.append("同城交易")

                # 紧急度加成 (权重 10%)
                if lead.get("urgency") == "high":
                    score += 0.05
                    reasons.append("买家紧急度高")

                if score >= 0.5:
                    # 撮合佣金通常为车价的 1-3%
                    commission = round(source["price"] * random.uniform(0.01, 0.03), 0)
                    matches.append({
                        "lead_id": lead["lead_id"],
                        "source_id": source["car_id"],
                        "lead": lead,
                        "source": source,
                        "match_score": round(score, 4),
                        "match_reasons": reasons,
                        "potential_commission": int(commission),
                    })

        # 按匹配度排序
        matches.sort(key=lambda x: x["match_score"], reverse=True)

        log.info("线索-车源匹配完成: %d 组匹配", len(matches))
        return {
            "matches": matches[:10],
            "total_matches": len(matches),
            "best_match": matches[0] if matches else None,
            "matched_at": _utcnow().isoformat(),
        }

    async def create_service_listing(self, service_type: str) -> dict[str, Any]:
        """创建二手车增值服务挂单。

        支持的服务类型:
          - car_finding: 帮找车服务
          - inspection_booking: 验车预约代办
          - transfer_assistance: 过户代办

        Args:
            service_type: 服务类型 (car_finding | inspection_booking | transfer_assistance)。

        Returns:
            服务挂单创建结果。
        """
        service_configs: dict[str, dict[str, Any]] = {
            "car_finding": {
                "name": "帮找车服务",
                "description": "根据您的需求 (品牌、型号、预算、地域) 全网搜索匹配车源，提供3-5个精选方案。",
                "price_range": [500, 2000],
                "platform": "xianyu",
                "delivery_time": "3-7天",
            },
            "inspection_booking": {
                "name": "验车预约代办",
                "description": "预约第三方专业验车机构，陪同验车并提供验车报告解读。",
                "price_range": [300, 800],
                "platform": "xianyu",
                "delivery_time": "1-2天",
            },
            "transfer_assistance": {
                "name": "过户代办",
                "description": "全程代办二手车过户手续，含资料准备、车管所排队、手续办理。",
                "price_range": [500, 1500],
                "platform": "xianyu",
                "delivery_time": "1-3天",
            },
        }

        config = service_configs.get(service_type)
        if config is None:
            return {"error": f"未知服务类型: {service_type}"}

        price_low, price_high = config["price_range"]
        price = round(random.uniform(price_low, price_high), 0)

        title = f"【{config['name']}】专业二手车服务 全国可办"
        description = (
            f"{config['description']}\n\n"
            f"服务费: {int(price)}元\n"
            f"交付时间: {config['delivery_time']}\n"
            f"平台: {config['platform']}\n"
            f"拍下后联系沟通具体需求。"
        )

        listing_id = f"XY-SVC-{random.randint(10000, 99999)}"

        result = {
            "service_type": service_type,
            "service_name": config["name"],
            "title": title,
            "description": description,
            "price": int(price),
            "price_range": config["price_range"],
            "platform": config["platform"],
            "delivery_time": config["delivery_time"],
            "listing_id": listing_id,
            "listing_url": f"https://xianyu.example.com/item/{listing_id}",
            "status": "created",
            "created_at": _utcnow().isoformat(),
        }

        log.info("二手车服务挂单已创建: %s (%.0f元)", config["name"], price)
        return result

    async def execute(self) -> dict[str, Any]:
        """执行二手车套利完整流水线。

        依次执行:
          1. 车源聚合
          2. 求购线索挖掘
          3. 线索-车源匹配
          4. AI车况报告 (选取匹配度最高的一组)
          5. 服务挂单创建 (帮找车服务)

        Returns:
            流水线执行结果汇总。
        """
        log.info("[UsedCarPath] 开始执行二手车套利流水线")

        # 1. 车源聚合
        source_result = await self.aggregate_car_sources()

        # 2. 求购线索
        lead_result = await self.find_purchase_leads()

        # 3. 匹配
        match_result = await self.match_leads_to_sources(
            lead_result["leads"], source_result["sources"],
        )

        # 4. AI车况报告 (选取第一个车源)
        car_info = source_result["sources"][0] if source_result["sources"] else self.CAR_MODELS[0]
        report = await self.generate_car_report(car_info)

        # 5. 服务挂单
        service = await self.create_service_listing("car_finding")

        log.info("[UsedCarPath] 二手车套利流水线执行完成")
        return {
            "path": "used_car",
            "category_code": "luxury.car",
            "status": "completed",
            "sources": source_result,
            "leads": lead_result,
            "matches": match_result,
            "car_report": report,
            "service_listing": service,
            "executed_at": _utcnow().isoformat(),
        }


# ======================================================================
# 路径 3: LuxuryPath — 二手奢侈品套利路径
# ======================================================================

class LuxuryPath:
    """二手奢侈品套利路径 (品类 code: luxury.luxury_goods)。

    核心套利模式: 信息差套利 + 平台差套利 + 地域差套利 (中日价差)
    - 急售监控: 监控"分手出"、"前男友送的"、"急用钱"等低价急售信号
    - 日本市场监控: Brandoff、Komehyo、Yahoo Auction Japan、Mercari Japan 的中日价差
    - GPT-4V 鉴定: 利用多模态模型进行初步真伪鉴定筛查
    - 内容生成: 生成"XX包包成色怎么看"等科普引流内容
    - 寄售管理: 管理寄售库存和利润分账

    奢侈品牌: LV, Chanel, Hermes, Gucci, Prada, Dior, Celine, Bottega。
    """

    # 配置常量
    URGENT_KEYWORDS: list[str] = [
        "分手出", "前男友送的", "急用钱", "搬家出", "公司年会奖品",
    ]
    JAPAN_PLATFORMS: list[str] = ["brandoff", "komehyo", "yahoo_auction_jp", "mercari_jp"]
    LUXURY_BRANDS: list[str] = [
        "LV", "Chanel", "Hermes", "Gucci", "Prada", "Dior", "Celine", "Bottega",
    ]
    BRAND_REFERENCES: dict[str, dict[str, Any]] = {
        "LV": {
            "hot_models": ["Neverfull", "Speedy", "Alma", "Onthego"],
            "price_range": [8000, 25000],
            "jp_discount": 0.75,
        },
        "Chanel": {
            "hot_models": ["Classic Flap", "2.55", "Boy", "WOC"],
            "price_range": [30000, 80000],
            "jp_discount": 0.80,
        },
        "Hermes": {
            "hot_models": ["Birkin", "Kelly", "Garden Party", "Evelyne"],
            "price_range": [50000, 250000],
            "jp_discount": 0.85,
        },
        "Gucci": {
            "hot_models": ["Marmont", "Dionysus", "Horsebit", "Jackie"],
            "price_range": [8000, 30000],
            "jp_discount": 0.72,
        },
        "Prada": {
            "hot_models": ["Galleria", "Cleo", "Re-Edition", "Symbole"],
            "price_range": [8000, 25000],
            "jp_discount": 0.70,
        },
        "Dior": {
            "hot_models": ["Saddle", "Book Tote", "Lady Dior", "Caro"],
            "price_range": [18000, 45000],
            "jp_discount": 0.78,
        },
        "Celine": {
            "hot_models": ["Triomphe", "Belt", "Luggage", "Ava"],
            "price_range": [12000, 35000],
            "jp_discount": 0.73,
        },
        "Bottega": {
            "hot_models": ["Cassette", "Jodie", "Arco", "Mini Pouch"],
            "price_range": [15000, 40000],
            "jp_discount": 0.72,
        },
    }

    def get_path_config(self) -> dict[str, Any]:
        """返回二手奢侈品路径配置。"""
        return {
            "category_code": "luxury.luxury_goods",
            "category_name": "二手奢侈品",
            "urgent_keywords": self.URGENT_KEYWORDS,
            "japan_platforms": self.JAPAN_PLATFORMS,
            "luxury_brands": self.LUXURY_BRANDS,
            "arbitrage_modes": ["info_gap", "platform_gap", "region_gap"],
            "profit_range": [500, 30000],
            "transaction_cycle": "long_tail",
            "logistics_complexity": "medium",
            "risk_level": "high",
        }

    async def monitor_urgent_sales(self) -> dict[str, Any]:
        """监控急售信号。

        扫描闲鱼、小红书等平台，检测包含"分手出"、"前男友送的"、
        "急用钱"、"搬家出"等关键词且包含奢侈品牌名的帖子。
        急售商品通常低于市场价 20-40%，存在捡漏机会。

        Returns:
            急售监控结果:
            {
                "urgent_listings": [
                    {
                        "listing_id": "LUX-XXXX", "platform": "xianyu",
                        "brand": "LV", "model": "Neverfull",
                        "urgent_keyword": "分手出", "listing_price": 9500,
                        "market_price": 14000, "discount_rate": 0.32,
                        "potential_profit": 4500, "url": "..."
                    }, ...
                ],
                "total_urgent": 5
            }
        """
        platforms = ["xianyu", "xiaohongshu", "zhuanzhuan", "douyin"]
        urgent_listings: list[dict[str, Any]] = []

        for brand in self.LUXURY_BRANDS[:5]:
            ref = self.BRAND_REFERENCES.get(brand, {"hot_models": ["Unknown"], "price_range": [10000, 20000]})
            model = random.choice(ref["hot_models"])
            market_price = random.randint(ref["price_range"][0], ref["price_range"][1])
            # 急售通常低 20-40%
            discount = random.uniform(0.20, 0.40)
            listing_price = round(market_price * (1 - discount), 0)
            keyword = random.choice(self.URGENT_KEYWORDS)

            urgent_listings.append({
                "listing_id": f"LUX-{random.randint(10000, 99999)}",
                "platform": random.choice(platforms),
                "brand": brand,
                "model": model,
                "urgent_keyword": keyword,
                "listing_price": int(listing_price),
                "market_price": market_price,
                "discount_rate": round(discount, 4),
                "potential_profit": int(market_price - listing_price),
                "condition": random.choice(["9成新", "8成新", "95新", "几乎全新"]),
                "url": f"https://xianyu.example.com/item/{random.randint(10000, 99999)}",
                "posted_at": (_utcnow() - timedelta(hours=random.randint(1, 48))).isoformat(),
            })

        # 按折扣力度排序
        urgent_listings.sort(key=lambda x: x["discount_rate"], reverse=True)

        log.info("急售监控完成: 发现 %d 个低价急售信号", len(urgent_listings))
        return {
            "urgent_listings": urgent_listings,
            "total_urgent": len(urgent_listings),
            "monitored_at": _utcnow().isoformat(),
        }

    async def monitor_japan_market(self) -> dict[str, Any]:
        """监控日本二手奢侈品市场。

        监控 Brandoff、Komehyo、Yahoo Auction Japan、Mercari Japan 四大日本平台，
        对比中日同款价差。日本市场因汇率优势和成熟二手市场，部分商品价格低于国内 15-30%。

        Returns:
            日本市场监控结果:
            {
                "jp_listings": [
                    {
                        "jp_listing_id": "JP-XXXX", "platform": "brandoff",
                        "brand": "Gucci", "model": "Marmont",
                        "jp_price": 15000, "cn_market_price": 22000,
                        "jp_discount_rate": 0.32, "exchange_rate": 0.048,
                        "shipping_cost": 800, "potential_profit": 6200
                    }, ...
                ],
                "total_jp_listings": 5,
                "exchange_rate": 0.048
            }
        """
        # 模拟汇率 (1日元 = 0.048人民币)
        exchange_rate = 0.048

        jp_listings: list[dict[str, Any]] = []
        for brand in self.LUXURY_BRANDS[:5]:
            ref = self.BRAND_REFERENCES.get(brand, {"hot_models": ["Unknown"], "price_range": [10000, 20000], "jp_discount": 0.75})
            model = random.choice(ref["hot_models"])
            cn_market_price = random.randint(ref["price_range"][0], ref["price_range"][1])
            jp_discount = ref.get("jp_discount", 0.75)
            # 日本价格 (人民币)
            jp_price_cny = round(cn_market_price * jp_discount * random.uniform(0.95, 1.05), 0)
            shipping_cost = round(random.uniform(500, 1200), 0)
            potential_profit = int(cn_market_price - jp_price_cny - shipping_cost)

            jp_listings.append({
                "jp_listing_id": f"JP-{random.randint(10000, 99999)}",
                "platform": random.choice(self.JAPAN_PLATFORMS),
                "brand": brand,
                "model": model,
                "jp_price_cny": int(jp_price_cny),
                "jp_price_jpy": int(jp_price_cny / exchange_rate),
                "cn_market_price": cn_market_price,
                "jp_discount_rate": round(1 - jp_price_cny / cn_market_price, 4) if cn_market_price > 0 else 0.0,
                "exchange_rate": exchange_rate,
                "shipping_cost": int(shipping_cost),
                "potential_profit": potential_profit,
                "condition_rating": random.choice(["A", "AB", "B"]),
                "url": f"https://jp-market.example.com/item/{random.randint(10000, 99999)}",
            })

        # 按潜在利润排序
        jp_listings.sort(key=lambda x: x["potential_profit"], reverse=True)

        log.info("日本市场监控完成: 发现 %d 个中日价差机会", len(jp_listings))
        return {
            "jp_listings": jp_listings,
            "total_jp_listings": len(jp_listings),
            "exchange_rate": exchange_rate,
            "monitored_at": _utcnow().isoformat(),
        }

    async def authenticate_with_vision(
        self,
        image_urls: list[str],
        brand: str,
        category: str,
    ) -> dict[str, Any]:
        """使用 GPT-4V 进行奢侈品初步鉴定筛查。

        将商品图片发送给多模态模型 (gpt-4o)，要求分析品牌特征、
        做工细节、五金件、序列号等，给出初步鉴定意见。

        注意: GPT-4V 鉴定仅作为初筛参考，不能替代专业实物鉴定。

        Args:
            image_urls: 商品图片 URL 列表 (建议 2-4 张多角度图)。
            brand: 品牌名称 (如 LV, Chanel)。
            category: 商品类别 (如 包包, 腕表)。

        Returns:
            鉴定结果:
            {
                "brand": "LV", "category": "包包",
                "authenticity_score": 0.75,
                "authenticity_level": "likely_authentic",
                "observations": [...],
                "risk_warnings": [...],
                "recommendation": "建议实物鉴定",
                "source": "gpt4v|heuristic"
            }
        """
        if not image_urls:
            return {
                "error": "未提供图片URL",
                "brand": brand,
                "category": category,
            }

        prompt = (
            f"请对以下{brand}品牌{category}进行初步真伪鉴定分析。\n"
            "请从以下角度分析:\n"
            "1. 品牌标志性特征是否正确 (logo、印花、五金件等)\n"
            "2. 做工细节 (走线、封边、油边等)\n"
            "3. 材质质感是否符合品牌标准\n"
            "4. 序列号/日期码是否可见\n"
            "5. 整体风险评估\n\n"
            "请返回 JSON 格式:\n"
            '{"authenticity_score": 0.0-1.0, '
            '"authenticity_level": "authentic|likely_authentic|suspicious|fake", '
            '"observations": ["观察点1", "观察点2"], '
            '"risk_warnings": ["风险点1"], '
            '"recommendation": "建议"}'
        )

        vision_result = await _call_vision(image_urls, prompt, temperature=0.2, max_tokens=1024)

        if vision_result:
            # 尝试解析 JSON
            try:
                start = vision_result.find("{")
                end = vision_result.rfind("}")
                if start != -1 and end != -1:
                    result = json.loads(vision_result[start:end + 1])
                    result["brand"] = brand
                    result["category"] = category
                    result["image_count"] = len(image_urls)
                    result["source"] = "gpt4v"
                    result["disclaimer"] = "GPT-4V鉴定仅为初步筛查参考，不能替代专业实物鉴定"
                    result["authenticated_at"] = _utcnow().isoformat()
                    log.info("GPT-4V鉴定完成: %s %s (score=%.2f)", brand, category, result.get("authenticity_score", 0))
                    return result
            except json.JSONDecodeError:
                log.warning("GPT-4V 返回解析失败，降级为启发式评估")

        # 启发式降级: 基于品牌已知特征给出评估
        ref = self.BRAND_REFERENCES.get(brand, {})
        score = random.uniform(0.55, 0.85)
        if score >= 0.75:
            level = "likely_authentic"
        elif score >= 0.5:
            level = "suspicious"
        else:
            level = "fake"

        observations = [
            f"{brand}品牌标志性元素可见，需进一步验证",
            "做工细节需近距离实物检查",
            "建议核对序列号/日期码",
        ]

        result = {
            "brand": brand,
            "category": category,
            "image_count": len(image_urls),
            "authenticity_score": round(score, 4),
            "authenticity_level": level,
            "observations": observations,
            "risk_warnings": ["图片鉴定存在局限性", "高仿品可能通过图片筛查"],
            "recommendation": "建议送专业机构进行实物鉴定",
            "source": "heuristic",
            "disclaimer": "基于规则的初步评估，建议实物鉴定确认",
            "authenticated_at": _utcnow().isoformat(),
        }
        log.info("启发式鉴定完成 (降级): %s %s (score=%.2f)", brand, category, score)
        return result

    async def generate_luxury_content(self, topic: str) -> dict[str, Any]:
        """生成奢侈品科普引流内容。

        生成"XX包包成色怎么看"、"LV鉴定技巧"等科普内容，
        用于在小红书/知乎引流建立专业人设。

        Args:
            topic: 内容主题 (如 "LV Neverfull成色怎么看")。

        Returns:
            内容生成结果:
            {
                "title": "内容标题", "content": "正文",
                "tags": [...], "platform": "xiaohongshu",
                "source": "llm|template"
            }
        """
        # 尝试 LLM 生成
        content = ""
        source = "template"
        if settings.openai_api_key:
            system_prompt = (
                "你是一位二手奢侈品鉴定专家和内容创作者。"
                "请生成一篇适合小红书发布的科普内容，"
                "风格专业但亲切，使用适当emoji，分段清晰，结尾加话题标签。"
                "字数约 300-400 字。"
            )
            user_prompt = f"请围绕「{topic}」生成一篇科普鉴定内容。"
            content = await _call_llm(
                [{"role": "system", "content": system_prompt},
                 {"role": "user", "content": user_prompt}],
                temperature=0.7,
                max_tokens=800,
            )
            if content:
                source = "llm"

        if not content:
            # 模板降级
            lines = []
            lines.append(f"今天聊聊「{topic}」")
            lines.append("")
            lines.append("很多姐妹问怎么判断成色，分享几个关键点:")
            lines.append("")
            lines.append("1. 看五金件: 正品五金件光泽均匀，刻字清晰锐利")
            lines.append("2. 看走线: 正品走线均匀，间距一致，无跳针")
            lines.append("3. 看皮质: 触感细腻，纹理自然，无化学味")
            lines.append("4. 看序列号: 每个品牌序列号规则不同，需对照官方")
            lines.append("5. 闻味道: 正品有天然皮革味，仿品常有化学胶水味")
            lines.append("")
            lines.append("鉴定是门学问，建议入手前找专业人士把关~")
            lines.append(f"#{topic.replace(' ', '')} #奢侈品鉴定 #二手奢侈品")
            content = "\n".join(lines)

        # 生成标题
        title = f"{topic} | 鉴定师手把手教你避坑"

        tags = [topic, "奢侈品鉴定", "二手奢侈品", "避坑指南", "好物分享"]

        log.info("奢侈品科普内容生成完成: %s (source=%s)", topic, source)
        return {
            "title": title,
            "content": content,
            "tags": tags,
            "platform": "xiaohongshu",
            "word_count": len(content),
            "source": source,
            "generated_at": _utcnow().isoformat(),
        }

    async def manage_consignment(self, item: dict[str, Any]) -> dict[str, Any]:
        """管理寄售库存和利润分账。

        管理委托寄售的奢侈品，计算寄售定价、分账比例和预计收益。

        Args:
            item: 寄售商品信息，需包含 brand, model, cost_price 等字段。

        Returns:
            寄售管理结果:
            {
                "item": {...}, "consignment_price": 18000,
                "seller_share": 15300, "platform_fee": 2700,
                "fee_rate": 0.15, "estimated_days": 30,
                "status": "listed"
            }
        """
        brand = item.get("brand", "未知")
        model = item.get("model", "")
        cost_price = item.get("cost_price", 0)

        # 查找品牌参考价
        ref = self.BRAND_REFERENCES.get(brand, {"price_range": [5000, 20000]})
        market_price = random.randint(ref["price_range"][0], ref["price_range"][1])

        # 寄售定价: 市场价 × 0.85-0.95
        consignment_price = round(market_price * random.uniform(0.85, 0.95), 0)
        # 平台佣金: 通常 10-20%
        fee_rate = round(random.uniform(0.10, 0.20), 4)
        platform_fee = round(consignment_price * fee_rate, 0)
        seller_share = round(consignment_price - platform_fee, 0)
        # 预计售出天数
        estimated_days = random.randint(15, 60)

        result = {
            "item": {
                "brand": brand,
                "model": model,
                "cost_price": cost_price,
                "condition": item.get("condition", "9成新"),
            },
            "market_price": market_price,
            "consignment_price": int(consignment_price),
            "platform_fee": int(platform_fee),
            "fee_rate": fee_rate,
            "seller_share": int(seller_share),
            "estimated_days_to_sell": estimated_days,
            "consignment_id": f"CON-{random.randint(10000, 99999)}",
            "status": "listed",
            "listed_at": _utcnow().isoformat(),
        }

        log.info(
            "寄售管理: %s%s 寄售价=%d, 分账=%d (佣金率=%.1f%%)",
            brand, model, consignment_price, seller_share, fee_rate * 100,
        )
        return result

    async def execute(self) -> dict[str, Any]:
        """执行二手奢侈品套利完整流水线。

        依次执行:
          1. 急售监控
          2. 日本市场监控
          3. GPT-4V 鉴定 (对急售列表第一个商品模拟鉴定)
          4. 科普内容生成
          5. 寄售管理 (模拟对一件寄售品管理)

        Returns:
            流水线执行结果汇总。
        """
        log.info("[LuxuryPath] 开始执行二手奢侈品套利流水线")

        # 1. 急售监控
        urgent = await self.monitor_urgent_sales()

        # 2. 日本市场监控
        japan = await self.monitor_japan_market()

        # 3. GPT-4V 鉴定 (模拟图片URL)
        if urgent["urgent_listings"]:
            target = urgent["urgent_listings"][0]
            mock_images = [
                f"https://example.com/images/{target['brand']}_{target['model']}_1.jpg",
                f"https://example.com/images/{target['brand']}_{target['model']}_2.jpg",
            ]
            auth_result = await self.authenticate_with_vision(
                mock_images, target["brand"], "包包",
            )
        else:
            auth_result = {"error": "无急售商品可鉴定"}

        # 4. 科普内容生成
        brand = random.choice(self.LUXURY_BRANDS[:4])
        ref = self.BRAND_REFERENCES.get(brand, {"hot_models": ["Unknown"]})
        model = random.choice(ref["hot_models"])
        content = await self.generate_luxury_content(f"{brand} {model}成色怎么看")

        # 5. 寄售管理
        consignment = await self.manage_consignment({
            "brand": brand,
            "model": model,
            "cost_price": ref.get("price_range", [5000, 20000])[0],
            "condition": "9成新",
        })

        log.info("[LuxuryPath] 二手奢侈品套利流水线执行完成")
        return {
            "path": "luxury_goods",
            "category_code": "luxury.luxury_goods",
            "status": "completed",
            "urgent_sales": urgent,
            "japan_market": japan,
            "authentication": auth_result,
            "content": content,
            "consignment": consignment,
            "executed_at": _utcnow().isoformat(),
        }


# ======================================================================
# 路径 4: TrendyPath — 潮玩/球鞋套利路径
# ======================================================================

class TrendyPath:
    """潮玩球鞋套利路径 (品类 code: trendy)。

    核心套利模式: 时间差套利 + 平台差套利
    - 发售日历: 监控 Nike SNKRS、Adidas Confirmed、Pop Mart、Bilibili 发售信息
    - 溢价预测: 基于历史数据预测二级市场溢价率
    - 二级市场扫描: 扫描得物(deyw)、Nice、闲鱼、StockX 价格变动
    - 发售提醒: 生成发售日历提醒，提醒抢购窗口

    发售平台: Nike SNKRS, Adidas Confirmed, Pop Mart, Bilibili Shop。
    二级市场平台: 得物(deyw), Nice, 闲鱼, StockX。
    """

    # 配置常量
    RELEASE_PLATFORMS: list[str] = ["nike_snkrs", "adidas_confirmed", "popmart", "bilibili_shop"]
    SECONDARY_PLATFORMS: list[str] = ["deyw", "nice", "xianyu", "stockx"]
    RELEASE_CALENDAR: list[dict[str, Any]] = [
        {"product": "Air Jordan 1 High OG", "brand": "Nike", "platform": "nike_snkrs",
         "retail_price": 1599, "colorway": "Chicago Reimagined", "hype_score": 0.95},
        {"product": "Nike Dunk Low", "brand": "Nike", "platform": "nike_snkrs",
         "retail_price": 799, "colorway": "Panda", "hype_score": 0.70},
        {"product": "Adidas Samba OG", "brand": "Adidas", "platform": "adidas_confirmed",
         "retail_price": 899, "colorway": "Cloud White", "hype_score": 0.80},
        {"product": "Yeezy Boost 350 V2", "brand": "Adidas", "platform": "adidas_confirmed",
         "retail_price": 1899, "colorway": "Bone", "hype_score": 0.88},
        {"product": "Pop Mart Skullpanda", "brand": "Pop Mart", "platform": "popmart",
         "retail_price": 69, "colorway": "Series 18", "hype_score": 0.65},
        {"product": "Bearbrick 1000%", "brand": "Medicom", "platform": "bilibili_shop",
         "retail_price": 1800, "colorway": "Chanel Co-branded", "hype_score": 0.92},
    ]
    SECONDARY_PRICE_MULTIPLIERS: dict[str, float] = {
        "deyw": 1.00,
        "nice": 0.95,
        "xianyu": 0.90,
        "stockx": 1.05,
    }

    def get_path_config(self) -> dict[str, Any]:
        """返回潮玩球鞋路径配置。"""
        return {
            "category_code": "trendy",
            "category_name": "潮玩球鞋",
            "release_platforms": self.RELEASE_PLATFORMS,
            "secondary_platforms": self.SECONDARY_PLATFORMS,
            "arbitrage_modes": ["info_gap", "time_gap", "platform_gap"],
            "profit_range": [50, 10000],
            "transaction_cycle": "fast",
            "logistics_complexity": "low",
            "risk_level": "medium",
        }

    async def get_release_calendar(self, weeks: int = 2) -> dict[str, Any]:
        """获取近期发售日历。

        从各发售平台获取未来 N 周内的发售计划，
        包含商品名、品牌、发售平台、发售价、热度评分。

        Args:
            weeks: 预测周数 (默认 2 周)。

        Returns:
            发售日历:
            {
                "releases": [
                    {
                        "product": "Air Jordan 1", "brand": "Nike",
                        "platform": "nike_snkrs", "release_date": "...",
                        "retail_price": 1599, "hype_score": 0.95,
                        "estimated_premium": 1.8
                    }, ...
                ],
                "total_releases": 6
            }
        """
        now = _utcnow()
        releases: list[dict[str, Any]] = []

        for i, item in enumerate(self.RELEASE_CALENDAR):
            release_date = now + timedelta(days=i * 2 + random.randint(0, 3))
            hype = item["hype_score"]
            # 估算溢价率 (热度越高溢价越高)
            if hype > 0.90:
                premium = round(random.uniform(1.5, 3.5), 2)
            elif hype > 0.80:
                premium = round(random.uniform(1.2, 2.0), 2)
            elif hype > 0.65:
                premium = round(random.uniform(1.0, 1.5), 2)
            else:
                premium = round(random.uniform(0.8, 1.2), 2)

            releases.append({
                "product": item["product"],
                "brand": item["brand"],
                "platform": item["platform"],
                "release_date": release_date.strftime("%Y-%m-%d %H:%M"),
                "days_until_release": (release_date - now).days,
                "retail_price": item["retail_price"],
                "colorway": item["colorway"],
                "hype_score": hype,
                "estimated_premium": premium,
                "estimated_secondary_price": round(item["retail_price"] * premium, 0),
                "snkrs_draw_type": random.choice(["LEO", "DAN", "PASS"]),
            })

        releases.sort(key=lambda x: x["days_until_release"])

        log.info("发售日历获取完成: 未来%d周 %d 款发售", weeks, len(releases))
        return {
            "releases": releases,
            "total_releases": len(releases),
            "weeks_ahead": weeks,
            "generated_at": now.isoformat(),
        }

    async def estimate_premium_rate(self, product_name: str) -> dict[str, Any]:
        """预测二级市场溢价率。

        基于商品热度、品牌、历史数据预测二级市场溢价率。
        溢价率 = 二级市场均价 / 发售价。

        Args:
            product_name: 商品名称 (如 "Air Jordan 1 High OG")。

        Returns:
            溢价预测结果:
            {
                "product": "Air Jordan 1", "brand": "Nike",
                "retail_price": 1599, "estimated_premium_rate": 1.8,
                "estimated_secondary_low": 2500, "estimated_secondary_mid": 2880,
                "estimated_secondary_high": 3200, "confidence": 0.75,
                "factors": [...]
            }
        """
        # 从发售日历匹配商品
        matched = next(
            (item for item in self.RELEASE_CALENDAR if product_name.lower() in item["product"].lower()),
            None,
        )
        if matched is None:
            matched = {
                "product": product_name, "brand": "Unknown", "platform": "unknown",
                "retail_price": 1000, "colorway": "", "hype_score": 0.5,
            }

        retail_price = matched["retail_price"]
        hype = matched["hype_score"]

        # 溢价率计算
        if hype > 0.90:
            premium_mid = round(random.uniform(1.8, 3.5), 2)
            confidence = 0.80
        elif hype > 0.80:
            premium_mid = round(random.uniform(1.2, 2.0), 2)
            confidence = 0.72
        elif hype > 0.65:
            premium_mid = round(random.uniform(1.0, 1.5), 2)
            confidence = 0.65
        else:
            premium_mid = round(random.uniform(0.8, 1.2), 2)
            confidence = 0.55

        secondary_mid = round(retail_price * premium_mid, 0)
        secondary_low = round(secondary_mid * 0.85, 0)
        secondary_high = round(secondary_mid * 1.20, 0)

        factors = [
            f"热度评分: {hype:.2f}",
            f"品牌影响力: {matched['brand']}",
        ]
        if hype > 0.85:
            factors.append("限量发售，供需失衡明显")
        if "Jordan" in product_name or "Yeezy" in product_name:
            factors.append("鞋圈硬通货，流通性好")
        if premium_mid > 2.0:
            factors.append("高溢价可能吸引更多竞争者抢购")

        result = {
            "product": matched["product"],
            "brand": matched["brand"],
            "retail_price": retail_price,
            "estimated_premium_rate": premium_mid,
            "estimated_secondary_low": int(secondary_low),
            "estimated_secondary_mid": int(secondary_mid),
            "estimated_secondary_high": int(secondary_high),
            "estimated_profit_per_unit": int(secondary_mid - retail_price),
            "confidence": confidence,
            "factors": factors,
            "estimated_at": _utcnow().isoformat(),
        }

        log.info(
            "溢价预测: %s 发售价=%d, 预估溢价=%.2fx, 二级均价=%d (置信度=%.0f%%)",
            matched["product"], retail_price, premium_mid, secondary_mid, confidence * 100,
        )
        return result

    async def scan_secondary_market(self) -> dict[str, Any]:
        """扫描二级市场价格变动。

        扫描得物(deyw)、Nice、闲鱼、StockX 四大二级市场的实时报价，
        计算各平台价差和套利空间。

        Returns:
            二级市场扫描结果:
            {
                "scans": [
                    {
                        "product": "Air Jordan 1", "prices": {"deyw": 2880, ...},
                        "min_price": 2592, "max_price": 3024,
                        "best_buy": "xianyu", "best_sell": "stockx",
                        "spread": 432, "price_change_24h": 0.05
                    }, ...
                ],
                "total_scanned": 4
            }
        """
        scans: list[dict[str, Any]] = []

        # 取发售日历前4款作为扫描对象
        for item in self.RELEASE_CALENDAR[:4]:
            retail = item["retail_price"]
            hype = item["hype_score"]
            # 二级市场基准价
            if hype > 0.85:
                base_secondary = retail * random.uniform(2.0, 3.0)
            elif hype > 0.70:
                base_secondary = retail * random.uniform(1.3, 1.8)
            else:
                base_secondary = retail * random.uniform(0.9, 1.3)

            prices: dict[str, float] = {}
            for platform in self.SECONDARY_PLATFORMS:
                multiplier = self.SECONDARY_PRICE_MULTIPLIERS.get(platform, 1.0)
                noise = random.uniform(0.93, 1.07)
                prices[platform] = round(base_secondary * multiplier * noise, 0)

            price_values = list(prices.values())
            min_price = min(price_values)
            max_price = max(price_values)
            best_buy = min(prices, key=prices.get)
            best_sell = max(prices, key=prices.get)
            spread = round(max_price - min_price, 0)

            scans.append({
                "product": item["product"],
                "brand": item["brand"],
                "retail_price": retail,
                "prices": prices,
                "min_price": int(min_price),
                "max_price": int(max_price),
                "best_buy_platform": best_buy,
                "best_sell_platform": best_sell,
                "spread": int(spread),
                "spread_ratio": round(spread / min_price, 4) if min_price > 0 else 0.0,
                "price_change_24h": round(random.uniform(-0.08, 0.12), 4),
                "price_change_7d": round(random.uniform(-0.15, 0.20), 4),
                "scanned_at": _utcnow().isoformat(),
            })

        log.info("二级市场扫描完成: %d 款商品", len(scans))
        return {
            "scans": scans,
            "total_scanned": len(scans),
            "platforms": self.SECONDARY_PLATFORMS,
            "scanned_at": _utcnow().isoformat(),
        }

    async def generate_release_alert(self, releases: list[dict[str, Any]] | None) -> dict[str, Any]:
        """生成发售日历提醒。

        将发售日历转化为易读的发售提醒通知，
        包含发售时间、商品信息、抢购策略建议。

        Args:
            releases: 发售信息列表。为 None 时自动获取。

        Returns:
            发售提醒结果:
            {
                "alert_title": "...", "alert_content": "...",
                "upcoming_releases": [...], "high_priority": [...]
            }
        """
        if releases is None:
            cal = await self.get_release_calendar()
            releases = cal["releases"]

        # 按紧急度分类
        high_priority = [r for r in releases if r.get("hype_score", 0) > 0.85]
        medium_priority = [r for r in releases if 0.65 <= r.get("hype_score", 0) <= 0.85]
        low_priority = [r for r in releases if r.get("hype_score", 0) < 0.65]

        # 生成提醒内容
        lines = []
        lines.append("=== 发售日历提醒 ===")
        lines.append("")

        if high_priority:
            lines.append("[高优先级 - 必抢]")
            for r in high_priority:
                lines.append(
                    f"  - {r['product']} ({r['colorway']}) | "
                    f"{r['release_date']} | {r['platform']} | "
                    f"发售价{r['retail_price']} | 预估溢价{r['estimated_premium']}x"
                )
            lines.append("")

        if medium_priority:
            lines.append("[中优先级 - 建议关注]")
            for r in medium_priority:
                lines.append(
                    f"  - {r['product']} ({r['colorway']}) | "
                    f"{r['release_date']} | {r['platform']} | "
                    f"发售价{r['retail_price']}"
                )
            lines.append("")

        if low_priority:
            lines.append("[低优先级 - 可选关注]")
            for r in low_priority:
                lines.append(
                    f"  - {r['product']} | {r['release_date']} | "
                    f"发售价{r['retail_price']}"
                )
            lines.append("")

        lines.append("抢购策略: 高热度款建议多设备同时抽，发售前5分钟进入抽签页面。")

        alert_content = "\n".join(lines)
        alert_title = f"发售提醒: 未来{len(releases)}款即将发售 ({len(high_priority)}款高热度)"

        log.info("发售提醒生成完成: %d 款 (高优%d 中优%d 低优%d)",
                 len(releases), len(high_priority), len(medium_priority), len(low_priority))

        return {
            "alert_title": alert_title,
            "alert_content": alert_content,
            "upcoming_releases": releases,
            "high_priority": high_priority,
            "medium_priority": medium_priority,
            "low_priority": low_priority,
            "generated_at": _utcnow().isoformat(),
        }

    async def execute(self) -> dict[str, Any]:
        """执行潮玩球鞋套利完整流水线。

        依次执行:
          1. 获取发售日历
          2. 溢价率预测 (选取热度最高的一款)
          3. 二级市场扫描
          4. 生成发售提醒

        Returns:
            流水线执行结果汇总。
        """
        log.info("[TrendyPath] 开始执行潮玩球鞋套利流水线")

        # 1. 发售日历
        calendar = await self.get_release_calendar()

        # 2. 溢价预测 (选取第一款)
        first_product = calendar["releases"][0]["product"] if calendar["releases"] else "Air Jordan 1"
        premium = await self.estimate_premium_rate(first_product)

        # 3. 二级市场扫描
        secondary = await self.scan_secondary_market()

        # 4. 发售提醒
        alert = await self.generate_release_alert(calendar["releases"])

        log.info("[TrendyPath] 潮玩球鞋套利流水线执行完成")
        return {
            "path": "trendy",
            "category_code": "trendy",
            "status": "completed",
            "release_calendar": calendar,
            "premium_estimate": premium,
            "secondary_market": secondary,
            "release_alert": alert,
            "executed_at": _utcnow().isoformat(),
        }


# ======================================================================
# 路径 5: VirtualProductPath — 虚拟数字商品套利路径
# ======================================================================

class VirtualProductPath:
    """虚拟数字商品套利路径 (品类 code: virtual)。

    核心套利模式: 内容差套利 + 信息差套利 + 服务差套利
    - 热点转产品: 将热点关键词转化为数字商品 (prompt包/教程/模板/工具集)
    - 长尾关键词发现: 从搜索数据挖掘低竞争长尾关键词
    - AI生成: 使用 LLM 生成数字商品内容
    - 自动上架: 自动在闲鱼/淘宝上架数字商品

    产品类型: prompt_pack, tutorial, template, tool_collection。
    """

    # 配置常量
    PRODUCT_TYPES: list[str] = ["prompt_pack", "tutorial", "template", "tool_collection"]
    PRODUCT_TYPE_INFO: dict[str, dict[str, Any]] = {
        "prompt_pack": {
            "name_cn": "AI提示词包",
            "price_range": [9.9, 49.9],
            "description": "精心整理的AI提示词合集，覆盖多个使用场景",
            "delivery": "电子文档即时交付",
        },
        "tutorial": {
            "name_cn": "实战教程",
            "price_range": [19.9, 99.0],
            "description": "从入门到精通的系统化教程，含实战案例",
            "delivery": "视频+图文教程",
        },
        "template": {
            "name_cn": "模板素材包",
            "price_range": [9.9, 49.9],
            "description": "可直接使用的模板和素材，即下即用",
            "delivery": "文件包即时下载",
        },
        "tool_collection": {
            "name_cn": "工具合集",
            "price_range": [29.9, 199.0],
            "description": "精选工具合集，附使用说明和配置教程",
            "delivery": "网盘链接+说明文档",
        },
    }
    HOT_KEYWORDS: list[str] = [
        "AI绘画", "ChatGPT使用", "Midjourney", "短视频剪辑",
        "Excel技巧", "PPT设计", "小红书运营", "抖音带货",
        "Python入门", "数据分析", "AI写真", "logo设计",
    ]

    def get_path_config(self) -> dict[str, Any]:
        """返回虚拟数字商品路径配置。"""
        return {
            "category_code": "virtual",
            "category_name": "虚拟数字商品",
            "product_types": self.PRODUCT_TYPES,
            "arbitrage_modes": ["content_gap", "info_gap", "service_gap"],
            "profit_range": [10, 2000],
            "transaction_cycle": "fast",
            "logistics_complexity": "low",
            "risk_level": "low",
        }

    async def hotspot_to_product(self, keyword: str) -> dict[str, Any]:
        """将热点关键词转化为数字商品方案。

        根据热点关键词匹配最佳产品类型，生成商品方案
        (产品名称、类型、定价、卖点、目标受众)。

        Args:
            keyword: 热点关键词 (如 "AI绘画", "ChatGPT使用")。

        Returns:
            产品方案:
            {
                "keyword": "AI绘画", "product_type": "tutorial",
                "product_name": "...", "suggested_price": 49.9,
                "selling_points": [...], "target_audience": "...",
                "market_demand": "high"
            }
        """
        # 根据关键词匹配产品类型
        keyword_lower = keyword.lower()
        if any(k in keyword_lower for k in ["提示词", "prompt", "chatgpt", "ai"]):
            product_type = "prompt_pack"
        elif any(k in keyword_lower for k in ["教程", "入门", "学习", "教程"]):
            product_type = "tutorial"
        elif any(k in keyword_lower for k in ["模板", "素材", "设计", "ppt"]):
            product_type = "template"
        elif any(k in keyword_lower for k in ["工具", "合集", "软件"]):
            product_type = "tool_collection"
        else:
            # 默认根据热度选择
            product_type = random.choice(self.PRODUCT_TYPES)

        type_info = self.PRODUCT_TYPE_INFO[product_type]
        price_low, price_high = type_info["price_range"]
        suggested_price = round(random.uniform(price_low, price_high), 1)

        # 生成产品名称
        product_name = f"{keyword}{type_info['name_cn']} - 从入门到精通"

        # 卖点
        selling_points = [
            f"紧跟{keyword}热点，内容新鲜时效性强",
            type_info["description"],
            f"定价仅{suggested_price}元，超高性价比",
            f"{type_info['delivery']}，购买后立即可用",
        ]

        # 目标受众
        audience_map = {
            "prompt_pack": "AI工具使用者、效率追求者",
            "tutorial": f"想学习{keyword}的零基础新手",
            "template": f"需要{keyword}模板的职场人/设计师",
            "tool_collection": f"对{keyword}感兴趣但不知从何入手的用户",
        }

        # 市场需求评估
        demand_score = random.uniform(0.5, 0.95)
        if demand_score > 0.8:
            market_demand = "high"
        elif demand_score > 0.6:
            market_demand = "medium"
        else:
            market_demand = "low"

        result = {
            "keyword": keyword,
            "product_type": product_type,
            "product_type_name": type_info["name_cn"],
            "product_name": product_name,
            "suggested_price": suggested_price,
            "price_range": [price_low, price_high],
            "selling_points": selling_points,
            "target_audience": audience_map.get(product_type, "通用用户"),
            "market_demand": market_demand,
            "demand_score": round(demand_score, 4),
            "delivery_method": type_info["delivery"],
            "generated_at": _utcnow().isoformat(),
        }

        log.info("热点转产品: %s -> %s (%.1f元, 需求=%s)", keyword, product_type, suggested_price, market_demand)
        return result

    async def discover_longtail_keywords(self) -> dict[str, Any]:
        """发现长尾关键词。

        从模拟的搜索数据 (Google Trends / 淘宝搜索) 挖掘低竞争、
        有搜索量的长尾关键词，为数字商品选题提供方向。

        Returns:
            长尾关键词发现结果:
            {
                "longtail_keywords": [
                    {
                        "keyword": "AI绘画stable diffusion入门教程",
                        "search_volume": 3200, "competition": 0.25,
                        "opportunity_score": 0.85, "trend": "rising",
                        "suggested_product_type": "tutorial"
                    }, ...
                ],
                "total_keywords": 6
            }
        """
        # 模拟长尾关键词 (基于热门关键词 + 修饰词)
        modifiers = ["入门教程", "进阶指南", "实战案例", "完整版", "从零开始", "保姆级教程"]
        longtail_keywords: list[dict[str, Any]] = []

        for hot_kw in self.HOT_KEYWORDS[:6]:
            modifier = random.choice(modifiers)
            longtail = f"{hot_kw}{modifier}"
            search_volume = random.randint(500, 8000)
            competition = round(random.uniform(0.1, 0.6), 4)
            # 机会分 = 搜索量高 + 竞争低
            vol_score = min(search_volume / 8000, 1.0)
            opp_score = round(vol_score * 0.6 + (1 - competition) * 0.4, 4)

            if opp_score > 0.7:
                trend = "rising"
            elif opp_score > 0.5:
                trend = "stable"
            else:
                trend = "falling"

            # 推荐产品类型
            if "教程" in longtail or "入门" in longtail:
                suggested_type = "tutorial"
            elif "案例" in longtail:
                suggested_type = "template"
            else:
                suggested_type = "prompt_pack"

            longtail_keywords.append({
                "keyword": longtail,
                "base_keyword": hot_kw,
                "search_volume": search_volume,
                "competition": competition,
                "opportunity_score": opp_score,
                "trend": trend,
                "suggested_product_type": suggested_type,
            })

        # 按机会分排序
        longtail_keywords.sort(key=lambda x: x["opportunity_score"], reverse=True)

        log.info("长尾关键词发现完成: %d 个 (高分%d个)", len(longtail_keywords),
                 sum(1 for k in longtail_keywords if k["opportunity_score"] > 0.7))
        return {
            "longtail_keywords": longtail_keywords,
            "total_keywords": len(longtail_keywords),
            "best_opportunity": longtail_keywords[0] if longtail_keywords else None,
            "discovered_at": _utcnow().isoformat(),
        }

    async def generate_digital_product(
        self,
        keyword: str,
        product_type: str,
    ) -> dict[str, Any]:
        """生成数字商品内容。

        使用 LLM 生成数字商品的实际内容 (教程大纲、提示词列表、模板说明等)。
        LLM 不可用时降级为模板生成。

        Args:
            keyword: 商品主题关键词。
            product_type: 产品类型 (prompt_pack | tutorial | template | tool_collection)。

        Returns:
            数字商品内容:
            {
                "keyword": "...", "product_type": "...",
                "title": "...", "content": "...",
                "outline": [...], "word_count": 1200,
                "source": "llm|template"
            }
        """
        type_info = self.PRODUCT_TYPE_INFO.get(product_type, self.PRODUCT_TYPE_INFO["prompt_pack"])
        content = ""
        outline: list[str] = []
        source = "template"

        # 尝试 LLM 生成
        if settings.openai_api_key:
            system_prompt = (
                f"你是一位数字商品创作者。请围绕「{keyword}」创建一个{type_info['name_cn']}。"
                f"要求内容实用、结构清晰、可操作性强。"
                f"先输出大纲，再输出正文内容。"
            )
            user_prompt = (
                f"关键词: {keyword}\n"
                f"产品类型: {type_info['name_cn']}\n"
                f"请生成完整的数字商品内容。"
            )
            llm_content = await _call_llm(
                [{"role": "system", "content": system_prompt},
                 {"role": "user", "content": user_prompt}],
                temperature=0.6,
                max_tokens=2048,
            )
            if llm_content:
                content = llm_content
                source = "llm"
                # 从内容中提取大纲 (简单按行提取)
                for line in llm_content.split("\n"):
                    stripped = line.strip()
                    if stripped and (stripped.startswith("#") or stripped.startswith("第")):
                        outline.append(stripped.lstrip("# ").strip())

        if not content:
            # 模板降级
            title = f"{keyword}{type_info['name_cn']}"
            outline = [
                f"1. {keyword}基础认知",
                f"2. 核心概念与术语",
                f"3. 从零开始的操作步骤",
                f"4. 常见问题与避坑指南",
                f"5. 进阶技巧与资源推荐",
                f"6. 实战案例分享",
            ]
            lines = []
            lines.append(f"# {title}")
            lines.append("")
            lines.append(f"## 1. {keyword}基础认知")
            lines.append(f"本教程将带你从零开始掌握{keyword}的核心知识和实操技能。")
            lines.append("")
            lines.append(f"## 2. 核心概念与术语")
            lines.append(f"在学习{keyword}之前，需要了解以下核心概念:")
            lines.append(f"- 基础术语解释")
            lines.append(f"- 常用工具介绍")
            lines.append(f"- 核心原理简述")
            lines.append("")
            lines.append(f"## 3. 从零开始的操作步骤")
            lines.append(f"Step 1: 准备工作")
            lines.append(f"Step 2: 基础设置")
            lines.append(f"Step 3: 实操练习")
            lines.append(f"Step 4: 进阶优化")
            lines.append("")
            lines.append(f"## 4. 常见问题与避坑指南")
            lines.append(f"Q: 新手最容易犯的错误是什么？")
            lines.append(f"A: 建议先从基础操作开始，不要急于求成。")
            lines.append("")
            lines.append(f"## 5. 进阶技巧与资源推荐")
            lines.append(f"- 进阶技巧1: 批量处理提升效率")
            lines.append(f"- 进阶技巧2: 结合AI工具加速")
            lines.append(f"- 推荐资源: 官方文档、社区论坛")
            lines.append("")
            lines.append(f"## 6. 实战案例分享")
            lines.append(f"案例: 一个零基础用户通过本教程在3天内掌握{keyword}。")
            content = "\n".join(lines)

        title = f"{keyword}{type_info['name_cn']}"

        log.info("数字商品内容生成: %s [%s] (source=%s, %d字)", keyword, product_type, source, len(content))
        return {
            "keyword": keyword,
            "product_type": product_type,
            "product_type_name": type_info["name_cn"],
            "title": title,
            "content": content,
            "outline": outline[:10],
            "word_count": len(content),
            "source": source,
            "generated_at": _utcnow().isoformat(),
        }

    async def auto_list_virtual_product(self, product: dict[str, Any]) -> dict[str, Any]:
        """自动上架虚拟数字商品。

        将生成的数字商品自动上架到闲鱼和淘宝，
        生成商品标题、描述和定价。

        Args:
            product: 商品信息 (需包含 title, content, product_type, suggested_price 等)。

        Returns:
            上架结果:
            {
                "listings": [
                    {"platform": "xianyu", "listing_id": "...", "url": "...", "price": 29.9},
                    {"platform": "taobao", "listing_id": "...", "url": "...", "price": 39.9}
                ],
                "total_listed": 2
            }
        """
        title = product.get("title", "数字商品")
        content = product.get("content", "")
        product_type = product.get("product_type", "prompt_pack")
        base_price = product.get("suggested_price", 29.9)
        type_info = self.PRODUCT_TYPE_INFO.get(product_type, {})

        platforms = ["xianyu", "taobao"]
        listings: list[dict[str, Any]] = []

        for platform in platforms:
            # 不同平台定价策略
            if platform == "xianyu":
                price = round(base_price * 0.85, 1)
                listing_title = f"【电子版】{title} 即时发货"
                description = (
                    f"{type_info.get('description', '数字商品')}\n\n"
                    f"拍下后自动发货，即时获取下载链接。\n"
                    f"内容包含完整教程和素材，{type_info.get('delivery', '电子文档')}。\n"
                    f"如有问题随时联系，满意好评~"
                )
            else:
                price = round(base_price, 1)
                listing_title = f"【正版数字商品】{title}"
                description = (
                    f"商品名称: {title}\n"
                    f"商品类型: {type_info.get('name_cn', '数字商品')}\n"
                    f"交付方式: {type_info.get('delivery', '即时交付')}\n\n"
                    f"{type_info.get('description', '')}\n\n"
                    f"购买后请联系客服获取下载链接。"
                )

            listing_id = f"{platform.upper()}-{random.randint(10000, 99999)}"
            listings.append({
                "platform": platform,
                "title": listing_title,
                "description": description,
                "price": price,
                "product_type": product_type,
                "listing_id": listing_id,
                "url": f"https://{platform}.example.com/item/{listing_id}",
                "status": "listed",
                "listed_at": _utcnow().isoformat(),
            })

        log.info("虚拟商品自动上架完成: %s (闲鱼%.1f + 淘宝%.1f)", title, listings[0]["price"], listings[1]["price"])
        return {
            "product_title": title,
            "listings": listings,
            "total_listed": len(listings),
            "listed_at": _utcnow().isoformat(),
        }

    async def execute(self) -> dict[str, Any]:
        """执行虚拟数字商品套利完整流水线。

        依次执行:
          1. 长尾关键词发现
          2. 热点转产品 (选取机会分最高的关键词)
          3. AI 生成数字商品内容
          4. 自动上架 (闲鱼 + 淘宝)

        Returns:
            流水线执行结果汇总。
        """
        log.info("[VirtualProductPath] 开始执行虚拟数字商品套利流水线")

        # 1. 长尾关键词发现
        keywords = await self.discover_longtail_keywords()
        best_kw = keywords["longtail_keywords"][0]["keyword"] if keywords["longtail_keywords"] else "AI绘画入门"

        # 2. 热点转产品
        product_plan = await self.hotspot_to_product(best_kw)

        # 3. 生成数字商品内容
        product_content = await self.generate_digital_product(
            best_kw, product_plan["product_type"],
        )

        # 4. 自动上架
        listing_result = await self.auto_list_virtual_product({
            "title": product_content["title"],
            "content": product_content["content"],
            "product_type": product_plan["product_type"],
            "suggested_price": product_plan["suggested_price"],
        })

        log.info("[VirtualProductPath] 虚拟数字商品套利流水线执行完成")
        return {
            "path": "virtual_product",
            "category_code": "virtual",
            "status": "completed",
            "longtail_keywords": keywords,
            "product_plan": product_plan,
            "product_content": product_content,
            "listings": listing_result,
            "executed_at": _utcnow().isoformat(),
        }


# ======================================================================
# 路径注册表
# ======================================================================

# 品类 code → 路径类 映射
PATH_REGISTRY: dict[str, type] = {
    "daily": DailyGoodsPath,
    "luxury.car": UsedCarPath,
    "luxury.luxury_goods": LuxuryPath,
    "trendy": TrendyPath,
    "virtual": VirtualProductPath,
}


def get_path_for_category(category_code: str) -> Any | None:
    """根据品类 code 获取对应的套利路径实例。

    Args:
        category_code: 品类编码 (如 "daily", "luxury.car", "trendy")。

    Returns:
        对应的路径实例，未找到时返回 None。
    """
    path_cls = PATH_REGISTRY.get(category_code)
    if path_cls is None:
        # 尝试前缀匹配 (如 "daily.beauty" → "daily")
        prefix = category_code.split(".")[0]
        path_cls = PATH_REGISTRY.get(prefix)

    if path_cls is None:
        log.warning("未找到品类 %s 的专属套利路径", category_code)
        return None

    return path_cls()


def list_available_paths() -> list[dict[str, str]]:
    """列出所有可用的品类套利路径。

    Returns:
        路径信息列表:
        [{"category_code": "daily", "path_name": "DailyGoodsPath", "category_name": "日常用品"}, ...]
    """
    path_names = {
        "daily": "DailyGoodsPath",
        "luxury.car": "UsedCarPath",
        "luxury.luxury_goods": "LuxuryPath",
        "trendy": "TrendyPath",
        "virtual": "VirtualProductPath",
    }
    category_names = {
        "daily": "日常用品",
        "luxury.car": "二手车",
        "luxury.luxury_goods": "二手奢侈品",
        "trendy": "潮玩球鞋",
        "virtual": "虚拟数字商品",
    }
    return [
        {
            "category_code": code,
            "path_name": path_names[code],
            "category_name": category_names[code],
        }
        for code in PATH_REGISTRY
    ]


async def execute_path(category_code: str) -> dict[str, Any]:
    """执行指定品类的套利路径。

    便捷入口函数: 根据品类 code 查找路径并执行其完整流水线。

    Args:
        category_code: 品类编码。

    Returns:
        路径执行结果，路径不存在时返回错误信息。
    """
    path = get_path_for_category(category_code)
    if path is None:
        return {
            "status": "error",
            "error": f"品类 {category_code} 未配置专属套利路径",
            "available_paths": list_available_paths(),
        }

    log.info("执行品类套利路径: %s -> %s", category_code, path.__class__.__name__)
    return await path.execute()
