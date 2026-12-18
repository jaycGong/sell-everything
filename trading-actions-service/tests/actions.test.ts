import { describe, it, expect, vi } from 'vitest';
import request from 'supertest';
import express from 'express';
import { actionsRouter } from '../src/routes/actions';

/**
 * 交易动作库集成测试
 *
 * 这些测试验证核心动作的执行流程，不依赖真实数据库连接。
 * 使用 mock 数据库查询替代实际 PostgreSQL 交互。
 */

// ── Mock 数据库 ──
const mockQueryResults = new Map<string, any[]>();

vi.mock('../src/db', () => ({
  pool: { end: vi.fn() },
  query: vi.fn(async (text: string, params?: unknown[]) => {
    // 返回模拟结果
    if (text.includes('INSERT INTO action_logs')) {
      return { rows: [{ id: 'mock-log-id-001' }], rowCount: 1 };
    }
    if (text.includes('INSERT INTO monitor_tasks')) {
      return {
        rows: [{
          id: 'mock-task-id-001',
          status: 'active',
          next_check_at: new Date(Date.now() + 300000).toISOString(),
        }],
        rowCount: 1,
      };
    }
    if (text.includes('INSERT INTO monitor_results')) {
      return { rows: [], rowCount: 1 };
    }
    if (text.includes('INSERT INTO listings')) {
      return {
        rows: [{
          id: 'mock-listing-id-001',
          platform: 'xianyu',
          title: '测试商品',
          price: 499,
          status: 'active',
          created_at: new Date().toISOString(),
        }],
        rowCount: 1,
      };
    }
    if (text.includes('INSERT INTO content_drafts')) {
      return {
        rows: [{
          id: 'mock-content-id-001',
          status: 'draft',
          created_at: new Date().toISOString(),
        }],
        rowCount: 1,
      };
    }
    if (text.includes('INSERT INTO alerts')) {
      return { rows: [], rowCount: 1 };
    }
    if (text.includes('INSERT INTO daily_reports')) {
      return {
        rows: [{ id: 'mock-report-id-001', report_date: '2026-08-02' }],
        rowCount: 1,
      };
    }
    if (text.includes('UPDATE action_logs')) {
      return { rows: [], rowCount: 1 };
    }
    if (text.includes('UPDATE listings')) {
      return { rows: [], rowCount: 1 };
    }
    if (text.includes('SELECT') && text.includes('FROM listings')) {
      return {
        rows: [{
          id: 'mock-listing-id-001',
          title: '测试商品',
          price: 499,
          status: 'active',
        }],
        rowCount: 1,
      };
    }
    if (text.includes('SELECT') && text.includes('FROM content_drafts')) {
      return {
        rows: [{
          id: 'mock-content-id-001',
          content_type: 'text',
          prompt: 'test',
          generated_content: 'mock content',
          style: '通用',
          status: 'draft',
        }],
        rowCount: 1,
      };
    }
    if (text.includes('SELECT') && text.includes('FROM reply_templates')) {
      return { rows: [], rowCount: 0 };
    }
    if (text.includes('COUNT')) {
      return { rows: [{ count: '0', total: '0' }], rowCount: 1 };
    }
    if (text.includes('GROUP BY')) {
      return { rows: [], rowCount: 0 };
    }
    if (text.includes('FILTER')) {
      return { rows: [{ active_monitors: 1, total_monitors: 1 }], rowCount: 1 };
    }
    // Default
    return { rows: [], rowCount: 0 };
  }),
  testConnection: vi.fn(async () => true),
  getClient: vi.fn(),
}));

// Mock AI 服务
vi.mock('../src/services/ai-service', () => ({
  aiService: {
    generateText: vi.fn(async (prompt: string) =>
      `[测试AI生成内容] 基于: ${prompt.substring(0, 50)}...`
    ),
    summarize: vi.fn(async (text: string) =>
      `[测试AI摘要] ${text.substring(0, 80)}...`
    ),
  },
}));

// Mock 通知服务
vi.mock('../src/services/notification-service', () => ({
  notificationService: {
    sendAlert: vi.fn(async (_type: string, _msg: string, _channel: string) => ({
      sent: true,
      detail: 'Mock alert sent',
    })),
  },
}));

// Mock 迁移
vi.mock('../src/migrate', () => ({
  runMigrations: vi.fn(async () => undefined),
}));

// 构建测试 app
const app = express();
app.use(express.json());
app.use('/api', actionsRouter);

describe('交易动作库 API 集成测试', () => {

  // ════════════════════════════════════════
  //  1. 基础端点
  // ════════════════════════════════════════
  describe('基础端点', () => {
    it('GET /api/health — 应返回健康状态', async () => {
      const res = await request(app).get('/api/health');
      expect(res.status).toBe(200);
      expect(res.body.status).toBe('ok');
      expect(res.body.service).toBe('trading-actions-service');
    });

    it('GET /api/actions — 应返回所有已注册动作', async () => {
      const res = await request(app).get('/api/actions');
      expect(res.status).toBe(200);
      expect(res.body.total).toBe(13);
      expect(res.body.actions).toHaveLength(13);

      // 验证包含所有动作类型
      const types = res.body.actions.map((a: any) => a.action_type);
      expect(types).toContain('monitor_price');
      expect(types).toContain('create_listing');
      expect(types).toContain('generate_content');
      expect(types).toContain('send_alert');
      expect(types).toContain('daily_report');
    });
  });

  // ════════════════════════════════════════
  //  2. 信息采集类动作
  // ════════════════════════════════════════
  describe('信息采集类', () => {
    it('POST /api/actions/execute — monitor_price 应创建监控任务', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'monitor_price',
          params: {
            url: 'https://item.taobao.com/item.htm?id=123456',
            platform: 'taobao',
            check_interval: 300,
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('pending');
      expect(res.body.result.task_id).toBeDefined();
      expect(res.body.result.monitor_type).toBe('price');
      expect(res.body.result.initial_price).toBeDefined();
      expect(res.body.result.initial_price.price).toBeGreaterThan(0);
    });

    it('POST /api/actions/execute — monitor_price 缺少 url 应返回错误', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'monitor_price',
          params: { platform: 'taobao' },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('pending');
      expect(res.body.result.error).toContain('url');
    });

    it('POST /api/actions/execute — monitor_stock 应创建库存监控', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'monitor_stock',
          params: {
            product_id: 'SKU-TEST-001',
            platform: 'tmall',
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('pending');
      expect(res.body.result.monitor_type).toBe('stock');
      expect(res.body.result.initial_stock).toBeDefined();
    });

    it('POST /api/actions/execute — monitor_keyword 应创建关键词监控', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'monitor_keyword',
          params: {
            keyword: '求推荐 保温杯',
            platform: 'xiaohongshu',
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('pending');
      expect(res.body.result.monitor_type).toBe('keyword');
      expect(res.body.result.initial_search.total_results).toBeGreaterThan(0);
    });

    it('POST /api/actions/execute — fetch_social_trend 应返回热度数据', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'fetch_social_trend',
          params: {
            topic: '联名保温杯',
            source: 'twitter',
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('success');
      expect(res.body.result.mentions).toBeGreaterThan(0);
      expect(res.body.result.sentiment).toBeDefined();
      expect(res.body.result.trend_direction).toBeDefined();
    });
  });

  // ════════════════════════════════════════
  //  3. 商品操作类动作
  // ════════════════════════════════════════
  describe('商品操作类', () => {
    it('POST /api/actions/execute — create_listing 应创建商品', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'create_listing',
          params: {
            platform: 'xianyu',
            title: '正品联名保温杯 现货秒发',
            price: 499.00,
            description: '全新未拆封',
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('success');
      expect(res.body.result.listing_id).toBeDefined();
      expect(res.body.result.listing_url).toContain('xianyu');
    });

    it('POST /api/actions/execute — update_price 应更新价格', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'update_price',
          params: {
            listing_id: 'mock-listing-id-001',
            new_price: 399.00,
            platform: 'xianyu',
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('success');
      expect(res.body.result.old_price).toBe(499);
      expect(res.body.result.new_price).toBe(399);
    });

    it('POST /api/actions/execute — delist 应下架商品', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'delist',
          params: {
            listing_id: 'mock-listing-id-001',
            platform: 'xianyu',
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('success');
      expect(res.body.result.new_status).toBe('delisted');
    });

    it('POST /api/actions/execute — auto_order 应创建订单', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'auto_order',
          params: {
            product_url: 'https://item.taobao.com/item.htm?id=123',
            quantity: 2,
            shipping_info: { name: '张三', address: '北京市朝阳区' },
            payment_method: 'alipay',
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('success');
      expect(res.body.result.order_id).toContain('ORD-');
      expect(res.body.result.total_amount).toBeGreaterThan(0);
    });
  });

  // ════════════════════════════════════════
  //  4. 内容操作类动作
  // ════════════════════════════════════════
  describe('内容操作类', () => {
    it('POST /api/actions/execute — generate_content 应调用AI生成内容', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'generate_content',
          params: {
            prompt: '为联名保温杯写一篇小红书种草笔记',
            content_type: 'text',
            style: '种草风',
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('success');
      expect(res.body.result.content_id).toBeDefined();
      expect(res.body.result.generated_content).toContain('测试AI生成内容');
    });

    it('POST /api/actions/execute — publish_content 应发布内容', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'publish_content',
          params: {
            content_id: 'mock-content-id-001',
            platform: 'xiaohongshu',
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('success');
      expect(res.body.result.platform).toBe('xiaohongshu');
      expect(res.body.result.publish_url).toBeDefined();
    });

    it('POST /api/actions/execute — auto_reply 应自动回复', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'auto_reply',
          params: {
            target_id: 'comment_001',
            platform: 'xianyu',
            reply_mode: 'template',
            message: '请问这个还有吗？',
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('success');
      expect(res.body.result.reply_content).toBeDefined();
      expect(res.body.result.reply_content.length).toBeGreaterThan(0);
    });
  });

  // ════════════════════════════════════════
  //  5. 通知操作类动作
  // ════════════════════════════════════════
  describe('通知操作类', () => {
    it('POST /api/actions/execute — send_alert 应发送告警', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'send_alert',
          params: {
            alert_type: 'price_drop',
            message: '闲鱼均价跌破300元，建议清仓',
            channel: 'log',
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('success');
      expect(res.body.result.sent).toBe(true);
      expect(res.body.result.alert_type).toBe('price_drop');
    });

    it('POST /api/actions/execute — daily_report 应生成日报', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'daily_report',
          params: {
            report_date: '2026-08-02',
            metrics: { revenue: 3500, orders: 12 },
          },
        });

      expect(res.status).toBe(200);
      expect(res.body.status).toBe('success');
      expect(res.body.result.report_id).toBeDefined();
      expect(res.body.result.ai_summary).toContain('测试AI');
      expect(res.body.result.metrics.report_date).toBe('2026-08-02');
    });
  });

  // ════════════════════════════════════════
  //  6. 错误处理
  // ════════════════════════════════════════
  describe('错误处理', () => {
    it('POST /api/actions/execute — 未知动作类型应返回错误', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({
          action_type: 'unknown_action',
          params: {},
        });

      expect(res.status).toBe(422);
      expect(res.body.status).toBe('failed');
      expect(res.body.error).toContain('Unknown action type');
    });

    it('POST /api/actions/execute — 缺少 action_type 应返回400', async () => {
      const res = await request(app)
        .post('/api/actions/execute')
        .send({ params: {} });

      expect(res.status).toBe(400);
      expect(res.body.error).toContain('action_type');
    });
  });
});
