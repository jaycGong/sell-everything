"""Base channel adapter — unified interface for all platform crawlers.

Every adapter receives a `channel_config` dict (from the Channel model's
sentiment_config field) and returns a list of `CollectedText` objects.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("empire.adapters")


@dataclass
class CollectedText:
    """A single piece of text collected from a channel's discussion area."""
    text: str
    url: str = ""
    title: str = ""
    author: str = ""
    source_id: str = ""  # the channel's source_id
    platform: str = ""  # platform_type
    extra: dict[str, Any] = field(default_factory=dict)


class ChannelAdapterError(Exception):
    """Raised when an adapter fails to collect data."""


class BaseChannelAdapter:
    """Base class — subclass and implement `fetch()`.

    The adapter receives the full channel configuration and returns
    standardized text items that feed into the intelligence pipeline.
    """

    platform_type: str = "generic"

    async def fetch(self, channel_config: dict, source_id: str = "") -> list[CollectedText]:
        """Fetch pain-point text from the channel.

        Args:
            channel_config: The channel's sentiment_config dict, containing:
                - mode: "preset" | "custom"
                - urls: list of URLs to monitor
                - selectors: CSS selectors (for custom mode)
                - frequency_minutes, max_depth, keywords, proxy
            source_id: The channel's unique data source ID

        Returns:
            List of CollectedText items

        Raises:
            ChannelAdapterError on failure
        """
        raise NotImplementedError

    async def test_connection(self, channel_config: dict) -> dict:
        """Test the channel configuration without full collection.

        Returns a dict with:
            - success: bool
            - message: str
            - sample_count: int
            - samples: list of sample texts (max 5)
        """
        raise NotImplementedError

    def _filter_by_keywords(self, texts: list[CollectedText], keywords: list[str]) -> list[CollectedText]:
        """Filter collected texts by keyword list. Empty keywords = keep all."""
        if not keywords:
            return texts
        kw_lower = [k.lower() for k in keywords]
        result = []
        for t in texts:
            text_lower = t.text.lower()
            if any(k in text_lower for k in kw_lower):
                result.append(t)
        return result

    def _limit_depth(self, texts: list[CollectedText], max_depth: int) -> list[CollectedText]:
        """Limit the number of collected items."""
        if max_depth and max_depth > 0:
            return texts[:max_depth]
        return texts
