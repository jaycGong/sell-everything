"""Demand scorer — clusters pain items and ranks them into a dev queue.

Pipeline:
  1. Embed unclustered pain summaries (OpenAI text-embedding-3-small).
  2. Cluster by cosine similarity (DBSCAN-style single-linkage on embeddings).
  3. Score each cluster: Vol × Trend × Pain × Gap × Feasibility.
  4. Top clusters become "dev cards" published to `product.dev.queue`.
"""
from __future__ import annotations

import json
import logging
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import numpy as np
from sklearn.cluster import DBSCAN
from sqlalchemy import func, select

from empire.common import events, llm
from empire.common.db import DemandCluster, PainItem, SessionLocal

log = logging.getLogger("empire.intel.scorer")

# Feasibility rules by solution type
HIGH_FEASIBILITY = {"one-click installer", "docker image", "template pack", "info guide", "mini web app"}
LOW_FEASIBILITY_KEYWORDS = ["hardware", "gpu driver", "custom silicon", "firmware"]


def _cosine_matrix(vectors: np.ndarray) -> np.ndarray:
    """Pairwise cosine similarity matrix."""
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms[norms == 0] = 1
    normed = vectors / norms
    return normed @ normed.T


async def _embed_pending(session) -> list[PainItem]:
    """Embed all pain items that lack an embedding vector."""
    stmt = select(PainItem).where(PainItem.embedding == "")
    result = await session.execute(stmt)
    pending = result.scalars().all()
    for item in pending:
        vec = await llm.embed(item.pain_summary)
        item.embedding = json.dumps(vec) if vec else "[]"
    return pending


async def _cluster_by_keyword(session, min_cluster_size: int = 2) -> int:
    """Fallback clustering: group pain items by target_tool (no embeddings needed).

    Each unique target_tool becomes its own cluster. This is used when no LLM
    API key is available for embedding-based clustering.
    """
    stmt = select(PainItem).where(PainItem.cluster_id.is_(None))
    result = await session.execute(stmt)
    items = result.scalars().all()

    if len(items) < min_cluster_size:
        log.info("Scorer (keyword): only %d items, need %d", len(items), min_cluster_size)
        await session.commit()
        return 0

    # Group by target_tool
    groups: dict[str, list[PainItem]] = defaultdict(list)
    for it in items:
        key = it.target_tool or "unknown"
        groups[key].append(it)

    new_clusters = 0
    for tool, cluster_items in groups.items():
        if all(it.cluster_id is not None for it in cluster_items):
            continue

        n = len(cluster_items)
        avg_sentiment = sum(it.sentiment_intensity for it in cluster_items) / n
        rep_summary = cluster_items[0].pain_summary

        vol = min(n / 20.0, 1.0)
        trend = 0.5
        pain = avg_sentiment / 5.0
        gap = 0.7
        sol_type = cluster_items[0].desired_solution_type.lower()
        feasibility = 0.9 if sol_type in HIGH_FEASIBILITY else 0.4
        if any(kw in rep_summary.lower() for kw in LOW_FEASIBILITY_KEYWORDS):
            feasibility = 0.1

        final_score = (vol ** 0.4) * (max(trend, 0.1) ** 0.2) * (pain ** 0.2) * (gap ** 0.2) * feasibility
        suggested_price = 29 if n < 5 else (39 if n < 15 else 49)

        cluster = DemandCluster(
            representative_summary=rep_summary,
            target_tool=tool,
            vol_index=round(vol, 3),
            trend_index=round(trend, 3),
            pain_index=round(pain, 3),
            gap_index=round(gap, 3),
            feasibility=round(feasibility, 3),
            final_score=round(final_score, 4),
            suggested_price=suggested_price,
            status="new",
        )
        session.add(cluster)
        await session.flush()

        for it in cluster_items:
            it.cluster_id = cluster.id

        new_clusters += 1

        if final_score >= 0.15:
            await events.publish(events.TOPIC_DEV_QUEUE, {
                "cluster_id": cluster.id,
                "target_tool": tool,
                "pain_summary": rep_summary,
                "desired_solution_type": cluster_items[0].desired_solution_type,
                "final_score": round(final_score, 4),
                "volume": n,
                "suggested_price": suggested_price,
                "platforms": list(set(it.platform for it in cluster_items)),
            })
            cluster.status = "queued"
            log.info("Dev card #%d (keyword): '%s' score=%.3f vol=%d", cluster.id, rep_summary[:60], final_score, n)

    await session.commit()
    log.info("Scorer (keyword): created %d clusters from %d items", new_clusters, len(items))
    return new_clusters


async def cluster_and_score(min_cluster_size: int = 2) -> int:
    """Embed, cluster, score, and generate dev cards. Returns # of new clusters.

    If no LLM API key is available (embeddings are empty), falls back to
    keyword-based clustering by target_tool.
    """
    async with SessionLocal() as session:
        await _embed_pending(session)

        # Load all pain items with valid embeddings
        stmt = select(PainItem).where(PainItem.embedding != "", PainItem.embedding != "[]")
        result = await session.execute(stmt)
        items = result.scalars().all()

        # Fallback: if no embeddings (no API key), cluster by target_tool
        if len(items) < min_cluster_size:
            log.info("Scorer: only %d embedded items, trying keyword fallback", len(items))
            return await _cluster_by_keyword(session, min_cluster_size)

        # Build embedding matrix
        vectors = np.array([json.loads(it.embedding) for it in items])
        if vectors.shape[1] < 2:
            log.info("Scorer: embedding dimension too small, trying keyword fallback")
            return await _cluster_by_keyword(session, min_cluster_size)

        # DBSCAN clustering on cosine distance
        sim = _cosine_matrix(vectors)
        distance = 1.0 - sim
        np.fill_diagonal(distance, 0)
        clustering = DBSCAN(eps=0.25, min_samples=min_cluster_size, metric="precomputed").fit(distance)
        labels = clustering.labels_

        new_clusters = 0
        unique_labels = set(labels)

        for label in unique_labels:
            if label == -1:
                continue  # noise
            cluster_items = [items[i] for i in range(len(items)) if labels[i] == label]
            # Skip if all already assigned to a cluster
            if all(it.cluster_id is not None for it in cluster_items):
                continue

            # Aggregate stats
            target_tool = max((it.target_tool for it in cluster_items if it.target_tool), key=lambda t: sum(1 for c in cluster_items if c.target_tool == t), default="")
            rep_summary = cluster_items[0].pain_summary
            n = len(cluster_items)
            avg_sentiment = sum(it.sentiment_intensity for it in cluster_items) / n
            platforms = set(it.platform for it in cluster_items)

            # --- Scoring dimensions ---
            vol = min(n / 20.0, 1.0)  # normalize: 20 items = max
            trend = 0.5  # MVP: neutral; trend needs time-series history
            pain = avg_sentiment / 5.0
            gap = 0.7  # MVP: optimistic default; production would call SerpAPI
            sol_type = cluster_items[0].desired_solution_type.lower()
            feasibility = 0.9 if sol_type in HIGH_FEASIBILITY else 0.4
            if any(kw in rep_summary.lower() for kw in LOW_FEASIBILITY_KEYWORDS):
                feasibility = 0.1

            final_score = (vol ** 0.4) * (max(trend, 0.1) ** 0.2) * (pain ** 0.2) * (gap ** 0.2) * feasibility

            suggested_price = 29 if n < 5 else (39 if n < 15 else 49)

            cluster = DemandCluster(
                representative_summary=rep_summary,
                target_tool=target_tool,
                vol_index=round(vol, 3),
                trend_index=round(trend, 3),
                pain_index=round(pain, 3),
                gap_index=round(gap, 3),
                feasibility=round(feasibility, 3),
                final_score=round(final_score, 4),
                suggested_price=suggested_price,
                status="new",
            )
            session.add(cluster)
            await session.flush()

            for it in cluster_items:
                it.cluster_id = cluster.id

            new_clusters += 1

            # Publish dev card for high-scoring clusters
            if final_score >= 0.15:
                await events.publish(events.TOPIC_DEV_QUEUE, {
                    "cluster_id": cluster.id,
                    "target_tool": target_tool,
                    "pain_summary": rep_summary,
                    "desired_solution_type": cluster_items[0].desired_solution_type,
                    "final_score": round(final_score, 4),
                    "volume": n,
                    "suggested_price": suggested_price,
                    "platforms": list(platforms),
                })
                cluster.status = "queued"
                log.info("Dev card #%d: '%s' score=%.3f vol=%d", cluster.id, rep_summary[:60], final_score, n)

        await session.commit()

    log.info("Scorer: created %d new clusters from %d items", new_clusters, len(items))
    return new_clusters


async def top_demands(limit: int = 20) -> list[dict]:
    """Return the top-scored demand clusters (for the dashboard)."""
    async with SessionLocal() as session:
        stmt = (
            select(DemandCluster)
            .order_by(DemandCluster.final_score.desc())
            .limit(limit)
        )
        result = await session.execute(stmt)
        clusters = result.scalars().all()
        return [
            {
                "id": c.id,
                "target_tool": c.target_tool,
                "summary": c.representative_summary,
                "score": c.final_score,
                "volume": c.vol_index,
                "pain": c.pain_index,
                "feasibility": c.feasibility,
                "suggested_price": c.suggested_price,
                "status": c.status,
            }
            for c in clusters
        ]
