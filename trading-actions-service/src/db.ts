import { Pool, PoolClient, QueryResult, QueryResultRow } from 'pg';
import { config } from './config';

/**
 * PostgreSQL 连接池
 * - max: 最大连接数
 * - idleTimeoutMillis: 空闲连接超时
 */
export const pool = new Pool({
  host: config.db.host,
  port: config.db.port,
  database: config.db.name,
  user: config.db.user,
  password: config.db.password,
  max: 20,
  idleTimeoutMillis: 30000,
  connectionTimeoutMillis: 5000,
});

/** 便捷查询函数 */
export async function query<T extends QueryResultRow = QueryResultRow>(
  text: string,
  params?: unknown[]
): Promise<QueryResult<T>> {
  const start = Date.now();
  const result = await pool.query<T>(text, params);
  const duration = Date.now() - start;
  if (duration > 200) {
    console.warn(`[DB] Slow query (${duration}ms):`, text.substring(0, 80));
  }
  return result;
}

/** 获取事务客户端 */
export async function getClient(): Promise<PoolClient> {
  return pool.connect();
}

/** 测试数据库连接 */
export async function testConnection(): Promise<boolean> {
  try {
    const res = await query('SELECT NOW() as now');
    console.log('[DB] Connected at:', res.rows[0].now);
    return true;
  } catch (err) {
    console.error('[DB] Connection failed:', err);
    return false;
  }
}
