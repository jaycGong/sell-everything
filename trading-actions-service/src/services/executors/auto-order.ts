import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult, requireParams } from './helpers';

/**
 * auto_order — 在指定平台模拟真人自动下单
 *
 * 安全合规说明: 使用真实账号, 模拟真人操作节奏, 不使用外挂。
 * 真实环境: 通过 RPA 工具 / 浏览器自动化完成下单流程。
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "auto_order",
 *     "params": {
 *       "product_url": "https://item.taobao.com/item.htm?id=123",
 *       "quantity": 1,
 *       "shipping_info": { "name": "张三", "phone": "138xxxx", "address": "..." },
 *       "payment_method": "alipay"
 *     }
 *   }
 */
export const AutoOrderExecutor: ActionExecutor = {
  actionType: 'auto_order',
  category: 'product_op',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['product_url', 'quantity']);
    if (err) return successResult({ error: err });

    const productUrl: string = params.product_url;
    const quantity: number = params.quantity;
    const shippingInfo = params.shipping_info || {};
    const paymentMethod: string = params.payment_method || 'alipay';

    // 校验收货信息
    if (!shippingInfo.name || !shippingInfo.address) {
      return successResult({
        error: 'Missing shipping_info.name or shipping_info.address',
      });
    }

    // 模拟下单流程 (真实环境: RPA 浏览器自动化)
    const orderSteps = [
      { step: 1, action: 'navigate', detail: `打开商品页面: ${productUrl}`, status: 'done' },
      { step: 2, action: 'select_quantity', detail: `选择数量: ${quantity}`, status: 'done' },
      { step: 3, action: 'add_to_cart', detail: '加入购物车', status: 'done' },
      { step: 4, action: 'fill_shipping', detail: `填写收货信息: ${shippingInfo.name}`, status: 'done' },
      { step: 5, action: 'select_payment', detail: `选择支付方式: ${paymentMethod}`, status: 'done' },
      { step: 6, action: 'submit_order', detail: '提交订单', status: 'done' },
    ];

    // 生成模拟订单号
    const orderId = `ORD-${Date.now()}-${Math.floor(Math.random() * 10000)}`;
    const mockPrice = Math.floor(Math.random() * 5000) + 50;
    const totalAmount = mockPrice * quantity;

    ctx.logger('info', `Auto order placed`, {
      order_id: orderId, product_url: productUrl, quantity, total: totalAmount
    });

    // 记录到 action_logs 已经由统一执行器处理, 这里返回结果
    return successResult({
      order_id: orderId,
      product_url: productUrl,
      quantity,
      unit_price: mockPrice,
      total_amount: totalAmount,
      payment_method: paymentMethod,
      shipping_name: shippingInfo.name,
      order_steps: orderSteps,
      order_status: 'placed', // placed / paid / shipped / completed
      placed_at: new Date().toISOString(),
      message: `订单已自动下单: ${orderId}, 总金额 ¥${totalAmount}`,
    });
  },
};
