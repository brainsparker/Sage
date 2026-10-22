"""
You.com 搜索 Provider

设置 YDC_API_KEY 时使用付费接口 (POST https://ydc-index.io/v1/search)。
未设置 key 时，可通过 YOU_SEARCH_KEYLESS=1 显式启用免费接口
(GET https://api.you.com/v1/agents/search，每个 IP 每天 100 次)。
"""

import asyncio

import httpx

from .base import BaseSearchProvider, SearchResult

KEYED_ENDPOINT = "https://ydc-index.io/v1/search"
KEYLESS_ENDPOINT = "https://api.you.com/v1/agents/search"
USER_AGENT = "youdotcom-integration/ZHangZHengEric-Sage"
MAX_RETRY_AFTER_SECONDS = 10.0

_TIME_RANGES = {"day", "week", "month", "year"}


class YouSearchError(RuntimeError):
    """You.com 搜索请求失败"""


def _retry_after_seconds(value: str) -> float | None:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if seconds < 0:
        return None
    return seconds


class YouProvider(BaseSearchProvider):
    """You.com 搜索 Provider (可选，支持无 key 模式)"""

    name = "you"
    env_key = "YDC_API_KEY"
    keyless_env_flag = "YOU_SEARCH_KEYLESS"
    supports_images = False
    supports_time_range = True

    @classmethod
    def get_required_env_vars(cls) -> dict:
        """获取必需的环境变量说明"""
        return {
            cls.env_key: {
                "description": "You.com Search API Key (可选，设置后使用付费接口)",
                "required": False,
                "url": "https://you.com/platform",
            },
            cls.keyless_env_flag: {
                "description": "设为 1 以在无 key 时启用 You.com 免费接口 (每个 IP 每天 100 次)",
                "required": False,
                "url": "https://you.com/docs",
            },
        }

    @classmethod
    def get_config_example(cls) -> str:
        """获取配置示例"""
        return """# You.com 搜索 (二选一)
export YDC_API_KEY=your_api_key_here
# 或者无 key 模式 (每个 IP 每天 100 次)
export YOU_SEARCH_KEYLESS=1"""

    def _build_request(self, query: str, count: int, time_range: str) -> dict:
        params = {"query": query, "count": max(1, min(count, 100))}
        if time_range in _TIME_RANGES:
            params["freshness"] = time_range
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
            headers["Content-Type"] = "application/json"
            return {
                "method": "POST",
                "url": KEYED_ENDPOINT,
                "headers": headers,
                "json": params,
            }
        return {
            "method": "GET",
            "url": KEYLESS_ENDPOINT,
            "headers": headers,
            "params": params,
        }

    async def _send(self, client: httpx.AsyncClient, request: dict) -> httpx.Response:
        response = await client.request(**request, timeout=15.0)
        if response.status_code == 429:
            delay = _retry_after_seconds(response.headers.get("Retry-After", ""))
            if delay is None or delay > MAX_RETRY_AFTER_SECONDS:
                raise YouSearchError(
                    "You.com 搜索触发限流 (429)"
                    + (f"，请 {delay:.0f} 秒后重试" if delay is not None else "")
                )
            await asyncio.sleep(delay)
            response = await client.request(**request, timeout=15.0)

        status = response.status_code
        if status in (401, 403):
            raise YouSearchError(f"You.com 搜索鉴权失败 ({status})，请检查 YDC_API_KEY")
        if status == 402:
            raise YouSearchError(
                "You.com 搜索额度已用完 (402)。免费接口每个 IP 每天 100 次，"
                "可设置 YDC_API_KEY 使用付费接口"
            )
        if status == 429:
            raise YouSearchError("You.com 搜索触发限流 (429)")
        response.raise_for_status()
        return response

    async def search_web(
        self, query: str, count: int, time_range: str = ""
    ) -> list[SearchResult]:
        """使用 You.com 搜索"""
        request = self._build_request(query, count, time_range)
        async with httpx.AsyncClient() as client:
            response = await self._send(client, request)
            data = response.json()

        results = []
        sections = data.get("results") or {}
        for item in sections.get("web") or []:
            snippets = item.get("snippets") or []
            results.append(
                SearchResult(
                    title=item.get("title", ""),
                    url=item.get("url", ""),
                    snippet=item.get("description")
                    or (snippets[0] if snippets else ""),
                    source="you.com",
                )
            )
        return results[:count]
