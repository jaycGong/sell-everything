import dotenv from 'dotenv';

dotenv.config();

/**
 * 全局配置 — 从环境变量读取
 */
export const config = {
  port: parseInt(process.env.PORT || '3100', 10),

  db: {
    host: process.env.DB_HOST || 'localhost',
    port: parseInt(process.env.DB_PORT || '5432', 10),
    name: process.env.DB_NAME || 'trading_actions',
    user: process.env.DB_USER || 'postgres',
    password: process.env.DB_PASSWORD || 'postgres123',
  },

  ai: {
    apiKey: process.env.AI_API_KEY || '',
    baseUrl: process.env.AI_BASE_URL || 'https://api.openai.com/v1',
    model: process.env.AI_MODEL || 'gpt-4o-mini',
  },

  alert: {
    emailTo: process.env.ALERT_EMAIL_TO || 'operator@example.com',
    webhookUrl: process.env.ALERT_WEBHOOK_URL || '',
  },

  logLevel: process.env.LOG_LEVEL || 'info',
};

/** 构建数据库连接字符串 */
export const dbConnectionString = `postgresql://${config.db.user}:${config.db.password}@${config.db.host}:${config.db.port}/${config.db.name}`;
