import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult, requireParams } from './helpers';

/**
 * send_alert — 向运营者推送高优先级告警
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "send_alert",
 *     "params": {
 *       "alert_type": "price_drop",
 *       "message": "XX联名保温杯闲鱼均价已跌破300元, 建议清仓",
 *       "channel": "webhook"
 *     }
 *   }
 */
export const SendAlertExecutor: ActionExecutor = {
  actionType: 'send_alert',
  category: 'notification',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['alert_type', 'message', 'channel']);
    if (err) return successResult({ error: err });

    const alertType: string = params.alert_type;
    const message: string = params.message;
    const channel: string = params.channel; // email / sms / webhook / log

    ctx.logger('info', `Sending alert`, { type: alertType, channel });

    const sendResult = await ctx.notificationService.sendAlert(
      alertType,
      message,
      channel
    );

    return successResult({
      alert_type: alertType,
      channel,
      message,
      sent: sendResult.sent,
      detail: sendResult.detail,
      sent_at: new Date().toISOString(),
      result_message: sendResult.sent
        ? `告警已通过${channel}发送: ${alertType}`
        : `告警发送失败: ${sendResult.detail}`,
    });
  },
};
