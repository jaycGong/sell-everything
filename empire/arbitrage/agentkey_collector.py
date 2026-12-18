"""AgentKey 数据采集器 — 从 AgentKey 拉取多平台热榜/热门内容，写入 RawSignal。

这是热点引擎的「燃料供应」：AgentKey 负责采集，热点引擎负责分析。

采集的平台：
- weibo: 微博热搜
- zhihu: 知乎热榜（AgentKey 支持）
- bilibili: B站热门
- xiaohongshu: 小红书热门
- douyin: 抖音热榜
- twitter: X/Twitter 趋势

用法：
    # 手动触发一次全量采集
    python -m empire.arbitrage.agentkey_collector

    # 在调度器中定时运行
    await collect_all_platforms()
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert

from empire.common.db import RawSignal, SignalPlatform, SessionLocal
from empire.common.agentkey_client import agentkey
from empire.common.simhash import simhash as compute_simhash

log = logging.getLogger("empire.agentkey_collector")

# 每个平台每次采集最大条数
MAX_PER_PLATFORM = 50


async def collect_weibo() -> int:
    """采集微博热搜，写入 RawSignal。返回新增条数。"""
    try:
        items = await agentkey.get_weibo_hot()
        if not items:
            log.info("weibo: 0 items collected")
            return 0

        count = await _batch_insert(SignalPlatform.WEIBO, items)
        log.info("weibo: collected %d items, %d new", len(items), count)
        return count
    except Exception as e:
        log.error("weibo collect failed: %s", e)
        return 0


async def collect_zhihu() -> int:
    """采集知乎热榜。"""
    try:
        items = await agentkey.get_zhihu_hot()
        if not items:
            log.info("zhihu: 0 items collected")
            return 0

        count = await _batch_insert(SignalPlatform.ZHIHU, items)
        log.info("zhihu: collected %d items, %d new", len(items), count)
        return count
    except Exception as e:
        log.error("zhihu collect failed: %s", e)
        return 0


async def collect_bilibili() -> int:
    """采集B站热门。"""
    try:
        tools = await agentkey.find_tools(q="bilibili hot trending")
        if not tools:
            log.info("bilibili: no tool found")
            return 0

        tool_name = tools[0].get("name")
        data = await agentkey.execute_tool(tool_name)

        items = []
        if isinstance(data, dict):
            lst = data.get("data", data.get("list", data.get("result", [])))
            if isinstance(lst, dict):
                lst = lst.get("list", lst.get("archives", []))
            if not isinstance(lst, list):
                lst = []
        elif isinstance(data, list):
            lst = data
        else:
            lst = []

        for item in lst[:MAX_PER_PLATFORM]:
            if isinstance(item, dict):
                items.append({
                    "title": item.get("title", ""),
                    "url": item.get("url", item.get("short_link_v2", "")),
                    "hot_value": item.get("hot", item.get("stat", {}).get("view", 0) if isinstance(item.get("stat"), dict) else 0),
                    "author": item.get("owner", {}).get("name", "") if isinstance(item.get("owner"), dict) else "",
                    "external_id": str(item.get("bvid", item.get("aid", ""))),
                    "raw_text": item.get("desc", ""),
                })

        if not items:
            return 0

        count = await _batch_insert(SignalPlatform.BILIBILI, items)
        log.info("bilibili: collected %d items, %d new", len(items), count)
        return count
    except Exception as e:
        log.error("bilibili collect failed: %s", e)
        return 0


async def collect_xiaohongshu() -> int:
    """采集小红书热门。"""
    try:
        tools = await agentkey.find_tools(q="xiaohongshu hot trending notes")
        if not tools:
            log.info("xiaohongshu: no tool found")
            return 0

        tool_name = tools[0].get("name")
        data = await agentkey.execute_tool(tool_name)

        items = []
        # 尝试各种返回结构
        if isinstance(data, dict):
            lst = data.get("data", data.get("notes", data.get("list", [])))
            if isinstance(lst, dict):
                lst = lst.get("items", lst.get("data", []))
            if not isinstance(lst, list):
                lst = []
        elif isinstance(data, list):
            lst = data
        else:
            lst = []

        for item in lst[:MAX_PER_PLATFORM]:
            if isinstance(item, dict):
                title = item.get("title", item.get("note_title", ""))
                items.append({
                    "title": title,
                    "url": item.get("url", ""),
                    "hot_value": item.get("liked_count", item.get("view_count", 0)),
                    "author": item.get("user", {}).get("nickname", "") if isinstance(item.get("user"), dict) else "",
                    "external_id": str(item.get("note_id", item.get("id", ""))),
                    "raw_text": item.get("desc", item.get("content", "")),
                })

        if not items:
            return 0

        count = await _batch_insert(SignalPlatform.XIAOHONGSHU, items)
        log.info("xiaohongshu: collected %d items, %d new", len(items), count)
        return count
    except Exception as e:
        log.error("xiaohongshu collect failed: %s", e)
        return 0


async def collect_douyin() -> int:
    """采集抖音热榜。"""
    try:
        tools = await agentkey.find_tools(q="douyin hot trending board")
        if not tools:
            log.info("douyin: no tool found")
            return 0

        tool_name = tools[0].get("name")
        data = await agentkey.execute_tool(tool_name)

        items = []
        if isinstance(data, dict):
            lst = data.get("data", data.get("word_list", data.get("trending", [])))
            if isinstance(lst, dict):
                lst = lst.get("list", lst.get("data", []))
            if not isinstance(lst, list):
                lst = []
        elif isinstance(data, list):
            lst = data
        else:
            lst = []

        for item in lst[:MAX_PER_PLATFORM]:
            if isinstance(item, dict):
                items.append({
                    "title": item.get("word", item.get("title", item.get("slogan", ""))),
                    "url": item.get("url", f"https://www.douyin.com/hot/{item.get('word', '')}"),
                    "hot_value": item.get("hot_value", item.get("hot", 0)),
                    "author": "",
                    "external_id": str(item.get("sentence_id", item.get("id", item.get("word", "")))),
                    "raw_text": item.get("event_desc", ""),
                })

        if not items:
            return 0

        count = await _batch_insert(SignalPlatform.DOUYIN, items)
        log.info("douyin: collected %d items, %d new", len(items), count)
        return count
    except Exception as e:
        log.error("douyin collect failed: %s", e)
        return 0


async def _batch_insert(platform: SignalPlatform, items: list[dict]) -> int:
    """批量写入 RawSignal，去重（platform + external_id）。返回新增条数。"""
    if not items:
        return 0

    async with SessionLocal() as session:
        now = datetime.now(timezone.utc)
        inserted = 0

        for item in items:
            title = item.get("title", "")[:500]
            raw_text = item.get("raw_text", title)
            external_id = str(item.get("external_id", item.get("title", "")))[:200]
            url = item.get("url", "")
            author = item.get("author", "")[:300]
            hot_value = item.get("hot_value", 0)

            # simhash 去重
            sh = compute_simhash(f"{title} {raw_text}")

            meta = {
                "hot_value": hot_value,
                "source": "agentkey",
                "rank": item.get("rank", 0),
            }

            # 构造 insert
            values = {
                "platform": platform,
                "external_id": external_id,
                "url": url,
                "author": author,
                "raw_text": raw_text,
                "title": title,
                "meta": meta,
                "simhash": sh,
                "collected_at": now,
                "processed": False,
            }

            try:
                # 用 INSERT ... ON CONFLICT DO NOTHING 来判断是否新增
                from config.settings import settings
                if "postgresql" in settings.database_url:
                    stmt = pg_insert(RawSignal).values(**values)
                    stmt = stmt.on_conflict_do_nothing(
                        index_elements=["platform", "external_id"]
                    )
                    result = await session.execute(stmt)
                    if result.rowcount and result.rowcount > 0:
                        inserted += 1
                else:
                    # SQLite: 先查后插
                    existing = await session.execute(
                        select(RawSignal.id).where(
                            RawSignal.platform == platform,
                            RawSignal.external_id == external_id,
                        )
                    )
                    if existing.scalar_one_or_none() is None:
                        session.add(RawSignal(**values))
                        inserted += 1
            except Exception as e:
                log.debug("insert skip (dup or error): %s", e)
                continue

        await session.commit()
        return inserted


async def collect_all_platforms() -> dict[str, int]:
    """采集所有可用平台的数据。返回各平台新增数量。"""
    if not agentkey.enabled:
        log.warning("AgentKey not enabled, skipping collection")
        return {}

    results = {}
    platforms = [
        ("weibo", collect_weibo),
        ("zhihu", collect_zhihu),
        ("bilibili", collect_bilibili),
        ("xiaohongshu", collect_xiaohongshu),
        ("douyin", collect_douyin),
    ]

    for name, fn in platforms:
        try:
            count = await fn()
            results[name] = count
        except Exception as e:
            log.error("collect %s failed: %s", name, e)
            results[name] = -1

    total = sum(max(0, v) for v in results.values())
    log.info("AgentKey collection complete: %d new signals total (%s)", total, results)
    return results


# ============================================================
# CLI 入口
# ============================================================

async def _main():
    import logging
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    print("Starting AgentKey data collection...")
    results = await collect_all_platforms()
    print("\n=== 采集结果 ===")
    for name, count in results.items():
        status = f"{count} new" if count >= 0 else "FAILED"
        print(f"  {name}: {status}")
    total = sum(max(0, v) for v in results.values())
    print(f"\n总计: {total} 条新数据")

    await agentkey.close()


if __name__ == "__main__":
    asyncio.run(_main())
