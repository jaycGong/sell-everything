import type { ActionExecutor, ActionResult, ActionContext } from '../../types';
import { successResult } from './helpers';

/**
 * daily_report — 生成每日运营报告
 *
 * 汇总当天所有动作执行情况、监控结果、商品状态等,
 * 并结合 AI 生成摘要和建议。
 *
 * 策略匹配器调用示例:
 *   POST /api/actions/execute
 *   {
 *     "action_type": "daily_report",
 *     "params": {
 *       "report_date": "2026-08-02",
 *       "metrics": { "revenue": 3500, "orders": 12 }
 *     }
 *   }
 */
export const DailyReportExecutor: ActionExecutor = {
  actionType: 'daily_report',
  category: 'notification',

  async execute(params: Record<string, any>, ctx: ActionContext): Promise<ActionResult> {
    const reportDate: string = params.report_date || new Date().toISOString().split('T')[0];
    const customMetrics = params.metrics || {};

    // ── 汇总数据库数据 ──

    // 1. 当日动作执行统计
    const actionStats = await ctx.query(
      `SELECT action_type, status, COUNT(*) as count
       FROM action_logs
       WHERE created_at::date = $1::date
       GROUP BY action_type, status
       ORDER BY action_type`,
      [reportDate]
    );

    // 2. 当日监控任务统计
    const monitorStats = await ctx.query(
      `SELECT
         COUNT(*) FILTER (WHERE status = 'active') as active_monitors,
         COUNT(*) FILTER (WHERE status = 'stopped') as stopped_monitors,
         COUNT(*) as total_monitors
       FROM monitor_tasks
       WHERE created_at::date = $1::date`,
      [reportDate]
    );

    // 3. 当日告警统计
    const alertStats = await ctx.query(
      `SELECT alert_type, COUNT(*) as count
       FROM alerts
       WHERE sent_at::date = $1::date
       GROUP BY alert_type
       ORDER BY count DESC`,
      [reportDate]
    );

    // 4. 商品上架统计
    const listingStats = await ctx.query(
      `SELECT
         COUNT(*) FILTER (WHERE status = 'active') as active_listings,
         COUNT(*) FILTER (WHERE status = 'delisted') as delisted,
         COUNT(*) FILTER (WHERE status = 'sold') as sold,
         COALESCE(SUM(price), 0) as total_listing_value
       FROM listings
       WHERE created_at::date = $1::date`,
      [reportDate]
    );

    // 5. 内容生成统计
    const contentStats = await ctx.query(
      `SELECT
         COUNT(*) as total_generated,
         COUNT(*) FILTER (WHERE status = 'published') as published,
         COUNT(*) FILTER (WHERE status = 'draft') as drafts
       FROM content_drafts
       WHERE created_at::date = $1::date`,
      [reportDate]
    );

    // 组装报告指标
    const metrics = {
      report_date: reportDate,
      actions: actionStats.rows,
      monitors: monitorStats.rows[0] || { active_monitors: 0, total_monitors: 0 },
      alerts: alertStats.rows,
      listings: listingStats.rows[0] || { active_listings: 0, total_listing_value: 0 },
      content: contentStats.rows[0] || { total_generated: 0, published: 0 },
      custom: customMetrics,
      generated_at: new Date().toISOString(),
    };

    // ── AI 生成报告摘要 ──
    const summaryInput = JSON.stringify(metrics, null, 2);
    const aiSummary = await ctx.aiService.summarize(
      `以下是 ${reportDate} 的运营数据, 请生成一份简洁的中文日报摘要, 突出关键数据、异常情况和行动建议:\n\n${summaryInput}`,
      500
    );

    // ── 写入 daily_reports 表 ──
    const reportResult = await ctx.query(
      `INSERT INTO daily_reports (report_date, metrics, ai_summary, raw_data)
       VALUES ($1, $2, $3, $4)
       ON CONFLICT (report_date) DO UPDATE
       SET metrics = $2, ai_summary = $3, raw_data = $4
       RETURNING id, report_date`,
      [reportDate, JSON.stringify(metrics), aiSummary, JSON.stringify(metrics)]
    );

    const report = reportResult.rows[0];

    ctx.logger('info', `Daily report generated`, { report_date: reportDate, report_id: report.id });

    return successResult({
      report_id: report.id,
      report_date: reportDate,
      metrics,
      ai_summary: aiSummary,
      message: `${reportDate} 日报已生成`,
    });
  },
};
