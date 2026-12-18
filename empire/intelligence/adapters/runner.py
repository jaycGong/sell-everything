"""Channel collection runner — bridges configured channels to the intelligence pipeline.

This module:
1. Loads all active channels from the database
2. Instantiates the appropriate adapter for each channel
3. Runs the adapter to collect pain-point text
4. Saves results as RawSignals (feeding into the intelligence pipeline)
5. Publishes raw.pain.signals events

This is the glue between the channel configuration engine and the
existing intelligence system.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from empire.common import events
from empire.common.db import Channel, RawSignal, SessionLocal, SignalPlatform
from empire.common.simhash import simhash

log = logging.getLogger("empire.channels.runner")


def _get_adapter(platform_type: str):
    """Late import to avoid circular dependency."""
    from empire.intelligence.adapters import get_adapter
    return get_adapter(platform_type)

# Map platform_type strings to SignalPlatform enum values
_PLATFORM_MAP = {
    "douyin": SignalPlatform.OTHER,
    "kuaishou": SignalPlatform.OTHER,
    "xiaohongshu": SignalPlatform.OTHER,
    "instagram": SignalPlatform.OTHER,
    "twitter": SignalPlatform.OTHER,
    "reddit": SignalPlatform.REDDIT,
    "youtube": SignalPlatform.OTHER,
    "facebook": SignalPlatform.OTHER,
    "bilibili": SignalPlatform.BILIBILI,
    "weibo": SignalPlatform.OTHER,
    "zhihu": SignalPlatform.ZHIHU,
    "tiktok": SignalPlatform.OTHER,
    "forum": SignalPlatform.OTHER,
    "other": SignalPlatform.OTHER,
}


async def run_channel_collection() -> dict:
    """Run collection for all active channels.

    Returns a summary dict with per-channel results.
    """
    log.info("=== Channel collection cycle starting ===")
    summary: dict = {"channels_processed": 0, "total_texts": 0, "new_signals": 0, "errors": []}

    async with SessionLocal() as session:
        stmt = select(Channel).where(Channel.status == "active")
        result = await session.execute(stmt)
        channels = result.scalars().all()

    if not channels:
        log.info("No active channels configured")
        return summary

    for channel in channels:
        try:
            # 每个频道最多 300 秒，防止阻塞整个采集循环
            result = await asyncio.wait_for(
                _collect_channel(channel),
                timeout=300,
            )
            summary["channels_processed"] += 1
            summary["total_texts"] += result["collected"]
            summary["new_signals"] += result["new"]
            if result.get("error"):
                summary["errors"].append({"channel": channel.name, "error": result["error"]})
        except asyncio.TimeoutError:
            log.error("Channel '%s' collection timed out (300s)", channel.name)
            summary["errors"].append({"channel": channel.name, "error": "timeout (300s)"})
        except Exception as exc:
            log.error("Channel %s collection failed: %s", channel.name, exc, exc_info=True)
            summary["errors"].append({"channel": channel.name, "error": str(exc)})

    log.info(
        "=== Channel collection complete: %d channels, %d texts, %d new signals ===",
        summary["channels_processed"],
        summary["total_texts"],
        summary["new_signals"],
    )
    return summary


async def _collect_channel(channel: Channel) -> dict:
    """Collect pain-point text from a single channel.

    Returns dict with: collected, new, error
    """
    result = {"collected": 0, "new": 0, "error": ""}

    if not channel.sentiment_config:
        result["error"] = "No sentiment config"
        return result

    # Get the appropriate adapter
    adapter = _get_adapter(channel.platform_type)

    # Inject platform name into config for SocialPlaywrightAdapter
    config = dict(channel.sentiment_config) if channel.sentiment_config else {}
    if channel.platform_type in ("xiaohongshu", "douyin", "weibo", "zhihu",
                                 "tiktok", "twitter", "instagram", "facebook", "kuaishou"):
        config.setdefault("platform", channel.platform_type)

    try:
        texts = await adapter.fetch(config, source_id=channel.source_id)
    except Exception as exc:
        result["error"] = str(exc)
        # Update channel status to error
        async with SessionLocal() as session:
            ch = await session.get(Channel, channel.id)
            if ch:
                ch.status = "error"
                ch.last_error = str(exc)
                await session.commit()
        return result
    finally:
        # Close adapter's http client if it has one
        if hasattr(adapter, "client"):
            await adapter.client.aclose()

    result["collected"] = len(texts)

    # Save as RawSignals — collect data first, commit, THEN publish events
    platform = _PLATFORM_MAP.get(channel.platform_type, SignalPlatform.OTHER)
    new_count = 0
    pending_events = []  # Collect events to publish AFTER commit

    async with SessionLocal() as session:
        for ct in texts:
            if len(ct.text.strip()) < 15:
                continue

            # Generate external_id from URL or text hash
            ext_id = ct.url or f"ch_{channel.id}_{simhash(ct.text)[:16]}"

            # Check for duplicates
            exists = await session.scalar(
                select(RawSignal.id).where(
                    RawSignal.platform == platform,
                    RawSignal.external_id == ext_id,
                )
            )
            if exists:
                continue

            sh = simhash(f"{ct.title} {ct.text}")
            sig = RawSignal(
                platform=platform,
                external_id=ext_id,
                url=ct.url,
                author=ct.author,
                raw_text=ct.text,
                title=ct.title,
                meta={
                    **ct.extra,
                    "source_id": channel.source_id,
                    "channel_name": channel.name,
                    "channel_platform": channel.platform_type,
                },
                simhash=sh,
            )
            session.add(sig)
            new_count += 1

            # Queue event for publishing AFTER commit (avoid nested DB writes)
            pending_events.append({
                "platform": channel.platform_type,
                "external_id": ext_id,
                "url": ct.url,
                "title": ct.title,
                "text": ct.text,
                "simhash": sh,
                "source_id": channel.source_id,
                "channel_name": channel.name,
            })

        # Commit signals first (separate transaction to reduce lock contention)
        await session.commit()

    # Update channel stats in a separate transaction (non-critical, don't fail if locked)
    try:
        async with SessionLocal() as session:
            ch = await session.get(Channel, channel.id)
            if ch:
                ch.last_collected_at = datetime.now(timezone.utc)
                ch.total_pains_collected += new_count
                ch.last_error = ""
                if ch.status == "error":
                    ch.status = "active"
            await session.commit()
    except Exception as ch_exc:
        log.warning("Channel stats update failed (non-critical): %s", ch_exc)

    # Now publish events (after DB commit, avoiding lock contention)
    for evt_data in pending_events:
        try:
            await events.publish(events.TOPIC_RAW_PAIN, evt_data)
        except Exception as e:
            log.warning("Failed to publish event for %s: %s", evt_data.get("external_id", ""), e)

    result["new"] = new_count
    log.info(
        "Channel '%s' (%s): collected %d texts, %d new signals",
        channel.name,
        channel.platform_type,
        len(texts),
        new_count,
    )
    return result


async def test_channel(channel_config: dict, platform_type: str) -> dict:
    """Test a channel configuration without saving.

    Args:
        channel_config: The sentiment_config to test
        platform_type: The platform type (determines which adapter to use)

    Returns:
        Test result dict from the adapter
    """
    adapter = _get_adapter(platform_type)
    try:
        result = await adapter.test_connection(channel_config)
    finally:
        if hasattr(adapter, "client"):
            await adapter.client.aclose()
    return result


def generate_source_id(platform_type: str, name: str) -> str:
    """Generate a unique data source ID for a channel.

    Format: source_{platform}_{slug}_{random}
    """
    import uuid

    slug = "".join(c.lower() if c.isalnum() else "_" for c in name)[:20].strip("_")
    short = uuid.uuid4().hex[:6]
    return f"source_{platform_type}_{slug}_{short}"
