import { Router, Request, Response } from 'express';
import { actionExecutorService } from '../services/action-executor';
import { logger } from '../utils/logger';

export const actionsRouter = Router();

/**
 * 健康检查
 * GET /api/health
 */
actionsRouter.get('/health', (_req: Request, res: Response) => {
  res.json({
    status: 'ok',
    service: 'trading-actions-service',
    version: '1.0.0',
    timestamp: new Date().toISOString(),
  });
});

/**
 * 列出所有可用动作
 * GET /api/actions
 */
actionsRouter.get('/actions', (_req: Request, res: Response) => {
  const actions = actionExecutorService.listActions();
  res.json({
    total: actions.length,
    actions,
  });
});

/**
 * ────────────────────────────────────────────────────────
 *  统一动作执行入口
 * ────────────────────────────────────────────────────────
 * POST /api/actions/execute
 *
 * 策略匹配器调用示例:
 *   curl -X POST http://localhost:3100/api/actions/execute \
 *     -H "Content-Type: application/json" \
 *     -d '{"action_type":"monitor_price","params":{"url":"https://item.taobao.com/item.htm?id=123","platform":"taobao","check_interval":300}}'
 */
actionsRouter.post('/actions/execute', async (req: Request, res: Response) => {
  const { action_type, params } = req.body;

  if (!action_type) {
    return res.status(400).json({
      error: 'Missing required field: action_type',
    });
  }

  logger.info(`POST /api/actions/execute`, { action_type });

  try {
    const result = await actionExecutorService.execute({
      action_type,
      params: params || {},
    });

    const statusCode = result.status === 'failed' ? 422 : 200;
    return res.status(statusCode).json(result);
  } catch (err: any) {
    logger.error('Execute error', { error: err.message });
    return res.status(500).json({
      action_id: null,
      status: 'failed',
      result: {},
      timestamp: new Date().toISOString(),
      error: err.message,
    });
  }
});

/**
 * 查询动作执行历史
 * GET /api/actions/history?action_type=monitor_price&status=success&limit=20
 */
actionsRouter.get('/actions/history', async (req: Request, res: Response) => {
  try {
    const result = await actionExecutorService.getActionHistory({
      action_type: req.query.action_type as string,
      status: req.query.status as string,
      limit: req.query.limit ? parseInt(req.query.limit as string, 10) : 50,
      offset: req.query.offset ? parseInt(req.query.offset as string, 10) : 0,
    });
    res.json(result);
  } catch (err: any) {
    res.status(500).json({ error: err.message });
  }
});

/**
 * 查询监控任务列表
 * GET /api/actions/monitor/tasks?status=active&monitor_type=price
 */
actionsRouter.get('/actions/monitor/tasks', async (req: Request, res: Response) => {
  try {
    const tasks = await actionExecutorService.getMonitorTasks({
      status: req.query.status as string,
      monitor_type: req.query.monitor_type as string,
    });
    res.json({ total: tasks.length, tasks });
  } catch (err: any) {
    res.status(500).json({ error: err.message });
  }
});

/**
 * 停止监控任务
 * POST /api/actions/monitor/:taskId/stop
 */
actionsRouter.post('/actions/monitor/:taskId/stop', async (req: Request, res: Response) => {
  try {
    const task = await actionExecutorService.stopMonitorTask(req.params.taskId);
    if (!task) {
      return res.status(404).json({ error: 'Active monitor task not found' });
    }
    res.json({ message: 'Monitor task stopped', task });
  } catch (err: any) {
    res.status(500).json({ error: err.message });
  }
});

/**
 * 查询监控任务的结果历史
 * GET /api/actions/monitor/:taskId/results
 */
actionsRouter.get('/actions/monitor/:taskId/results', async (req: Request, res: Response) => {
  try {
    const { query } = require('../db');
    const limit = req.query.limit ? parseInt(req.query.limit as string, 10) : 50;
    const result = await query(
      `SELECT * FROM monitor_results WHERE monitor_task_id = $1 ORDER BY detected_at DESC LIMIT $2`,
      [req.params.taskId, limit]
    );
    res.json({ total: result.rowCount, results: result.rows });
  } catch (err: any) {
    res.status(500).json({ error: err.message });
  }
});

/**
 * 查询单个动作详情 (放在最后避免与 /actions/history 等路由冲突)
 * GET /api/actions/:id
 */
actionsRouter.get('/actions/:id', async (req: Request, res: Response) => {
  try {
    const detail = await actionExecutorService.getActionDetail(req.params.id);
    if (!detail) {
      return res.status(404).json({ error: 'Action not found' });
    }
    res.json(detail);
  } catch (err: any) {
    res.status(500).json({ error: err.message });
  }
});
