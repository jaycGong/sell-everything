-- ═══════════════════════════════════════════════════════════════
--  全品类通用交易动作库 — 数据库初始化脚本
--  数据库: PostgreSQL 16
--  设计要点: JSONB 存储动态参数, UUID 主键, 索引优化查询
-- ═══════════════════════════════════════════════════════════════

-- 启用 UUID 扩展
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- ───────── 1. 动作执行日志 ─────────
-- 记录每一次动作调用的完整生命周期
CREATE TABLE IF NOT EXISTS action_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    action_type     VARCHAR(50)  NOT NULL,           -- 动作标识: monitor_price, create_listing, ...
    action_category VARCHAR(30)  NOT NULL,           -- 分类: info_collect, product_op, content_op, notification
    params          JSONB        NOT NULL DEFAULT '{}', -- 输入参数 (灵活存储)
    status          VARCHAR(20)  NOT NULL DEFAULT 'pending', -- pending / running / success / failed
    result          JSONB        DEFAULT NULL,       -- 执行结果
    error           TEXT         DEFAULT NULL,       -- 错误信息
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    started_at      TIMESTAMPTZ  DEFAULT NULL,
    completed_at    TIMESTAMPTZ  DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_action_logs_type     ON action_logs(action_type);
CREATE INDEX IF NOT EXISTS idx_action_logs_status    ON action_logs(status);
CREATE INDEX IF NOT EXISTS idx_action_logs_created   ON action_logs(created_at DESC);

-- ───────── 2. 监控任务 (长时异步任务) ─────────
-- 价格监控、库存监控、关键词监控等持续性任务
CREATE TABLE IF NOT EXISTS monitor_tasks (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    action_log_id   UUID REFERENCES action_logs(id) ON DELETE SET NULL,
    monitor_type    VARCHAR(50)  NOT NULL,           -- price / stock / keyword / social_trend
    target_url      TEXT,
    platform        VARCHAR(50),
    params          JSONB        NOT NULL DEFAULT '{}',
    status          VARCHAR(20)  NOT NULL DEFAULT 'active', -- active / paused / stopped / expired
    check_interval  INT          NOT NULL DEFAULT 300,     -- 检查间隔(秒)
    last_check_at   TIMESTAMPTZ  DEFAULT NULL,
    last_result     JSONB        DEFAULT NULL,
    next_check_at   TIMESTAMPTZ  DEFAULT NULL,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_monitor_tasks_status ON monitor_tasks(status);
CREATE INDEX IF NOT EXISTS idx_monitor_tasks_next   ON monitor_tasks(next_check_at) WHERE status = 'active';

-- ───────── 3. 监控结果历史 ─────────
CREATE TABLE IF NOT EXISTS monitor_results (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    monitor_task_id  UUID REFERENCES monitor_tasks(id) ON DELETE CASCADE,
    result_data      JSONB        NOT NULL,
    detected_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_monitor_results_task ON monitor_results(monitor_task_id);
CREATE INDEX IF NOT EXISTS idx_monitor_results_time ON monitor_results(detected_at DESC);

-- ───────── 4. 商品上架记录 ─────────
CREATE TABLE IF NOT EXISTS listings (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    platform        VARCHAR(50)  NOT NULL,           -- xianyu / taobao / douyin / ...
    title           VARCHAR(500) NOT NULL,
    price           DECIMAL(10,2),
    description     TEXT,
    images          JSONB        DEFAULT '[]',       -- 图片URL数组
    listing_url     TEXT,
    status          VARCHAR(20)  NOT NULL DEFAULT 'active', -- active / delisted / sold
    extra           JSONB        DEFAULT '{}',       -- 平台特有字段
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_listings_platform ON listings(platform);
CREATE INDEX IF NOT EXISTS idx_listings_status   ON listings(status);

-- ───────── 5. 内容草稿 (AI生成) ─────────
CREATE TABLE IF NOT EXISTS content_drafts (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    content_type      VARCHAR(20)  NOT NULL,        -- text / image / video
    prompt            TEXT         NOT NULL,
    style             VARCHAR(50),
    generated_content TEXT,
    metadata          JSONB        DEFAULT '{}',    -- 生成参数、token消耗等
    status            VARCHAR(20)  NOT NULL DEFAULT 'draft', -- draft / published / archived
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    published_at      TIMESTAMPTZ  DEFAULT NULL,
    published_platform VARCHAR(50) DEFAULT NULL
);

CREATE INDEX IF NOT EXISTS idx_content_drafts_status ON content_drafts(status);

-- ───────── 6. 告警记录 ─────────
CREATE TABLE IF NOT EXISTS alerts (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    alert_type      VARCHAR(50)  NOT NULL,           -- price_drop / stock_out / hot_event / ...
    message         TEXT         NOT NULL,
    channel         VARCHAR(30)  NOT NULL,           -- email / sms / webhook / log
    recipient       VARCHAR(200),
    status          VARCHAR(20)  NOT NULL DEFAULT 'sent', -- pending / sent / failed
    metadata        JSONB        DEFAULT '{}',
    sent_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_alerts_type   ON alerts(alert_type);
CREATE INDEX IF NOT EXISTS idx_alerts_sent   ON alerts(sent_at DESC);

-- ───────── 7. 每日运营报告 ─────────
CREATE TABLE IF NOT EXISTS daily_reports (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    report_date     DATE         NOT NULL UNIQUE,
    metrics         JSONB        NOT NULL DEFAULT '{}', -- revenue, orders, clicks, etc.
    ai_summary      TEXT,
    raw_data        JSONB        DEFAULT '{}',
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_daily_reports_date ON daily_reports(report_date DESC);

-- ───────── 8. 自动回复模板 ─────────
CREATE TABLE IF NOT EXISTS reply_templates (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            VARCHAR(100) NOT NULL,
    platform        VARCHAR(50),
    content         TEXT         NOT NULL,
    trigger_keywords JSONB       DEFAULT '[]',
    is_active       BOOLEAN      NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- ───────── 9. updated_at 触发器 ─────────
CREATE OR REPLACE FUNCTION update_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_monitor_tasks_updated ON monitor_tasks;
CREATE TRIGGER trg_monitor_tasks_updated BEFORE UPDATE ON monitor_tasks
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

DROP TRIGGER IF EXISTS trg_listings_updated ON listings;
CREATE TRIGGER trg_listings_updated BEFORE UPDATE ON listings
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
