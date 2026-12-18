import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult, requireParams } from './helpers';

/**
 * update_price — 动态调整商品价格
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "update_price",
 *     "params": {
 *       "listing_id": "uuid-here",
 *       "new_price": 399.00,
 *       "platform": "xianyu",
 *       "reason": "竞品降价，保持竞争力"
 *     }
 *   }
 */
export const UpdatePriceExecutor: ActionExecutor = {
  actionType: 'update_price',
  category: 'product_op',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['listing_id', 'new_price']);
    if (err) return successResult({ error: err });

    const listingId: string = params.listing_id;
    const newPrice: number = params.new_price;
    const platform: string = params.platform || 'unknown';
    const reason: string = params.reason || '';

    // 查询当前价格
    const current = await ctx.query(
      'SELECT id, title, price, status FROM listings WHERE id = $1',
      [listingId]
    );

    if (current.rowCount === 0) {
      return successResult({ error: `Listing not found: ${listingId}` });
    }

    const oldPrice = current.rows[0].price;
    const title = current.rows[0].title;

    // 更新价格
    await ctx.query(
      `UPDATE listings SET price = $1, updated_at = NOW() WHERE id = $2`,
      [newPrice, listingId]
    );

    const priceChange = newPrice - Number(oldPrice);
    const changePercent = Number(oldPrice) > 0
      ? ((priceChange / Number(oldPrice)) * 100).toFixed(2)
      : '0';

    ctx.logger('info', `Price updated`, {
      listing_id: listingId, old: oldPrice, new: newPrice, change: `${changePercent}%`
    });

    // 价格大幅下降时告警
    let alertTriggered = false;
    if (priceChange < 0 && Math.abs(Number(changePercent)) > 20) {
      await ctx.notificationService.sendAlert(
        'price_drop',
        `商品大幅降价! 「${title}」从 ¥${oldPrice} 降至 ¥${newPrice} (${changePercent}%)`,
        'log'
      );
      alertTriggered = true;
    }

    return successResult({
      listing_id: listingId,
      platform,
      old_price: Number(oldPrice),
      new_price: newPrice,
      change: priceChange,
      change_percent: `${changePercent}%`,
      reason,
      alert_triggered: alertTriggered,
      message: `价格已更新: ¥${oldPrice} → ¥${newPrice}`,
    });
  },
};
