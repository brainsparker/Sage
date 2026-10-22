import asyncio
import os
import unittest
from unittest.mock import patch

import httpx

from mcp_servers.search.search_providers.you_provider import (
    KEYED_ENDPOINT,
    KEYLESS_ENDPOINT,
    USER_AGENT,
    YouProvider,
    YouSearchError,
)

SAMPLE = {
    "results": {
        "web": [
            {
                "title": "asyncio",
                "url": "https://docs.python.org/3/library/asyncio.html",
                "description": "Asynchronous I/O",
                "snippets": ["snippet"],
            },
            {
                "title": "No description",
                "url": "https://example.com",
                "snippets": ["first"],
            },
        ]
    }
}


def _run(provider, handler, **kwargs):
    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    def client_factory(*args, **kw):
        kw["transport"] = transport
        return real_client(*args, **kw)

    with patch(
        "mcp_servers.search.search_providers.you_provider.httpx.AsyncClient",
        client_factory,
    ):
        return asyncio.run(provider.search_web("python asyncio", 5, **kwargs))


class TestYouSearchProvider(unittest.TestCase):
    def test_keyless_uses_get_with_user_agent(self):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json=SAMPLE)

        results = _run(YouProvider(""), handler, time_range="week")
        request = seen[0]
        self.assertEqual(request.method, "GET")
        self.assertTrue(str(request.url).startswith(KEYLESS_ENDPOINT))
        self.assertEqual(request.url.params["query"], "python asyncio")
        self.assertEqual(request.url.params["freshness"], "week")
        self.assertEqual(request.headers["User-Agent"], USER_AGENT)
        self.assertNotIn("X-API-Key", request.headers)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].snippet, "Asynchronous I/O")
        self.assertEqual(results[1].snippet, "first")

    def test_keyed_uses_post_with_api_key(self):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, json=SAMPLE)

        _run(YouProvider("secret"), handler)
        request = seen[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(str(request.url), KEYED_ENDPOINT)
        self.assertEqual(request.headers["X-API-Key"], "secret")
        self.assertIn(b'"query"', request.content)

    def test_auth_and_quota_errors(self):
        for status in (401, 403, 402):
            with self.subTest(status=status):
                with self.assertRaises(YouSearchError) as ctx:
                    _run(YouProvider("bad"), lambda r, s=status: httpx.Response(s))
                self.assertIn(str(status), str(ctx.exception))

    def test_429_honors_short_retry_after(self):
        calls = []

        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            return httpx.Response(200, json=SAMPLE)

        results = _run(YouProvider(""), handler)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(results), 2)

    def test_429_with_long_retry_after_fails_fast(self):
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(429, headers={"Retry-After": "3600"})

        with self.assertRaises(YouSearchError):
            _run(YouProvider(""), handler)
        self.assertEqual(len(calls), 1)

    def test_provider_is_opt_in(self):
        from mcp_servers.search.unified_search_server import get_available_providers

        clean = {
            k: v
            for k, v in os.environ.items()
            if k not in ("YDC_API_KEY", "YOU_SEARCH_KEYLESS")
        }
        with patch.dict(os.environ, clean, clear=True):
            self.assertNotIn("you", [p.name for p in get_available_providers()])
        with patch.dict(os.environ, {**clean, "YOU_SEARCH_KEYLESS": "1"}, clear=True):
            self.assertIn("you", [p.name for p in get_available_providers()])
        with patch.dict(os.environ, {**clean, "YDC_API_KEY": "k"}, clear=True):
            names = {p.name: p for p in get_available_providers()}
            self.assertEqual(names["you"].api_key, "k")


if __name__ == "__main__":
    unittest.main()
