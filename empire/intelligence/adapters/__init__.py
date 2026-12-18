"""Channel adapter architecture — plugin-based crawlers for any UGC platform.

Each adapter implements a unified interface to fetch pain-point text from
a configured channel's discussion/comment area. The output feeds directly
into the intelligence pipeline as raw pain signals.

Architecture:
    BaseChannelAdapter (interface)
    ├── RedditChannelAdapter         — Reddit JSON API
    ├── YouTubeChannelAdapter        — YouTube Data API v3
    ├── BilibiliAdapter              — B站公开API（搜索+评论）
    ├── SocialPlaywrightAdapter      — Playwright浏览器自动化（8平台）
    │   ├── 小红书 / 抖音 / 微博 / 知乎
    │   └── TikTok / X / Instagram / Facebook
    ├── DouyinChannelAdapter         — 旧版regex适配器（保留降级）
    └── GenericWebAdapter            — CSS selector based, any website

The factory function `get_adapter(platform_type)` returns the right adapter.
"""
from __future__ import annotations

from .base import BaseChannelAdapter, ChannelAdapterError, CollectedText
from .reddit_adapter import RedditChannelAdapter
from .youtube_adapter import YouTubeChannelAdapter
from .bilibili_adapter import BilibiliAdapter
from .social_playwright_adapter import SocialPlaywrightAdapter
from .douyin_adapter import DouyinChannelAdapter
from .generic_adapter import GenericWebAdapter
from .runner import run_channel_collection, test_channel, generate_source_id

# 共享的 Playwright 适配器实例（避免重复创建浏览器）
_social_adapter: SocialPlaywrightAdapter | None = None


def _get_social_adapter() -> SocialPlaywrightAdapter:
    global _social_adapter
    if _social_adapter is None:
        _social_adapter = SocialPlaywrightAdapter()
    return _social_adapter


# Registry: platform_type -> adapter class
_ADAPTER_REGISTRY: dict[str, type[BaseChannelAdapter]] = {
    "reddit": RedditChannelAdapter,
    "youtube": YouTubeChannelAdapter,
    "bilibili": BilibiliAdapter,
    # Playwright 浏览器自动化平台
    "xiaohongshu": SocialPlaywrightAdapter,
    "douyin": SocialPlaywrightAdapter,
    "weibo": SocialPlaywrightAdapter,
    "zhihu": SocialPlaywrightAdapter,
    "tiktok": SocialPlaywrightAdapter,
    "twitter": SocialPlaywrightAdapter,
    "instagram": SocialPlaywrightAdapter,
    "facebook": SocialPlaywrightAdapter,
    # 旧版兼容
    "kuaishou": SocialPlaywrightAdapter,
    "forum": GenericWebAdapter,
    "other": GenericWebAdapter,
}


def get_adapter(platform_type: str) -> BaseChannelAdapter:
    """Factory: return the appropriate adapter for a platform type.

    For Playwright-based platforms (xiaohongshu/douyin/weibo/zhihu/tiktok/
    twitter/instagram/facebook), returns a shared SocialPlaywrightAdapter
    instance. The platform name is passed via channel_config["platform"].

    Falls back to GenericWebAdapter for unknown types.
    """
    cls = _ADAPTER_REGISTRY.get(platform_type, GenericWebAdapter)
    if cls is SocialPlaywrightAdapter:
        return _get_social_adapter()
    return cls()


__all__ = [
    "BaseChannelAdapter",
    "ChannelAdapterError",
    "CollectedText",
    "RedditChannelAdapter",
    "YouTubeChannelAdapter",
    "BilibiliAdapter",
    "SocialPlaywrightAdapter",
    "DouyinChannelAdapter",
    "GenericWebAdapter",
    "get_adapter",
    "run_channel_collection",
    "test_channel",
    "generate_source_id",
]
