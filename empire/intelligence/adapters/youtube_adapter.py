"""YouTube channel adapter — fetches comments from videos/channels.

Uses the YouTube Data API v3 if an API key is configured,
otherwise falls back to parsing the page HTML.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from .base import BaseChannelAdapter, ChannelAdapterError, CollectedText

log = logging.getLogger("empire.adapters.youtube")


class YouTubeChannelAdapter(BaseChannelAdapter):
    """Adapter for YouTube comment monitoring."""

    platform_type = "youtube"

    def __init__(self) -> None:
        self.client = httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={"User-Agent": "DigitalEmpire-Intel/1.0"},
        )

    async def fetch(self, channel_config: dict, source_id: str = "") -> list[CollectedText]:
        urls = channel_config.get("urls", [])
        api_key = channel_config.get("api_key", "")
        max_depth = channel_config.get("max_depth", 50)
        keywords = channel_config.get("keywords", [])

        all_texts: list[CollectedText] = []

        for url in urls:
            try:
                video_ids = await self._extract_video_ids(url, api_key)
                for vid in video_ids[:5]:  # limit videos per URL
                    texts = await self._fetch_comments(vid, api_key, source_id)
                    all_texts.extend(texts)
            except Exception as exc:
                log.warning("YouTube fetch error for %s: %s", url, exc)

        all_texts = self._filter_by_keywords(all_texts, keywords)
        all_texts = self._limit_depth(all_texts, max_depth)

        return all_texts

    async def _extract_video_ids(self, url: str, api_key: str) -> list[str]:
        """Extract video IDs from a YouTube URL (channel, video, or search)."""
        video_ids: list[str] = []

        # Direct video URL
        if "watch?v=" in url:
            vid = url.split("watch?v=")[-1].split("&")[0]
            return [vid]

        # Short URL
        if "youtu.be/" in url:
            vid = url.split("youtu.be/")[-1].split("?")[0]
            return [vid]

        # Channel URL — need API to get uploads
        if api_key:
            # Extract channel ID
            channel_id = ""
            if "/channel/" in url:
                channel_id = url.split("/channel/")[-1].split("/")[0]
            elif "/@" in url:
                # Handle handle URLs — search for channel
                handle = url.split("/@")[-1].split("/")[0]
                resp = await self.client.get(
                    "https://www.googleapis.com/youtube/v3/search",
                    params={"part": "snippet", "q": handle, "type": "channel", "key": api_key, "maxResults": 1},
                )
                if resp.status_code == 200:
                    items = resp.json().get("items", [])
                    if items:
                        channel_id = items[0].get("id", {}).get("channelId", "")

            if channel_id:
                # Get upload playlist
                resp = await self.client.get(
                    "https://www.googleapis.com/youtube/v3/channels",
                    params={"part": "contentDetails", "id": channel_id, "key": api_key},
                )
                if resp.status_code == 200:
                    items = resp.json().get("items", [])
                    if items:
                        upload_playlist = items[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads", "")
                        if upload_playlist:
                            # Get recent videos
                            resp2 = await self.client.get(
                                "https://www.googleapis.com/youtube/v3/playlistItems",
                                params={"part": "snippet", "playlistId": upload_playlist, "key": api_key, "maxResults": 5},
                            )
                            if resp2.status_code == 200:
                                for item in resp2.json().get("items", []):
                                    vid = item.get("snippet", {}).get("resourceId", {}).get("videoId", "")
                                    if vid:
                                        video_ids.append(vid)

        if not video_ids:
            log.warning("YouTube: could not extract video IDs from %s", url)

        return video_ids

    async def _fetch_comments(self, video_id: str, api_key: str, source_id: str) -> list[CollectedText]:
        """Fetch comments for a video using YouTube Data API."""
        if not api_key:
            return []

        texts: list[CollectedText] = []
        resp = await self.client.get(
            "https://www.googleapis.com/youtube/v3/commentThreads",
            params={
                "part": "snippet",
                "videoId": video_id,
                "key": api_key,
                "maxResults": 50,
                "textFormat": "plainText",
            },
        )
        if resp.status_code != 200:
            log.warning("YouTube comments API returned %s for video %s", resp.status_code, video_id)
            return []

        for item in resp.json().get("items", []):
            comment = item.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
            text = comment.get("textDisplay", "") or comment.get("textOriginal", "")
            if len(text.strip()) < 15:
                continue
            texts.append(CollectedText(
                text=text,
                url=f"https://www.youtube.com/watch?v={video_id}",
                title=comment.get("videoTitle", ""),
                author=comment.get("authorDisplayName", ""),
                source_id=source_id,
                platform=self.platform_type,
                extra={"like_count": comment.get("likeCount", 0)},
            ))

        return texts

    async def test_connection(self, channel_config: dict) -> dict:
        urls = channel_config.get("urls", [])
        if not urls:
            return {"success": False, "message": "未配置任何URL", "sample_count": 0, "samples": []}

        try:
            api_key = channel_config.get("api_key", "")
            video_ids = await self._extract_video_ids(urls[0], api_key)
            if not video_ids:
                return {"success": False, "message": "无法从URL提取视频ID", "sample_count": 0, "samples": []}

            texts = await self._fetch_comments(video_ids[0], api_key, "test")
            return {
                "success": True,
                "message": f"成功捕获 {len(texts)} 条评论",
                "sample_count": len(texts),
                "samples": [{"title": t.title, "text": t.text[:200]} for t in texts[:5]],
            }
        except Exception as exc:
            return {"success": False, "message": f"连接失败: {exc}", "sample_count": 0, "samples": []}
