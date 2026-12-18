import { v4 as uuidv4 } from 'uuid';
import { query } from '../db';
import { aiService } from './ai-service';
import { notificationService } from './notification-service';
import { logger } from '../utils/logger';
import { executorRegistry, getRegisteredActions } from './executors';
import type {
  ActionExecutor,
  ActionResult,
  ActionContext,
  ExecuteActionRequest,
  ActionCategory,
} from '../types';

/**
 * 统一动作执行器 — 所有动作调用的入口
 *
 * 工作流:
 * 1. 接收 action_type + params
 * 2. 在注册表中查找对应执行器
 * 3. 创建 action_logs 记录 (pending → running → success/failed)
 * 4. 执行动作, 返回标准化响应
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "monitor_price",
 *     "params": { "url": "...", "platform": "taobao", "check_interval": 300 }
 *   }
 */
export class ActionExecutorService {
  private getContext(): ActionContext {
    return {
      query: async (text: string, params?: unknown[]) => {
        const res = await query(text, params as any[]);
        return { rows: res.rows as Record<string, any>[], rowCount: res.rowCount || 0 };
      },
      aiService,
      notificationService,
      logger: (level: string, message: string, meta?: any) =>
        logger[level as 'debug' | 'info' | 'warn' | 'error']?.(message, meta) ?? logger.info(message, meta),
    };
  }

  /**
   * 执行动作 (统一入口)
   */
  async execute(req: ExecuteActionRequest): Promise<ActionResult> {
    const { action_type, params } = req;

    // 查找执行器
    const executor = executorRegistry.get(action_type);
    if (!executor) {
      logger.error(`Unknown action type: ${action_type}`);
      return {
        action_id: uuidv4(),
        status: 'failed',
        result: {},
        timestamp: new Date().toISOString(),
        error: `Unknown action type: ${action_type}. Available: ${getRegisteredActions().map(a => a.action_type).join(', ')}`,
      };
    }

    // 创建 action_log (pending)
    const logResult = await query(
      `INSERT INTO action_logs (action_type, action_category, params, status)
       VALUES ($1, $2, $3, 'pending')
       RETURNING id`,
      [action_type, executor.category, JSON.stringify(params)]
    );
    const logId = logResult.rows[0].id;

    // 更新为 running
    await query(
      `UPDATE action_logs SET status = 'running', started_at = NOW() WHERE id = $1`,
      [logId]
    );

    logger.info(`Executing action: ${action_type}`, { log_id: logId, params_keys: Object.keys(params) });

    try {
      // 执行
      const ctx = this.getContext();
      const result = await executor.execute(params, ctx);

      // 更新日志: success 或 failed
      const finalStatus = result.status === 'pending' ? 'success' : result.status;
      await query(
        `UPDATE action_logs
         SET status = $1, result = $2, error = $3, completed_at = NOW()
         WHERE id = $4`,
        [
          finalStatus,
          JSON.stringify(result.result),
          result.error || null,
          logId,
        ]
      );

      logger.info(`Action completed: ${action_type}`, {
        log_id: logId, status: finalStatus,
      });

      // 返回时附加 log_id 便于追踪
      return {
        ...result,
        result: { ...result.result, log_id: logId },
      };
    } catch (err: any) {
      // 更新日志: failed
      await query(
        `UPDATE action_logs
         SET status = 'failed', error = $1, completed_at = NOW()
         WHERE id = $2`,
        [err.message, logId]
      );

      logger.error(`Action failed: ${action_type}`, { log_id: logId, error: err.message });

      return {
        action_id: uuidv4(),
        status: 'failed',
        result: { log_id: logId },
        timestamp: new Date().toISOString(),
        error: err.message,
      };
    }
  }

  /** 获取所有已注册的动作 */
  listActions() {
    return getRegisteredActions();
  }

  /** 查询动作执行历史 */
  async getActionHistory(filters: {
    action_type?: string;
    status?: string;
    limit?: number;
    offset?: number;
  }) {
    const conditions: string[] = [];
    const values: unknown[] = [];
    let idx = 1;

    if (filters.action_type) {
      conditions.push(`action_type = $${idx++}`);
      values.push(filters.action_type);
    }
    if (filters.status) {
      conditions.push(`status = $${idx++}`);
      values.push(filters.status);
    }

    const where = conditions.length > 0 ? `WHERE ${conditions.join(' AND ')}` : '';
    const limit = filters.limit || 50;
    const offset = filters.offset || 0;

    const result = await query(
      `SELECT id, action_type, action_category, params, status, result, error, created_at, completed_at
       FROM action_logs ${where}
       ORDER BY created_at DESC
       LIMIT $${idx++} OFFSET $${idx++}`,
      [...values, limit, offset]
    );

    const countResult = await query(
      `SELECT COUNT(*) as total FROM action_logs ${where}`,
      values
    );

    return {
      items: result.rows,
      total: parseInt(countResult.rows[0].total, 10),
      limit,
      offset,
    };
  }

  /** 查询单个动作详情 */
  async getActionDetail(id: string) {
    const result = await query(
      `SELECT * FROM action_logs WHERE id = $1`,
      [id]
    );
    return result.rows[0] || null;
  }

  /** 查询监控任务列表 */
  async getMonitorTasks(filters: { status?: string; monitor_type?: string }) {
    const conditions: string[] = [];
    const values: unknown[] = [];
    let idx = 1;

    if (filters.status) {
      conditions.push(`status = $${idx++}`);
      values.push(filters.status);
    }
    if (filters.monitor_type) {
      conditions.push(`monitor_type = $${idx++}`);
      values.push(filters.monitor_type);
    }

    const where = conditions.length > 0 ? `WHERE ${conditions.join(' AND ')}` : '';

    const result = await query(
      `SELECT * FROM monitor_tasks ${where} ORDER BY created_at DESC LIMIT 100`,
      values
    );

    return result.rows;
  }

  /** 停止监控任务 */
  async stopMonitorTask(taskId: string) {
    const result = await query(
      `UPDATE monitor_tasks SET status = 'stopped', updated_at = NOW() WHERE id = $1 AND status = 'active' RETURNING *`,
      [taskId]
    );
    return result.rows[0] || null;
  }
}

/** 单例 */
export const actionExecutorService = new ActionExecutorService();
