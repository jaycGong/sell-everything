"""Report Auto Publisher — 研报产品自动上架逻辑。

根据热点检测结果，自动识别有商业价值的行业话题，生成行业研报产品并上架销售。

流程:
  1. 从 HotEvent 表中获取近期高热度话题
  2. 筛选出适合做研报的话题（行业性强、有深度、有付费意愿）
  3. 自动创建 WorkOrder → 触发构建 → 富化 → 上架
  4. 设置合理定价（行业研报通常 29-99 元）

Usage:
    # 扫描热点并自动生成研报产品
    python -m empire.factory.report_auto_publisher --scan

    # 为指定主题生成研报产品
    python -m empire.factory.report_auto_publisher --topic "AI Agent行业"
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from datetime import datetime, timezone, timedelta

from sqlalchemy import select, func

from config.settings import settings
from empire.common import events
from empire.common.db import (
    BuildStatus, HotEvent, HotLevel, Product, ProductType,
    SessionLocal, WorkOrder, make_sku,
)

log = logging.getLogger("empire.factory.report_auto")

# 研报定价策略
REPORT_PRICE_TIERS = {
    "high": 99,    # 高热度行业研报
    "medium": 59,  # 中等热度
    "low": 29,     # 细分领域
}

# 每日最大自动生成数
MAX_DAILY_REPORTS = 3

# 关键词过滤 — 这些话题不适合做研报
BLACKLIST_KEYWORDS = [
    "娱乐", "八卦", "明星", "绯闻", "游戏", "综艺",
    "地震", "火灾", "事故", "灾难", "死亡",
    "政治敏感", "违法", "色情",
]


async def _scan_hot_topics(hours: int = 24, min_score: float = 50) -> list[HotEvent]:
    """扫描近期热点事件，筛选适合做研报的。"""
    async with SessionLocal() as session:
        since = datetime.now(timezone.utc) - timedelta(hours=hours)
        stmt = (
            select(HotEvent)
            .where(HotEvent.first_seen >= since)
            .where(HotEvent.heat_score >= min_score)
            .order_by(HotEvent.heat_score.desc())
            .limit(20)
        )
        result = await session.execute(stmt)
        events = result.scalars().all()
        return list(events)


def _is_report_worthy(topic: str, heat_score: float) -> tuple[bool, str]:
    """判断一个话题是否值得做研报。

    Returns: (是否值得, 原因/行业分类)
    """
    topic_lower = topic.lower()

    # 黑名单过滤
    for kw in BLACKLIST_KEYWORDS:
        if kw in topic:
            return False, f"包含黑名单关键词: {kw}"

    # 行业关键词匹配 — 有明确行业属性的话题适合做研报
    industry_keywords = {
        "AI/人工智能": ["ai", "人工智能", "大模型", "llm", "gpt", "agent", "智能体", "机器学习", "深度学习"],
        "新能源/汽车": ["新能源", "电动车", "电动汽车", "特斯拉", "比亚迪", "动力电池", "充电桩"],
        "半导体/芯片": ["芯片", "半导体", "gpu", "cpu", "光刻机", "集成电路", "晶圆"],
        "电商/消费": ["电商", "直播带货", "消费", "零售", "品牌", "营销"],
        "企业服务/SaaS": ["saas", "企业服务", "to b", "tob", "数字化", "云服务"],
        "生物医药": ["医药", "生物", "疫苗", "创新药", "医疗", "健康"],
        "元宇宙/VR": ["元宇宙", "vr", "ar", "xr", "虚拟现实"],
        "机器人": ["机器人", "人形机器人", "自动化", "工业机器人"],
    }

    matched_industry = None
    for industry, keywords in industry_keywords.items():
        for kw in keywords:
            if kw.lower() in topic_lower:
                matched_industry = industry
                break
        if matched_industry:
            break

    if not matched_industry:
        return False, "未匹配到明确行业分类"

    # 热度足够
    if heat_score < 30:
        return False, f"热度不足 ({heat_score})"

    return True, matched_industry


def _price_tier(heat_score: float) -> int:
    """根据热度定价。"""
    if heat_score >= 80:
        return REPORT_PRICE_TIERS["high"]
    elif heat_score >= 50:
        return REPORT_PRICE_TIERS["medium"]
    else:
        return REPORT_PRICE_TIERS["low"]


async def _report_exists_for_topic(topic: str) -> bool:
    """检查是否已有同类研报产品。"""
    async with SessionLocal() as session:
        # 用关键词模糊匹配产品名称
        stmt = (
            select(Product)
            .where(Product.product_type == ProductType.INDUSTRY_REPORT)
            .where(Product.name.contains(topic[:10]))  # 前10个字符匹配
        )
        result = await session.execute(stmt)
        existing = result.scalars().first()
        return existing is not None


async def create_report_product(
    topic: str,
    industry: str,
    heat_score: float = 50.0,
    auto_build: bool = True,
) -> dict:
    """为一个话题创建研报产品。

    Args:
        topic: 研报主题
        industry: 行业分类
        heat_score: 热度分数（用于定价）
        auto_build: 是否自动触发构建

    Returns:
        {"success": bool, "product_id": int, "work_order_id": int, "error": str}
    """
    result = {"success": False, "product_id": 0, "work_order_id": 0, "error": ""}

    try:
        async with SessionLocal() as session:
            # 检查是否已存在
            if await _report_exists_for_topic(topic):
                result["error"] = f"已有同类研报产品: {topic}"
                return result

            price = _price_tier(heat_score)
            product_name = f"2026年{topic}行业研究报告"

            # 创建产品
            product = Product(
                name=product_name,
                description=f"深度分析{industry}行业发展趋势、市场规模、竞争格局和投资机会。基于全网最新数据，由AI专业生成。",
                price=price,
                product_type=ProductType.INDUSTRY_REPORT,
                sku=make_sku(ProductType.INDUSTRY_REPORT),
                is_published=False,  # 先不发布，构建完再发布
                created_at=datetime.now(timezone.utc),
            )
            session.add(product)
            await session.flush()

            # 创建工单
            plan = {
                "industry": industry,
                "topic": topic,
                "heat_score": heat_score,
                "marketing_points": [
                    f"{industry}行业深度分析",
                    "最新市场数据与趋势预测",
                    "竞争格局与头部企业研究",
                    "投资机会与风险提示",
                ],
                "auto_publish": True,
            }

            wo = WorkOrder(
                product_id=product.id,
                product_name=product_name,
                product_type=ProductType.INDUSTRY_REPORT,
                plan=plan,
                status=BuildStatus.QUEUED if auto_build else BuildStatus.SUCCESS,
                created_at=datetime.now(timezone.utc),
            )
            session.add(wo)
            await session.commit()

            result["success"] = True
            result["product_id"] = product.id
            result["work_order_id"] = wo.id

            log.info("Created report product #%d: %s (price: %d, industry: %s)",
                     product.id, product_name, price, industry)

            # 发布事件
            await events.publish(
                "product.report.created",
                {
                    "product_id": product.id,
                    "product_name": product_name,
                    "industry": industry,
                    "heat_score": heat_score,
                    "price": price,
                    "auto_build": auto_build,
                },
            )

    except Exception as e:
        log.error("Create report product failed: %s", e, exc_info=True)
        result["error"] = str(e)

    return result


async def scan_and_publish(max_reports: int = MAX_DAILY_REPORTS) -> dict:
    """扫描热点并自动生成研报产品。

    Returns:
        {"scanned": N, "created": N, "skipped": N, "details": [...]}
    """
    log.info("=== Scanning hot topics for report products ===")

    topics = await _scan_hot_topics(hours=24, min_score=40)
    log.info("Found %d hot topics", len(topics))

    created = 0
    skipped = 0
    details = []

    for event in topics:
        if created >= max_reports:
            log.info("Reached max daily reports limit (%d), stopping", max_reports)
            break

        topic = event.topic
        score = event.heat_score

        worthy, reason = _is_report_worthy(topic, score)
        if not worthy:
            log.debug("Skip '%s': %s", topic[:30], reason)
            skipped += 1
            continue

        # 创建研报产品
        result = await create_report_product(
            topic=topic,
            industry=reason,
            heat_score=score,
            auto_build=True,
        )

        if result["success"]:
            created += 1
            details.append({
                "topic": topic,
                "industry": reason,
                "product_id": result["product_id"],
                "heat_score": score,
            })
            log.info("  ✓ Created: %s", topic)
        else:
            skipped += 1
            log.info("  ✗ Failed: %s - %s", topic, result["error"])

        await asyncio.sleep(1)

    log.info("=== Scan complete: %d created, %d skipped ===", created, skipped)

    return {
        "scanned": len(topics),
        "created": created,
        "skipped": skipped,
        "details": details,
    }


async def main():
    parser = argparse.ArgumentParser(description="研报自动上架")
    parser.add_argument("--scan", action="store_true", help="扫描热点并自动生成研报")
    parser.add_argument("--topic", type=str, help="为指定主题生成研报产品")
    parser.add_argument("--industry", type=str, default="", help="行业分类")
    parser.add_argument("--max", type=int, default=MAX_DAILY_REPORTS, help="最大生成数量")
    args = parser.parse_args()

    if args.scan:
        result = await scan_and_publish(max_reports=args.max)
        print(f"\n扫描结果:")
        print(f"  扫描热点: {result['scanned']}")
        print(f"  生成研报: {result['created']}")
        print(f"  跳过: {result['skipped']}")
        if result["details"]:
            print(f"\n已生成的研报:")
            for d in result["details"]:
                print(f"  - [{d['industry']}] {d['topic']} (product #{d['product_id']})")

    elif args.topic:
        result = await create_report_product(
            topic=args.topic,
            industry=args.industry or args.topic,
            heat_score=60,
            auto_build=True,
        )
        if result["success"]:
            print(f"✓ 研报产品创建成功!")
            print(f"  产品ID: {result['product_id']}")
            print(f"  工单ID: {result['work_order_id']}")
        else:
            print(f"✗ 创建失败: {result['error']}")

    else:
        parser.print_help()


if __name__ == "__main__":
    asyncio.run(main())
