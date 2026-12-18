import express from 'express';
import { config } from './config';
import { testConnection } from './db';
import { runMigrations } from './migrate';
import { actionsRouter } from './routes/actions';
import { logger } from './utils/logger';

/**
 * ═══════════════════════════════════════════════════════════
 *  全品类通用交易动作库后端服务
 *  Express + TypeScript + PostgreSQL
 * ═══════════════════════════════════════════════════════════
 */

const app = express();

// ── 中间件 ──
app.use(express.json({ limit: '10mb' }));
app.use(express.urlencoded({ extended: true }));

// 请求日志
app.use((req, _res, next) => {
  logger.info(`${req.method} ${req.path}`);
  next();
});

// ── 路由 ──
app.use('/api', actionsRouter);

// 根路径
app.get('/', (_req, res) => {
  res.json({
    name: '全品类通用交易动作库',
    version: '1.0.0',
    docs: '/api',
    health: '/api/health',
  });
});

// ── 错误处理 ──
app.use((err: any, _req: express.Request, res: express.Response, _next: express.NextFunction) => {
  logger.error('Unhandled error', { error: err.message, stack: err.stack });
  res.status(500).json({ error: 'Internal server error', message: err.message });
});

// ── 启动 ──
async function start(): Promise<void> {
  // 测试数据库连接
  const connected = await testConnection();
  if (!connected) {
    logger.error('Failed to connect to database, retrying in 5s...');
    await new Promise(r => setTimeout(r, 5000));
    const retry = await testConnection();
    if (!retry) {
      logger.error('Database connection failed after retry. Exiting.');
      process.exit(1);
    }
  }

  // 执行数据库迁移
  try {
    await runMigrations();
  } catch (err: any) {
    logger.error('Migration failed', { error: err.message });
    // 迁移失败不退出 (可能表已存在)
  }

  // 启动 HTTP 服务
  app.listen(config.port, () => {
    logger.info(`Server running on http://localhost:${config.port}`);
    logger.info(`API docs: http://localhost:${config.port}/api`);
    logger.info(`Health check: http://localhost:${config.port}/api/health`);
  });
}

start().catch(err => {
  logger.error('Failed to start server', { error: err.message });
  process.exit(1);
});

export default app;
