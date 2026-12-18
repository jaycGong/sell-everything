"""B站 (Bilibili) 适配器 — 通过公开 API 采集视频搜索结果和评论。

无需登录即可搜索视频和读取评论，是中文平台中唯一可用 API 直接采集的。

API 端点:
  - 搜索: https://api.bilibili.com/x/web-interface/search/type?search_type=video&keyword=XXX
  - 评论: https://api.bilibili.com/x/v2/reply?type=1&oid=XXX&pn=1
  - 热搜: https://app.bilibili.com/x/v2/search/trending/ranking

集成方式:
  在 Channel 表中配置 platform_type="bilibili"，sentiment_config 中设置 keywords。
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import quote

import httpx

from .base import BaseChannelAdapter, ChannelAdapterError, CollectedText

log = logging.getLogger("empire.adapters.bilibili")

# B站搜索API的必要Cookie（无需登录，但需要buvid3防风控）
_DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Referer": "https://search.bilibili.com/",
    "Origin": "https://search.bilibili.com",
}

# 痛点关键词
_BILI_PAIN_KEYWORDS = [
    "求推荐", "怎么用", "不会用", "安装失败", "报错", "崩溃", "闪退",
    "有没有", "替代", "求助", "求教", "搞不定", "太难了", "问题",
    "求教程", "新手", "小白", "求助大佬", "求插件", "求工具",
]


class BilibiliAdapter(BaseChannelAdapter):
    """B站适配器 — 通过公开API搜索视频和评论中的用户痛点。

    支持两种模式:
    1. keyword模式: 按关键词搜索视频，提取标题/描述/标签
    2. url模式: 直接抓取指定视频的评论
    """

    platform_type = "bilibili"

    def __init__(self) -> None:
        self.client = httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers=_DEFAULT_HEADERS,
        )
        self._buvid3: str | None = None

    async def _ensure_buvid3(self) -> str:
        """获取buvid3 Cookie，B站反风控需要。"""
        if self._buvid3:
            return self._buvid3
        try:
            resp = await self.client.get(
                "https://api.bilibili.com/x/frontend/finger/spi",
                headers={"Referer": "https://www.bilibili.com/"},
            )
            data = resp.json()
            if data.get("code") == 0:
                self._buvid3 = data["data"]["b_3"]
                self.client.cookies.set("buvid3", self._buvid3, domain=".bilibili.com")
                log.info("B站 buvid3 获取成功")
                return self._buvid3
        except Exception as e:
            log.warning("B站 buvid3 获取失败: %s", e)
        return ""

    async def fetch(self, channel_config: dict, source_id: str = "") -> list[CollectedText]:
        """从B站采集痛点文本。

        channel_config 支持以下字段:
            - keywords: list[str]  搜索关键词列表
            - urls: list[str]     视频URL列表（抓取评论）
            - max_depth: int      最大采集条数（默认50）
            - search_count: int   每个关键词搜索结果数（默认20）
            - fetch_comments: bool 是否抓取视频评论（默认True）
        """
        await self._ensure_buvid3()

        keywords = channel_config.get("keywords", [])
        urls = channel_config.get("urls", [])
        max_depth = channel_config.get("max_depth", 50)
        search_count = channel_config.get("search_count", 20)
        fetch_comments = channel_config.get("fetch_comments", True)

        all_texts: list[CollectedText] = []

        # 模式1: 关键词搜索
        for kw in keywords:
            try:
                videos = await self._search_videos(kw, search_count)
                for v in videos:
                    all_texts.append(CollectedText(
                        text=v.get("description", "") or v.get("title", ""),
                        url=v.get("url", ""),
                        title=v.get("title", ""),
                        author=v.get("author", ""),
                        source_id=source_id,
                        platform="bilibili",
                        extra={
                            "play_count": v.get("play", 0),
                            "danmaku_count": v.get("danmaku", 0),
                            "reply_count": v.get("review", 0),
                            "tag": v.get("tag", ""),
                            "search_keyword": kw,
                            "content_type": "video",
                        },
                    ))

                    # 抓取高互动视频的评论
                    if fetch_comments and v.get("review", 0) > 10:
                        comments = await self._fetch_comments(v["aid"], max_count=20)
                        for c in comments:
                            all_texts.append(CollectedText(
                                text=c.get("content", ""),
                                url=v.get("url", ""),
                                title=f"评论: {c.get('content', '')[:30]}",
                                author=c.get("name", ""),
                                source_id=source_id,
                                platform="bilibili",
                                extra={
                                    "like_count": c.get("like", 0),
                                    "search_keyword": kw,
                                    "content_type": "comment",
                                    "parent_video": v.get("title", ""),
                                },
                            ))

                        # 避免请求过快
                        await asyncio.sleep(0.5)

            except Exception as exc:
                log.warning("B站搜索 '%s' 失败: %s", kw, exc)

        # 模式2: 直接URL抓取评论
        for url in urls:
            try:
                aid = self._extract_aid(url)
                if aid:
                    comments = await self._fetch_comments(aid, max_count=30)
                    for c in comments:
                        all_texts.append(CollectedText(
                            text=c.get("content", ""),
                            url=url,
                            title=f"评论: {c.get('content', '')[:30]}",
                            author=c.get("name", ""),
                            source_id=source_id,
                            platform="bilibili",
                            extra={
                                "like_count": c.get("like", 0),
                                "content_type": "comment",
                            },
                        ))
            except Exception as exc:
                log.warning("B站评论抓取 %s 失败: %s", url, exc)

        # 过滤
        filter_keywords = channel_config.get("filter_keywords", _BILI_PAIN_KEYWORDS)
        all_texts = self._filter_by_keywords(all_texts, filter_keywords)
        all_texts = self._limit_depth(all_texts, max_depth)

        log.info("B站: 采集到 %d 条文本 (keywords=%s, urls=%d)",
                 len(all_texts), keywords, len(urls))
        return all_texts

    async def _search_videos(self, keyword: str, count: int = 20) -> list[dict]:
        """搜索B站视频，返回结构化结果。"""
        results: list[dict] = []
        page_size = min(count, 20)
        url = "https://api.bilibili.com/x/web-interface/search/type"
        params = {
            "search_type": "video",
            "keyword": keyword,
            "page": 1,
            "page_size": page_size,
            "order": "totalrank",  # 综合排序
        }

        resp = await self.client.get(url, params=params)
        data = resp.json()

        if data.get("code") != 0:
            log.warning("B站搜索返回错误: code=%s msg=%s", data.get("code"), data.get("message"))
            return results

        for item in data.get("data", {}).get("result", []):
            # 清除HTML高亮标签
            title = re.sub(r"<[^>]+>", "", item.get("title", ""))
            description = re.sub(r"<[^>]+>", "", item.get("description", ""))

            results.append({
                "aid": item.get("aid"),
                "bvid": item.get("bvid"),
                "title": title,
                "description": description,
                "author": item.get("author", ""),
                "play": item.get("play", 0),
                "danmaku": item.get("video_review", 0),
                "review": item.get("review", 0),  # 评论数
                "tag": item.get("tag", ""),
                "url": f"https://www.bilibili.com/video/{item.get('bvid', '')}",
            })

        return results[:count]

    async def _fetch_comments(self, aid: int, max_count: int = 30) -> list[dict]:
        """获取视频评论。"""
        results: list[dict] = []
        url = "https://api.bilibili.com/x/v2/reply"
        params = {
            "type": 1,  # 视频类型
            "oid": aid,
            "pn": 1,
            "ps": min(max_count, 30),
            "sort": 1,  # 按热度排序
        }

        resp = await self.client.get(url, params=params)
        data = resp.json()

        if data.get("code") != 0:
            return results

        replies = data.get("data", {}).get("replies", []) or []
        for r in replies[:max_count]:
            content = r.get("content", {}).get("message", "")
            if not content or len(content) < 10:
                continue
            results.append({
                "content": content,
                "name": r.get("member", {}).get("uname", ""),
                "like": r.get("like", 0),
                "rcount": r.get("rcount", 0),  # 回复数
            })

        return results

    def _extract_aid(self, url: str) -> int | None:
        """从B站URL中提取aid。"""
        # BV转AV或直接匹配AV号
        match = re.search(r"/video/(BV\w+)", url)
        if match:
            # 使用BV号即可，API支持bvid参数
            # 这里返回0表示需要用bvid查询
            return 0
        match = re.search(r"/video/av(\d+)", url, re.IGNORECASE)
        if match:
            return int(match.group(1))
        return None

    async def test_connection(self, channel_config: dict) -> dict:
        """测试B站连接。"""
        try:
            await self._ensure_buvid3()
            videos = await self._search_videos("测试", count=3)
            return {
                "success": True,
                "message": f"B站连接正常，搜索返回 {len(videos)} 条结果",
                "sample_count": len(videos),
                "samples": [{"title": v["title"], "play": v.get("play", 0)} for v in videos[:5]],
            }
        except Exception as exc:
            return {
                "success": False,
                "message": f"B站连接失败: {exc}",
                "sample_count": 0,
                "samples": [],
            }
