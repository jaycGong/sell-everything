"""Generic web adapter — CSS selector based scraping for any website.

For forums, blogs, and custom platforms where no preset adapter exists.
The user provides CSS selectors via the channel config, and this adapter
uses them to extract text from the page.

In production, this would use Playwright for JS-rendered pages.
For the MVP, it uses httpx + regex-based HTML parsing (no external deps).
"""
from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from .base import BaseChannelAdapter, ChannelAdapterError, CollectedText

log = logging.getLogger("empire.adapters.generic")


class GenericWebAdapter(BaseChannelAdapter):
    """Adapter for any website using custom CSS selector configuration.

    Config structure (in sentiment_config.selectors):
        list_container: CSS selector for post/comment list items
        title_field: CSS selector for title within each item
        link_field: CSS selector for link (href extracted)
        comment_container: CSS selector for comment items on detail page
        comment_text: CSS selector for comment text
        pagination_type: "button" | "url_pattern"
        pagination_selector: CSS selector for "next" button
        pagination_url_pattern: URL with {page} placeholder
    """

    platform_type = "generic"

    def __init__(self) -> None:
        self.client = httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "text/html,application/xhtml+xml",
            },
        )

    async def fetch(self, channel_config: dict, source_id: str = "") -> list[CollectedText]:
        urls = channel_config.get("urls", [])
        selectors = channel_config.get("selectors", {})
        max_depth = channel_config.get("max_depth", 50)
        keywords = channel_config.get("keywords", [])
        mode = channel_config.get("mode", "custom")

        all_texts: list[CollectedText] = []

        for url in urls:
            try:
                texts = await self._fetch_page(url, selectors, source_id)
                all_texts.extend(texts)
            except Exception as exc:
                log.warning("Generic fetch error for %s: %s", url, exc)

        all_texts = self._filter_by_keywords(all_texts, keywords)
        all_texts = self._limit_depth(all_texts, max_depth)

        return all_texts

    async def _fetch_page(self, url: str, selectors: dict, source_id: str) -> list[CollectedText]:
        """Fetch a page and extract text using CSS-like selectors."""
        texts: list[CollectedText] = []

        resp = await self.client.get(url)
        if resp.status_code != 200:
            raise ChannelAdapterError(f"HTTP {resp.status_code}")

        html = resp.text

        # Since we don't have BeautifulSoup/lxml in MVP, we use regex-based
        # extraction that mimics CSS selector behavior for common patterns.

        list_container = selectors.get("list_container", "")
        title_field = selectors.get("title_field", "")
        link_field = selectors.get("link_field", "")
        comment_text = selectors.get("comment_text", "")

        if comment_text:
            # Extract comments directly
            texts = self._extract_by_selector(html, comment_text, url, source_id)
        elif title_field:
            # Extract titles
            texts = self._extract_by_selector(html, title_field, url, source_id)
        else:
            # Fallback: extract all paragraph text
            texts = self._extract_paragraphs(html, url, source_id)

        return texts

    def _extract_by_selector(self, html: str, selector: str, url: str, source_id: str) -> list[CollectedText]:
        """Extract text matching a CSS-like selector using regex.

        Supports: .classname, #id, tagname, tag.class
        """
        texts: list[CollectedText] = []

        # Convert CSS selector to regex pattern
        regex = self._css_to_regex(selector)
        if not regex:
            return texts

        matches = re.findall(regex, html, re.DOTALL)
        for match in matches[:50]:
            # Clean HTML tags from extracted content
            clean = re.sub(r"<[^>]+>", "", match).strip()
            if len(clean) > 15:
                texts.append(CollectedText(
                    text=clean,
                    url=url,
                    title=clean[:50],
                    source_id=source_id,
                    platform=self.platform_type,
                ))

        return texts

    def _css_to_regex(self, selector: str) -> str | None:
        """Convert a simple CSS selector to a regex pattern.

        Supports:
        - .class -> <[^>]*class="[^"]*classname[^"]*"[^>]*>(.*?)</...>
        - #id -> <[^>]*id="[^"]*idname[^"]*"[^>]*>(.*?)</...>
        - tag -> <tag[^>]*>(.*?)</tag>
        - tag.class -> <tag[^>]*class="[^"]*classname[^"]*"[^>]*>(.*?)</tag>
        """
        selector = selector.strip()
        if not selector:
            return None

        # tag.class
        if "." in selector and not selector.startswith("."):
            parts = selector.split(".", 1)
            tag = parts[0] or r"\w+"
            cls = parts[1]
            return rf'<{tag}[^>]*class="[^"]*{re.escape(cls)}[^"]*"[^>]*>(.*?)</{tag}>'

        # .class
        if selector.startswith("."):
            cls = selector[1:]
            return rf'<\w+[^>]*class="[^"]*{re.escape(cls)}[^"]*"[^>]*>(.*?)</\w+>'

        # #id
        if selector.startswith("#"):
            id_name = selector[1:]
            return rf'<\w+[^>]*id="[^"]*{re.escape(id_name)}[^"]*"[^>]*>(.*?)</\w+>'

        # tag
        return rf'<{re.escape(selector)}[^>]*>(.*?)</{re.escape(selector)}>'

    def _extract_paragraphs(self, html: str, url: str, source_id: str) -> list[CollectedText]:
        """Fallback: extract all <p> text."""
        texts: list[CollectedText] = []
        matches = re.findall(r"<p[^>]*>([^<]{15,})</p>", html)
        for match in matches[:30]:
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
            selectors = channel_config.get("selectors", {})
            texts = await self._fetch_page(urls[0], selectors, "test")
            return {
                "success": True,
                "message": f"成功捕获 {len(texts)} 条文本",
                "sample_count": len(texts),
                "samples": [{"title": t.title, "text": t.text[:200]} for t in texts[:5]],
            }
        except Exception as exc:
            return {"success": False, "message": f"连接失败: {exc}", "sample_count": 0, "samples": []}
