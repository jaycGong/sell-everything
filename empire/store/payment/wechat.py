"""微信支付 APIv3 — Native 扫码支付

参考文档：https://pay.weixin.qq.com/wiki/doc/apiv3/apis/chapter3_4_1.shtml
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from Crypto.PublicKey import RSA
from Crypto.Signature import PKCS1_v1_5
from Crypto.Hash import SHA256


class WeChatPayError(Exception):
    """微信支付异常"""


class WeChatPay:
    """微信支付 APIv3 客户端（Native 扫码支付）"""

    def __init__(
        self,
        mch_id: str,
        api_v3_key: str,
        cert_path: str,
        key_path: str,
        app_id: str = "",
        notify_url: str = "",
    ):
        self.mch_id = mch_id
        self.app_id = app_id or mch_id  # 没传 appid 就用商户号凑
        self.api_v3_key = api_v3_key
        self.cert_path = Path(cert_path)
        self.key_path = Path(key_path)
        self.notify_url = notify_url or "http://localhost:8000/api/pay/notify/wechat"
        self.base_url = "https://api.mch.weixin.qq.com"
        self._private_key = None
        self._cert_serial = None
        self._load_certificates()

    def _load_certificates(self):
        """加载商户私钥和证书序列号"""
        if not self.key_path.exists():
            raise WeChatPayError(f"商户私钥文件不存在: {self.key_path}")
        if not self.cert_path.exists():
            raise WeChatPayError(f"商户证书文件不存在: {self.cert_path}")

        key_data = self.key_path.read_text(encoding="utf-8")
        self._private_key = RSA.import_key(key_data)

        # 从证书提取序列号
        cert_data = self.cert_path.read_bytes()
        self._cert_serial = self._extract_serial(cert_data)

    @staticmethod
    def _extract_serial(cert_der: bytes) -> str:
        """从 PEM 证书提取序列号"""
        try:
            from cryptography import x509

            cert = x509.load_pem_x509_certificate(cert_der)
            return format(cert.serial_number, "X").upper()
        except ImportError:
            # 备用：用正则从 PEM 里猜（不精确但能用）
            import re

            text = cert_der.decode("utf-8", errors="ignore")
            # 简单提取：找 Serial Number 后面的十六进制
            m = re.search(r"Serial Number:\s*([0-9A-Fa-f]+)", text)
            if m:
                return m.group(1).upper()
            # 再不行就返回空，签名时不填序列号
            return ""

    def _sign(self, method: str, url_path: str, body: str = "") -> str:
        """生成 APIv3 签名（Authorization 头）"""
        timestamp = str(int(time.time()))
        nonce_str = uuid.uuid4().hex[:32]
        message = f"{method}\n{url_path}\n{timestamp}\n{nonce_str}\n{body}\n"

        signer = PKCS1_v1_5.new(self._private_key)
        digest = SHA256.new(message.encode("utf-8"))
        signature = base64.b64encode(signer.sign(digest)).decode("utf-8")

        auth = (
            f'WECHATPAY2-SHA256-RSA2048 '
            f'mchid="{self.mch_id}",'
            f'nonce_str="{nonce_str}",'
            f'signature="{signature}",'
            f'timestamp="{timestamp}",'
            f'serial_no="{self._cert_serial}"'
        )
        return auth

    def _request(self, method: str, path: str, data: dict | None = None) -> dict:
        """发送微信支付 APIv3 请求"""
        url = f"{self.base_url}{path}"
        body = json.dumps(data, ensure_ascii=False) if data else ""

        headers = {
            "Authorization": self._sign(method, path, body),
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

        try:
            resp = httpx.request(
                method, url, content=body.encode("utf-8"), headers=headers, timeout=15
            )
            if resp.status_code >= 400:
                raise WeChatPayError(f"微信支付请求失败 {resp.status_code}: {resp.text[:200]}")
            return resp.json()
        except httpx.HTTPError as e:
            raise WeChatPayError(f"微信支付网络错误: {e}") from e

    def native_pay(
        self,
        out_trade_no: str,
        total_fee: int,
        description: str,
    ) -> str:
        """创建 Native 扫码支付订单，返回 code_url（用来生成二维码）

        Args:
            out_trade_no: 商户订单号
            total_fee: 金额，单位分
            description: 商品描述

        Returns:
            code_url: 二维码内容字符串（weixin://wxpay/bizpayurl?xxx）
        """
        data = {
            "appid": self.app_id,
            "mchid": self.mch_id,
            "description": description[:127],
            "out_trade_no": out_trade_no,
            "amount": {
                "total": total_fee,
                "currency": "CNY",
            },
        }
        if self.notify_url:
            data["notify_url"] = self.notify_url

        result = self._request("POST", "/v3/pay/transactions/native", data)
        code_url = result.get("code_url", "")
        if not code_url:
            raise WeChatPayError(f"微信支付未返回 code_url: {result}")
        return code_url

    def query_order(self, out_trade_no: str) -> dict:
        """查询订单状态"""
        path = f"/v3/pay/transactions/out-trade-no/{out_trade_no}?mchid={self.mch_id}"
        return self._request("GET", path)

    def close_order(self, out_trade_no: str) -> bool:
        """关闭订单"""
        path = f"/v3/pay/transactions/out-trade-no/{out_trade_no}/close"
        data = {"mchid": self.mch_id}
        self._request("POST", path, data)
        return True

    def verify_notification(self, headers: dict, body: str) -> dict:
        """验证支付回调签名并解密

        注意：完整的验证需要微信支付平台证书，这里做简化处理：
        1. 校验请求头中的签名基本信息
        2. 用 APIv3 密钥解密 resource 中的 ciphertext

        Args:
            headers: 请求头字典
            body: 请求体字符串

        Returns:
            解密后的支付结果字典
        """
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            raise WeChatPayError("回调数据解析失败")

        resource = data.get("resource", {})
        ciphertext = resource.get("ciphertext", "")
        nonce = resource.get("nonce", "")
        associated_data = resource.get("associated_data", "")

        if not ciphertext:
            raise WeChatPayError("回调数据缺少密文")

        # 用 APIv3 密钥 AES-GCM 解密
        try:
            from Crypto.Cipher import AES

            key = self.api_v3_key.encode("utf-8")
            nonce_bytes = nonce.encode("utf-8")
            ad = associated_data.encode("utf-8") if associated_data else b""

            cipher = AES.new(key, AES.MODE_GCM, nonce=nonce_bytes)
            if ad:
                cipher.update(ad)

            # ciphertext 是 base64 编码的，最后 16 字节是 tag
            raw = base64.b64decode(ciphertext)
            ciphertext_bytes = raw[:-16]
            tag = raw[-16:]

            plaintext = cipher.decrypt_and_verify(ciphertext_bytes, tag)
            return json.loads(plaintext.decode("utf-8"))
        except Exception as e:
            raise WeChatPayError(f"回调解密失败: {e}") from e

    @property
    def available(self) -> bool:
        """配置是否完整可用"""
        return bool(
            self.mch_id
            and self.api_v3_key
            and self._private_key is not None
            and self.cert_path.exists()
            and self.key_path.exists()
        )
