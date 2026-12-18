import { v4 as uuidv4 } from 'uuid';
import type { ActionResult } from '../../types';

/** 构造成功响应 */
export function successResult(result: Record<string, any>): ActionResult {
  return {
    action_id: uuidv4(),
    status: 'success',
    result,
    timestamp: new Date().toISOString(),
  };
}

/** 构造失败响应 */
export function failedResult(error: string, result?: Record<string, any>): ActionResult {
  return {
    action_id: uuidv4(),
    status: 'failed',
    result: result || {},
    timestamp: new Date().toISOString(),
    error,
  };
}

/** 构造异步任务响应 (pending) */
export function pendingResult(result: Record<string, any>): ActionResult {
  return {
    action_id: uuidv4(),
    status: 'pending',
    result,
    timestamp: new Date().toISOString(),
  };
}

/** 参数校验: 检查必填字段 */
export function requireParams(params: Record<string, any>, fields: string[]): string | null {
  for (const f of fields) {
    if (params[f] === undefined || params[f] === null || params[f] === '') {
      return `Missing required parameter: ${f}`;
    }
  }
  return null;
}

/**
 * 模拟价格抓取 (真实环境对接各平台 API/爬虫)
 * 返回一个模拟价格
 */
export function mockFetchPrice(url: string): { price: number; currency: string; available: boolean } {
  // 基于URL hash 生成稳定的模拟价格
  let hash = 0;
  for (let i = 0; i < url.length; i++) {
    hash = ((hash << 5) - hash) + url.charCodeAt(i);
    hash |= 0;
  }
  const basePrice = Math.abs(hash % 5000) + 50;
  return {
    price: basePrice,
    currency: 'CNY',
    available: Math.random() > 0.1,
  };
}

/**
 * 模拟库存查询
 */
export function mockFetchStock(sku: string): { inStock: boolean; quantity: number } {
  return {
    inStock: Math.random() > 0.2,
    quantity: Math.floor(Math.random() * 100),
  };
}
