import type { ActionExecutor } from '../../types';

// ── 信息采集类 ──
import { MonitorPriceExecutor } from './monitor-price';
import { MonitorStockExecutor } from './monitor-stock';
import { MonitorKeywordExecutor } from './monitor-keyword';
import { FetchSocialTrendExecutor } from './fetch-social-trend';

// ── 商品操作类 ──
import { CreateListingExecutor } from './create-listing';
import { UpdatePriceExecutor } from './update-price';
import { DelistExecutor } from './delist';
import { AutoOrderExecutor } from './auto-order';

// ── 内容操作类 ──
import { GenerateContentExecutor } from './generate-content';
import { PublishContentExecutor } from './publish-content';
import { AutoReplyExecutor } from './auto-reply';

// ── 通知操作类 ──
import { SendAlertExecutor } from './send-alert';
import { DailyReportExecutor } from './daily-report';

/**
 * 执行器注册表 — 所有动作执行器的映射
 * 新增动作只需在此注册即可
 */
export const executorRegistry: Map<string, ActionExecutor> = new Map();

const allExecutors: ActionExecutor[] = [
  // info_collect
  MonitorPriceExecutor,
  MonitorStockExecutor,
  MonitorKeywordExecutor,
  FetchSocialTrendExecutor,
  // product_op
  CreateListingExecutor,
  UpdatePriceExecutor,
  DelistExecutor,
  AutoOrderExecutor,
  // content_op
  GenerateContentExecutor,
  PublishContentExecutor,
  AutoReplyExecutor,
  // notification
  SendAlertExecutor,
  DailyReportExecutor,
];

for (const executor of allExecutors) {
  executorRegistry.set(executor.actionType, executor);
}

/** 获取所有已注册的动作类型 */
export function getRegisteredActions(): Array<{
  action_type: string;
  category: string;
}> {
  return Array.from(executorRegistry.values()).map(e => ({
    action_type: e.actionType,
    category: e.category,
  }));
}
