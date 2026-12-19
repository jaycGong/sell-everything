"""Knowledge RAG — 接生产底座 wuhan_ai 共用知识库。

连接 jiangxiaolan-pg (PostgreSQL 17 + pgvector 512)，
独立 engine，不干扰比赛老库 sell-everything-pg。

Phase 1: 关键词 + category 粗匹配（可运行，生产就绪前的 fallback）
Phase 2: Xenova/bge-small-zh-v1.5 CLS+normalize → cosine 相似度搜索
         （迁移 006 已确保 embedding 格式: vector(512), 模型固定）

嵌入模型不变协议：
  Xenova/bge-small-zh-v1.5, 512 维, CLS 池化 + L2 normalize
  换模型前必读 docs/知识库共用使用手册.md 第 8 节。
"""
from __future__ import annotations

import logging
from typing import Optional

import asyncpg

from config.settings import settings

log = logging.getLogger("empire.rag")

# 独立 asyncpg 连接池 —— 不依赖 SQLAlchemy（避免 pgvector ORM 类型冲突）
_pool: Optional[asyncpg.Pool] = None


async def get_pool() -> Optional[asyncpg.Pool]:
    """懒加载知识库连接池。未配置 KNOWLEDGE_DB_URL 时返回 None（无知识库）。"""
    global _pool
    if not settings.knowledge_db_url:
        return None
    if _pool is None:
        try:
            # asyncpg 用 postgresql:// 前缀，settings 里是 postgresql+asyncpg://
            dsn = settings.knowledge_db_url.replace("+asyncpg", "")
            _pool = await asyncpg.create_pool(dsn, min_size=1, max_size=3, timeout=10)
            log.info("Knowledge RAG pool connected: %s", settings.knowledge_db_url.split("@")[-1])
        except Exception as e:
            log.warning("Knowledge RAG pool failed: %s", e)
            return None
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


# =========================================================================
# 检索 API
# =========================================================================

# category 前缀规则：迁移 006 已放开枚举，项目用前缀命名，如 "enterprise_diagnosis"
_ENTERPRISE_CATS = ["enterprise", "ai_transformation", "diagnosis", "manufacturing",
                   "retail", "service", "tech", "spu"]


async def retrieve_for_enterprise_diagnosis(company_name: str = "",
                                              industry: str = "",
                                              query: str = "",
                                              top_k: int = 5) -> list[dict]:
    """给 #31 企业诊断检索生产底座知识库 chunks。

    Phase 1 实现（关键词 + category 粗匹配），Phase 2 换 bge-small-zh vector cosine。
    """
    pool = await get_pool()
    if not pool:
        return []

    # 构建匹配条件
    keywords = [w for w in [company_name, industry, query, "企业诊断", "AI转型", "智能体", "SPU"] if w]
    like_clauses = []
    params: list = []
    for kw in keywords[:4]:  # 限制 IN 参数数量
        params.append(f"%{kw[:6]}%")  # 关键词截断避免 SQL 太长
        like_clauses.append("content ILIKE $%d" % len(params))

    cat_clauses = []
    params.append(f"%enterprise%"); cat_clauses.append("category ILIKE $%d" % len(params))
    params.append(f"%diagnosis%"); cat_clauses.append("category ILIKE $%d" % len(params))
    params.append(f"%spu%"); cat_clauses.append("category ILIKE $%d" % len(params))

    where = "(%s) OR (%s)" % (
        " OR ".join(like_clauses) if like_clauses else "FALSE",
        " OR ".join(cat_clauses),
    )

    sql = f"""
        SELECT kd.title as doc_title, kd.category, kc.content, kc.chunk_index
        FROM knowledge_chunks kc
        JOIN knowledge_docs kd ON kd.id = kc.doc_id
        WHERE {where}
        ORDER BY kd.updated_at DESC
        LIMIT {top_k}
    """

    try:
        async with pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
            return [dict(r) for r in rows]
    except Exception as e:
        log.warning("RAG query failed: %s", e)
        return []


async def health_check() -> dict:
    """生产底座探针——比赛验收用（真实可验证的底座连接）。"""
    pool = await get_pool()
    if not pool:
        return {"knowledge_db": False, "chunks": 0}
    try:
        async with pool.acquire() as conn:
            total = await conn.fetchval("SELECT COUNT(*) FROM knowledge_chunks")
            docs = await conn.fetchval("SELECT COUNT(*) FROM knowledge_docs")
            return {"knowledge_db": True, "chunks": int(total), "docs": int(docs)}
    except Exception as e:
        return {"knowledge_db": False, "error": str(e)}
