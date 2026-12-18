"""连连支付 — 全球收单 v3 API（托管收银台模式）

文档参考：
- 创单: https://doc.lianlianpay.com/doc-api/open-api/pay-order
- 查询: https://doc.lianlianpay.com/doc-api/open-api/query-order
- 回调: https://doc.lianlianpay.com/3476484e0
- 签名规则: https://doc.lianlianpay.com/338527m0
"""
from __future__ import annotations

import base64
import json
import time
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding


class LianLianPayError(Exception):
    """连连支付异常"""


class LianLianPay:
    """连连全球收单 v3 API 客户端（托管收银台）"""

    # 接口路径（v3，merchant_id 嵌在 URL 路径中）
    PATH_CREATE = "/v3/merchants/{merchant_id}/payments"
    PATH_QUERY = "/v3/merchants/{merchant_id}/payments/{merchant_transaction_id}"

    def __init__(
        self,
        merchant_id: str,
        sub_merchant_id: str,
        private_key: str,
        public_key: str,
        api_url: str = "https://celer-api.lianlianpay-inc.com",
        notify_url: str = "",
        redirect_url: str = "",
        cancel_url: str = "",
        sandbox: bool = True,
        timezone: str = "Asia/Shanghai",
        country: str = "CN",
        currency: str = "CNY",
    ):
        self.merchant_id = merchant_id
        self.sub_merchant_id = sub_merchant_id
        self.api_url = api_url.rstrip("/")
        self.notify_url = notify_url
        self.redirect_url = redirect_url
        self.cancel_url = cancel_url
        self.sandbox = sandbox
        self.timezone = timezone
        self.country = country
        self.currency = currency

        # 加载密钥
        self._private_key_pem = self._normalize_private_key(private_key)
        self._public_key_pem = self._normalize_public_key(public_key)

        self._private_key = serialization.load_pem_private_key(
            self._private_key_pem.encode("utf-8"),
            password=None,
        )
        self._lianlian_public_key = serialization.load_pem_public_key(
            self._public_key_pem.encode("utf-8"),
        )

    # ------------------------------------------------------------ 密钥规范化

    @staticmethod
    def _normalize_private_key(key: str) -> str:
        """将单行私钥转为 PEM 格式（PKCS#8）"""
        key = key.strip().replace(" ", "").replace("\n", "").replace("\r", "")
        if "-----BEGIN" in key:
            return key
        lines = [key[i : i + 64] for i in range(0, len(key), 64)]
        return (
            "-----BEGIN PRIVATE KEY-----\n"
            + "\n".join(lines)
            + "\n-----END PRIVATE KEY-----"
        )

    @staticmethod
    def _normalize_public_key(key: str) -> str:
        """将单行公钥转为 PEM 格式"""
        key = key.strip().replace(" ", "").replace("\n", "").replace("\r", "")
        if "-----BEGIN" in key:
            return key
        lines = [key[i : i + 64] for i in range(0, len(key), 64)]
        return (
            "-----BEGIN PUBLIC KEY-----\n"
            + "\n".join(lines)
            + "\n-----END PUBLIC KEY-----"
        )

    # ------------------------------------------------------------ 签名 (SHA1withRSA)

    @staticmethod
    def _build_sign_string(data: Any) -> str:
        """构建签名因子字符串 — 递归按字母正序排序，拼接 key=value&key=value

        官方规则（https://doc.lianlianpay.com/338527m0）：
        示例 {"a":"100","b":[{"d":"1","e":"2","f":"3"},{"h":"4","i":"5","j":"6"}],"c":{"a":"10","b":"11"}}
        签名串 = "a=100&d=1&e=2&f=3&h=4&i=5&j=6&a=10&b=11"
        即：嵌套 dict/list 展开后直接拼接，不带父级 key 前缀。
        NULL 不参与签名，空字符串参与签名。
        """
        if data is None:
            return ""

        if isinstance(data, dict):
            parts = []
            for k in sorted(data.keys()):
                v = data[k]
                if v is None:
                    continue
                if isinstance(v, (dict, list)):
                    nested = LianLianPay._build_sign_string(v)
                    if nested:
                        parts.append(nested)
                else:
                    parts.append(f"{k}={v}")
            return "&".join(parts)

        if isinstance(data, list):
            parts = []
            for item in data:
                if item is None:
                    continue
                nested = LianLianPay._build_sign_string(item)
                if nested:
                    parts.append(nested)
            return "&".join(parts)

        # 基本类型
        return str(data)

    def sign(self, data: dict) -> str:
        """SHA1withRSA 签名，返回 base64 字符串

        注意：URL 路径中的 merchant_id 不参与签名，仅 body 参数参与。
        """
        message = self._build_sign_string(data)
        signature = self._private_key.sign(
            message.encode("utf-8"),
            padding.PKCS1v15(),
            hashes.SHA1(),
        )
        return base64.b64encode(signature).decode("utf-8")

    def verify(self, data: dict, signature: str) -> bool:
        """使用连连公钥验签（SHA1withRSA）"""
        message = self._build_sign_string(data)
        try:
            sig_bytes = base64.b64decode(signature)
            self._lianlian_public_key.verify(
                sig_bytes,
                message.encode("utf-8"),
                padding.PKCS1v15(),
                hashes.SHA1(),
            )
            return True
        except Exception:
            return False

    # ------------------------------------------------------------ HTTP 请求

    def _request(
        self,
        method: str,
        path: str,
        data: dict | None = None,
    ) -> dict:
        """发送 HTTP 请求，自动加签 + 组装 header，并验证响应签名

        Args:
            method: "GET" / "POST"
            path: 接口路径
            data: 签名参数（POST 时也是请求体）

        Returns:
            解析后的响应字典
        """
        import logging as _log

        url = f"{self.api_url}{path}"
        timestamp = time.strftime("%Y%m%d%H%M%S")
        sign_data = data if data else {}
        signature = self.sign(sign_data)

        headers = {
            "Content-Type": "application/json;charset=UTF-8",
            "sign-type": "RSA",
            "signature": signature,
            "timezone": self.timezone,
            "timestamp": timestamp,
        }

        try:
            if method.upper() == "POST":
                body = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                resp = httpx.post(
                    url,
                    content=body.encode("utf-8"),
                    headers=headers,
                    timeout=20,
                )
            else:
                resp = httpx.get(url, headers=headers, timeout=20)

            try:
                text = resp.content.decode("utf-8")
            except UnicodeDecodeError:
                text = resp.content.decode("gbk")

            result = json.loads(text)

            # 验证响应签名（成功时连连会在响应头带 signature）
            resp_signature = resp.headers.get("signature", "")
            resp_sign_type = resp.headers.get("sign-type", "")
            if resp_signature and resp_sign_type == "RSA":
                if not self.verify(result, resp_signature):
                    _log.getLogger(__name__).warning(
                        "连连响应验签失败 (url=%s)", path
                    )

            return result
        except httpx.HTTPError as e:
            raise LianLianPayError(f"连连支付网络错误: {e}") from e
        except json.JSONDecodeError as e:
            raise LianLianPayError(
                f"连连支付响应解析失败: {e}, HTTP {resp.status_code}, 原始: {resp.text[:300]}"
            ) from e

    def _post(self, path: str, data: dict) -> dict:
        return self._request("POST", path, data)

    def _get(self, path: str, data: dict | None = None) -> dict:
        return self._request("GET", path, data)

    # ------------------------------------------------------------ 业务接口

    def create_order(
        self,
        merchant_transaction_id: str,
        amount: float,
        product_name: str = "",
        product_description: str = "",
        user_id: str = "",
        info_order: str = "",
        payment_method: str = "",
    ) -> dict:
        """创建托管收银台订单，返回包含 payment_url 的完整响应

        Args:
            merchant_transaction_id: 商户支付交易ID（唯一）
            amount: 金额，单位元（保留 2 位小数，最低 0.01）
            product_name: 商品名称
            product_description: 订单描述（收银台展示）
            user_id: 商户用户ID
            info_order: 透传字段（放在 additional_info 中）
            payment_method: 指定支付方式（可选）
                - "" 或不传: 收银台展示所有可用方式
                - "wechat_pay": 微信支付
                - "inter_credit_card": 国际信用卡
                - 具体枚举值以连连官方文档为准

        Returns:
            连连响应字典，成功时 order 字段包含 payment_url
        """
        dt_order = time.strftime("%Y%m%d%H%M%S")

        # 商品列表（products 嵌在 merchant_order 内，字段按官方示例）
        # 注：信用卡支付（inter_credit_card）要求 url / sku / shipping_provider 必填
        product_url = info_order if info_order and info_order.startswith("http") else ""
        if not product_url and self.redirect_url:
            product_url = self.redirect_url
        product_sku = merchant_transaction_id[:32]
        products = [
            {
                "product_id": merchant_transaction_id[:16],
                "name": product_name[:128] if product_name else "商品订单",
                "description": product_description[:256] if product_description else "",
                "price": f"{amount:.2f}",
                "quantity": "1",
                "url": product_url,
                "sku": product_sku,
                "shipping_provider": "OTHER",
            }
        ]

        # 商户订单信息（order_amount 为字符串，官方示例用字符串）
        merchant_order: dict[str, Any] = {
            "merchant_order_id": merchant_transaction_id,
            "merchant_order_time": dt_order,
            "order_amount": f"{amount:.2f}",
            "order_currency_code": self.currency,
            "products": products,
        }
        if product_description:
            merchant_order["order_description"] = product_description[:256]
        if user_id:
            merchant_order["merchant_user_no"] = user_id

        # 请求体
        data: dict[str, Any] = {
            "merchant_transaction_id": merchant_transaction_id,
            "merchant_id": self.merchant_id,
            "sub_merchant_id": self.sub_merchant_id,
            "notification_url": self.notify_url,
            "redirect_url": self.redirect_url,
            "country": self.country,
            "merchant_order": merchant_order,
        }

        if payment_method:
            data["payment_method"] = payment_method

        if self.cancel_url:
            data["cancel_url"] = self.cancel_url

        if info_order:
            # 透传信息放到 additional_info
            data["additional_info"] = json.dumps(
                {"info_order": info_order}, ensure_ascii=False
            )

        path = self.PATH_CREATE.format(merchant_id=self.merchant_id)
        result = self._post(path, data)

        # 检查返回码
        return_code = result.get("return_code", "")
        if return_code != "SUCCESS":
            return_message = result.get("return_message", "未知错误")
            trace_id = result.get("trace_id", "")
            raise LianLianPayError(
                f"连连创单失败 [{return_code}]: {return_message} (trace_id: {trace_id})"
            )

        return result

    def query_order(self, merchant_transaction_id: str) -> dict:
        """查询订单状态

        Args:
            merchant_transaction_id: 商户支付交易ID

        Returns:
            订单详情字典（v3 结构：return_code + order.payment_data.payment_status）
        """
        path = self.PATH_QUERY.format(
            merchant_id=self.merchant_id,
            merchant_transaction_id=merchant_transaction_id,
        )
        # GET 请求签名参数：merchant_id + merchant_transaction_id
        # 实测验证：只传这两个字段才能通过签名验证
        sign_data = {
            "merchant_id": self.merchant_id,
            "merchant_transaction_id": merchant_transaction_id,
        }
        result = self._get(path, sign_data)
        return result

    def verify_notify(self, body_data: dict, signature: str) -> dict:
        """验证连连异步回调签名

        Args:
            body_data: 回调请求体（JSON 解析后的 dict）
            signature: 请求头中的 signature

        Returns:
            验签通过返回 body_data，失败抛异常
        """
        if not self.verify(body_data, signature):
            raise LianLianPayError("连连回调验签失败")
        return body_data

    @property
    def available(self) -> bool:
        """配置是否完整可用"""
        return bool(
            self.merchant_id
            and self.sub_merchant_id
            and self._private_key is not None
            and self._lianlian_public_key is not None
        )
