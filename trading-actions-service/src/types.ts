/**
 * ═══════════════════════════════════════════════════════════
 *  核心类型定义
 * ═══════════════════════════════════════════════════════════
 */

/** 动作分类 */
export type ActionCategory =
  | 'info_collect'    // 信息采集类
  | 'product_op'      // 商品操作类
  | 'content_op'      // 内容操作类
  | 'notification';   // 通知操作类

/** 动作状态 */
export type ActionStatus = 'pending' | 'running' | 'success' | 'failed';

/** 标准化动作执行结果 */
export interface ActionResult {
  action_id: string;
  status: ActionStatus;
  result: Record<string, any>;
  timestamp: string;
  error?: string;
}

/** 动作参数 (灵活键值对) */
export interface ActionParams {
  [key: string]: any;
}

/** 数据库查询函数类型 */
export type QueryFn = (text: string, params?: unknown[]) => Promise<{ rows: Record<string, any>[]; rowCount: number }>;

/** 动作执行上下文 — 传递给每个执行器 */
export interface ActionContext {
  /** 数据库查询函数 */
  query: QueryFn;
  /** AI 服务 */
  aiService: IAIService;
  /** 通知服务 */
  notificationService: INotificationService;
  /** 日志函数 */
  logger: (level: string, message: string, meta?: any) => void;
}

/** AI 服务接口 */
export interface IAIService {
  /** 文本生成 */
  generateText(prompt: string, options?: { style?: string; length?: string }): Promise<string>;
  /** 摘要生成 */
  summarize(text: string, maxTokens?: number): Promise<string>;
}

/** 通知服务接口 */
export interface INotificationService {
  /** 发送告警 */
  sendAlert(alertType: string, message: string, channel: string): Promise<{ sent: boolean; detail: string }>;
}

/** 动作执行器接口 — 每个动作实现此接口 */
export interface ActionExecutor {
  /** 动作标识 (如 monitor_price) */
  readonly actionType: string;
  /** 动作分类 */
  readonly category: ActionCategory;
  /** 执行动作 */
  execute(params: ActionParams, ctx: ActionContext): Promise<ActionResult>;
}

/** 统一执行入口的请求体 */
export interface ExecuteActionRequest {
  /** 动作标识 (如 monitor_price, create_listing) */
  action_type: string;
  /** 动作参数 */
  params: ActionParams;
}

/** 监控任务行 */
export interface MonitorTaskRow {
  id: string;
  action_log_id: string | null;
  monitor_type: string;
  target_url: string | null;
  platform: string | null;
  params: Record<string, any>;
  status: string;
  check_interval: number;
  last_check_at: string | null;
  last_result: Record<string, any> | null;
  next_check_at: string | null;
  created_at: string;
  updated_at: string;
}
