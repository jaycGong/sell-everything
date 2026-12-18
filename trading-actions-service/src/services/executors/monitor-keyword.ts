import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { pendingResult, requireParams } from './helpers';

/**
 * monitor_keyword — 监控平台关键词搜索结果
 *
 * 定时搜索指定平台的关键词，追踪搜索结果数量、新帖数、热度变化。
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "monitor_keyword",
 *     "params": {
 *       "keyword": "求推荐 保温杯",
 *       "platform": "xiaohongshu",
 *       "search_interval": 600,
 *       "exclude_keywords": ["广告", "直播"]
 *     }
 *   }
 */
export const MonitorKeywordExecutor: ActionExecutor = {
  actionType: 'monitor_keyword',
  category: 'info_collect',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['keyword', 'platform']);
    if (err) return pendingResult({ error: err });

    const keyword: string = params.keyword;
    const platform: string = params.platform;
    const searchInterval: number = params.search_interval || 600;
    const excludeKeywords: string[] = params.exclude_keywords || [];

    // 模拟首次搜索结果
    const searchResult = {
      keyword,
      platform,
      total_results: Math.floor(Math.random() * 5000) + 100,
      new_posts_24h: Math.floor(Math.random() * 200) + 5,
      avg_engagement: Math.floor(Math.random() * 5000) + 50,
      top_posts: [
        { title: `关于「${keyword}」的最新讨论`, likes: Math.floor(Math.random() * 10000), platform },
      ],
      searched_at: new Date().toISOString(),
    };

    ctx.logger('info', `Keyword search executed`, { keyword, platform, results: searchResult.total_results });

    // 声量异常检测
    let alertTriggered = false;
    if (searchResult.new_posts_24h > 100) {
      await ctx.notificationService.sendAlert(
        'keyword_surge',
        `关键词声量飙升! 「${keyword}」在${platform}上24小时新增 ${searchResult.new_posts_24h} 条内容`,
        'log'
      );
      alertTriggered = true;
    }

    // 创建监控任务
    const result = await ctx.query(
      `INSERT INTO monitor_tasks (monitor_type, target_url, platform, params, status, check_interval, last_check_at, last_result, next_check_at)
       VALUES ('keyword', NULL, $1, $2, 'active', $3, NOW(), $4, NOW() + ($3::int * interval '1 second'))
       RETURNING id, status, next_check_at`,
      [
        platform,
        JSON.stringify({ keyword, exclude_keywords: excludeKeywords }),
        searchInterval,
        JSON.stringify(searchResult),
      ]
    );

    const task = result.rows[0];

    await ctx.query(
      `INSERT INTO monitor_results (monitor_task_id, result_data) VALUES ($1, $2)`,
      [task.id, JSON.stringify(searchResult)]
    );

    return pendingResult({
      task_id: task.id,
      monitor_type: 'keyword',
      status: task.status,
      next_check_at: task.next_check_at,
      initial_search: searchResult,
      alert_triggered: alertTriggered,
      message: `关键词监控任务已创建, 间隔 ${searchInterval}秒, 首次搜索结果 ${searchResult.total_results} 条`,
    });
  },
};
