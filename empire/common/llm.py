"""Unified LLM client — multi-provider with automatic fallback + markyin key pool rotation.

Supports:
  - Multi-provider: markyin → DeepSeek → OpenRouter → Gemini → Volc (auto-select first available)
  - **Key pool rotation (markyin only):** when a single key hits 429/503,
    automatically cool it down and try the next key in the pool. 30+ keys → 6000+ 200k-token quotas.
  - Provider fallback: if ALL markyin keys fail, fall back to DeepSeek, then OpenAI, etc.
  - structured JSON output (function-calling / response_format)
  - fast vs strong model tiers
  - graceful degradation when no API key is configured (returns heuristic stubs)
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

import httpx
from openai import AsyncOpenAI

from config.settings import settings

log = logging.getLogger("empire.llm")

# —— 全局 provider 缓存（单 key 场景沿用）——
_client: AsyncOpenAI | None = None
_active_provider: str = ""
_active_models: dict[str, str] = {}
# 按 provider+key 缓存客户端：markyin 多 key 池场景下每个 key 独立客户端，
# 避免同一个 AsyncOpenAI 实例在不同 key 之间复用导致的串号问题。
_chat_clients: dict[tuple[str, str], AsyncOpenAI] = {}

# —— markyin 多 key 池状态 ——
# key → {"cooldown_until": float (monotonic), "bad": bool, "uses": int, "last_ok": float}
_KEY_POOL: dict[str, dict[str, Any]] = {}
_POOL_LOCK = asyncio.Lock()
# round-robin 游标：上次选中的 key 索引，下次从后面开始挑
_POOL_ROUND_ROBIN: int = 0

# —— 熔断常量 ——
_COOLDOWN_429 = 30.0      # 单 key 限流冷却 30s
_COOLDOWN_503 = 15.0      # 网关 503 冷却 15s（网关抖动通常瞬时，冷却短一点让其他 key 顶上）
_COOLDOWN_NET = 10.0      # 网络错误冷却 10s
# —— 全 provider 熔断 ——
_ALL_DOWN: dict[str, float] = {"until": 0.0}
_ALL_DOWN_COOLDOWN = 45.0  # 秒


def _ensure_pool() -> None:
    """确保 _KEY_POOL 已从 settings 初始化（惰性，服务启动第一次调用时才做）。"""
    global _POOL_ROUND_ROBIN
    if _KEY_POOL:
        return
    for k in settings.markyin_key_list:
        _KEY_POOL.setdefault(k, {"cooldown_until": 0.0, "bad": False, "uses": 0, "last_ok": 0.0})
    _POOL_ROUND_ROBIN = 0
    if len(_KEY_POOL) > 1:
        log.info("markyin key pool 初始化: %d 个 key", len(_KEY_POOL))


def _pick_key() -> str | None:
    """从池中挑一个可用 key（round-robin，避开冷却中和永久坏的）。

    返回 None 表示全部 key 都熔断/坏了。
    """
    _ensure_pool()
    keys = list(_KEY_POOL.keys())
    if not keys:
        return None
    now = time.monotonic()
    total = len(keys)
    for i in range(total):
        idx = (_POOL_ROUND_ROBIN + i) % total
        k = keys[idx]
        st = _KEY_POOL[k]
        if st["bad"]:
            continue
        if st["cooldown_until"] > now:
            continue
        _KEY_POOL[k]["uses"] = st["uses"] + 1
        return k
    return None


def _cool_key(key: str, seconds: float) -> None:
    """熔断某个 key N 秒。并发安全。"""
    _ensure_pool()
    if key in _KEY_POOL:
        until = time.monotonic() + seconds
        prev = _KEY_POOL[key]["cooldown_until"]
        # 已在更长冷却中则不缩短
        _KEY_POOL[key]["cooldown_until"] = max(prev, until)


def _bad_key(key: str) -> None:
    """永久标记坏（401/403 auth 失败）。"""
    _ensure_pool()
    if key in _KEY_POOL:
        _KEY_POOL[key]["bad"] = True
        log.warning("markyin key 永久标记为坏（auth 失败）: ...%s", key[-12:])


def _ok_key(key: str) -> None:
    """成功后清除冷却 + 记录时间。"""
    _ensure_pool()
    if key in _KEY_POOL:
        _KEY_POOL[key]["cooldown_until"] = 0.0
        _KEY_POOL[key]["last_ok"] = time.monotonic()


def _pool_status() -> dict[str, Any]:
    """返回当前 key 池状态摘要（给运维探针/健康检查用）。"""
    _ensure_pool()
    total = len(_KEY_POOL)
    now = time.monotonic()
    bad = sum(1 for s in _KEY_POOL.values() if s["bad"])
    cooling = sum(1 for s in _KEY_POOL.values() if 0 < s["cooldown_until"] <= now)
    active = total - bad - cooling
    return {"total": total, "active": active, "cooling": cooling, "bad": bad}


# ─── 全 provider 熔断（原有逻辑）───────────────────────────────────

def _is_all_down() -> bool:
    return time.monotonic() < _ALL_DOWN["until"]


def _mark_all_down() -> None:
    _ALL_DOWN["until"] = time.monotonic() + _ALL_DOWN_COOLDOWN


def _clear_all_down() -> None:
    _ALL_DOWN["until"] = 0.0


# ─── 客户端缓存 ──────────────────────────────────────────────────

def _get_cached_client(provider: str, api_key: str, base_url: str) -> AsyncOpenAI:
    """按 (provider, api_key) 二元组缓存 AsyncOpenAI 客户端 —— 避免 key 间串号。"""
    cache_key = (provider, api_key)
    client = _chat_clients.get(cache_key)
    if client is not None:
        return client
    # markyin 网关高峰期首字延迟可达 60s+（2026-12-19 实测 pong 都要 59.6s），
    # 30s 超时会把慢但可用的网关误判为全挂 → #30 生成店铺失败。放宽到 120s、不重试。
    timeout_s = 120 if provider == "markyin" else 60
    client = AsyncOpenAI(
        api_key=api_key,
        base_url=base_url,
        http_client=httpx.AsyncClient(timeout=timeout_s, trust_env=False),
        max_retries=0,
    )
    _chat_clients[cache_key] = client
    return client


def _invalidate_client() -> None:
    """清除全局缓存（auth 失败后用）—— 不影响 key 级缓存，让下次按新 key 挑。"""
    global _client, _active_provider, _active_models
    _client = None
    _active_provider = ""
    _active_models = {}


def get_active_model(tier: str = "fast") -> str:
    """获取当前活跃提供商的模型名（引擎徽章口径）。"""
    if _active_models:
        return _active_models.get(tier, _active_models.get("fast", "gpt-4o-mini"))
    available = settings.available_llm_providers
    if available:
        cfg = settings.get_llm_config(available[0])
        models = cfg.get("models", {}) if cfg else {}
        if models:
            return models.get(tier, models.get("fast", "gpt-4o-mini"))
    return settings.llm_fast_model if tier == "fast" else settings.llm_strong_model


# ─── markyin 单次 key 调用 ────────────────────────────────────────

async def _markyin_chat_with_key(
    key: str,
    *,
    messages: list[dict],
    actual_model: str,
    temperature: float,
    max_tokens: int,
    json_mode: bool,
    models: dict[str, str],
) -> str | None:
    """用指定 key 调一次 markyin chat。

    Returns:
        str: 成功时是 content
        None: 失败（调用方根据异常类型决定 cool/bad 并换下一个 key）
    """
    client = _get_cached_client("markyin", key, settings.markyin_base_url)
    kwargs: dict[str, Any] = {
        "model": actual_model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    try:
        resp = await client.chat.completions.create(**kwargs)
        content = resp.choices[0].message.content or ""
        # 成功后清除冷却 + 更新全局 active provider
        _ok_key(key)
        global _active_provider, _active_models
        _active_provider = "markyin"
        _active_models = models
        _clear_all_down()
        return content
    except Exception as e:
        err_str = str(e)
        # 分类处理
        if any(kw in err_str for kw in ("401", "403", "auth", "api key", "invalid", "ACTIVITY_DENIED")):
            _bad_key(key)
            log.warning("markyin key auth 永久失败: ...%s  err=%s", key[-12:], err_str[:120])
            raise  # 永久坏不换 markyin 内部 key，直接让外层 fallback 下一个 provider
        if "429" in err_str or "rate limit" in err_str.lower() or "Upstream rate limit" in err_str:
            _cool_key(key, _COOLDOWN_429)
            log.info("markyin key 429 限流冷却 %ds: ...%s", _COOLDOWN_429, key[-12:])
            return None  # 让外层换下一个 key
        if "503" in err_str or "Service temporarily unavailable" in err_str:
            _cool_key(key, _COOLDOWN_503)
            log.info("markyin key 503 冷却 %ds: ...%s", _COOLDOWN_503, key[-12:])
            return None  # 网关抖动，换下一个 key 可能命中不同后端
        # 其他网络/超时错误
        _cool_key(key, _COOLDOWN_NET)
        log.warning("markyin key 网络错误冷却 %ds: ...%s err=%s", _COOLDOWN_NET, key[-12:], err_str[:120])
        return None


# ─── 公开 chat —— 多 provider + markyin key 池 ───────────────────

async def chat(
    messages: list[dict],
    *,
    model: str | None = None,
    json_mode: bool = False,
    temperature: float = 0.3,
    max_tokens: int = 4096,
    tier: str = "fast",
) -> str:
    """Send a chat completion with multi-provider fallback + markyin key pool rotation.

    调用顺序：markyin（内部 key pool 轮询）→ DeepSeek → OpenAI → OpenRouter → Gemini → Volc
    - markyin: 对每个 key 尝试，429/503/网络错 冷却后换下一个 key；auth 永久坏则整 provider 跳过
    - 所有 markyin key 都熔断/坏 → fallback 到 DeepSeek
    - DeepSeek 也挂 → 继续下一个 provider
    - 全部 provider 都挂 → 返回 ""
    """
    available = settings.available_llm_providers
    if not available:
        log.warning("No LLM provider configured — returning empty response")
        return ""

    if _is_all_down():
        log.warning("LLM 全部 provider 处于熔断冷却期，直接降级（不发起网络请求）")
        return ""

    last_error: Exception | None = None

    for provider in available:
        config = settings.get_llm_config(provider)
        if not config or not config.get("api_key"):
            continue

        models = config.get("models", {})
        provider_model_names = set(models.values())
        if model and model in provider_model_names:
            actual_model = model
        else:
            actual_model = models.get(tier, models.get("fast", "gpt-4o-mini"))

        # ── markyin 特殊处理：多 key 池 ──
        if provider == "markyin":
            _ensure_pool()
            total = len(_KEY_POOL)
            # 最多尝试 total 次，遍历整个池
            for _ in range(total + 1):
                async with _POOL_LOCK:
                    key = _pick_key()
                if key is None:
                    log.warning("markyin key pool 全部熔断/坏了，fallback 到下一个 provider")
                    break  # 跳出 markyin，让外层 provider 循环继续
                try:
                    content = await _markyin_chat_with_key(
                        key,
                        messages=messages,
                        actual_model=actual_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        json_mode=json_mode,
                        models=models,
                    )
                    if content is not None:
                        log.debug("LLM succeeded: provider=markyin key=...%s", key[-12:])
                        return content
                    # _markyin_chat_with_key 返回 None 表示当前 key 冷却了，换下一个
                except Exception as e:
                    last_error = e
                    # auth 永久坏，_markyin_chat_with_key 已经 raise，这里让外层处理
                    break  # 跳出 markyin 循环，走下一个 provider
            continue  # markyin 池耗尽，继续下一个 provider

        # ── 其他 provider（单 key，原有逻辑保持不变） ──
        client = _get_cached_client(provider, config["api_key"], config["base_url"])
        kwargs: dict[str, Any] = {
            "model": actual_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            resp = await client.chat.completions.create(**kwargs)
            content = resp.choices[0].message.content or ""
            global _active_provider, _active_models
            _active_provider = provider
            _active_models = models
            _clear_all_down()
            log.debug("LLM succeeded via provider: %s", provider)
            return content
        except Exception as e:
            last_error = e
            err_str = str(e).lower()
            if any(kw in err_str for kw in ("auth", "401", "403", "api key", "invalid")):
                log.warning("Provider %s auth failed, skipping...", provider)
            else:
                log.warning("Provider %s error: %s, trying next...", provider, str(e)[:120])
            continue

    _mark_all_down()
    log.error("All LLM providers failed. Last error: %s", last_error)
    return ""


async def chat_json(
    messages: list[dict],
    *,
    model: str | None = None,
    temperature: float = 0.2,
    tier: str = "fast",
    max_tokens: int = 4096,
) -> dict:
    """Chat that always returns a parsed dict. Falls back to {} on failure."""
    raw = await chat(messages, model=model, json_mode=True, temperature=temperature, max_tokens=max_tokens, tier=tier)
    if not raw:
        raw = await chat(messages, model=model, json_mode=False, temperature=temperature, max_tokens=max_tokens, tier=tier)
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end != -1:
            try:
                return json.loads(raw[start : end + 1])
            except json.JSONDecodeError:
                pass
        log.error("LLM returned non-JSON: %s", raw[:200])
        return {}


# ─── 图片生成：同样走 markyin key 池 ──────────────────────────────

async def text_to_image(prompt: str, *, model: str | None = None, size: str = "1024x1024") -> bytes | None:
    """调用 SAIG markyin 图片生成接口（wan2.7-image-pro），返回图片二进制。

    多 key 池轮询切换：429/503 自动冷却换下一个 key，全部挂掉才返回 None。
    """
    _ensure_pool()
    if not _KEY_POOL:
        return None
    body = json.dumps({
        "model": model or settings.markyin_image_model,
        "prompt": prompt,
        "n": 1,
        "size": size,
        "stream": False,
    })

    total = len(_KEY_POOL)
    async with httpx.AsyncClient(timeout=180, follow_redirects=True, trust_env=False) as c:
        for _ in range(total + 1):
            async with _POOL_LOCK:
                key = _pick_key()
            if key is None:
                log.warning("Image pool 全部熔断，放弃")
                return None
            try:
                r = await c.post(
                    f"{settings.markyin_base_url}/images/generations",
                    headers={"Authorization": f"Bearer {key}"},
                    content=body,
                )
                if r.status_code == 200:
                    _ok_key(key)
                    data = r.json().get("data", [])
                    if not data:
                        log.warning("Image API returned empty data (key ...%s)", key[-12:])
                        return None
                    item = data[0]
                    if item.get("url"):
                        img = await c.get(item["url"])
                        if img.status_code == 200:
                            return img.content
                        log.warning("Image download failed: %d", img.status_code)
                        return None
                    if item.get("b64_json"):
                        import base64
                        return base64.b64decode(item["b64_json"])
                # 非 200：分类冷却
                err_body = r.text[:200]
                if r.status_code in (401, 403):
                    _bad_key(key)
                    log.warning("Image key auth 永久失败: ...%s HTTP %d", key[-12:], r.status_code)
                    break  # auth 永久坏，整池不再试
                if r.status_code == 429:
                    _cool_key(key, _COOLDOWN_429)
                    log.info("Image key 429 冷却 %ds: ...%s", _COOLDOWN_429, key[-12:])
                    continue
                if r.status_code == 503:
                    _cool_key(key, _COOLDOWN_503)
                    log.info("Image key 503 冷却 %ds: ...%s", _COOLDOWN_503, key[-12:])
                    continue
                _cool_key(key, _COOLDOWN_NET)
                log.warning("Image API %d: %s (key ...%s)", r.status_code, err_body, key[-12:])
            except Exception as e:
                _cool_key(key, _COOLDOWN_NET)
                log.warning("Image generation failed: %s (key ...%s)", str(e)[:120], key[-12:])
    return None


# ─── embeddings（单 provider，不变） ──────────────────────────────

async def embed(text: str, *, model: str | None = None) -> list[float]:
    """Get an embedding vector for a text.

    DeepSeek 不支持 embeddings API，所以这里只尝试支持 embeddings 的提供商。
    """
    embedding_providers = settings.embedding_providers
    if not embedding_providers:
        log.warning("No embedding-capable provider configured — returning empty vector (keyword clustering fallback)")
        return []

    for provider in embedding_providers:
        config = settings.get_llm_config(provider)
        if not config or not config.get("api_key"):
            continue
        try:
            client = AsyncOpenAI(
                api_key=config["api_key"],
                base_url=config["base_url"],
                http_client=httpx.AsyncClient(timeout=60, trust_env=False),
            )
            resp = await client.embeddings.create(
                model=model or settings.embedding_model,
                input=text[:8000],
            )
            await client.aclose()
            return resp.data[0].embedding
        except Exception as e:
            log.warning("Embedding failed via %s: %s, trying next...", provider, str(e)[:120])
            try:
                await client.aclose()
            except Exception:
                pass
            continue

    log.warning("All embedding providers failed — returning empty vector (keyword clustering fallback)")
    return []
