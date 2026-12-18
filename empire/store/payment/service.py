"""支付服务 — 统一封装连连支付（微信/支付宝/银行卡均走连连）"""
from __future__ import annotations

import logging
from typing import Literal

from config.settings import settings
from empire.store.payment.lianlian import LianLianPay, LianLianPayError

log = logging.getLogger(__name__)

PayMethod = Literal["lianlian", "wechat", "alipay"]

# 内部支付方式 → 连连 payment_method 枚举值
# 文档：https://doc.lianlianpay.com/globalpay/338582m0
# 沙箱环境：wechat_pay 确认可用；inter_credit_card / alipay_cn 需确认开通
# 银行卡按钮用聚合收银台模式（不传 payment_method），页面自带三个切换Tab
_LL_PAYMENT_METHOD_MAP: dict[str, str] = {
    "lianlian": "",                    # 银行卡 → 聚合收银台（展示所有可用方式含Visa/Master）
    "wechat": "wechat_pay",            # 微信支付
    "alipay": "alipay_cn",             # 支付宝
}


class PaymentService:
    """统一支付服务（全部走连连聚合支付）"""

    def __init__(self, lianlian: LianLianPay | None = None):
        self.lianlian = lianlian

    @property
    def available(self) -> bool:
        """连连支付是否可用"""
        return bool(self.lianlian and self.lianlian.available)

    @property
    def available_methods(self) -> list[str]:
        """返回可用的支付方式（前端展示用）

        只要连连可用，三种方式都显示（实际在连连收银台完成支付）。
        """
        if self.available:
            return ["lianlian", "wechat", "alipay"]
        return []

    @property
    def primary_method(self) -> str:
        """主支付方式"""
        return "lianlian" if self.available else "mock"

    # ------------------------------------------------------------ 创单
    def create_payment(
        self,
        method: PayMethod,
        order_no: str,
        amount_fen: int,
        subject: str,
        info_order: str = "",
    ) -> dict:
        """创建支付订单，全部走连连托管收银台

        Args:
            method: 支付方式 lianlian / wechat / alipay
            order_no: 商户订单号
            amount_fen: 金额，单位分
            subject: 商品标题
            info_order: 透传字段

        Returns:
            {method, payment_url, merchant_transaction_id, amount_yuan, raw}
        """
        if not self.lianlian or not self.lianlian.available:
            raise LianLianPayError("连连支付未配置")

        if method not in ("lianlian", "wechat", "alipay"):
            raise ValueError(f"不支持的支付方式: {method}")

        amount_yuan = amount_fen / 100.0
        ll_method = _LL_PAYMENT_METHOD_MAP.get(method, "")
        actual_method = method  # 实际使用的支付方式（降级后会变化）

        try:
            result = self.lianlian.create_order(
                merchant_transaction_id=order_no,
                amount=amount_yuan,
                product_name=subject,
                info_order=info_order,
                payment_method=ll_method,
            )
        except LianLianPayError as e:
            # 指定支付方式不可用时，降级为聚合收银台（展示所有可用Tab）
            # 错误码 INVALID_PARAMETER + payment type invalid 表示该渠道未开通
            if ll_method and "payment type invalid" in str(e):
                log.warning("支付方式 %s 未开通，降级为聚合收银台: %s", method, e)
                actual_method = "lianlian"  # 降级为聚合收银台
                result = self.lianlian.create_order(
                    merchant_transaction_id=order_no,
                    amount=amount_yuan,
                    product_name=subject,
                    info_order=info_order,
                    payment_method="",
                )
            else:
                raise

        order_info = result.get("order", {})
        return {
            "method": method,              # 用户选择的支付方式
            "actual_method": actual_method, # 实际使用的支付方式（降级后为 lianlian）
            "payment_url": order_info.get("payment_url", ""),
            "merchant_transaction_id": order_no,
            "amount_yuan": amount_yuan,
            "raw": result,
        }

    # ------------------------------------------------------------ 查询
    def query_order(self, method: PayMethod, order_no: str) -> dict:
        """查询订单状态（全部走连连）"""
        if not self.lianlian:
            raise LianLianPayError("连连支付未配置")
        return self.lianlian.query_order(order_no)

    # ------------------------------------------------------------ 回调验签
    def verify_lianlian_notify(self, body: dict, signature: str) -> dict:
        """验证连连支付回调（所有方式都走这个）"""
        if not self.lianlian:
            raise LianLianPayError("连连支付未配置")
        return self.lianlian.verify_notify(body, signature)


def create_payment_service() -> PaymentService:
    """根据 settings 创建支付服务实例"""
    lianlian = None

    # 连连支付（聚合支付：微信/支付宝/银行卡）
    if settings.lianlian_merchant_id and settings.lianlian_private_key and settings.lianlian_public_key:
        try:
            api_url = settings.lianlian_api_url
            if not settings.lianlian_sandbox:
                api_url = "https://gpapi.lianlianpay.com"
            lianlian = LianLianPay(
                merchant_id=settings.lianlian_merchant_id,
                sub_merchant_id=settings.lianlian_sub_merchant_id,
                private_key=settings.lianlian_private_key,
                public_key=settings.lianlian_public_key,
                api_url=api_url,
                notify_url=settings.lianlian_notify_url,
                redirect_url=settings.lianlian_redirect_url,
                cancel_url=settings.lianlian_cancel_url,
                sandbox=settings.lianlian_sandbox,
            )
            log.info("连连支付已初始化: 商户号=%s, 沙箱=%s", settings.lianlian_merchant_id, settings.lianlian_sandbox)
        except Exception as e:
            log.warning("连连支付初始化失败: %s", e)

    if not lianlian:
        log.warning("⚠️  未配置支付通道，订单支付将使用模拟模式")

    return PaymentService(lianlian=lianlian)
