"""Reddit collector — monitors tool-frustration subreddits via official API.

Uses OAuth2 client-credentials flow (app-only token) for read access.
Targets subreddits where users ask for alternatives / express frustration.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from config.settings import settings
from empire.common.db import SignalPlatform
from .base import BaseCollector, CollectedItem

log = logging.getLogger("empire.intel.reddit")

# High-signal subreddits for tool pain points
SUBREDDITS = ["software", "techsupport", "selfhosted", "AIart", "MachineLearning", "StableDiffusion", "LocalLLaMA"]
PAIN_PHRASES = [
    "alternative to", "looking for", "frustrated with", "wish there was",
    "how to install", "can't get", "anyone know", "is there a simple",
    "i hate setting up", "nightmare to", "keep getting error",
]


class RedditCollector(BaseCollector):
    platform = SignalPlatform.REDDIT
    rate_limit_delay = 1.5

    def __init__(self) -> None:
        super().__init__()
        self._token: str | None = None

    async def _get_token(self) -> str | None:
        if self._token:
            return self._token
        if not settings.reddit_client_id:
            log.warning("Reddit credentials not configured")
            return None
        resp = await self.client.post(
            "https://www.reddit.com/api/v1/access_token",
            auth=(settings.reddit_client_id, settings.reddit_client_secret),
            data={"grant_type": "client_credentials"},
            headers={"User-Agent": settings.reddit_user_agent},
        )
        if resp.status_code == 200:
            self._token = resp.json().get("access_token")
            return self._token
        log.warning("Reddit auth failed: %s", resp.status_code)
        return None

    async def collect(self) -> list[CollectedItem]:
        token = await self._get_token()
        if not token:
            return []

        headers = {"Authorization": f"Bearer {token}", "User-Agent": settings.reddit_user_agent}
        items: list[CollectedItem] = []

        for sub in SUBREDDITS:
            url = f"https://oauth.reddit.com/r/{sub}/new"
            params = {"limit": 50}
            try:
                resp = await self.client.get(url, headers=headers, params=params)
                if resp.status_code != 200:
                    log.warning("Reddit r/%s -> %s", sub, resp.status_code)
                    continue
                children = resp.json().get("data", {}).get("children", [])
                for child in children:
                    post = child.get("data", {})
                    title = post.get("title", "")
                    selftext = post.get("selftext", "") or ""
                    text = f"{title}\n{selftext[:1500]}"
                    text_lower = text.lower()
                    # Filter for pain phrases
                    if not any(p in text_lower for p in PAIN_PHRASES):
                        continue
                    permalink = post.get("permalink", "")
                    items.append(CollectedItem(
                        platform=self.platform,
                        external_id=post.get("id", ""),
                        url=f"https://reddit.com{permalink}",
                        title=title,
                        raw_text=text,
                        author=post.get("author", ""),
                        meta={
                            "subreddit": sub,
                            "score": post.get("score", 0),
                            "num_comments": post.get("num_comments", 0),
                            "upvote_ratio": post.get("upvote_ratio", 0),
                            "created_utc": post.get("created_utc", 0),
                        },
                    ))
            except Exception as exc:  # noqa: BLE001
                log.error("Reddit r/%s error: %s", sub, exc)
            await asyncio.sleep(self.rate_limit_delay)

        log.info("Reddit: %d candidate posts", len(items))
        return items
