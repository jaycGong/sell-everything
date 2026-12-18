"""Lightweight async event bus — the empire's nervous system.

MVP uses an in-process pub/sub (drop-in for Kafka).
Each topic name mirrors the production Kafka topic naming convention,
so swapping to aiokafka later is a one-line change in subscribe()/publish().
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Any, Callable, Awaitable

log = logging.getLogger("empire.events")

# Topic name -> list of async handlers
_subscribers: dict[str, list[Callable[[Any], Awaitable[None]]]] = defaultdict(list)

# Standard topic names (match the blueprint's Kafka topics)
TOPIC_RAW_PAIN = "raw.pain.signals"
TOPIC_ANALYZED = "analyzed.pain.items"
TOPIC_DEV_QUEUE = "product.dev.queue"
TOPIC_BUILD_START = "product.build.start"
TOPIC_BUILD_COMPLETE = "product.build.complete"
TOPIC_BUILD_FAIL = "product.build.fail"
TOPIC_ASSET_READY = "product.asset.ready"
TOPIC_LISTING_CREATED = "listing.created"
TOPIC_ORDER_PLACED = "order.placed"
TOPIC_ORDER_DELIVERED = "order.delivered"
TOPIC_ORDER_REFUNDED = "order.refunded"


def subscribe(topic: str, handler: Callable[[Any], Awaitable[None]]) -> None:
    _subscribers[topic].append(handler)
    log.debug("Subscribed handler to %s", topic)


async def publish(topic: str, payload: Any) -> None:
    """Publish an event — fire-and-forget to all subscribers.

    Also forwards to the real-time event bus (CloudEvents + SSE + persistence).
    """
    handlers = _subscribers.get(topic, [])
    if not handlers:
        log.debug("No subscribers for %s", topic)
    else:
        log.info("Event %s -> %d handler(s)", topic, len(handlers))
        # Run handlers concurrently; errors are logged but don't break the bus
        results = await asyncio.gather(
            *(_safe_call(h, payload) for h in handlers), return_exceptions=True
        )
        for r in results:
            if isinstance(r, Exception):
                log.error("Event handler error on %s: %s", topic, r)

    # Forward to real-time event bus (SSE + persistence + metrics)
    try:
        from empire.common.event_bus import publish_event
        event_type = f"com.empire.{topic}"
        source = f"/events/{topic.replace('.', '/')}"
        # Extract subject and data from payload
        if isinstance(payload, dict):
            subject = payload.get("subject", payload.get("name", payload.get("sku", "")))
            data = {k: v for k, v in payload.items() if k not in ("subject",)}
        else:
            subject = str(payload)[:100] if payload else ""
            data = {"payload": str(payload)[:500] if payload else ""}
        await publish_event(event_type, source, data, subject)
    except Exception as exc:
        log.debug("Event bus forward failed for %s: %s", topic, exc)


async def _safe_call(handler: Callable[[Any], Awaitable[None]], payload: Any) -> None:
    try:
        await handler(payload)
    except Exception as exc:  # noqa: BLE001
        log.error("Handler %s raised: %s", handler.__qualname__, exc, exc_info=True)
