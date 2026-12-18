"""Unified LLM client — multi-provider with automatic fallback.

Supports:
  - Multi-provider: OpenAI → DeepSeek → OpenRouter → Gemini → Volc (auto-select first available)
  - Provider fallback: if one provider fails (auth, rate limit), automatically tries next
  - structured JSON output (function-calling / response_format)
  - fast vs strong model tiers
  - graceful degradation when no API key is configured (returns heuristic stubs)
"""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx
from openai import AsyncOpenAI

from config.settings import settings

log = logging.getLogger("empire.llm")

_client: AsyncOpenAI | None = None
_active_provider: str = ""
_active_models: dict[str, str] = {}


def _get_client() -> AsyncOpenAI | None:
    """获取缓存的 LLM 客户端 — 如未初始化则选择第一个可用提供商。"""
    global _client, _active_provider, _active_models
    if _client is not None:
        return _client

    available = settings.available_llm_providers
    if not available:
        log.warning("No LLM provider configured — returning empty responses")
        return None

    for provider in available:
        config = settings.get_llm_config(provider)
        if not config or not config.get("api_key"):
            continue
        try:
            _client = AsyncOpenAI(
                api_key=config["api_key"],
                base_url=config["base_url"],
                http_client=httpx.AsyncClient(timeout=120),
            )
            _active_provider = provider
            _active_models = config.get("models", {})
            _fast_model = _active_models.get("fast", "unknown")
            log.info("LLM provider selected: %s (fast model: %s)", provider, _fast_model)
            return _client
        except Exception as e:
            log.warning("Failed to init provider %s: %s, trying next...", provider, e)
            continue

    log.error("All LLM providers failed to initialize")
    return None


def _invalidate_client() -> None:
    """清除缓存的客户端 — 在认证失败后调用，使下次 _get_client 选择新提供商。"""
    global _client, _active_provider, _active_models
    if _client is not None:
        try:
            import asyncio
            asyncio.get_event_loop().create_task(_client.aclose())
        except Exception:
            pass
    _client = None
    _active_provider = ""
    _active_models = {}


def get_active_model(tier: str = "fast") -> str:
    """获取当前活跃提供商的模型名。"""
    if _active_models:
        return _active_models.get(tier, _active_models.get("fast", "gpt-4o-mini"))
    return settings.llm_fast_model if tier == "fast" else settings.llm_strong_model


async def chat(
    messages: list[dict],
    *,
    model: str | None = None,
    json_mode: bool = False,
    temperature: float = 0.3,
    max_tokens: int = 4096,
    tier: str = "fast",
) -> str:
    """Send a chat completion with multi-provider fallback.

    Tries each available provider in order. If one fails (auth, rate limit, etc.),
    invalidates the cache and retries with the next provider.
    Returns the assistant text, or "" if all providers fail.

    Args:
        model: Explicit model name. If it doesn't match the provider's models,
               the provider's tier model is used instead.
        tier: Model tier ("fast" or "strong") used when model is None or doesn't match.
    """
    available = settings.available_llm_providers
    if not available:
        log.warning("No LLM provider configured — returning empty response")
        return ""

    last_error: Exception | None = None

    for provider in available:
        config = settings.get_llm_config(provider)
        if not config or not config.get("api_key"):
            continue

        client = AsyncOpenAI(
            api_key=config["api_key"],
            base_url=config["base_url"],
            http_client=httpx.AsyncClient(timeout=120),
        )
        models = config.get("models", {})
        provider_model_names = set(models.values())

        # Resolve model: if explicitly passed and belongs to this provider, use it.
        # Otherwise, use the provider's tier model.
        if model and model in provider_model_names:
            actual_model = model
        else:
            actual_model = models.get(tier, models.get("fast", "gpt-4o-mini"))
            if model and model != actual_model:
                log.debug("Model '%s' not in provider %s, using '%s' instead", model, provider, actual_model)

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

            # Cache the working provider for future calls
            global _client, _active_provider, _active_models
            _client = client
            _active_provider = provider
            _active_models = models
            log.debug("LLM call succeeded via provider: %s", provider)
            return content

        except Exception as e:
            last_error = e
            err_str = str(e).lower()
            if any(kw in err_str for kw in ("auth", "401", "403", "api key", "invalid")):
                log.warning("Provider %s auth failed, trying next provider...", provider)
            else:
                log.warning("Provider %s error: %s, trying next...", provider, str(e)[:120])
            continue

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
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Try to extract JSON from a code-fenced response
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end != -1:
            try:
                return json.loads(raw[start : end + 1])
            except json.JSONDecodeError:
                pass
        log.error("LLM returned non-JSON: %s", raw[:200])
        return {}


async def embed(text: str, *, model: str | None = None) -> list[float]:
    """Get an embedding vector for a text.

    DeepSeek 不支持 embeddings API，所以这里只尝试支持 embeddings 的提供商。
    如果所有提供商都不支持或失败，返回空列表（系统将降级为关键词聚类）。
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
                http_client=httpx.AsyncClient(timeout=60),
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
