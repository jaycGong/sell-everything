import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult, pendingResult, requireParams, mockFetchPrice } from './helpers';

/**
 * monitor_price — 持续监控特定商品 URL 的价格
 *
 * 创建一个异步监控任务，按指定间隔检查目标商品价格。
 * 当价格变化超过阈值时触发告警。
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "monitor_price",
 *     "params": {
 *       "url": "https://item.taobao.com/item.htm?id=123456",
 *       "platform": "taobao",
 *       "check_interval": 300,
 *       "price_threshold": 199.00,
 *       "alert_on_drop": true
 *     }
 *   }
 */
export const MonitorPriceExecutor: ActionExecutor = {
  actionType: 'monitor_price',
  category: 'info_collect',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['url', 'platform']);
    if (err) return pendingResult({ error: err });

    const url: string = params.url;
    const platform: string = params.platform;
    const checkInterval: number = params.check_interval || 300; // 默认5分钟
    const priceThreshold: number | undefined = params.price_threshold;
    const alertOnDrop: boolean = params.alert_on_drop ?? true;

    // 立即执行一次价格抓取
    const priceInfo = mockFetchPrice(url);
    ctx.logger('info', `Price fetched for ${url}`, { platform, ...priceInfo });

    // 判断是否需要告警
    let alertTriggered = false;
    if (priceThreshold !== undefined) {
      if (alertOnDrop && priceInfo.price < priceThreshold) {
        await ctx.notificationService.sendAlert(
          'price_drop',
          `商品价格低于阈值! 当前: ¥${priceInfo.price}, 阈值: ¥${priceThreshold}\nURL: ${url}`,
          'log'
        );
        alertTriggered = true;
      }
    }

    // 创建异步监控任务 (写入 monitor_tasks 表)
    const result = await ctx.query(
      `INSERT INTO monitor_tasks (monitor_type, target_url, platform, params, status, check_interval, last_check_at, last_result, next_check_at)
       VALUES ('price', $1, $2, $3, 'active', $4, NOW(), $5, NOW() + ($4::int * interval '1 second'))
       RETURNING id, status, next_check_at`,
      [
        url,
        platform,
        JSON.stringify({ price_threshold: priceThreshold, alert_on_drop: alertOnDrop }),
        checkInterval,
        JSON.stringify(priceInfo),
      ]
    );

    const task = result.rows[0];

    // 同时记录首次监控结果
    await ctx.query(
      `INSERT INTO monitor_results (monitor_task_id, result_data) VALUES ($1, $2)`,
      [task.id, priceInfo]
    );

    return pendingResult({
      task_id: task.id,
      monitor_type: 'price',
      status: task.status,
      next_check_at: task.next_check_at,
      initial_price: priceInfo,
      alert_triggered: alertTriggered,
      message: `价格监控任务已创建, 间隔 ${checkInterval}秒, 首次价格 ¥${priceInfo.price}`,
    });
  },
};
