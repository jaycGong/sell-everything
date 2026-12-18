"""Douyin/Kuaishou/Xiaohongshu adapter — browser-based comment scraping.

Uses httpx to fetch page HTML and parse embedded JSON data (INITIAL_STATE).
For platforms with heavy JS rendering, a Playwright-based approach would
be used in production. This adapter provides the structure and falls
back gracefully when Playwright is not available.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from .base import BaseChannelAdapter, ChannelAdapterError, CollectedText

log = logging.getLogger("empire.adapters.douyin")

# Pain-related keywords for Chinese platforms
CN_PAIN_KEYWORDS = [
    "安装", "报错", "失败", "崩溃", "闪退", "不会用", "怎么用",
    "求教", "求助", "有没有", "推荐", "替代", "太难了", "搞不定",
    "配置", "环境", "依赖", "下载", "无法", "不行", "问题",
]


class DouyinChannelAdapter(BaseChannelAdapter):
    """Adapter for Douyin/Kuaishou/Xiaohongshu comment monitoring.

    Supports two URL types:
    - Topic pages: https://www.douyin.com/topic/XXXXX
    - User pages: https://www.douyin.com/user/XXXXX

    Attempts to parse embedded JSON state from the HTML response.
    Falls back to extracting text from HTML comments.
    """

    platform_type = "douyin"

    def __init__(self) -> None:
        self.client = httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "zh-CN,zh;q=0.9",
            },
        )

    async def fetch(self, channel_config: dict, source_id: str = "") -> list[CollectedText]:
        urls = channel_config.get("urls", [])
        max_depth = channel_config.get("max_depth", 50)
        keywords = channel_config.get("keywords", [])

        all_texts: list[CollectedText] = []

        for url in urls:
            try:
                texts = await self._fetch_page(url, source_id)
                all_texts.extend(texts)
            except Exception as exc:
                log.warning("Douyin fetch error for %s: %s", url, exc)

        # Apply filters — use CN pain keywords if no explicit keywords
        if not keywords:
            keywords = CN_PAIN_KEYWORDS
        all_texts = self._filter_by_keywords(all_texts, keywords)
        all_texts = self._limit_depth(all_texts, max_depth)

        return all_texts

    async def _fetch_page(self, url: str, source_id: str) -> list[CollectedText]:
        """Fetch a Douyin/Kuaishou/Xiaohongshu page and extract text content."""
        texts: list[CollectedText] = []

        resp = await self.client.get(url)
        if resp.status_code != 200:
            raise ChannelAdapterError(f"HTTP {resp.status_code}")

        html = resp.text

        # Strategy 1: Try to extract embedded JSON state
        # Douyin uses window.__INITIAL_STATE__ or RENDER_DATA
        json_texts = self._extract_from_json_state(html, url, source_id)
        if json_texts:
            texts.extend(json_texts)

        # Strategy 2: Fallback — extract text from HTML elements that look like comments/descriptions
        if not texts:
            html_texts = self._extract_from_html(html, url, source_id)
            texts.extend(html_texts)

        log.info("Douyin: collected %d texts from %s", len(texts), url)
        return texts

    def _extract_from_json_state(self, html: str, url: str, source_id: str) -> list[CollectedText]:
        """Try to find and parse embedded JSON data in the page."""
        texts: list[CollectedText] = []

        # Pattern 1: window.__INITIAL_STATE__ = {...}
        patterns = [
            r"window\.__INITIAL_STATE__\s*=\s*(\{.+?\});",
            r"window\._SSR_DATA\s*=\s*(\{.+?\});",
            r"window\.__INITIAL_DATA__\s*=\s*(\{.+?\});",
            r'"desc"\s*:\s*"([^"]{15,})"',  # video descriptions
            r'"text"\s*:\s*"([^"]{15,})"',  # comment text
        ]

        for pattern in patterns:
            matches = re.findall(pattern, html, re.DOTALL)
            for match in matches[:30]:
                if isinstance(match, str) and len(match) > 15:
                    # Unescape if it looks like JSON string content
                    try:
                        text = match.encode().decode("unicode_escape")
                    except (UnicodeDecodeError, AttributeError):
                        text = match

                    texts.append(CollectedText(
                        text=text,
                        url=url,
                        title=text[:50],
                        source_id=source_id,
                        platform=self.platform_type,
                    ))

        return texts

    def _extract_from_html(self, html: str, url: str, source_id: str) -> list[CollectedText]:
        """Extract text from HTML by finding text-bearing elements."""
        texts: list[CollectedText] = []

        # Extract text from common content elements
        # This is a simplified approach; production would use BeautifulSoup
        text_patterns = [
            r'<p[^>]*>([^<]{15,})</p>',
            r'<div[^>]*class="[^"]*desc[^"]*"[^>]*>([^<]{15,})</div>',
            r'<div[^>]*class="[^"]*comment[^"]*"[^>]*>([^<]{15,})</div>',
            r'<span[^>]*class="[^"]*title[^"]*"[^>]*>([^<]{15,})</span>',
        ]

        for pattern in text_patterns:
            matches = re.findall(pattern, html)
            for match in matches[:20]:
                match = match.strip()
                if len(match) > 15:
                    texts.append(CollectedText(
                        text=match,
                        url=url,
                        title=match[:50],
                        source_id=source_id,
                        platform=self.platform_type,
                    ))

        return texts

    async def test_connection(self, channel_config: dict) -> dict:
        urls = channel_config.get("urls", [])
        if not urls:
            return {"success": False, "message": "未配置任何URL", "sample_count": 0, "samples": []}

        try:
            texts = await self._fetch_page(urls[0], "test")
            return {
                "success": True,
                "message": f"成功捕获 {len(texts)} 条文本",
                "sample_count": len(texts),
                "samples": [{"title": t.title, "text": t.text[:200]} for t in texts[:5]],
            }
        except Exception as exc:
            return {"success": False, "message": f"连接失败: {exc}", "sample_count": 0, "samples": []}
