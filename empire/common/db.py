"""SQLAlchemy async models — the empire's memory.

Maps the full data lifecycle:
  raw signal -> pain item -> demand cluster -> dev card -> work order
  -> build -> product (SKU) -> listing -> order
"""
from __future__ import annotations

import enum
import hashlib
import logging
from datetime import datetime, timezone
from typing import AsyncIterator, Optional

from sqlalchemy import (
    JSON, Boolean, DateTime, Enum, Float, Integer, String, Text, ForeignKey, Index, select,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from config.settings import settings

log = logging.getLogger("empire.db")


def _utcnow() -> datetime:
    # 返回 naive UTC datetime（兼容 PostgreSQL TIMESTAMP WITHOUT TIME ZONE）
    return datetime.utcnow()


class Base(DeclarativeBase):
    pass


# ------------------------------------------------------------------ engine
engine = create_async_engine(
    settings.database_url,
    echo=False,
    connect_args={"check_same_thread": False, "timeout": 30} if "sqlite" in settings.database_url else {},
    pool_pre_ping=True,
    pool_recycle=300,
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

# Set PRAGMA on every new SQLite connection for better concurrency
if "sqlite" in settings.database_url:
    from sqlalchemy import event as _sa_event

    @_sa_event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_conn, conn_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=60000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()

# PostgreSQL: 自动将带时区的 datetime 转为 naive UTC
# 解决 asyncpg "can't subtract offset-naive and offset-aware datetimes" 问题
if "postgresql" in settings.database_url:
    import datetime as _dt
    from sqlalchemy import event as _sa_event
    from sqlalchemy.engine import Engine as _Engine

    def _strip_tz(value):
        """递归去除 datetime 中的时区信息（统一转为 UTC naive）"""
        if isinstance(value, _dt.datetime) and value.tzinfo is not None:
            offset = value.tzinfo.utcoffset(value)
            if offset is not None:
                value = value.astimezone(_dt.timezone.utc)
            return value.replace(tzinfo=None)
        if isinstance(value, _dt.date) and not isinstance(value, _dt.datetime):
            return value
        if isinstance(value, (list, tuple)):
            return type(value)(_strip_tz(v) for v in value)
        if isinstance(value, dict):
            return {k: _strip_tz(v) for k, v in value.items()}
        return value

    @_sa_event.listens_for(_Engine, "before_cursor_execute", retval=True)
    def _pg_strip_tz_before_execute(
        conn, cursor, statement, parameters, context, executemany
    ):
        if parameters is None:
            return statement, parameters
        new_params = _strip_tz(parameters)
        return statement, new_params


async def init_db() -> None:
    """Create all tables. Call once on startup."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Enable WAL mode for SQLite to allow concurrent reads during writes
        if "sqlite" in settings.database_url:
            await conn.execute(__import__("sqlalchemy").text("PRAGMA journal_mode=WAL"))
    # Run migrations in a separate sync connection (SQLite ALTER TABLE)
    await _run_migrations()
    # PostgreSQL 增量列迁移（幂等）
    if "postgresql" in settings.database_url:
        try:
            from sqlalchemy import text as _sa_text
            async with engine.begin() as conn:
                await conn.execute(_sa_text(
                    "ALTER TABLE opc_stores ADD COLUMN IF NOT EXISTS admin_key VARCHAR(40) DEFAULT ''"))
        except Exception as e:
            log.warning("PG migration opc_stores.admin_key failed: %s", e)


async def _run_migrations() -> None:
    """Add new columns to existing tables (SQLite ALTER TABLE ADD COLUMN)."""
    if "sqlite" not in settings.database_url:
        return
    import sqlite3
    db_path = settings.database_url.replace("sqlite+aiosqlite:///", "").replace("sqlite:///", "")
    if not db_path:
        return
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        # Check existing columns on products table
        cursor.execute("PRAGMA table_info(products)")
        existing_cols = {row[1] for row in cursor.fetchall()}
        new_cols = {
            "pain_points_solved": "TEXT DEFAULT ''",
            "usage_guide": "TEXT DEFAULT ''",
            "table_of_contents": "TEXT DEFAULT ''",
            "marketing_copy": "TEXT DEFAULT ''",
            "marketing_copy_platforms": "TEXT DEFAULT ''",
            "cover_image_url": "TEXT DEFAULT ''",
            "seo_keywords": "TEXT DEFAULT ''",
            "tags": "TEXT DEFAULT ''",
            "delivery_info": "TEXT DEFAULT ''",
            "enriched": "BOOLEAN DEFAULT 0",
            "enriched_at": "DATETIME",
        }
        for col_name, col_def in new_cols.items():
            if col_name not in existing_cols:
                try:
                    cursor.execute(f"ALTER TABLE products ADD COLUMN {col_name} {col_def}")
                    log.info("Migration: added column %s to products", col_name)
                except Exception:
                    pass

        # V5.0: Add loop_id to event_logs table
        cursor.execute("PRAGMA table_info(event_logs)")
        event_cols = {row[1] for row in cursor.fetchall()}
        if "loop_id" not in event_cols:
            try:
                cursor.execute("ALTER TABLE event_logs ADD COLUMN loop_id VARCHAR(60) DEFAULT ''")
                cursor.execute("CREATE INDEX IF NOT EXISTS ix_event_logs_loop_id ON event_logs(loop_id)")
                log.info("Migration: added column loop_id to event_logs")
            except Exception as e:
                log.warning("Migration: failed to add loop_id to event_logs: %s", e)

        # V4.0 Phase B: Add physical goods columns to orders table
        cursor.execute("PRAGMA table_info(orders)")
        order_cols = {row[1] for row in cursor.fetchall()}
        order_new_cols = {
            "sku_id": "INTEGER REFERENCES sku_inventory(id)",
            "platform": "VARCHAR(40) DEFAULT ''",
            "platform_order_id": "VARCHAR(100) DEFAULT ''",
            "buyer_nick": "VARCHAR(100) DEFAULT ''",
            "buyer_phone": "VARCHAR(30) DEFAULT ''",
            "shipping_address": "TEXT DEFAULT '{}'",
            "cost_amount": "INTEGER DEFAULT 0",
            "shipping_fee": "INTEGER DEFAULT 0",
            "quantity": "INTEGER DEFAULT 1",
            "tracking_number": "VARCHAR(100) DEFAULT ''",
            "tracking_company": "VARCHAR(50) DEFAULT ''",
            "paid_at": "DATETIME",
            "shipped_at": "DATETIME",
            "delivered_at": "DATETIME",
            "remark": "VARCHAR(500) DEFAULT ''",
            "extra": "TEXT DEFAULT '{}'",
        }
        for col_name, col_def in order_new_cols.items():
            if col_name not in order_cols:
                try:
                    cursor.execute(f"ALTER TABLE orders ADD COLUMN {col_name} {col_def}")
                    log.info("Migration: added column %s to orders", col_name)
                except Exception as e:
                    log.warning("Migration: failed to add %s to orders: %s", col_name, e)

        # Add index on platform_order_id if not exists
        try:
            cursor.execute("CREATE INDEX IF NOT EXISTS ix_orders_platform_order_id ON orders(platform_order_id)")
        except Exception:
            pass

        # V5.1: Add payment_method to orders + download_tokens table
        cursor.execute("PRAGMA table_info(orders)")
        order_cols2 = {row[1] for row in cursor.fetchall()}
        if "payment_method" not in order_cols2:
            try:
                cursor.execute("ALTER TABLE orders ADD COLUMN payment_method VARCHAR(20) DEFAULT ''")
                log.info("Migration: added column payment_method to orders")
            except Exception as e:
                log.warning("Migration: failed to add payment_method to orders: %s", e)

        # download_tokens 表
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS download_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token VARCHAR(64) UNIQUE NOT NULL,
                product_id INTEGER NOT NULL,
                order_id INTEGER,
                expires_at DATETIME NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                used INTEGER DEFAULT 0,
                use_count INTEGER DEFAULT 0
            )
        """)
        try:
            cursor.execute("CREATE INDEX IF NOT EXISTS ix_download_tokens_token ON download_tokens(token)")
            cursor.execute("CREATE INDEX IF NOT EXISTS ix_download_tokens_product_id ON download_tokens(product_id)")
        except Exception:
            pass

        # V4.0 Phase B: Expand listings table for content + persona association
        cursor.execute("PRAGMA table_info(listings)")
        listing_cols = {row[1] for row in cursor.fetchall()}
        listing_new_cols = {
            "sku_id": "INTEGER REFERENCES sku_inventory(id)",
            "title": "VARCHAR(300) DEFAULT ''",
            "description": "TEXT DEFAULT ''",
            "persona_id": "VARCHAR(30) DEFAULT ''",
            "tags": "TEXT DEFAULT '[]'",
            "status": "VARCHAR(20) DEFAULT 'active'",
            "view_count": "INTEGER DEFAULT 0",
            "want_count": "INTEGER DEFAULT 0",
            "sold_count": "INTEGER DEFAULT 0",
            "extra": "TEXT DEFAULT '{}'",
            "updated_at": "DATETIME",
        }
        for col_name, col_def in listing_new_cols.items():
            if col_name not in listing_cols:
                try:
                    cursor.execute(f"ALTER TABLE listings ADD COLUMN {col_name} {col_def}")
                    log.info("Migration: added column %s to listings", col_name)
                except Exception as e:
                    log.warning("Migration: failed to add %s to listings: %s", col_name, e)

        conn.commit()
        conn.close()
    except Exception as e:
        log.warning("Migration failed: %s", e)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


# ------------------------------------------------------------------ enums
class SignalPlatform(str, enum.Enum):
    GITHUB = "github"
    REDDIT = "reddit"
    HACKERNEWS = "hackernews"
    STACKOVERFLOW = "stackoverflow"
    ZHIHU = "zhihu"
    BILIBILI = "bilibili"
    WEIBO = "weibo"
    XIAOHONGSHU = "xiaohongshu"
    DOUYIN = "douyin"
    TWITTER = "twitter"
    NEWS = "news"
    OTHER = "other"


class ProductType(str, enum.Enum):
    LAUNCHER_PACK = "launcher_pack"      # 类型A — one-click installer
    TEMPLATE_PACK = "template_pack"      # 类型B — content templates
    INFO_GUIDE = "info_guide"            # 类型C — info-gap report / PDF
    MINI_WEB_APP = "mini_web_app"        # 类型D — lightweight tool
    PHYSICAL_GOODS = "physical_goods"    # 类型E — 实物商品（V4.0 套利模块）
    INDUSTRY_REPORT = "industry_report"  # 类型F — 行业研报（AgentKey+LLM生成）


class BuildStatus(str, enum.Enum):
    QUEUED = "queued"
    BUILDING = "building"
    TESTING = "testing"
    SUCCESS = "success"
    FAILED = "failed"


class OrderStatus(str, enum.Enum):
    PENDING = "pending"      # 待付款
    PAID = "paid"            # 已付款
    SHIPPED = "shipped"      # 已发货
    DELIVERED = "delivered"  # 已收货/已完成
    REFUNDED = "refunded"    # 已退款
    CANCELLED = "cancelled"  # 已取消


# ------------------------------------------------------------------ models
class RawSignal(Base):
    __tablename__ = "raw_signals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[SignalPlatform] = mapped_column(Enum(SignalPlatform))
    external_id: Mapped[str] = mapped_column(String(200))  # platform's own id
    url: Mapped[str] = mapped_column(Text)
    author: Mapped[str] = mapped_column(String(300), default="")
    raw_text: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    simhash: Mapped[str] = mapped_column(String(32), default="")
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    processed: Mapped[bool] = mapped_column(default=False)

    __table_args__ = (Index("ix_raw_platform_ext", "platform", "external_id", unique=True),)


class PainItem(Base):
    """A structured, LLM-extracted pain point."""
    __tablename__ = "pain_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    signal_id: Mapped[Optional[int]] = mapped_column(ForeignKey("raw_signals.id"))
    platform: Mapped[str] = mapped_column(String(40))
    target_tool: Mapped[str] = mapped_column(String(200), default="")
    pain_summary: Mapped[str] = mapped_column(Text)
    tool_category: Mapped[str] = mapped_column(String(60), default="")
    desired_solution_type: Mapped[str] = mapped_column(String(60), default="")
    sentiment_intensity: Mapped[int] = mapped_column(Integer, default=3)
    language: Mapped[str] = mapped_column(String(10), default="en")
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1)
    embedding: Mapped[str] = mapped_column(Text, default="")  # JSON-serialised vector
    cluster_id: Mapped[Optional[int]] = mapped_column(ForeignKey("demand_clusters.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class DemandCluster(Base):
    """A cluster of similar pain items = one marketable demand."""
    __tablename__ = "demand_clusters"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    representative_summary: Mapped[str] = mapped_column(Text)
    target_tool: Mapped[str] = mapped_column(String(200), default="")
    vol_index: Mapped[float] = mapped_column(Float, default=0.0)
    trend_index: Mapped[float] = mapped_column(Float, default=0.0)
    pain_index: Mapped[float] = mapped_column(Float, default=0.0)
    gap_index: Mapped[float] = mapped_column(Float, default=0.0)
    feasibility: Mapped[float] = mapped_column(Float, default=0.5)
    final_score: Mapped[float] = mapped_column(Float, default=0.0)
    suggested_price: Mapped[int] = mapped_column(Integer, default=39)
    status: Mapped[str] = mapped_column(String(30), default="new")  # new|queued|dev|done
    items: Mapped[list[PainItem]] = relationship(backref="cluster")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class WorkOrder(Base):
    """Production work order — output of the R&D agent."""
    __tablename__ = "work_orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cluster_id: Mapped[Optional[int]] = mapped_column(ForeignKey("demand_clusters.id"))
    product_type: Mapped[ProductType] = mapped_column(Enum(ProductType))
    product_name: Mapped[str] = mapped_column(String(300))
    plan: Mapped[dict] = mapped_column(JSON)         # build_plan steps
    test_scenario: Mapped[str] = mapped_column(Text, default="")
    marketing_points: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[BuildStatus] = mapped_column(Enum(BuildStatus), default=BuildStatus.QUEUED)
    error_log: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Product(Base):
    """A finished, sellable digital product (SKU)."""
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sku: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    work_order_id: Mapped[Optional[int]] = mapped_column(ForeignKey("work_orders.id"))
    name: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    product_type: Mapped[ProductType] = mapped_column(Enum(ProductType))
    price: Mapped[int] = mapped_column(Integer, default=39)  # in minor units (fen / cents)
    artifact_path: Mapped[str] = mapped_column(Text, default="")  # relative to storage
    download_token: Mapped[str] = mapped_column(String(64), default="")
    cover_prompt: Mapped[str] = mapped_column(Text, default="")
    faq_text: Mapped[str] = mapped_column(Text, default="")
    demo_video_path: Mapped[str] = mapped_column(Text, default="")
    sha256: Mapped[str] = mapped_column(String(64), default="")
    is_active: Mapped[bool] = mapped_column(default=True)
    refund_rate: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)

    # --- 产品内容富化字段 (V5.0) ---
    pain_points_solved: Mapped[str] = mapped_column(Text, default="")  # 该产品解决的痛点描述(JSON)
    usage_guide: Mapped[str] = mapped_column(Text, default="")  # 使用指南(Markdown)
    table_of_contents: Mapped[str] = mapped_column(Text, default="")  # 产品目录(JSON数组)
    marketing_copy: Mapped[str] = mapped_column(Text, default="")  # 主营销文案
    marketing_copy_platforms: Mapped[str] = mapped_column(Text, default="")  # 多平台营销文案(JSON)
    cover_image_url: Mapped[str] = mapped_column(Text, default="")  # 封面图URL
    seo_keywords: Mapped[str] = mapped_column(Text, default="")  # SEO关键词(逗号分隔)
    tags: Mapped[str] = mapped_column(Text, default="")  # 产品标签(逗号分隔)
    delivery_info: Mapped[str] = mapped_column(Text, default="")  # 交付信息(JSON)
    enriched: Mapped[bool] = mapped_column(default=False)  # 是否已富化
    enriched_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # 富化时间


class Listing(Base):
    """A product listed on a sales channel."""
    __tablename__ = "listings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    sku_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sku_inventory.id"), nullable=True)  # 实物 SKU
    channel: Mapped[str] = mapped_column(String(40))  # self_store|xianyu|taobao|bilibili|xiaohongshu|douyin
    external_id: Mapped[str] = mapped_column(String(200), default="")  # 平台商品 ID
    url: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[int] = mapped_column(Integer, default=39)  # 售价（分）
    title: Mapped[str] = mapped_column(String(300), default="")  # 上架标题
    description: Mapped[str] = mapped_column(Text, default="")  # 上架描述
    persona_id: Mapped[str] = mapped_column(String(30), default="")  # 使用的人设 ID
    tags: Mapped[dict] = mapped_column(JSON, default=list)  # 标签列表
    status: Mapped[str] = mapped_column(String(20), default="active")  # active|paused|sold_out|removed
    view_count: Mapped[int] = mapped_column(Integer, default=0)  # 浏览量
    want_count: Mapped[int] = mapped_column(Integer, default=0)  # 想要数
    sold_count: Mapped[int] = mapped_column(Integer, default=0)  # 已售数量
    extra: Mapped[dict] = mapped_column(JSON, default=dict)  # 平台特定字段
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    product_id: Mapped[Optional[int]] = mapped_column(ForeignKey("products.id"), nullable=True)
    sku_id: Mapped[Optional[int]] = mapped_column(ForeignKey("sku_inventory.id"), nullable=True)  # 实物 SKU
    channel: Mapped[str] = mapped_column(String(40), default="self_store")
    platform: Mapped[str] = mapped_column(String(40), default="")  # xianyu|taobao|pinduoduo|...
    platform_order_id: Mapped[str] = mapped_column(String(100), default="", index=True)  # 平台订单号

    # 买家信息
    customer_email: Mapped[str] = mapped_column(String(300), default="")
    buyer_nick: Mapped[str] = mapped_column(String(100), default="")  # 买家昵称
    buyer_phone: Mapped[str] = mapped_column(String(30), default="")
    shipping_address: Mapped[dict] = mapped_column(JSON, default=dict)  # {name, phone, province, city, district, detail}

    # 金额
    amount: Mapped[int] = mapped_column(Integer, default=0)  # 实付金额（分）
    cost_amount: Mapped[int] = mapped_column(Integer, default=0)  # 成本金额（分），用于计算毛利
    shipping_fee: Mapped[int] = mapped_column(Integer, default=0)  # 运费（分）

    # 数量
    quantity: Mapped[int] = mapped_column(Integer, default=1)

    # 物流
    tracking_number: Mapped[str] = mapped_column(String(100), default="")
    tracking_company: Mapped[str] = mapped_column(String(50), default="")

    # 状态
    status: Mapped[OrderStatus] = mapped_column(Enum(OrderStatus), default=OrderStatus.PENDING)
    payment_method: Mapped[str] = mapped_column(String(20), default="")  # wechat|alipay|manual
    external_txn: Mapped[str] = mapped_column(String(200), default="")
    download_link: Mapped[str] = mapped_column(Text, default="")

    # 时间
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # 付款时间
    shipped_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # 发货时间
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # 收货时间

    # 备注
    remark: Mapped[str] = mapped_column(String(500), default="")
    extra: Mapped[dict] = mapped_column(JSON, default=dict)  # 其他平台特定数据


class Channel(Base):
    """A configurable sales + intelligence channel.

    Each channel serves dual purpose:
    - Sales: store URL, API credentials, order sync method
    - Intelligence: discussion/comment area URLs that become pain point data sources
    """
    __tablename__ = "channels"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200))  # 渠道名称
    platform_type: Mapped[str] = mapped_column(String(40))  # douyin|kuaishou|xiaohongshu|instagram|twitter|reddit|youtube|facebook|forum|other
    icon_url: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="active")  # active|paused|error

    # Sales configuration (JSON)
    sales_config: Mapped[dict] = mapped_column(JSON, default=dict)
    # {store_url, api_key, api_secret, order_sync_method: api|rpa|csv}

    # Sentiment / intelligence configuration (JSON)
    sentiment_config: Mapped[dict] = mapped_column(JSON, default=dict)
    # {mode: preset|custom, urls: [...], selectors: {list_container, title_field, link_field,
    #   comment_container, comment_text, pagination_type, pagination_selector, pagination_url_pattern},
    #   frequency_minutes, max_depth, keywords: [...], proxy: default|dedicated}

    # Data source ID for the intelligence system
    source_id: Mapped[str] = mapped_column(String(100), default="")

    last_collected_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    total_pains_collected: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


# ------------------------------------------------------------------ V4.0 Models
class HotEventStatus(str, enum.Enum):
    DETECTED = "detected"      # 刚检测到
    ANALYZING = "analyzing"    # AI分析中
    ACTIONABLE = "actionable"  # 已生成行动方案
    EXECUTING = "executing"    # 正在执行
    COMPLETED = "completed"    # 已完成
    ARCHIVED = "archived"      # 已归档（无套利价值）


class ActionStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


class MonitorSource(Base):
    """V4.0 全域热点监控源 — 可配置的任意平台信息流采集器。

    支持关键词组、品类筛选、语义扩展、地域限制等高级配置。
    每个监控源产出 RawItem 进入热点检测引擎。
    """
    __tablename__ = "monitor_sources"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200))
    platform: Mapped[str] = mapped_column(String(40))  # douyin|xiaohongshu|xianyu|taobao|weibo|reddit|twitter|youtube|google_trends|rss|custom
    monitor_type: Mapped[str] = mapped_column(String(40), default="keyword")  # keyword|account|category|trend

    # 关键词组配置 (JSON)
    # {"keyword_groups": [["求推荐","哪里买","好想要"], ["闲置出","急售","捡漏"]], "exclude_words": ["广告","直播"], "semantic_expansion": true}
    keyword_config: Mapped[dict] = mapped_column(JSON, default=dict)

    # 品类筛选 (JSON)
    # {"category_id": 5, "price_min": 100, "price_max": 5000, "brands": ["LV","Gucci"]}
    category_filter: Mapped[dict] = mapped_column(JSON, default=dict)

    # 高级配置 (JSON)
    # {"frequency_minutes": 30, "priority": "high", "region": "全国", "language": "zh", "proxy": "default"}
    advanced_config: Mapped[dict] = mapped_column(JSON, default=dict)

    status: Mapped[str] = mapped_column(String(20), default="active")  # active|paused|error
    source_id: Mapped[str] = mapped_column(String(100), default="")
    last_collected_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    total_items_collected: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class Category(Base):
    """V4.0 品类知识图谱节点。

    树状结构，每个节点关联套利模式、利润区间、风险等级等元数据。
    """
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    parent_id: Mapped[Optional[int]] = mapped_column(ForeignKey("categories.id"), nullable=True)
    code: Mapped[str] = mapped_column(String(60), unique=True, index=True)  # e.g. "virtual.software"
    name: Mapped[str] = mapped_column(String(200))
    level: Mapped[int] = mapped_column(Integer, default=1)  # 1=一级 2=二级 3=三级

    # 品类元数据 (JSON)
    # {"typical_arbitrage_modes": ["info_gap","platform_gap"], "profit_range": [100,5000],
    #  "transaction_cycle": "fast|long_tail", "authentication_difficulty": "low|medium|high",
    #  "logistics_complexity": "low|medium|high", "risk_level": "low|medium|high",
    #  "monitor_keywords": [["求推荐","哪里买"], ["闲置出","急售"]],
    #  "recommended_platforms": ["xianyu","taobao","xiaohongshu"]}
    meta: Mapped[dict] = mapped_column(JSON, default=dict)

    is_active: Mapped[bool] = mapped_column(default=True)
    item_count: Mapped[int] = mapped_column(Integer, default=0)  # 关联的监控项数量
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)

    children: Mapped[list["Category"]] = relationship(backref="parent", remote_side=[id])


class HotEvent(Base):
    """V4.0 热点事件 — 系统检测到的供需失衡信号。

    由热点检测引擎生成，经过AI分析后可能产出套利策略。
    """
    __tablename__ = "hot_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(60), unique=True, index=True)  # HOT-20260802-001
    title: Mapped[str] = mapped_column(String(500))
    summary: Mapped[str] = mapped_column(Text, default="")

    # 检测信息
    trigger_type: Mapped[str] = mapped_column(String(40))  # speed_anomaly|interaction_anomaly|authority|calendar|cross_platform
    trigger_details: Mapped[dict] = mapped_column(JSON, default=dict)
    # {"keyword": "XX联名杯", "platforms": ["xiaohongshu","xianyu"], "volume_change": 320, "time_window": "1h"}

    # 品类关联
    category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("categories.id"), nullable=True)
    category_name: Mapped[str] = mapped_column(String(200), default="")

    # AI分析结果 (JSON)
    # {"event_type": "short_term|long_trend|policy_driven|social", "arbitrage_window": "2-4 weeks",
    #  "confidence": 0.85, "key_entities": [...], "sentiment": "positive|negative|neutral"}
    ai_analysis: Mapped[dict] = mapped_column(JSON, default=dict)

    # 状态
    status: Mapped[str] = mapped_column(String(20), default=HotEventStatus.DETECTED.value)
    hotness_score: Mapped[float] = mapped_column(Float, default=0.0)  # 0-100

    # 关联的原始信号
    related_signal_ids: Mapped[list] = mapped_column(JSON, default=list)
    related_urls: Mapped[list] = mapped_column(JSON, default=list)

    detected_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    analyzed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class ArbitrageStrategy(Base):
    """V4.0 套利策略 — 针对热点事件生成的套利行动方案。

    由策略匹配器生成，包含利润预估、风险评估和具体步骤。
    """
    __tablename__ = "arbitrage_strategies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    hot_event_id: Mapped[int] = mapped_column(ForeignKey("hot_events.id"))
    event_title: Mapped[str] = mapped_column(String(500))

    # 策略信息
    strategy_mode: Mapped[str] = mapped_column(String(40))  # info_gap|platform_gap|region_gap|time_gap|service_gap|content_gap
    strategy_mode_name: Mapped[str] = mapped_column(String(60), default="")  # 信息差/平台差/地域差/时间差/服务差/内容差
    category_name: Mapped[str] = mapped_column(String(200), default="")

    # 利润预估 (JSON)
    # {"estimated_buy_price": "199-299", "estimated_sell_price": "350-500",
    #  "estimated_profit_per_unit": "100-200", "price_trend": "rising|falling|stable"}
    profit_estimation: Mapped[dict] = mapped_column(JSON, default=dict)

    # 风险评估 (JSON)
    # {"risk_score": 0.3, "risk_factors": ["假货风险","热度消退"], "mitigation": ["控制囤货量","设止损线"]}
    risk_assessment: Mapped[dict] = mapped_column(JSON, default=dict)

    # 综合得分
    overall_score: Mapped[float] = mapped_column(Float, default=0.0)  # 0-100
    estimated_profit_rate: Mapped[float] = mapped_column(Float, default=0.0)  # 预估利润率

    # 行动方案 (JSON list)
    # [{"step": 1, "action": "monitor_stock", "detail": "...", "automation": "已启动", "status": "pending"}, ...]
    action_plan: Mapped[list] = mapped_column(JSON, default=list)

    # 状态
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|approved|executing|completed|rejected
    approved_by: Mapped[str] = mapped_column(String(100), default="")
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    risk_warning: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class TradingAction(Base):
    """V4.0 交易动作执行记录 — 通用交易动作库的执行日志。

    每个动作由策略匹配器生成，由自动化执行层执行。
    """
    __tablename__ = "trading_actions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_id: Mapped[Optional[int]] = mapped_column(ForeignKey("arbitrage_strategies.id"), nullable=True)
    hot_event_id: Mapped[Optional[int]] = mapped_column(ForeignKey("hot_events.id"), nullable=True)

    # 动作信息
    action_type: Mapped[str] = mapped_column(String(40))  # monitor_price|monitor_stock|monitor_keyword|create_listing|update_price|delist|auto_order|generate_content|publish_content|auto_reply|send_alert|daily_report
    action_name: Mapped[str] = mapped_column(String(100), default="")
    target_platform: Mapped[str] = mapped_column(String(40), default="")

    # 动作参数 (JSON)
    params: Mapped[dict] = mapped_column(JSON, default=dict)

    # 执行状态
    status: Mapped[str] = mapped_column(String(20), default=ActionStatus.PENDING.value)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error_message: Mapped[str] = mapped_column(Text, default="")

    # 优先级
    priority: Mapped[int] = mapped_column(Integer, default=5)  # 1=最高 10=最低

    scheduled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


# ------------------------------------------------------------------ V4.0 库存与进销存
class InventoryTransactionType(str, enum.Enum):
    PURCHASE = "purchase"        # 采购入库
    SALE = "sale"                # 销售出库
    ADJUSTMENT = "adjustment"    # 库存调整
    RETURN = "return"            # 退货入库
    LOST = "lost"                # 损耗/丢失
    INIT = "init"                # 初始库存


class SkuInventory(Base):
    """V4.0 SKU 库存 — 实物商品的进销存管理。

    每个 SKU 对应一条库存记录，跟踪库存数量、成本、位置等。
    """
    __tablename__ = "sku_inventory"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sku_code: Mapped[str] = mapped_column(String(100), unique=True, index=True)  # SKU 编码
    product_id: Mapped[Optional[int]] = mapped_column(ForeignKey("products.id"), nullable=True)

    # 基本信息
    name: Mapped[str] = mapped_column(String(300), default="")  # SKU 名称
    category: Mapped[str] = mapped_column(String(100), default="")  # 品类
    specs: Mapped[dict] = mapped_column(JSON, default=dict)  # 规格：{color, size, version, ...}

    # 库存数量
    quantity: Mapped[int] = mapped_column(Integer, default=0)  # 当前库存
    reserved_qty: Mapped[int] = mapped_column(Integer, default=0)  # 已预留（已付款待发货）
    available_qty: Mapped[int] = mapped_column(Integer, default=0)  # 可售数量 = quantity - reserved_qty

    # 成本与定价
    cost_price: Mapped[int] = mapped_column(Integer, default=0)  # 单位采购成本（分）
    avg_cost_price: Mapped[int] = mapped_column(Integer, default=0)  # 加权平均成本（分）
    selling_price: Mapped[int] = mapped_column(Integer, default=0)  # 建议售价（分）
    min_selling_price: Mapped[int] = mapped_column(Integer, default=0)  # 最低售价（止损线）

    # 采购信息
    supplier: Mapped[str] = mapped_column(String(200), default="")  # 供应商
    supplier_url: Mapped[str] = mapped_column(Text, default="")  # 供应商链接
    last_purchase_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    # 库存预警
    min_stock: Mapped[int] = mapped_column(Integer, default=5)  # 最低库存预警
    max_stock: Mapped[int] = mapped_column(Integer, default=100)  # 最高库存上限

    # 状态
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # active|low_stock|out_of_stock|discontinued

    # 清仓止损
    listed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # 首次上架时间
    last_price_adjust_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    price_cut_count: Mapped[int] = mapped_column(Integer, default=0)  # 已降价次数
    is_clearance: Mapped[bool] = mapped_column(default=False)  # 是否清仓中

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class InventoryTransaction(Base):
    """V4.0 库存流水 — 每一次库存变动的完整记录。"""
    __tablename__ = "inventory_transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sku_id: Mapped[int] = mapped_column(ForeignKey("sku_inventory.id"), index=True)
    sku_code: Mapped[str] = mapped_column(String(100), default="", index=True)

    # 变动类型
    tx_type: Mapped[str] = mapped_column(String(30), index=True)  # purchase|sale|adjustment|return|lost|init
    tx_direction: Mapped[str] = mapped_column(String(10), default="in")  # in|out

    # 数量与金额
    quantity_change: Mapped[int] = mapped_column(Integer, default=0)  # 变动数量（正数=增加，负数=减少）
    unit_price: Mapped[int] = mapped_column(Integer, default=0)  # 单价（分），采购为成本，销售为售价
    total_amount: Mapped[int] = mapped_column(Integer, default=0)  # 总金额（分）

    # 关联信息
    order_id: Mapped[Optional[int]] = mapped_column(ForeignKey("orders.id"), nullable=True)
    listing_id: Mapped[str] = mapped_column(String(100), default="")
    supplier: Mapped[str] = mapped_column(String(200), default="")

    # 库存快照（变动后）
    balance_after: Mapped[int] = mapped_column(Integer, default=0)

    # 备注
    remark: Mapped[str] = mapped_column(String(500), default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


# ------------------------------------------------------------------ V5.0 Marketing Scheduler
class ScheduleTaskStatus(str, enum.Enum):
    ACTIVE = "active"        # 启用中
    PAUSED = "paused"        # 已暂停
    DISABLED = "disabled"    # 已禁用


class ScheduleTaskType(str, enum.Enum):
    MARKETING_PUBLISH = "marketing_publish"  # 营销发布
    CUSTOM = "custom"                        # 自定义任务


class ScheduleTask(Base):
    """定时任务配置 — 用于自动执行营销发布等周期性任务。"""
    __tablename__ = "schedule_tasks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200))  # 任务名称
    task_type: Mapped[str] = mapped_column(String(40), default=ScheduleTaskType.MARKETING_PUBLISH.value)

    # Cron 表达式 (5段式: 分 时 日 月 周)
    cron_expression: Mapped[str] = mapped_column(String(60), default="0 7 * * *")
    timezone: Mapped[str] = mapped_column(String(60), default="Asia/Shanghai")

    # 任务配置 (JSON)
    # 营销发布: {platforms: ["xiaohongshu","douyin",...], product_scope: "all|random|specific", product_ids: [], count: 1}
    config: Mapped[dict] = mapped_column(JSON, default=dict)

    # 状态
    status: Mapped[str] = mapped_column(String(20), default=ScheduleTaskStatus.ACTIVE.value)

    # 运行统计
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_run_status: Mapped[str] = mapped_column(String(20), default="")  # success/failed/skipped
    last_run_result: Mapped[str] = mapped_column(Text, default="")  # 运行结果摘要
    total_runs: Mapped[int] = mapped_column(Integer, default=0)
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)

    # 下次运行时间（由调度器计算）
    next_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class ScheduleTaskLog(Base):
    """定时任务执行日志 — 记录每次任务执行的详细情况。"""
    __tablename__ = "schedule_task_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("schedule_tasks.id"), index=True)
    task_name: Mapped[str] = mapped_column(String(200), default="")

    status: Mapped[str] = mapped_column(String(20), default="running")  # running/success/failed/skipped
    started_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)

    # 执行详情 (JSON)
    # 营销发布: {results: [{platform, product_id, success, error}], summary: {total, success, failed}}
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    error_message: Mapped[str] = mapped_column(Text, default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, index=True)


# ------------------------------------------------------------------ helpers
class EventLog(Base):
    """实时事件总线持久化 — CloudEvents 1.0 格式事件全量存储。

    所有通过事件总线发布的事件都会持久化到此表，用于历史回溯、
    统计分析和智能查询。
    """
    __tablename__ = "event_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # UUID
    event_type: Mapped[str] = mapped_column(String(120), index=True)  # 完整类型 com.empire.xxx.yyy
    short_type: Mapped[str] = mapped_column(String(80), index=True)  # 短类型 xxx.yyy
    source: Mapped[str] = mapped_column(String(200), default="")
    subject: Mapped[str] = mapped_column(String(200), default="")
    severity: Mapped[str] = mapped_column(String(20), default="info", index=True)  # info/success/warning/error
    module: Mapped[str] = mapped_column(String(40), default="system", index=True)  # intelligence/factory/store/...
    label: Mapped[str] = mapped_column(String(60), default="")
    data_json: Mapped[str] = mapped_column(Text, default="{}")  # 业务数据 JSON
    raw_json: Mapped[str] = mapped_column(Text, default="{}")  # 完整 CloudEvents JSON
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, index=True)

    loop_id: Mapped[str] = mapped_column(String(60), default="")  # V5.0: 关联的商业闭环ID

    __table_args__ = (
        Index("ix_event_logs_module_time", "module", "created_at"),
        Index("ix_event_logs_severity_time", "severity", "created_at"),
        Index("ix_event_logs_loop_id", "loop_id"),
    )


# ======================================================================
# V5.0 护城河模块 — 商业决策闭环 (Decision Loop)
# ======================================================================
class DecisionLoopStatus(str, enum.Enum):
    SIGNAL_DETECTED = "signal_detected"    # 检测到痛点信号
    ANALYZING = "analyzing"                 # AI分析中
    DECISION_PENDING = "decision_pending"   # 等待人工决策
    APPROVED = "approved"                   # 已确认做
    SKIPPED = "skipped"                     # 已跳过（不做）
    BUILDING = "building"                   # 构建中
    LISTED = "listed"                       # 已上架
    MARKETING = "marketing"                 # 营销中
    FIRST_ORDER = "first_order"             # 已有首单
    COMPLETED = "completed"                 # 闭环完成（有结果）
    FAILED = "failed"                       # 闭环失败


class DecisionLoopOutcome(str, enum.Enum):
    SUCCESS = "success"           # 成功（达到或超过预期ROI）
    PARTIAL_SUCCESS = "partial"   # 部分成功（有收入但低于预期）
    FAILURE = "failure"           # 失败（几乎零收入或严重亏损）
    SKIPPED = "skipped"           # 主动跳过（未执行）


class DecisionLoop(Base):
    """V5.0 商业决策闭环 — 完整的"痛点→决策→产品→结果"轨迹。

    每一条记录代表一次完整的商业实验，是商业判断知识库的核心数据结构。
    通过 loop_id 将全链路事件串联起来，形成可检索、可复用的判断资产。
    """
    __tablename__ = "decision_loops"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    loop_id: Mapped[str] = mapped_column(String(30), unique=True, index=True)  # DL-YYYYMMDD-XXX

    # --- 信号层 ---
    pain_signal: Mapped[dict] = mapped_column(JSON, default=dict)
    # {source, original_text, analyzed_summary, intent_score, detected_category, detected_at}

    # --- 决策层 ---
    decision: Mapped[dict] = mapped_column(JSON, default=dict)
    # {action: product_create|skip, selected_product_type, expected_profit, expected_time_to_build,
    #  confidence_score, decision_reasoning, decided_at, decided_by}

    # --- 执行层 ---
    execution: Mapped[dict] = mapped_column(JSON, default=dict)
    # {cluster_id, work_order_id, product_id, sku, build_started_at, build_completed_at,
    #  listed_on: [...], first_order_at}

    # --- 结果层 ---
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    # {outcome: success|partial|failure|skipped, revenue_7d, revenue_30d, refund_rate,
    #  customer_feedback: [...], actual_roi, loop_completed_at}

    # --- 关联 ---
    cluster_id: Mapped[Optional[int]] = mapped_column(ForeignKey("demand_clusters.id"), nullable=True)
    product_id: Mapped[Optional[int]] = mapped_column(ForeignKey("products.id"), nullable=True)

    status: Mapped[str] = mapped_column(String(30), default=DecisionLoopStatus.SIGNAL_DETECTED.value, index=True)

    # 时间戳
    detected_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    build_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    build_completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    listed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    first_order_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        Index("ix_decision_loops_status_created", "status", "created_at"),
    )


# ======================================================================
# V5.0 护城河模块 — 客户反馈 (Customer Feedback)
# ======================================================================
class FeedbackStatus(str, enum.Enum):
    PENDING = "pending"       # 已发送，等待回复
    RECEIVED = "received"     # 已收到反馈
    CONVERTED = "converted"   # 已转化为信任资产
    EXPIRED = "expired"       # 超时未回复


class CustomerFeedback(Base):
    """V5.0 客户反馈 — 交付后收集的用户评价和使用体验。

    是信任资产库的原始数据来源，也是 DecisionLoop 结果层的重要输入。
    """
    __tablename__ = "customer_feedbacks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    loop_id: Mapped[str] = mapped_column(String(30), default="", index=True)  # 关联的决策闭环

    customer_email: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(20), default=FeedbackStatus.PENDING.value, index=True)

    # 评分（1-5星）
    rating: Mapped[int] = mapped_column(Integer, default=0)
    # 是否愿意推荐（NPS风格：0-10）
    nps_score: Mapped[int] = mapped_column(Integer, default=0)

    # 反馈内容
    positive_points: Mapped[str] = mapped_column(Text, default="")  # 觉得好的地方
    negative_points: Mapped[str] = mapped_column(Text, default="")  # 觉得不好的地方
    suggestions: Mapped[str] = mapped_column(Text, default="")      # 改进建议
    testimonial_text: Mapped[str] = mapped_column(Text, default="") # 客户证言（可用于营销）

    # 是否同意公开使用
    consent_public: Mapped[bool] = mapped_column(default=False)

    # 元数据
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)      # 询问发送时间
    received_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # 收到回复时间

    extra: Mapped[dict] = mapped_column(JSON, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


# ======================================================================
# V5.0 护城河模块 — 决策知识库 (Knowledge Base)
# ======================================================================
class CaseStatus(str, enum.Enum):
    DRAFT = "draft"           # 草稿（自动记录，未验证）
    VERIFIED = "verified"     # 已验证（人工确认结果正确）
    ARCHIVED = "archived"     # 已归档（参考价值降低）


class KnowledgeCase(Base):
    """V5.0 决策案例 — 知识库的核心实体。

    每个案例记录一个"决策→结果"的完整经验，包含：
    - 场景描述（痛点、需求、背景）
    - 决策内容（做了什么、为什么做）
    - 结果数据（收入、ROI、反馈）
    - 经验教训（成功原因/失败原因）
    - 嵌入向量（用于相似案例检索）

    新决策时，检索相似案例作为参考，提高决策置信度。
    """
    __tablename__ = "knowledge_cases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(String(30), unique=True, index=True)  # KC-YYYYMMDD-XXX

    # --- 场景层 ---
    scenario: Mapped[dict] = mapped_column(JSON, default=dict)
    # {category, pain_summary, target_audience, market_size, competition_level}

    # --- 决策层 ---
    decision: Mapped[dict] = mapped_column(JSON, default=dict)
    # {product_type, pricing_strategy, marketing_channels, key_differentiators,
    #  decision_reasoning, confidence_score, similar_cases_used: [...]}

    # --- 结果层 ---
    outcome: Mapped[dict] = mapped_column(JSON, default=dict)
    # {success_level: hit|moderate|miss, revenue_30d, roi, refund_rate,
    #  customer_satisfaction, key_success_factors, key_failures, lessons_learned}

    # --- 关联 ---
    loop_id: Mapped[str] = mapped_column(String(60), default="", index=True)
    product_id: Mapped[Optional[int]] = mapped_column(ForeignKey("products.id"), nullable=True)
    cluster_id: Mapped[Optional[int]] = mapped_column(ForeignKey("demand_clusters.id"), nullable=True)

    # --- 向量检索 ---
    embedding: Mapped[str] = mapped_column(Text, default="")  # JSON 序列化的向量
    # 用于相似度检索的"案例摘要文本"（把场景+决策+结果浓缩成一段文本做嵌入）
    case_text: Mapped[str] = mapped_column(Text, default="")

    status: Mapped[str] = mapped_column(String(20), default=CaseStatus.DRAFT.value, index=True)

    # 质量评分（0-100，越高参考价值越大）
    quality_score: Mapped[float] = mapped_column(Float, default=0.0)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


# ======================================================================
# V5.0 护城河模块 — 信任资产 (Trust Assets)
# ======================================================================
class TrustAssetType(str, enum.Enum):
    TESTIMONIAL = "testimonial"     # 客户证言
    CASE_STUDY = "case_study"       # 成功案例
    SOCIAL_PROOF = "social_proof"   # 社交证明（销量/好评数等）
    EXPERT_ENDORSEMENT = "expert"   # 专家背书
    GUARANTEE = "guarantee"         # 保障承诺（退款保证等）


class TrustAssetStatus(str, enum.Enum):
    PENDING = "pending"       # 待审核
    APPROVED = "approved"     # 已批准可使用
    REJECTED = "rejected"     # 不通过
    RETIRED = "retired"       # 已退役


class TrustAsset(Base):
    """V5.0 信任资产 — 可用于营销转化的信任构建素材。

    来源：
    - 客户反馈（好评自动转化为证言）
    - 成功案例（DecisionLoop 结果好的自动生成案例研究）
    - 社交证明（累计销量、好评率等数据）
    - 人工添加的专家背书、保障承诺等

    信任资产是"护城河"的直接体现 — 让新客户更快建立信任。
    """
    __tablename__ = "trust_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asset_id: Mapped[str] = mapped_column(String(30), unique=True, index=True)  # TA-YYYYMMDD-XXX

    # 类型
    asset_type: Mapped[str] = mapped_column(String(30), index=True)

    # 内容
    title: Mapped[str] = mapped_column(String(300), default="")
    content: Mapped[str] = mapped_column(Text, default="")         # 主要内容（证言文本等）
    author_name: Mapped[str] = mapped_column(String(200), default="")  # 作者/客户姓名
    author_avatar: Mapped[str] = mapped_column(String(500), default="")
    author_role: Mapped[str] = mapped_column(String(100), default="")   # 角色/身份

    # 评分（证言的星级评分）
    rating: Mapped[int] = mapped_column(Integer, default=0)

    # 关联
    product_id: Mapped[Optional[int]] = mapped_column(ForeignKey("products.id"), nullable=True)
    loop_id: Mapped[str] = mapped_column(String(60), default="", index=True)
    feedback_id: Mapped[Optional[int]] = mapped_column(ForeignKey("customer_feedbacks.id"), nullable=True)

    # 来源
    source: Mapped[str] = mapped_column(String(50), default="")  # feedback|manual|auto_generated
    source_url: Mapped[str] = mapped_column(String(500), default="")

    # 状态
    status: Mapped[str] = mapped_column(String(20), default=TrustAssetStatus.PENDING.value, index=True)

    # 使用统计
    use_count: Mapped[int] = mapped_column(Integer, default=0)     # 被用于营销的次数
    conversion_impact: Mapped[float] = mapped_column(Float, default=0.0)  # 对转化率的提升估计

    # 是否公开可用
    is_public: Mapped[bool] = mapped_column(default=False)

    extra: Mapped[dict] = mapped_column(JSON, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


# ================================================================
# V4.0 Phase B: 人设引擎 & 内容工厂
# ================================================================

class PersonaStatus(str, enum.Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    ARCHIVED = "archived"


class PersonaTone(str, enum.Enum):
    CASUAL = "casual"          # 随性日常
    PROFESSIONAL = "professional"  # 专业靠谱
    FRIENDLY = "friendly"      # 亲切邻家
    PLAYFUL = "playful"        # 活泼搞怪
    MINIMAL = "minimal"        # 简洁克制


class DownloadToken(Base):
    """下载凭证 — 持久化的下载 token，服务重启不失效。"""
    __tablename__ = "download_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    order_id: Mapped[Optional[int]] = mapped_column(ForeignKey("orders.id"), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    used: Mapped[bool] = mapped_column(default=False)  # 是否已使用过
    use_count: Mapped[int] = mapped_column(Integer, default=0)  # 下载次数


class PersonaCard(Base):
    """V4.0 人设卡片 — 卖家/账号的人格化设定。

    每个人设卡片定义一个虚拟身份的完整画像，
    用于生成人设化的商品描述和营销内容，
    让内容更有温度、更像真人发布，提升转化率。
    """
    __tablename__ = "persona_cards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    persona_id: Mapped[str] = mapped_column(String(30), unique=True, index=True)  # PERS-YYYYMMDD-XXX

    # 基础身份
    name: Mapped[str] = mapped_column(String(100), default="")  # 人设名称（昵称）
    avatar_style: Mapped[str] = mapped_column(String(100), default="")  # 头像风格描述
    age_range: Mapped[str] = mapped_column(String(20), default="")  # 年龄区间：20-25/25-30/30-35...
    gender: Mapped[str] = mapped_column(String(10), default="")  # male/female/neutral
    location: Mapped[str] = mapped_column(String(100), default="")  # 所在城市

    # 人设调性
    tone: Mapped[str] = mapped_column(Enum(PersonaTone), default=PersonaTone.CASUAL)
    catchphrases: Mapped[list] = mapped_column(JSON, default=list)  # 口头禅/常用语
    interests: Mapped[list] = mapped_column(JSON, default=list)  # 兴趣标签
    personality_traits: Mapped[list] = mapped_column(JSON, default=list)  # 性格特质

    # 背景故事
    backstory: Mapped[str] = mapped_column(Text, default="")  # 个人简介/背景故事
    selling_style: Mapped[str] = mapped_column(Text, default="")  # 卖货风格描述（如"自用闲置分享，佛系出"）

    # 语言风格参数
    emoji_frequency: Mapped[float] = mapped_column(Float, default=0.3)  # 表情使用频率 0-1
    sentence_length: Mapped[str] = mapped_column(String(20), default="medium")  # short/medium/long
    formality_level: Mapped[float] = mapped_column(Float, default=0.3)  # 正式程度 0-1

    # 适用品类
    categories: Mapped[list] = mapped_column(JSON, default=list)  # 适用品类编码列表
    platforms: Mapped[list] = mapped_column(JSON, default=list)  # 适用平台：xianyu/xiaohongshu/douyin...

    # 状态
    status: Mapped[str] = mapped_column(Enum(PersonaStatus), default=PersonaStatus.DRAFT)
    is_default: Mapped[bool] = mapped_column(default=False)  # 是否为默认人设

    # 使用统计
    use_count: Mapped[int] = mapped_column(Integer, default=0)  # 使用次数
    avg_conversion_rate: Mapped[float] = mapped_column(Float, default=0.0)  # 平均转化率估计

    extra: Mapped[dict] = mapped_column(JSON, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


def make_sku(name: str) -> str:
    """Generate a unique SKU from a product name.

    Includes a timestamp + random suffix to guarantee uniqueness
    across multiple builds of the same product.
    """
    import uuid
    slug = "".join(c.lower() if c.isalnum() else "-" for c in name)[:40].strip("-")
    short_id = uuid.uuid4().hex[:8]
    return f"{slug}-{short_id}"


async def fetch_one(session: AsyncSession, stmt):
    res = await session.execute(stmt)
    return res.scalars().first()


# ======================================================================
# SAIG 比赛 #30 — OPC 市集摊主一句话开店
# ======================================================================
class OPCStore(Base):
    """一句话生成的 OPC 店铺（#30）。"""
    __tablename__ = "opc_stores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(40), unique=True, index=True)  # URL 路径标识
    shop_name: Mapped[str] = mapped_column(String(200))                     # 店铺名
    owner_name: Mapped[str] = mapped_column(String(100), default="")       # 摊主名
    tagline: Mapped[str] = mapped_column(String(300), default="")          # 一句话定位
    description: Mapped[str] = mapped_column(Text, default="")             # 品牌介绍
    style_keywords: Mapped[list] = mapped_column(JSON, default=list)        # 风格关键词
    raw_input: Mapped[list] = mapped_column(JSON, default=list)            # 原始三句话
    knowledge_base: Mapped[dict] = mapped_column(JSON, default=dict)       # 店铺知识库（客服用）
    accent_color: Mapped[str] = mapped_column(String(20), default="#c0392b")  # 主题色
    admin_key: Mapped[str] = mapped_column(String(40), default="")  # 店主管理口令（明文，市集小店场景够用）
    status: Mapped[str] = mapped_column(String(20), default="live", index=True)  # live|draft
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)


class OPCStoreProduct(Base):
    """OPC 店铺下的商品卡（#30）。"""
    __tablename__ = "opc_store_products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("opc_stores.id"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(100), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[str] = mapped_column(String(50), default="待确认")  # 字符串，避免 AI 编造
    stock: Mapped[str] = mapped_column(String(50), default="待确认")
    highlights: Mapped[list] = mapped_column(JSON, default=list)       # 商品亮点
    image_prompt: Mapped[str] = mapped_column(Text, default="")        # 图生图 prompt
    cover_image_url: Mapped[str] = mapped_column(Text, default="")      # 封面图 URL（底座 text_to_image 生成）
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class OPCMarketingAsset(Base):
    """OPC 店铺营销素材（#30 超预期：开店即营销）。"""
    __tablename__ = "opc_marketing_assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("opc_stores.id"), index=True)
    platform: Mapped[str] = mapped_column(String(30))       # xiaohongshu / wechat_moments / douyin
    asset_type: Mapped[str] = mapped_column(String(30))      # graphic / copy / short_video_hook
    title: Mapped[str] = mapped_column(String(200), default="")
    copy_text: Mapped[str] = mapped_column(Text, default="")
    image_url: Mapped[str] = mapped_column(Text, default="")
    hashtags: Mapped[list] = mapped_column(JSON, default=list)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class OPCFeedback(Base):
    """OPC 店铺访客留言/反馈（#30 超预期：客户反馈回流）。"""
    __tablename__ = "opc_feedbacks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("opc_stores.id"), index=True)
    visitor_name: Mapped[str] = mapped_column(String(100), default="匿名")
    message: Mapped[str] = mapped_column(Text)
    sentiment: Mapped[str] = mapped_column(String(20), default="neutral")  # positive/neutral/negative
    category: Mapped[str] = mapped_column(String(50), default="general")  # product/service/price/other
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


# ======================================================================
# SAIG 比赛 #31 — 企业 AI 转型快速诊断
# ======================================================================
class EnterpriseDiagnosis(Base):
    """企业 AI 诊断会话与报告（#31）。"""
    __tablename__ = "enterprise_diagnoses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(40), unique=True, index=True)

    # 企业基础信息
    company_name: Mapped[str] = mapped_column(String(200), default="")
    industry: Mapped[str] = mapped_column(String(100), default="")
    company_size: Mapped[str] = mapped_column(String(50), default="")   # 1-10/11-50/51-200/200+
    main_business: Mapped[str] = mapped_column(Text, default="")

    # 诊断问答（最多 10 问）
    answers: Mapped[list] = mapped_column(JSON, default=list)
    # [{"q": "...", "a": "..."}]

    # AI 分析结果（JSON）
    current_situation: Mapped[dict] = mapped_column(JSON, default=dict)
    business_pain_points: Mapped[list] = mapped_column(JSON, default=list)

    # 三个智能体建议
    agent_suggestions: Mapped[list] = mapped_column(JSON, default=list)
    # [{"name": "...", "solve_what": "...", "implementation_steps": [...],
    #   "estimated_duration": "5-7天", "cost_estimate": {...}}]

    # 总报价
    total_cost_range: Mapped[dict] = mapped_column(JSON, default=dict)
    # {"low": 38000, "high": 68000, "currency": "CNY", "breakdown": {...}, "assumptions": [...]}

    # 状态
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    pdf_path: Mapped[str] = mapped_column(String(500), default="")

    # 时间
    started_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class TimeCapsule(Base):
    """Mark印时间胶囊会话与成品（SAIG #33）。"""
    __tablename__ = "time_capsules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    # 公开访问 slug（封存后才启用；私密模式下仅持完整链接可访问）
    slug: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    serial_no: Mapped[str] = mapped_column(String(40), default="")  # 封存编号 MARK-2026-XXXXXX

    # 引导对话历史 [{"role":"ai"/"user","text":"..."}]
    history: Mapped[list] = mapped_column(JSON, default=list)

    # 内容（AI 只做润色，raw_* 永久保留用户原话）
    raw_answers: Mapped[list] = mapped_column(JSON, default=list)   # [{"q":"...","a":"..."}]
    letter: Mapped[str] = mapped_column(Text, default="")           # 润色后正文（分段 \n\n）
    raw_letter: Mapped[str] = mapped_column(Text, default="")       # 润色前拼接稿（可一键还原）
    secret_code: Mapped[str] = mapped_column(String(300), default="")  # 底部小暗号
    title: Mapped[str] = mapped_column(String(120), default="")

    # 视觉
    theme: Mapped[str] = mapped_column(String(20), default="paper")   # paper/film/space
    cover_style: Mapped[str] = mapped_column(String(20), default="minimal")  # minimal/film/space/sketch
    cover_image_url: Mapped[str] = mapped_column(String(500), default="")
    cover_prompt: Mapped[str] = mapped_column(Text, default="")

    # 时间锚点
    years: Mapped[int] = mapped_column(Integer, default=10)
    sealed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    open_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    # 隐私（默认私密；is_public=true 才生成公开分享）
    is_public: Mapped[bool] = mapped_column(Boolean, default=False)
    # 跨场景来源：""/#32巴公房子/#30市集 等
    scene: Mapped[str] = mapped_column(String(40), default="")

    status: Mapped[str] = mapped_column(String(20), default="chatting", index=True)
    # chatting → preview → sealed → deleted

    # ── V2 时空对话式升级 ──
    # 记忆锚点 [{"type":"人物/地点/时间/物品/情绪","text":"...","quote":"原文片段"}]
    anchors: Mapped[list] = mapped_column(JSON, default=list)
    # 四风格叙事 {"letter":"书信体","diary":"日记体","poem":"诗化体","raw":"口语体"}
    styles: Mapped[dict] = mapped_column(JSON, default=dict)
    active_style: Mapped[str] = mapped_column(String(20), default="letter")
    # 情绪基调：warm温暖 / regret遗憾 / passion热血 / relief释然
    mood: Mapped[str] = mapped_column(String(20), default="warm")
    # 十年后的AI回信（与来信同胶囊封存）
    reply_letter: Mapped[str] = mapped_column(Text, default="")
    # 封存寄语（LLM专属生成，每次不同）
    seal_words: Mapped[str] = mapped_column(String(300), default="")
    # 时空密码（6位数字；空=不设密码；存哈希）
    passcode_hash: Mapped[str] = mapped_column(String(80), default="")
    # 匿名胶囊墙：用户主动选择公开片段
    wall_excerpt: Mapped[str] = mapped_column(String(200), default="")
    wall_likes: Mapped[int] = mapped_column(Integer, default=0)
    on_wall: Mapped[bool] = mapped_column(Boolean, default=False)
    # 个人时间轴归属（浏览器匿名 owner token，不收集身份）
    owner_token: Mapped[str] = mapped_column(String(40), default="", index=True)
    # 年度温柔提醒日期 MM-DD（空=不提醒）
    remind_mmdd: Mapped[str] = mapped_column(String(5), default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow, onupdate=_utcnow)
