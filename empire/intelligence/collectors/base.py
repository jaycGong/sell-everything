"""Base collector — async HTTP fetching with rate limiting and dedup."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from empire.common import events
from empire.common.db import RawSignal, SignalPlatform, SessionLocal
from empire.common.simhash import simhash, is_duplicate
from sqlalchemy import select

log = logging.getLogger("empire.intel.collectors")


@dataclass
class CollectedItem:
    platform: SignalPlatform
    external_id: str
    url: str
    title: str
    raw_text: str
    author: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


class BaseCollector:
    """Subclass and implement `collect()` -> list[CollectedItem]."""

    platform: SignalPlatform = SignalPlatform.OTHER
    rate_limit_delay: float = 1.0

    def __init__(self) -> None:
        self.client = httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            headers={"User-Agent": "DigitalEmpire-Intel/0.1"},
        )

    async def close(self) -> None:
        await self.client.aclose()

    async def collect(self) -> list[CollectedItem]:
        raise NotImplementedError

    async def run(self) -> int:
        """Collect, dedup, persist, and publish. Returns # of new signals."""
        try:
            items = await self.collect()
        except Exception as exc:  # noqa: BLE001
            log.error("Collector %s failed: %s", self.platform.value, exc, exc_info=True)
            return 0

        new_count = 0
        async with SessionLocal() as session:
            for item in items:
                # Skip if too short
                if len(item.raw_text.strip()) < 15:
                    continue
                # Dedup within platform by external_id
                exists = await session.scalar(
                    select(RawSignal.id).where(
                        RawSignal.platform == item.platform,
                        RawSignal.external_id == item.external_id,
                    )
                )
                if exists:
                    continue

                sh = simhash(f"{item.title} {item.raw_text}")
                sig = RawSignal(
                    platform=item.platform,
                    external_id=item.external_id,
                    url=item.url,
                    author=item.author,
                    raw_text=item.raw_text,
                    title=item.title,
                    meta=item.meta,
                    simhash=sh,
                )
                session.add(sig)
                new_count += 1
                # Publish raw signal event
                await events.publish(events.TOPIC_RAW_PAIN, {
                    "platform": item.platform.value,
                    "external_id": item.external_id,
                    "url": item.url,
                    "title": item.title,
                    "text": item.raw_text,
                    "simhash": sh,
                })

            await session.commit()

        log.info("[%s] collected %d items, %d new", self.platform.value, len(items), new_count)
        return new_count
