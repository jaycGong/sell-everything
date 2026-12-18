"""Reddit channel adapter — fetches comments/posts from configured subreddits.

Uses the Reddit JSON API (no auth needed for public subreddits).
Each URL should be a subreddit like r/software or a specific thread URL.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from .base import BaseChannelAdapter, ChannelAdapterError, CollectedText

log = logging.getLogger("empire.adapters.reddit")

PAIN_HINTS = [
    "can't", "cant", "error", "fail", "crash", "broken", "frustrated",
    "wish there was", "alternative to", "how to", "help", "issue",
    "problem", "doesn't work", "not working", "stuck", "install",
]


class RedditChannelAdapter(BaseChannelAdapter):
    """Adapter for Reddit subreddit monitoring."""

    platform_type = "reddit"

    def __init__(self) -> None:
        self.client = httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={"User-Agent": "DigitalEmpire-Intel/1.0"},
        )

    async def fetch(self, channel_config: dict, source_id: str = "") -> list[CollectedText]:
        urls = channel_config.get("urls", [])
        max_depth = channel_config.get("max_depth", 50)
        keywords = channel_config.get("keywords", [])

        all_texts: list[CollectedText] = []

        for url in urls:
            try:
                texts = await self._fetch_url(url, source_id)
                all_texts.extend(texts)
            except Exception as exc:
                log.warning("Reddit fetch error for %s: %s", url, exc)

        # Apply filters
        all_texts = self._filter_by_keywords(all_texts, keywords)
        all_texts = self._limit_depth(all_texts, max_depth)

        return all_texts

    async def _fetch_url(self, url: str, source_id: str) -> list[CollectedText]:
        """Fetch posts from a Reddit URL (subreddit or thread)."""
        texts: list[CollectedText] = []

        # Normalize URL to JSON API endpoint
        # r/software -> https://www.reddit.com/r/software/new.json
        if "/r/" in url and ".json" not in url:
            api_url = url.rstrip("/") + "/new.json?limit=25"
        elif ".json" not in url:
            api_url = url.rstrip("/") + ".json"
        else:
            api_url = url

        resp = await self.client.get(api_url)
        if resp.status_code != 200:
            raise ChannelAdapterError(f"Reddit API returned {resp.status_code}")

        data = resp.json()

        # Handle listing format
        children = []
        if isinstance(data, dict):
            if "data" in data and "children" in data["data"]:
                children = data["data"]["children"]
            elif isinstance(data, list) and len(data) > 0:
                # Thread format: [post, comments]
                children = data[0].get("data", {}).get("children", [])

        for child in children:
            post = child.get("data", {})
            title = post.get("title", "")
            selftext = post.get("selftext", "") or ""
            text = f"{title}\n{selftext[:1000]}".strip()
            if len(text) < 15:
                continue

            texts.append(CollectedText(
                text=text,
                url=f"https://reddit.com{post.get('permalink', '')}",
                title=title,
                author=post.get("author", ""),
                source_id=source_id,
                platform=self.platform_type,
                extra={
                    "score": post.get("score", 0),
                    "num_comments": post.get("num_comments", 0),
                    "subreddit": post.get("subreddit", ""),
                },
            ))

        log.info("Reddit: collected %d posts from %s", len(texts), url)
        return texts

    async def test_connection(self, channel_config: dict) -> dict:
        urls = channel_config.get("urls", [])
        if not urls:
            return {"success": False, "message": "未配置任何URL", "sample_count": 0, "samples": []}

        try:
            texts = await self._fetch_url(urls[0], "test")
            return {
                "success": True,
                "message": f"成功捕获 {len(texts)} 条文本",
                "sample_count": len(texts),
                "samples": [{"title": t.title, "text": t.text[:200]} for t in texts[:5]],
            }
        except Exception as exc:
            return {"success": False, "message": f"连接失败: {exc}", "sample_count": 0, "samples": []}
