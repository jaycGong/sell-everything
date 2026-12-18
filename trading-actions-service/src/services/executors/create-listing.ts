import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult, requireParams } from './helpers';

/**
 * create_listing — 在指定平台创建商品链接
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "create_listing",
 *     "params": {
 *       "platform": "xianyu",
 *       "title": "正品联名保温杯 现货秒发",
 *       "price": 499.00,
 *       "description": "全新未拆封，正品联名款...",
 *       "images": ["https://example.com/img1.jpg"]
 *     }
 *   }
 */
export const CreateListingExecutor: ActionExecutor = {
  actionType: 'create_listing',
  category: 'product_op',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['platform', 'title']);
    if (err) return successResult({ error: err });

    const platform: string = params.platform;
    const title: string = params.title;
    const price: number = params.price || 0;
    const description: string = params.description || '';
    const images: string[] = params.images || [];
    const extra: Record<string, any> = params.extra || {};

    // 写入 listings 表
    const result = await ctx.query(
      `INSERT INTO listings (platform, title, price, description, images, status, extra)
       VALUES ($1, $2, $3, $4, $5, 'active', $6)
       RETURNING id, platform, title, price, status, created_at`,
      [platform, title, price, description, JSON.stringify(images), JSON.stringify(extra)]
    );

    const listing = result.rows[0];

    // 模拟平台上架 (真实环境调用平台 API)
    const listingUrl = `https://${platform}.example.com/item/${listing.id}`;
    ctx.logger('info', `Listing created on ${platform}`, { id: listing.id, title, price });

    // 更新 listing URL
    await ctx.query(
      `UPDATE listings SET listing_url = $1 WHERE id = $2`,
      [listingUrl, listing.id]
    );

    return successResult({
      listing_id: listing.id,
      platform,
      title,
      price,
      status: listing.status,
      listing_url: listingUrl,
      message: `商品已在${platform}上架: ${title}, 价格 ¥${price}`,
    });
  },
};
