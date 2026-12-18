import axios from 'axios';
import { config } from '../config';
import { logger } from '../utils/logger';
import { query } from '../db';
import type { INotificationService } from '../types';

/**
 * 通知服务 — 支持邮件、短信、Webhook、日志四种渠道
 * 当前实现: 日志输出 + Webhook (如有配置)
 */
export class NotificationService implements INotificationService {
  /**
   * 发送告警通知
   * @param alertType 告警类型 (price_drop, stock_out, hot_event, ...)
   * @param message 告警消息
   * @param channel 渠道: email / sms / webhook / log
   */
  async sendAlert(
    alertType: string,
    message: string,
    channel: string
  ): Promise<{ sent: boolean; detail: string }> {
    // 写入数据库
    await query(
      `INSERT INTO alerts (alert_type, message, channel, status, metadata)
       VALUES ($1, $2, $3, 'sent', $4)`,
      [
        alertType,
        message,
        channel,
        JSON.stringify({ recipient: config.alert.emailTo, timestamp: new Date().toISOString() }),
      ]
    );

    switch (channel) {
      case 'webhook':
        return this.sendWebhook(alertType, message);

      case 'email':
        // 实际项目中接入 SMTP / SendGrid 等
        logger.info(`[EMAIL ALERT] To: ${config.alert.emailTo} | Type: ${alertType} | Message: ${message}`);
        return { sent: true, detail: `Email logged (SMTP not configured, would send to ${config.alert.emailTo})` };

      case 'sms':
        // 实际项目中接入阿里云短信 / Twilio 等
        logger.info(`[SMS ALERT] Type: ${alertType} | Message: ${message}`);
        return { sent: true, detail: 'SMS logged (SMS provider not configured)' };

      case 'log':
      default:
        logger.warn(`[ALERT] Type: ${alertType} | Message: ${message}`);
        return { sent: true, detail: 'Alert logged to console' };
    }
  }

  /** Webhook 推送 (如 Slack / 企业微信 / 钉钉) */
  private async sendWebhook(
    alertType: string,
    message: string
  ): Promise<{ sent: boolean; detail: string }> {
    if (!config.alert.webhookUrl) {
      logger.warn('Webhook URL not configured, alert logged only');
      return { sent: false, detail: 'Webhook URL not configured' };
    }

    try {
      await axios.post(config.alert.webhookUrl, {
        text: `🚨 [${alertType}] ${message}`,
        alert_type: alertType,
        timestamp: new Date().toISOString(),
      }, { timeout: 5000 });

      logger.info('Webhook alert sent', { alertType });
      return { sent: true, detail: 'Webhook delivered' };
    } catch (err: any) {
      logger.error('Webhook send failed', { error: err.message });
      return { sent: false, detail: `Webhook failed: ${err.message}` };
    }
  }
}

/** 单例 */
export const notificationService = new NotificationService();
