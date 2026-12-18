"""Hacker News collector — monitors Show HN / Ask HN for tool pain.

Uses the public Algolia HN Search API (no auth required).
Show HN comments often contain "how do I install this?" pain points.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from empire.common.db import SignalPlatform
from .base import BaseCollector, CollectedItem

log = logging.getLogger("empire.intel.hn")

PAIN_KEYWORDS = [
    "how to install", "can't get it to", "wouldn't install", "setup is",
    "dependency hell", "is there a", "wish there was", "alternative to",
    "any way to", "keep getting", "no windows", "windows support",
]


class HackerNewsCollector(BaseCollector):
    platform = SignalPlatform.HACKERNEWS
    rate_limit_delay = 1.0

    async def collect(self) -> list[CollectedItem]:
        items: list[CollectedItem] = []
        since_ts = int((datetime.now(timezone.utc) - timedelta(days=2)).timestamp())

        # Search recent comments mentioning pain keywords
        for kw in PAIN_KEYWORDS:
            url = "https://hn.algolia.com/api/v1/search"
            params = {
                "query": kw,
                "tags": "comment",
                "numericFilters": f"created_at_i>{since_ts}",
                "hitsPerPage": 20,
            }
            try:
                resp = await self.client.get(url, params=params)
                if resp.status_code != 200:
                    continue
                for hit in resp.json().get("hits", []):
                    text = hit.get("comment_text") or hit.get("story_text") or ""
                    if len(text.strip()) < 15:
                        continue
                    # Strip HTML tags crudely
                    import re
                    clean = re.sub(r"<[^>]+>", " ", text).strip()
                    story_title = hit.get("story_title", "") or ""
                    items.append(CollectedItem(
                        platform=self.platform,
                        external_id=str(hit.get("objectID", "")),
                        url=hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID','')}",
                        title=story_title,
                        raw_text=f"{story_title}\n{clean[:1500]}" if story_title else clean[:1500],
                        author=hit.get("author", ""),
                        meta={
                            "points": hit.get("points", 0),
                            "num_comments": hit.get("num_comments", 0),
                            "keyword": kw,
                            "story_id": hit.get("story_id"),
                        },
                    ))
            except Exception as exc:  # noqa: BLE001
                log.error("HN search '%s' error: %s", kw, exc)
            await asyncio.sleep(self.rate_limit_delay)

        # Also grab top Show HN stories (often spawn installation questions)
        try:
            resp = await self.client.get(
                "https://hn.algolia.com/api/v1/search",
                params={
                    "tags": "story",
                    "numericFilters": f"created_at_i>{since_ts},points>50",
                    "hitsPerPage": 30,
                },
            )
            if resp.status_code == 200:
                for hit in resp.json().get("hits", []):
                    title = hit.get("title", "") or ""
                    if not title.lower().startswith("show hn"):
                        continue
                    items.append(CollectedItem(
                        platform=self.platform,
                        external_id=str(hit.get("objectID", "")),
                        url=hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID','')}",
                        title=title,
                        raw_text=title,
                        author=hit.get("author", ""),
                        meta={"points": hit.get("points", 0), "num_comments": hit.get("num_comments", 0)},
                    ))
        except Exception as exc:  # noqa: BLE001
            log.error("HN Show HN fetch error: %s", exc)

        log.info("HackerNews: %d candidate items", len(items))
        return items
