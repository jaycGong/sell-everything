"""支付宝 — 当面付（扫码支付）

参考文档：https://opendocs.alipay.com/open/194/105072
"""
from __future__ import annotations

import base64
import json
import time
import urllib.parse
from typing import Any

import httpx
from Crypto.PublicKey import RSA
from Crypto.Signature import PKCS1_v1_5
from Crypto.Hash import SHA256


class AlipayError(Exception):
    """支付宝支付异常"""


class Alipay:
    """支付宝当面付客户端"""

    def __init__(
        self,
        app_id: str,
        private_key: str,
        public_key: str,
        merchant_id: str = "",
        gateway: str = "https://openapi.alipay.com/gateway.do",
        notify_url: str = "",
        sandbox: bool = False,
    ):
        self.app_id = app_id
        self.merchant_id = merchant_id
        self.private_key_str = self._normalize_key(private_key, "PRIVATE")
        self.public_key_str = self._normalize_key(public_key, "PUBLIC")
        self.gateway = gateway
        self.notify_url = notify_url
        self.sandbox = sandbox

        if sandbox:
            self.gateway = "https://openapi.alipaydev.com/gateway.do"

        self._private_key = RSA.import_key(self.private_key_str)
        self._alipay_public_key = RSA.import_key(self.public_key_str)

    @staticmethod
    def _normalize_key(key: str, key_type: str) -> str:
        """规范化 PEM 密钥格式"""
        key = key.strip()
        header = f"-----BEGIN {key_type} KEY-----"
        footer = f"-----END {key_type} KEY-----"
        if header in key:
            return key
        # 去掉空格换行，按 64 字符换行
        key = key.replace(" ", "").replace("\n", "").replace("\r", "")
        lines = [key[i : i + 64] for i in range(0, len(key), 64)]
        return header + "\n" + "\n".join(lines) + "\n" + footer

    def _sign(self, params: dict) -> str:
        """对参数进行 RSA2 签名"""
        # 按 key 排序，拼接成 key=value&key=value 格式
        sorted_params = sorted(params.items())
        message = "&".join(f"{k}={v}" for k, v in sorted_params if v != "" and v is not None)

        signer = PKCS1_v1_5.new(self._private_key)
        digest = SHA256.new(message.encode("utf-8"))
        return base64.b64encode(signer.sign(digest)).decode("utf-8")

    def _verify(self, params: dict, signature: str) -> bool:
        """验证支付宝返回的签名"""
        # 移除 sign 和 sign_type 字段
        verify_params = {k: v for k, v in params.items() if k not in ("sign", "sign_type")}
        sorted_params = sorted(verify_params.items())
        message = "&".join(f"{k}={v}" for k, v in sorted_params if v != "" and v is not None)

        verifier = PKCS1_v1_5.new(self._alipay_public_key)
        digest = SHA256.new(message.encode("utf-8"))
        try:
            sig_bytes = base64.b64decode(signature)
            return verifier.verify(digest, sig_bytes)
        except Exception:
            return False

    def _build_params(self, method: str, biz_content: dict) -> dict:
        """构造请求公共参数"""
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        params = {
            "app_id": self.app_id,
            "method": method,
            "format": "JSON",
            "charset": "utf-8",
            "sign_type": "RSA2",
            "timestamp": timestamp,
            "version": "1.0",
            "biz_content": json.dumps(biz_content, ensure_ascii=False, separators=(",", ":")),
        }
        if self.notify_url:
            params["notify_url"] = self.notify_url
        params["sign"] = self._sign(params)
        return params

    def precreate(
        self,
        out_trade_no: str,
        total_amount: float,
        subject: str,
    ) -> str:
        """预创建扫码支付订单，返回 qr_code（用来生成二维码）

        Args:
            out_trade_no: 商户订单号
            total_amount: 金额，单位元（支付宝用元，注意微信用分）
            subject: 商品标题

        Returns:
            qr_code: 二维码内容字符串
        """
        biz_content = {
            "out_trade_no": out_trade_no,
            "total_amount": f"{total_amount:.2f}",
            "subject": subject[:256],
        }

        params = self._build_params("alipay.trade.precreate", biz_content)

        try:
            resp = httpx.post(self.gateway, data=params, timeout=15)
            resp.raise_for_status()
            # 支付宝返回可能是 GBK 编码
            try:
                text = resp.content.decode("utf-8")
            except UnicodeDecodeError:
                text = resp.content.decode("gbk")
            result = json.loads(text)

            # 提取响应
            response_key = "alipay_trade_precreate_response"
            if response_key not in result:
                raise AlipayError(f"支付宝返回格式异常: {str(result)[:200]}")

            data = result[response_key]
            code = data.get("code", "")
            if code != "10000":
                raise AlipayError(f"支付宝预创建失败: {data.get('sub_msg', data.get('msg', code))}")

            qr_code = data.get("qr_code", "")
            if not qr_code:
                raise AlipayError("支付宝未返回 qr_code")
            return qr_code
        except httpx.HTTPError as e:
            raise AlipayError(f"支付宝网络错误: {e}") from e

    def query(self, out_trade_no: str) -> dict:
        """查询订单状态"""
        biz_content = {"out_trade_no": out_trade_no}
        params = self._build_params("alipay.trade.query", biz_content)

        resp = httpx.post(self.gateway, data=params, timeout=15)
        result = resp.json()
        return result.get("alipay_trade_query_response", {})

    def verify_notify(self, params: dict) -> bool:
        """验证支付宝异步通知签名

        Args:
            params: 回调的全部参数（form 表单）

        Returns:
            True 表示验证通过
        """
        sign = params.get("sign", "")
        if not sign:
            return False
        return self._verify(params, sign)

    @property
    def available(self) -> bool:
        """配置是否完整可用"""
        return bool(self.app_id and self._private_key and self._alipay_public_key)
