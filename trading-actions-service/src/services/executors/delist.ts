import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult, requireParams } from './helpers';

/**
 * delist — 下架商品
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "delist",
 *     "params": {
 *       "listing_id": "uuid-here",
 *       "platform": "xianyu",
 *       "reason": "已售罄"
 *     }
 *   }
 */
export const DelistExecutor: ActionExecutor = {
  actionType: 'delist',
  category: 'product_op',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['listing_id']);
    if (err) return successResult({ error: err });

    const listingId: string = params.listing_id;
    const platform: string = params.platform || 'unknown';
    const reason: string = params.reason || 'manual';

    // 查询商品
    const current = await ctx.query(
      'SELECT id, title, price, status FROM listings WHERE id = $1',
      [listingId]
    );

    if (current.rowCount === 0) {
      return successResult({ error: `Listing not found: ${listingId}` });
    }

    const listing = current.rows[0];

    // 检查是否已下架
    if (listing.status === 'delisted') {
      return successResult({
        listing_id: listingId,
        status: 'already_delisted',
        message: '商品已经是下架状态',
      });
    }

    // 更新状态
    await ctx.query(
      `UPDATE listings SET status = 'delisted', updated_at = NOW() WHERE id = $1`,
      [listingId]
    );

    ctx.logger('info', `Listing delisted`, { listing_id: listingId, title: listing.title, reason });

    return successResult({
      listing_id: listingId,
      platform,
      title: listing.title,
      previous_status: listing.status,
      new_status: 'delisted',
      reason,
      message: `商品已下架: ${listing.title}`,
    });
  },
};
