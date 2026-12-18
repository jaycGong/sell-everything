import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult, requireParams } from './helpers';

/**
 * generate_content — AI 生成图文/视频内容
 *
 * 调用 AI API 生成营销文案、产品描述、社交媒体内容等。
 * 生成的内容存入 content_drafts 表，等待审核或直接发布。
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "generate_content",
 *     "params": {
 *       "prompt": "为一款联名保温杯写一篇小红书种草笔记，强调限量、正品、高颜值",
 *       "content_type": "text",
 *       "style": "种草风",
 *       "length": "中"
 *     }
 *   }
 */
export const GenerateContentExecutor: ActionExecutor = {
  actionType: 'generate_content',
  category: 'content_op',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['prompt', 'content_type']);
    if (err) return successResult({ error: err });

    const prompt: string = params.prompt;
    const contentType: string = params.content_type; // text / image / video
    const style: string = params.style || '通用';
    const length: string = params.length || '中';

    // 调用 AI 服务生成内容
    ctx.logger('info', `Generating ${contentType} content`, { prompt_length: prompt.length, style });

    const generatedText = await ctx.aiService.generateText(prompt, { style, length });

    // 存入 content_drafts 表
    const result = await ctx.query(
      `INSERT INTO content_drafts (content_type, prompt, style, generated_content, metadata, status)
       VALUES ($1, $2, $3, $4, $5, 'draft')
       RETURNING id, status, created_at`,
      [
        contentType,
        prompt,
        style,
        generatedText,
        JSON.stringify({ length, model: 'configured', generated_at: new Date().toISOString() }),
      ]
    );

    const draft = result.rows[0];

    ctx.logger('info', `Content generated`, {
      draft_id: draft.id, type: contentType, content_length: generatedText.length
    });

    return successResult({
      content_id: draft.id,
      content_type: contentType,
      style,
      generated_content: generatedText,
      status: draft.status,
      created_at: draft.created_at,
      message: `AI内容已生成 (${contentType}, 风格: ${style}), 共 ${generatedText.length} 字`,
    });
  },
};
