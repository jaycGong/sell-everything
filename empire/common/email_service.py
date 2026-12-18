"""邮件发送服务 — 基于SMTP SSL（阿里云企业邮箱）"""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr

from config.settings import settings

log = logging.getLogger("empire.email")


class EmailService:
    """SMTP邮件发送服务"""

    def __init__(self) -> None:
        self.smtp_host = settings.smtp_host
        self.smtp_port = settings.smtp_port
        self.smtp_user = settings.smtp_user
        self.smtp_password = settings.smtp_password
        self.from_name = settings.smtp_from_name
        self.use_ssl = settings.smtp_use_ssl

    @property
    def available(self) -> bool:
        """是否配置了SMTP"""
        return bool(self.smtp_host and self.smtp_user and self.smtp_password)

    def send(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str = "",
    ) -> bool:
        """发送邮件

        Args:
            to_email: 收件人邮箱
            subject: 邮件主题
            html_body: HTML格式正文
            text_body: 纯文本正文（可选，用于不支持HTML的客户端）

        Returns:
            是否发送成功
        """
        if not self.available:
            log.warning("SMTP未配置，跳过邮件发送: %s", subject)
            return False

        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = formataddr((self.from_name, self.smtp_user))
            msg["To"] = to_email

            # 纯文本版本
            if text_body:
                part1 = MIMEText(text_body, "plain", "utf-8")
                msg.attach(part1)

            # HTML版本
            part2 = MIMEText(html_body, "html", "utf-8")
            msg.attach(part2)

            context = ssl.create_default_context()

            if self.use_ssl:
                # SSL 模式（端口465）
                with smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, context=context, timeout=30) as server:
                    server.login(self.smtp_user, self.smtp_password)
                    server.sendmail(self.smtp_user, [to_email], msg.as_string())
            else:
                # STARTTLS 模式（端口587）
                with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=30) as server:
                    server.ehlo()
                    server.starttls(context=context)
                    server.ehlo()
                    server.login(self.smtp_user, self.smtp_password)
                    server.sendmail(self.smtp_user, [to_email], msg.as_string())

            log.info("邮件发送成功: %s -> %s", subject, to_email)
            return True

        except Exception as e:
            log.error("邮件发送失败 [%s -> %s]: %s", subject, to_email, e)
            return False


# 支付成功邮件模板
def build_payment_success_email(
    order_id: int,
    product_name: str,
    amount_yuan: float,
    download_link: str,
    customer_email: str,
) -> tuple[str, str]:
    """构建支付成功邮件（HTML + 纯文本）

    Returns:
        (subject, html_body, text_body)
    """
    subject = f"【数字工具商店】您的订单 #{order_id} 支付成功，立即下载"

    html_body = f"""
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #f5f7fa; margin: 0; padding: 30px 0; color: #333; }}
    .container {{ max-width: 560px; margin: 0 auto; background: #fff; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 20px rgba(0,0,0,.08); }}
    .header {{ background: linear-gradient(135deg, #6366f1, #a855f7); padding: 28px 32px; color: #fff; }}
    .header h1 {{ margin: 0; font-size: 22px; font-weight: 700; }}
    .header p {{ margin: 6px 0 0; opacity: .9; font-size: 13px; }}
    .body {{ padding: 28px 32px; }}
    .product-card {{ background: #f8fafc; border-radius: 10px; padding: 16px; margin-bottom: 20px; }}
    .product-name {{ font-size: 16px; font-weight: 600; color: #1e293b; margin-bottom: 8px; }}
    .product-amount {{ font-size: 24px; font-weight: 700; color: #10b981; }}
    .info-row {{ display: flex; justify-content: space-between; padding: 10px 0; border-bottom: 1px solid #f1f5f9; font-size: 14px; }}
    .info-row:last-child {{ border-bottom: none; }}
    .info-label {{ color: #64748b; }}
    .info-value {{ color: #1e293b; font-weight: 500; }}
    .download-btn {{ display: block; width: 100%; padding: 14px; background: linear-gradient(135deg, #6366f1, #a855f7); color: #fff !important; text-align: center; text-decoration: none; border-radius: 10px; font-size: 15px; font-weight: 600; margin: 20px 0; }}
    .tips {{ background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 8px; padding: 14px; font-size: 12px; color: #0369a1; line-height: 1.8; }}
    .tips strong {{ color: #0284c7; }}
    .footer {{ padding: 20px 32px; background: #f8fafc; text-align: center; font-size: 12px; color: #94a3b8; }}
    .footer a {{ color: #6366f1; text-decoration: none; }}
</style>
</head>
<body>
<div class="container">
    <div class="header">
        <h1>⚡ 支付成功</h1>
        <p>感谢您的购买，您的数字产品已准备就绪</p>
    </div>
    <div class="body">
        <div class="product-card">
            <div class="product-name">{product_name}</div>
            <div class="product-amount">¥{amount_yuan:.2f}</div>
        </div>
        <div class="info-row">
            <span class="info-label">订单编号</span>
            <span class="info-value">#{order_id}</span>
        </div>
        <div class="info-row">
            <span class="info-label">支付状态</span>
            <span class="info-value" style="color: #10b981;">已支付</span>
        </div>
        <div class="info-row">
            <span class="info-label">收货邮箱</span>
            <span class="info-value">{customer_email}</span>
        </div>

        <a href="{download_link}" class="download-btn">📥 立即下载产品</a>

        <div class="tips">
            <strong>温馨提示：</strong><br>
            • 下载链接有效期 72 小时，请尽快保存文件<br>
            • 如遇下载问题，请回复本邮件联系客服<br>
            • 本邮件由系统自动发送，请勿直接回复
        </div>
    </div>
    <div class="footer">
        © 2026 数字工具商店 · <a href="https://www.yrmt.top">www.yrmt.top</a>
    </div>
</div>
</body>
</html>
"""

    text_body = f"""
支付成功！您的订单 #{order_id} 已确认支付。

商品：{product_name}
金额：¥{amount_yuan:.2f}
订单号：{order_id}

下载链接：{download_link}

（下载链接有效期72小时，请尽快保存）

—— 数字工具商店
"""

    return subject, html_body, text_body


# Singleton
email_service = EmailService()
