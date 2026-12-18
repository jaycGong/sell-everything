import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult, requireParams } from './helpers';

/**
 * fetch_social_trend — 获取社交媒体话题热度
 *
 * 一次性查询指定话题在社交媒体上的热度数据。
 * 与 monitor 系列不同，此动作为即时查询，非持续监控。
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "fetch_social_trend",
 *     "params": {
 *       "topic": "XX联名保温杯",
 *       "source": "twitter",
 *       "time_range": "24h"
 *     }
 *   }
 */
export const FetchSocialTrendExecutor: ActionExecutor = {
  actionType: 'fetch_social_trend',
  category: 'info_collect',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const err = requireParams(params, ['topic', 'source']);
    if (err) return successResult({ error: err });

    const topic: string = params.topic;
    const source: string = params.source; // twitter / reddit / weibo / douyin
    const timeRange: string = params.time_range || '24h';

    // 模拟获取社交媒体热度数据
    // 真实环境: 调用 Twitter API v2 / Reddit PRAW / 微博开放平台
    const trendData = {
      topic,
      source,
      time_range: timeRange,
      mentions: Math.floor(Math.random() * 50000) + 100,
      unique_authors: Math.floor(Math.random() * 10000) + 50,
      engagement_total: Math.floor(Math.random() * 500000) + 1000,
      sentiment: {
        positive: Math.floor(Math.random() * 60) + 20,
        neutral: Math.floor(Math.random() * 30) + 10,
        negative: Math.floor(Math.random() * 20) + 5,
      },
      top_hashtags: [`#${topic.replace(/\s/g, '')}`, '#好物推荐', '#种草'],
      trend_direction: ['rising', 'stable', 'declining'][Math.floor(Math.random() * 3)],
      peak_hour: `${Math.floor(Math.random() * 24)}:00`,
      fetched_at: new Date().toISOString(),
    };

    ctx.logger('info', `Social trend fetched`, {
      topic, source, mentions: trendData.mentions,
    });

    // 记录到监控结果 (复用表)
    await ctx.query(
      `INSERT INTO monitor_results (monitor_task_id, result_data)
       VALUES (NULL, $1)`,
      [JSON.stringify({ action: 'fetch_social_trend', ...trendData })]
    );

    // 热度异常告警
    let alertTriggered = false;
    if (trendData.mentions > 10000) {
      await ctx.notificationService.sendAlert(
        'hot_topic',
        `话题热度爆发! 「${topic}」在${source}上${timeRange}内提及 ${trendData.mentions} 次, 趋势: ${trendData.trend_direction}`,
        'log'
      );
      alertTriggered = true;
    }

    return successResult({
      ...trendData,
      alert_triggered: alertTriggered,
    });
  },
};
