import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult, pendingResult, requireParams, mockFetchStock } from './helpers';

/**
 * monitor_stock — 监控商品库存状态
 *
 * 创建库存监控任务，当库存变化(补货/断货)时触发通知。
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "monitor_stock",
 *     "params": {
 *       "product_id": "SKU-123456",
 *       "platform": "tmall",
 *       "check_interval": 120
 *     }
 *   }
 */
export const MonitorStockExecutor: ActionExecutor = {
  actionType: 'monitor_stock',
  category: 'info_collect',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['platform']);
    if (err) return pendingResult({ error: err });

    // product_id 或 sku 至少一个
    const productId: string = params.product_id || params.sku || '';
    if (!productId) {
      return pendingResult({ error: 'Missing required parameter: product_id or sku' });
    }

    const platform: string = params.platform;
    const checkInterval: number = params.check_interval || 120;

    // 立即查询一次库存
    const stockInfo = mockFetchStock(productId);
    ctx.logger('info', `Stock checked for ${productId}`, { platform, ...stockInfo });

    // 库存告警
    let alertTriggered = false;
    if (!stockInfo.inStock) {
      await ctx.notificationService.sendAlert(
        'stock_out',
        `商品缺货! SKU: ${productId}, 平台: ${platform}`,
        'log'
      );
      alertTriggered = true;
    }

    // 创建监控任务
    const result = await ctx.query(
      `INSERT INTO monitor_tasks (monitor_type, target_url, platform, params, status, check_interval, last_check_at, last_result, next_check_at)
       VALUES ('stock', $1, $2, $3, 'active', $4, NOW(), $5, NOW() + ($4::int * interval '1 second'))
       RETURNING id, status, next_check_at`,
      [
        productId,
        platform,
        JSON.stringify({ product_id: productId }),
        checkInterval,
        JSON.stringify(stockInfo),
      ]
    );

    const task = result.rows[0];

    await ctx.query(
      `INSERT INTO monitor_results (monitor_task_id, result_data) VALUES ($1, $2)`,
      [task.id, JSON.stringify(stockInfo)]
    );

    return pendingResult({
      task_id: task.id,
      monitor_type: 'stock',
      status: task.status,
      next_check_at: task.next_check_at,
      initial_stock: stockInfo,
      alert_triggered: alertTriggered,
      message: `库存监控任务已创建, 间隔 ${checkInterval}秒`,
    });
  },
};
