import { readFileSync, readdirSync } from 'fs';
import { join } from 'path';
import { pool, query } from './db';
import { logger } from './utils/logger';

/**
 * 数据库迁移 — 按序执行 migrations 目录下的 .sql 文件
 */
export async function runMigrations(): Promise<void> {
  const migrationsDir = join(__dirname, 'migrations');

  let files: string[];
  try {
    files = readdirSync(migrationsDir)
      .filter(f => f.endsWith('.sql'))
      .sort();
  } catch {
    // Docker 环境下 migrations 可能在 /app/migrations
    const altDir = join(process.cwd(), 'migrations');
    try {
      files = readdirSync(altDir).filter(f => f.endsWith('.sql')).sort();
    } catch {
      logger.error('No migrations directory found');
      return;
    }
  }

  // 确保 schema_migrations 表存在
  await query(`
    CREATE TABLE IF NOT EXISTS schema_migrations (
      filename  VARCHAR(255) PRIMARY KEY,
      applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
  `);

  for (const file of files) {
    const applied = await query(
      'SELECT 1 FROM schema_migrations WHERE filename = $1',
      [file]
    );
    if (applied.rowCount && applied.rowCount > 0) {
      logger.info(`Migration skipped (already applied): ${file}`);
      continue;
    }

    logger.info(`Running migration: ${file}`);
    const dir = readdirSync(join(__dirname, 'migrations')).includes(file)
      ? join(__dirname, 'migrations')
      : join(process.cwd(), 'migrations');
    const sql = readFileSync(join(dir, file), 'utf-8');

    await pool.query(sql);
    await query('INSERT INTO schema_migrations (filename) VALUES ($1)', [file]);
    logger.info(`Migration completed: ${file}`);
  }

  logger.info('All migrations applied successfully');
}

// 直接运行时执行迁移
if (require.main === module) {
  runMigrations()
    .then(() => {
      logger.info('Migration process finished');
      process.exit(0);
    })
    .catch(err => {
      logger.error('Migration failed', { error: err.message });
      process.exit(1);
    });
}
