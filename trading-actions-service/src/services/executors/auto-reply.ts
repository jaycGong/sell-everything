import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult, requireParams } from './helpers';

/**
 * auto_reply — 自动回复私信/评论
 *
 * 支持两种回复模式:
 * - template: 使用预设模板回复
 * - ai: 调用 AI 生成个性化回复
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "auto_reply",
 *     "params": {
 *       "target_id": "comment_12345",
 *       "platform": "xianyu",
 *       "reply_mode": "ai",
 *       "message": "请问这个还有吗？"
 *     }
 *   }
 */
export const AutoReplyExecutor: ActionExecutor = {
  actionType: 'auto_reply',
  category: 'content_op',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['target_id', 'platform', 'message']);
    if (err) return successResult({ error: err });

    const targetId: string = params.target_id;
    const platform: string = params.platform;
    const replyMode: string = params.reply_mode || 'template'; // template / ai
    const message: string = params.message;

    let replyContent: string;

    if (replyMode === 'ai') {
      // AI 生成个性化回复
      const prompt = `你是${platform}上的卖家, 收到买家消息: "${message}", 请生成一个友好、专业的回复, 不要太长, 50字以内。`;
      replyContent = await ctx.aiService.generateText(prompt, { style: '友好专业', length: '短' });
    } else {
      // 模板回复: 查找匹配的模板
      const templateResult = await ctx.query(
        `SELECT content FROM reply_templates
         WHERE is_active = true
         AND ($1 ILIKE ANY(SELECT elem::text FROM jsonb_array_elements_text(trigger_keywords) AS elem)
              OR trigger_keywords = '[]'::jsonb)
         ORDER BY created_at DESC LIMIT 1`,
        [message]
      );

      if (templateResult.rowCount && templateResult.rowCount > 0) {
        replyContent = templateResult.rows[0].content;
      } else {
        // 默认模板
        replyContent = '您好，感谢您的咨询！商品均为正品，支持验货。有问题随时联系我~';
      }
    }

    ctx.logger('info', `Auto reply sent`, {
      target_id: targetId, platform, mode: replyMode, reply_length: replyContent.length
    });

    return successResult({
      target_id: targetId,
      platform,
      reply_mode: replyMode,
      original_message: message,
      reply_content: replyContent,
      sent_at: new Date().toISOString(),
      message: `已${replyMode === 'ai' ? 'AI生成' : '模板'}回复${platform}消息`,
    });
  },
};
