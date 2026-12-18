import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult, requireParams } from './helpers';

/**
 * publish_content — 发布内容到指定平台
 *
 * 将已生成的内容发布到目标平台，支持定时发布。
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "publish_content",
 *     "params": {
 *       "content_id": "uuid-here",
 *       "platform": "xiaohongshu",
 *       "schedule_time": "2026-08-03T10:00:00Z"
 *     }
 *   }
 */
export const PublishContentExecutor: ActionExecutor = {
  actionType: 'publish_content',
  category: 'content_op',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['content_id', 'platform']);
    if (err) return successResult({ error: err });

    const contentId: string = params.content_id;
    const platform: string = params.platform;
    const scheduleTime: string | undefined = params.schedule_time;

    // 查询内容草稿
    const draftResult = await ctx.query(
      'SELECT id, content_type, prompt, generated_content, style, status FROM content_drafts WHERE id = $1',
      [contentId]
    );

    if (draftResult.rowCount === 0) {
      return successResult({ error: `Content not found: ${contentId}` });
    }

    const draft = draftResult.rows[0];

    // 检查是否已发布
    if (draft.status === 'published') {
      return successResult({
        content_id: contentId,
        status: 'already_published',
        message: '内容已经发布过',
      });
    }

    // 模拟发布到平台 (真实环境调用平台 API)
    const publishUrl = `https://${platform}.example.com/post/${contentId.substring(0, 8)}`;
    const isScheduled = scheduleTime && new Date(scheduleTime) > new Date();

    // 更新内容状态
    await ctx.query(
      `UPDATE content_drafts
       SET status = 'published', published_at = $1, published_platform = $2
       WHERE id = $3`,
      [isScheduled ? scheduleTime : new Date().toISOString(), platform, contentId]
    );

    ctx.logger('info', `Content ${isScheduled ? 'scheduled' : 'published'}`, {
      content_id: contentId, platform, schedule_time: scheduleTime
    });

    return successResult({
      content_id: contentId,
      platform,
      content_type: draft.content_type,
      published: !isScheduled,
      scheduled: isScheduled,
      schedule_time: scheduleTime || null,
      publish_url: publishUrl,
      message: isScheduled
        ? `内容已定时发布到${platform}, 时间: ${scheduleTime}`
        : `内容已发布到${platform}`,
    });
  },
};
