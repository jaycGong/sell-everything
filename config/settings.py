"""Central configuration — pydantic-settings loads from env / .env.

V4.0: 新增多LLM提供商支持 (OpenAI / OpenRouter / DeepSeek / Gemini / 火山引擎豆包)
密钥通过 config/secrets.py 统一管理，此处仅做 pydantic-settings 桥接。
"""
from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- LLM (多提供商) ---
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    gemini_api_key: str = ""
    anthropic_api_key: str = ""
    llm_fast_model: str = "gpt-4o-mini"
    llm_strong_model: str = "gpt-4o"
    llm_multimodal_model: str = "gpt-4o"

    # --- 火山引擎 (豆包) ---
    volc_api_key: str = ""
    volc_ak: str = ""
    volc_sk: str = ""
    doubao_model: str = "doubao-seed-2-0-lite-260215"
    doubao_endpoint: str = ""

    # --- 腾讯ima ---
    tencent_ima_api_key: str = ""
    tencent_ima_client_id: str = ""

    # --- Intelligence sources ---
    github_token: str = ""
    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    reddit_user_agent: str = "digital-empire/0.1"

    # --- AgentKey (MCP数据接入层) ---
    agentkey_api_key: str = ""  # Set AGENTKEY_API_KEY in the environment; never commit credentials.
    agentkey_base_url: str = "https://api.agentkey.app/v1/mcp"
    agentkey_enabled: bool = False  # Explicitly opt in after configuring a rotated key.

    # --- Embeddings ---
    embedding_model: str = "text-embedding-3-small"

    # --- DB ---
    database_url: str = "sqlite+aiosqlite:///./empire.db"

    # --- Storage ---
    storage_dir: str = str(PROJECT_ROOT / "storage")
    public_base_url: str = "http://localhost:8000"

    # --- Store ---
    lemonsqueezy_api_key: str = ""
    lemonsqueezy_webhook_secret: str = ""
    store_currency: str = "CNY"
    store_default_price: int = 39

    # --- 微信支付 (APIv3) ---
    wechat_mch_id: str = ""          # 商户号，如 1587449521
    wechat_app_id: str = ""          # 公众号/小程序 appid（扫码支付可留空，用商户号即可）
    wechat_api_v3_key: str = ""      # APIv3 密钥
    wechat_cert_path: str = ""       # 商户证书 apiclient_cert.pem 路径
    wechat_key_path: str = ""        # 商户私钥 apiclient_key.pem 路径
    wechat_notify_url: str = ""      # 支付结果回调地址，如 https://xxx/api/pay/notify/wechat

    # --- 支付宝 (当面付) ---
    alipay_app_id: str = ""          # 应用 ID
    alipay_merchant_id: str = ""     # 商户号
    alipay_private_key: str = ""     # 应用私钥（PEM 字符串）
    alipay_public_key: str = ""      # 支付宝公钥（PEM 字符串）
    alipay_gateway: str = "https://openapi.alipay.com/gateway.do"  # 正式环境
    alipay_notify_url: str = ""      # 支付结果回调地址，如 https://xxx/api/pay/notify/alipay
    alipay_sandbox: bool = False     # 是否沙箱环境

    # --- 连连支付（托管收银台，推荐） ---
    lianlian_merchant_id: str = ""       # 商户号
    lianlian_sub_merchant_id: str = ""   # 子商户号
    lianlian_private_key: str = ""       # 商户私钥（PKCS#8 单行字符串，无换行无空格）
    lianlian_public_key: str = ""        # 连连公钥（用于回调验签）
    lianlian_sandbox: bool = True        # 是否沙箱环境
    lianlian_api_url: str = "https://celer-api.lianlianpay-inc.com"  # 沙箱地址
    lianlian_notify_url: str = ""        # 异步回调地址（必须公网 HTTPS）
    lianlian_redirect_url: str = ""      # 支付成功回跳地址（仅展示，不做业务）
    lianlian_cancel_url: str = ""        # 取消支付回跳地址

    # --- SMTP 邮件发送 ---
    smtp_host: str = ""                  # SMTP服务器地址，如 smtp.qiye.aliyun.com
    smtp_port: int = 465                 # SMTP端口，SSL默认465，STARTTLS用587
    smtp_user: str = ""                  # 发件邮箱账号
    smtp_password: str = ""              # 发件邮箱密码/授权码
    smtp_from_name: str = "数字工具商店"  # 发件人名称
    smtp_use_ssl: bool = True            # 是否使用SSL（465端口用True，587用False）

    # --- Factory ---
    docker_host: str = "unix:///var/run/docker.sock"
    build_timeout: int = 900
    max_heal_retries: int = 3

    @property
    def storage_path(self) -> Path:
        p = Path(self.storage_dir)
        p.mkdir(parents=True, exist_ok=True)
        (p / "products").mkdir(exist_ok=True)
        (p / "launchers").mkdir(exist_ok=True)
        (p / "videos").mkdir(exist_ok=True)
        return p

    @property
    def has_openai(self) -> bool:
        return bool(self.openai_api_key)

    @property
    def has_openrouter(self) -> bool:
        return bool(self.openrouter_api_key)

    @property
    def has_deepseek(self) -> bool:
        return bool(self.deepseek_api_key)

    @property
    def has_gemini(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def has_volc(self) -> bool:
        return bool(self.volc_api_key)

    @property
    def available_llm_providers(self) -> list[str]:
        """返回当前可用的LLM提供商。DeepSeek 优先（国内速度更快）。"""
        providers = []
        if self.has_deepseek:
            providers.append("deepseek")
        if self.has_openai:
            providers.append("openai")
        if self.has_openrouter:
            providers.append("openrouter")
        if self.has_gemini:
            providers.append("gemini")
        if self.has_volc:
            providers.append("volc")
        return providers

    @property
    def embedding_providers(self) -> list[str]:
        """返回支持 embeddings 的提供商（DeepSeek 不支持 embeddings）。"""
        providers = []
        if self.has_openai:
            providers.append("openai")
        if self.has_openrouter:
            providers.append("openrouter")
        if self.has_gemini:
            providers.append("gemini")
        return providers

    def get_llm_config(self, provider: str | None = None) -> dict:
        """获取指定LLM提供商的配置。

        如果未指定provider，自动选择第一个可用的。
        """
        if provider is None:
            available = self.available_llm_providers
            if not available:
                return {}
            provider = available[0]

        configs = {
            "openai": {
                "api_key": self.openai_api_key,
                "base_url": self.openai_base_url,
                "models": {"fast": "gpt-4o-mini", "strong": "gpt-4o", "multimodal": "gpt-4o"},
            },
            "openrouter": {
                "api_key": self.openrouter_api_key,
                "base_url": self.openrouter_base_url,
                "models": {"fast": "openai/gpt-4o-mini", "strong": "openai/gpt-4o", "multimodal": "openai/gpt-4o"},
            },
            "deepseek": {
                "api_key": self.deepseek_api_key,
                "base_url": self.deepseek_base_url,
                "models": {"fast": "deepseek-chat", "strong": "deepseek-reasoner", "multimodal": "deepseek-chat"},
            },
            "gemini": {
                "api_key": self.gemini_api_key,
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "models": {"fast": "gemini-1.5-flash", "strong": "gemini-1.5-pro", "multimodal": "gemini-1.5-pro"},
            },
            "volc": {
                "api_key": self.volc_api_key,
                "base_url": f"https://ark.cn-beijing.volces.com/api/v3",
                "models": {"fast": self.doubao_model, "strong": self.doubao_model, "multimodal": self.doubao_model},
                "extra": {"endpoint": self.doubao_endpoint},
            },
        }
        return configs.get(provider, {})


settings = Settings()
