"""GitHub Issues collector — monitors popular repos for help/installation pain.

Uses the GitHub Search API to find issues tagged `bug`, `help wanted`,
`installation` etc. in repos with >1000 stars, focusing on those with
multiple "+1"/"same here" reactions (collective pain).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from config.settings import settings
from empire.common.db import SignalPlatform
from .base import BaseCollector, CollectedItem

log = logging.getLogger("empire.intel.github")

# Pain-indicative labels
PAIN_LABELS = ["bug", "help wanted", "installation", "question", "enhancement"]
# Search queries — repos with many stars + pain labels, created recently
SEARCH_QUERIES = [
    "label:bug stars:>1000 state:open sort:reactions-+1-desc",
    "label:\"help wanted\" stars:>500 state:open",
    "installation in:title stars:>1000 state:open",
    "is:issue label:question stars:>1000 state:open",
]
PAIN_KEYWORDS = ["install", "error", "fail", "crash", "cannot", "can't", "stuck", "dependency", "cuda", "environment"]


class GitHubCollector(BaseCollector):
    platform = SignalPlatform.GITHUB
    rate_limit_delay = 2.0  # GitHub search: 30 req/min authenticated

    def __init__(self) -> None:
        super().__init__()
        self.headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "DigitalEmpire-Intel/0.1",
        }
        if settings.github_token:
            self.headers["Authorization"] = f"Bearer {settings.github_token}"

    async def collect(self) -> list[CollectedItem]:
        items: list[CollectedItem] = []
        since = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%d")

        for query in SEARCH_QUERIES:
            full_query = f"{query} created:>={since}"
            url = "https://api.github.com/search/issues"
            params = {"q": full_query, "sort": "reactions-+1", "order": "desc", "per_page": 25}
            try:
                resp = await self.client.get(url, headers=self.headers, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    for issue in data.get("items", []):
                        title = issue.get("title", "")
                        body = issue.get("body", "") or ""
                        text = f"{title}\n{body[:1500]}"
                        # Filter by pain keywords for relevance
                        text_lower = text.lower()
                        if not any(kw in text_lower for kw in PAIN_KEYWORDS):
                            continue
                        html_url = issue.get("html_url", "")
                        repo_url = issue.get("repository_url", "")
                        repo_name = repo_url.split("/repos/")[-1] if "/repos/" in repo_url else ""
                        items.append(CollectedItem(
                            platform=self.platform,
                            external_id=str(issue.get("id", "")),
                            url=html_url,
                            title=title,
                            raw_text=text,
                            author=issue.get("user", {}).get("login", ""),
                            meta={
                                "repo": repo_name,
                                "reactions": issue.get("reactions", {}).get("total_count", 0),
                                "plus_one": issue.get("reactions", {}).get("+1", 0),
                                "comments": issue.get("comments", 0),
                                "labels": [l["name"] for l in issue.get("labels", [])],
                                "state": issue.get("state", ""),
                            },
                        ))
                elif resp.status_code == 403:
                    log.warning("GitHub rate limited; backing off")
                    break
                else:
                    log.warning("GitHub search %s -> %s", full_query[:60], resp.status_code)
            except Exception as exc:  # noqa: BLE001
                log.error("GitHub query error: %s", exc)
            await asyncio.sleep(self.rate_limit_delay)

        log.info("GitHub: %d candidate issues", len(items))
        return items
