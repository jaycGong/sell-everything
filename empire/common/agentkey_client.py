"""AgentKey 客户端 — MCP over HTTP 封装，统一外部数据接入。

AgentKey 是 MCP 协议的统一数据接入层，提供 2000+ 工具：
- search: 全网搜索
- scrape: 网页抓取
- social: 社交平台公开数据（微博、知乎、小红书、B站、抖音、X、Reddit等）
- crypto: 区块链/加密数据
- finance: 财经、股票
- ecommerce: 电商商品
- business: 企业工商信息
- weather: 天气
- travel: 旅游（机票酒店）

MCP 协议: https://modelcontextprotocol.io/
"""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from config.settings import settings

log = logging.getLogger("empire.agentkey")


class AgentKeyClient:
    """AgentKey MCP 客户端 — 通过 HTTP JSON-RPC 调用远程工具。"""

    def __init__(self):
        self.api_key = settings.agentkey_api_key
        self.base_url = settings.agentkey_base_url
        self.enabled = settings.agentkey_enabled and bool(self.api_key)
        self._client: httpx.AsyncClient | None = None
        self._initialized = False
        # 常用工具缓存（避免每次都 find_tools）
        self._tool_cache: dict[str, str] = {}

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=60.0,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
            )
        return self._client

    async def _ensure_initialized(self):
        """初始化 MCP 会话（只需一次）。"""
        if self._initialized:
            return
        if not self.enabled:
            return
        try:
            await self._rpc("initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "clientInfo": {"name": "sell-everything", "version": "1.0.0"},
            })
            self._initialized = True
            log.info("AgentKey MCP initialized")
        except Exception as e:
            log.error("AgentKey init failed: %s", e)
            raise

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """发送 JSON-RPC 请求。"""
        import uuid
        msg_id = str(uuid.uuid4())[:8]
        payload = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "method": method,
            "params": params or {},
        }
        client = self._get_client()
        try:
            resp = await client.post(self.base_url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            if "error" in data:
                err = data["error"]
                code = err.get("code", -1)
                msg = err.get("message", "Unknown error")
                log.error("AgentKey RPC error [%s]: %s", code, msg)
                raise ValueError(f"AgentKey error [{code}]: {msg}")
            return data.get("result", {})
        except Exception as e:
            log.error("AgentKey RPC failed: %s", e)
            raise

    async def _call_mcp_tool(self, name: str, arguments: dict | None = None) -> Any:
        """调用一个 MCP 工具，返回解析后的结果（自动从 content.text 解析 JSON）。"""
        result = await self._rpc("tools/call", {
            "name": name,
            "arguments": arguments or {},
        })
        content = result.get("content", [])
        if not content:
            return None
        # content 是列表，取第一项的 text
        first = content[0]
        if isinstance(first, dict) and "text" in first:
            text = first["text"].strip()
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
        return first

    # ============================================================
    # 基础工具（MCP 层原语）
    # ============================================================

    async def find_tools(self, q: str = "", prefix: str = "") -> list[dict[str, Any]]:
        """搜索可用工具。

        Args:
            q: 自然语言查询
            prefix: 分类前缀，如 "search"、"social"

        Returns:
            工具列表 [{name, description, cost, ...}, ...]
        """
        await self._ensure_initialized()
        if not self.enabled:
            return []
        try:
            result = await self._call_mcp_tool("find_tools", {
                **({"q": q} if q else {}),
                **({"prefix": prefix} if prefix else {}),
            })
            if isinstance(result, dict):
                tools = result.get("tools", result.get("items", []))
                return tools if isinstance(tools, list) else []
            return []
        except Exception as e:
            log.warning("find_tools failed: %s", e)
            return []

    async def describe_tool(self, name: str) -> dict[str, Any] | None:
        """获取工具参数 schema 和费用信息。"""
        await self._ensure_initialized()
        if not self.enabled:
            return None
        try:
            result = await self._call_mcp_tool("describe_tool", {"name": name})
            return result if isinstance(result, dict) else None
        except Exception as e:
            log.warning("describe_tool failed: %s", e)
            return None

    async def execute_tool(self, name: str, **params) -> Any:
        """执行工具调用，返回原始 data 结果。

        注意：这是计费调用，使用前请确认成本。
        """
        await self._ensure_initialized()
        if not self.enabled:
            raise RuntimeError("AgentKey is not enabled")
        try:
            result = await self._call_mcp_tool("execute_tool", {
                "name": name,
                "params": params,
            })
            # execute_tool 返回 {category, data, provider, took_ms}
            if isinstance(result, dict) and "data" in result:
                return result["data"]
            return result
        except Exception as e:
            log.error("execute_tool failed for %s: %s", name, e)
            raise

    # ============================================================
    # 常用便捷方法（语义层）
    # ============================================================

    async def search_web(self, query: str, num_results: int = 10) -> list[dict[str, str]]:
        """全网搜索（使用 Brave 搜索引擎）。

        Args:
            query: 搜索关键词
            num_results: 返回结果数量（最大 20）

        Returns:
            [{"title": "...", "url": "...", "snippet": "..."}, ...]
        """
        try:
            data = await self.execute_tool("Brave/getWebSearch", q=query, count=num_results)
            # data.web.results 是搜索结果列表
            results = []
            if isinstance(data, dict):
                web = data.get("web", data.get("results", {}))
                if isinstance(web, dict):
                    items = web.get("results", [])
                elif isinstance(web, list):
                    items = web
                else:
                    items = []
                for item in items:
                    if isinstance(item, dict):
                        results.append({
                            "title": item.get("title", ""),
                            "url": item.get("url", ""),
                            "snippet": item.get("description", item.get("snippet", "")),
                        })
            return results
        except Exception as e:
            log.warning("search_web failed: %s", e)
            return []

    async def scrape_url(self, url: str, only_main_text: bool = True) -> str:
        """抓取网页正文（使用 Firecrawl）。

        Args:
            url: 网页 URL
            only_main_text: 只提取正文（默认 True）

        Returns:
            网页正文文本
        """
        try:
            data = await self.execute_tool("Firecrawl/scrape", url=url)
            # Firecrawl 返回 {success: true, data: {...}}
            if isinstance(data, dict):
                inner = data.get("data", data)
                if isinstance(inner, dict):
                    return inner.get("markdown", inner.get("content", inner.get("text", "")))
                return str(inner)
            return str(data) if data else ""
        except Exception as e:
            log.warning("scrape_url failed: %s", e)
            return ""

    async def get_weibo_hot(self) -> list[dict[str, Any]]:
        """获取微博热搜榜。

        Returns:
            [{"rank": 1, "title": "...", "hot_value": "...", "url": "..."}, ...]
        """
        try:
            data = await self.execute_tool(
                "TikHub/fetch_hot_search_api_v1_weibo_web_v2_fetch_hot_search_get"
            )
            # 返回结构: {code:200, data: {hotgovs: [...], realtime: [...]}}
            items = []
            if isinstance(data, dict):
                inner = data.get("data", data)
                if isinstance(inner, dict):
                    # realtime 是实时热搜
                    realtime = inner.get("realtime", inner.get("hotgovs", []))
                    for i, item in enumerate(realtime):
                        if isinstance(item, dict):
                            items.append({
                                "rank": item.get("rank", i + 1),
                                "title": item.get("word", item.get("note", "")),
                                "hot_value": item.get("num", item.get("hot_word_trend", "")),
                                "url": item.get("url", f"https://s.weibo.com/weibo?q={item.get('word', '')}"),
                                "category": item.get("category", ""),
                            })
            return items
        except Exception as e:
            log.warning("get_weibo_hot failed: %s", e)
            return []

    async def get_zhihu_hot(self) -> list[dict[str, Any]]:
        """获取知乎热榜。"""
        try:
            tools = await self.find_tools(q="zhihu hot list")
            if not tools:
                return []
            tool_name = tools[0].get("name")
            data = await self.execute_tool(tool_name)
            items = []
            # 尝试解析不同结构
            if isinstance(data, dict):
                inner = data.get("data", data)
                if isinstance(inner, dict):
                    lst = inner.get("data", inner.get("list", inner.get("items", [])))
                elif isinstance(inner, list):
                    lst = inner
                else:
                    lst = []
            elif isinstance(data, list):
                lst = data
            else:
                lst = []
            for i, item in enumerate(lst):
                if isinstance(item, dict):
                    items.append({
                        "rank": item.get("rank", i + 1),
                        "title": item.get("title", item.get("name", "")),
                        "hot_value": item.get("hot", item.get("heat", "")),
                        "url": item.get("url", ""),
                    })
            return items
        except Exception as e:
            log.warning("get_zhihu_hot failed: %s", e)
            return []

    async def get_account_info(self) -> dict[str, Any]:
        """获取账户信息（剩余额度、服务状态）。免费调用。"""
        try:
            result = await self._call_mcp_tool("agentkey_account", {})
            if isinstance(result, dict):
                return result
            return {"raw": result}
        except Exception as e:
            log.warning("get_account_info failed: %s", e)
            return {"error": str(e)}

    async def close(self):
        """关闭 HTTP 客户端。"""
        if self._client:
            await self._client.aclose()
            self._client = None


# 全局单例
agentkey = AgentKeyClient()
