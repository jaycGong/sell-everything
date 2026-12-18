# 全品类通用交易动作库后端服务

> 可组合的交易动作 API 后端，为自动化交易策略平台提供统一的动作执行能力。

## 技术栈

| 组件 | 选型 | 理由 |
|------|------|------|
| **后端语言** | Node.js + TypeScript | 开发效率高，异步 IO 适合高并发动作调度 |
| **Web 框架** | Express.js | 轻量灵活，中间件生态丰富 |
| **数据库** | PostgreSQL 15+ | JSONB 存储动态参数，事务支持可靠，索引性能优秀 |
| **AI 集成** | OpenAI 兼容 API | 支持 GPT/DeepSeek/豆包等兼容接口 |
| **容器化** | Docker Compose | 一键启动后端 + 数据库 |

## 项目结构

```
trading-actions-service/
├── docker-compose.yml          # 容器编排
├── Dockerfile                  # 后端镜像构建
├── package.json
├── tsconfig.json
├── .env.example                # 环境变量模板
├── vitest.config.ts            # 测试配置
├── src/
│   ├── index.ts                # Express 入口
│   ├── config.ts               # 配置读取
│   ├── db.ts                   # PostgreSQL 连接池
│   ├── migrate.ts              # 数据库迁移
│   ├── types.ts                # 核心类型定义
│   ├── migrations/
│   │   └── 001_init.sql        # 数据库初始化脚本
│   ├── routes/
│   │   └── actions.ts          # REST API 路由
│   ├── services/
│   │   ├── action-executor.ts  # 统一动作执行器
│   │   ├── ai-service.ts       # AI 服务封装
│   │   ├── notification-service.ts
│   │   └── executors/
│   │       ├── index.ts        # 执行器注册表
│   │       ├── helpers.ts      # 共享工具函数
│   │       ├── monitor-price.ts
│   │       ├── monitor-stock.ts
│   │       ├── monitor-keyword.ts
│   │       ├── fetch-social-trend.ts
│   │       ├── create-listing.ts
│   │       ├── update-price.ts
│   │       ├── delist.ts
│   │       ├── auto-order.ts
│   │       ├── generate-content.ts
│   │       ├── publish-content.ts
│   │       ├── auto-reply.ts
│   │       ├── send-alert.ts
│   │       └── daily-report.ts
│   └── utils/
│       └── logger.ts           # 日志工具
└── tests/
    └── actions.test.ts         # 集成测试
```

## 快速启动

### 方式一：Docker Compose 一键启动 (推荐)

```bash
# 1. 复制环境变量配置
cp .env.example .env
# 编辑 .env 填入你的 AI_API_KEY

# 2. 启动所有服务
docker compose up --build

# 服务启动后:
# - API: http://localhost:3100
# - 数据库: localhost:5433
```

### 方式二：本地开发模式

```bash
# 1. 安装依赖
npm install

# 2. 复制环境变量配置
cp .env.example .env
# 编辑 .env 配置数据库连接

# 3. 启动 PostgreSQL (需本地安装或单独 docker run)
docker run -d --name ta-postgres \
  -e POSTGRES_DB=trading_actions \
  -e POSTGRES_USER=postgres \
  -e POSTGRES_PASSWORD=postgres123 \
  -p 5433:5432 \
  postgres:15

# 4. 执行数据库迁移
npm run migrate

# 5. 启动开发服务器
npm run dev

# 6. 运行测试
npm test
```

## API 端点

### 基础端点

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查 |
| GET | `/api/actions` | 列出所有可用动作 |

### 统一执行入口

| 方法 | 路径 | 说明 |
|------|------|------|
| **POST** | `/api/actions/execute` | **执行动作 (核心接口)** |
| GET | `/api/actions/history` | 查询执行历史 |
| GET | `/api/actions/:id` | 查询单个动作详情 |
| GET | `/api/actions/monitor/tasks` | 查询监控任务 |
| POST | `/api/actions/monitor/:taskId/stop` | 停止监控任务 |
| GET | `/api/actions/monitor/:taskId/results` | 查询监控结果 |

### 标准化响应格式

```json
{
  "action_id": "uuid",
  "status": "success | failed | pending",
  "result": { ... },
  "timestamp": "2026-08-02T12:00:00.000Z",
  "error": "仅失败时存在"
}
```

## 动作清单 (13个)

### 信息采集类 (4个)

| 动作 | 说明 |
|------|------|
| `monitor_price` | 持续监控商品价格 |
| `monitor_stock` | 监控商品库存状态 |
| `monitor_keyword` | 监控关键词搜索结果 |
| `fetch_social_trend` | 获取社交媒体话题热度 |

### 商品操作类 (4个)

| 动作 | 说明 |
|------|------|
| `create_listing` | 创建商品上架链接 |
| `update_price` | 动态调整价格 |
| `delist` | 下架商品 |
| `auto_order` | 自动下单购买 |

### 内容操作类 (3个)

| 动作 | 说明 |
|------|------|
| `generate_content` | AI 生成图文/视频内容 |
| `publish_content` | 发布内容到平台 |
| `auto_reply` | 自动回复私信/评论 |

### 通知操作类 (2个)

| 动作 | 说明 |
|------|------|
| `send_alert` | 推送告警通知 |
| `daily_report` | 生成每日运营报告 |

## 调用示例 (curl)

### 1. 触发价格监控

```bash
curl -X POST http://localhost:3100/api/actions/execute \
  -H "Content-Type: application/json" \
  -d '{
    "action_type": "monitor_price",
    "params": {
      "url": "https://item.taobao.com/item.htm?id=123456",
      "platform": "taobao",
      "check_interval": 300,
      "price_threshold": 199.00,
      "alert_on_drop": true
    }
  }'
```

### 2. 创建商品上架

```bash
curl -X POST http://localhost:3100/api/actions/execute \
  -H "Content-Type: application/json" \
  -d '{
    "action_type": "create_listing",
    "params": {
      "platform": "xianyu",
      "title": "正品联名保温杯 现货秒发",
      "price": 499.00,
      "description": "全新未拆封，正品联名款，支持验货",
      "images": ["https://example.com/img1.jpg"]
    }
  }'
```

### 3. AI 生成内容

```bash
curl -X POST http://localhost:3100/api/actions/execute \
  -H "Content-Type: application/json" \
  -d '{
    "action_type": "generate_content",
    "params": {
      "prompt": "为一款联名保温杯写一篇小红书种草笔记，强调限量、正品、高颜值",
      "content_type": "text",
      "style": "种草风",
      "length": "中"
    }
  }'
```

### 4. 发送告警

```bash
curl -X POST http://localhost:3100/api/actions/execute \
  -H "Content-Type: application/json" \
  -d '{
    "action_type": "send_alert",
    "params": {
      "alert_type": "price_drop",
      "message": "闲鱼均价跌破300元，建议清仓",
      "channel": "log"
    }
  }'
```

### 5. 生成每日报告

```bash
curl -X POST http://localhost:3100/api/actions/execute \
  -H "Content-Type: application/json" \
  -d '{
    "action_type": "daily_report",
    "params": {
      "report_date": "2026-08-02",
      "metrics": { "revenue": 3500, "orders": 12 }
    }
  }'
```

### 6. 自动下单

```bash
curl -X POST http://localhost:3100/api/actions/execute \
  -H "Content-Type: application/json" \
  -d '{
    "action_type": "auto_order",
    "params": {
      "product_url": "https://item.taobao.com/item.htm?id=123",
      "quantity": 1,
      "shipping_info": { "name": "张三", "phone": "13800138000", "address": "北京市朝阳区xx" },
      "payment_method": "alipay"
    }
  }'
```

### 7. 查询执行历史

```bash
curl "http://localhost:3100/api/actions/history?action_type=monitor_price&limit=20"
```

### 8. 查询监控任务

```bash
curl "http://localhost:3100/api/actions/monitor/tasks?status=active"
```

## 数据库设计

| 表名 | 说明 |
|------|------|
| `action_logs` | 动作执行日志 (全生命周期记录) |
| `monitor_tasks` | 监控任务 (价格/库存/关键词) |
| `monitor_results` | 监控结果历史 |
| `listings` | 商品上架记录 |
| `content_drafts` | AI 生成内容草稿 |
| `alerts` | 告警记录 |
| `daily_reports` | 每日运营报告 |
| `reply_templates` | 自动回复模板 |
| `schema_migrations` | 迁移版本追踪 |

## 架构设计

### 统一执行器模式

```
策略匹配器 ──→ POST /api/actions/execute
                        │
                        ▼
              ┌─── ActionExecutorService ───┐
              │                             │
              │  1. 查找执行器              │
              │  2. 写入 action_logs(pending)│
              │  3. 执行动作                │
              │  4. 更新 action_logs(result)│
              │  5. 返回标准化响应          │
              │                             │
              └───┬─────────────────────────┘
                  │
        ┌─────────┼─────────────────────────────┐
        ▼         ▼         ▼         ▼         ▼
   info_collect product_op content_op notification
   ┌──────────┐┌──────────┐┌──────────┐┌──────────┐
   │monitor_  ││create_   ││generate_ ││send_     │
   │price     ││listing   ││content   ││alert     │
   │monitor_  ││update_   ││publish_  ││daily_    │
   │stock     ││price     ││content   ││report    │
   │...       ││...       ││...       ││          │
   └──────────┘└──────────┘└──────────┘└──────────┘
```

### 扩展新动作

1. 在 `src/services/executors/` 创建新文件，实现 `ActionExecutor` 接口
2. 在 `src/services/executors/index.ts` 注册到 `executorRegistry`
3. 完成 — 无需修改其他代码

```typescript
// src/services/executors/my-action.ts
import type { ActionExecutor } from '../../types';
import { successResult } from './helpers';

export const MyActionExecutor: ActionExecutor = {
  actionType: 'my_action',
  category: 'product_op',
  async execute(params, ctx) {
    // 实现逻辑
    return successResult({ message: 'Done' });
  },
};
```

## 测试

```bash
# 运行所有测试
npm test

# 监听模式
npm run test:watch
```

测试覆盖:
- 基础端点 (health, actions 列表)
- 信息采集类 (4个动作)
- 商品操作类 (4个动作)
- 内容操作类 (3个动作)
- 通知操作类 (2个动作)
- 错误处理 (未知动作, 缺少参数)

## 环境变量

| 变量名 | 说明 | 默认值 |
|--------|------|--------|
| `PORT` | 服务端口 | 3100 |
| `DB_HOST` | 数据库地址 | localhost |
| `DB_PORT` | 数据库端口 | 5432 |
| `DB_NAME` | 数据库名 | trading_actions |
| `DB_USER` | 数据库用户 | postgres |
| `DB_PASSWORD` | 数据库密码 | postgres123 |
| `AI_API_KEY` | AI API 密钥 | (必填) |
| `AI_BASE_URL` | AI API 地址 | https://api.openai.com/v1 |
| `AI_MODEL` | AI 模型 | gpt-4o-mini |
| `ALERT_EMAIL_TO` | 告警邮件收件人 | operator@example.com |
| `ALERT_WEBHOOK_URL` | Webhook 告警地址 | (可选) |
| `LOG_LEVEL` | 日志级别 | info |
