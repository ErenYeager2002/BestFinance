import importlib
import unittest
from unittest.mock import patch

import httpx

web_tools = importlib.import_module("qwenpaw.agents.tools.web_search")


class WebFetchFailureHandlingTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_only_timeout_retries_then_returns_success(self):
        calls = []
        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                raise httpx.ReadTimeout("synthetic timeout", request=request)
            return httpx.Response(200, text="<p>recovered</p>", headers={"content-type": "text/html"})
        real_client = httpx.AsyncClient
        with patch.object(web_tools.httpx, "AsyncClient", side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)):
            result = await web_tools.web_fetch("https://example.test/read-only")
        self.assertEqual(len(calls), 2)
        self.assertEqual(result.state, "success")
        self.assertIn("recovered", str(result.content))

    async def test_temporary_failure_stops_after_three_attempts(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(503)
        real_client = httpx.AsyncClient
        with patch.object(web_tools.httpx, "AsyncClient", side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)):
            result = await web_tools.web_fetch("https://example.test/read-only")
        self.assertEqual(len(calls), 3)
        self.assertEqual(result.state, "error")
        self.assertEqual(result.metadata["attempts"], 3)
        self.assertFalse(result.metadata["automatic_retry_allowed"])

    async def test_authentication_stops_without_fallback_or_extra_attempts(self):
        for status in (401, 403):
            with self.subTest(status=status):
                calls = []
                def handler(request):
                    calls.append(request)
                    return httpx.Response(status)
                real_client = httpx.AsyncClient
                with patch.object(web_tools.httpx, "AsyncClient", side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)):
                    result = await web_tools.web_fetch("https://example.test/private")
                self.assertEqual(len(calls), 1)
                self.assertEqual(result.metadata["error_category"], "authentication_or_permission")
                self.assertIn("Do not retry via curl", str(result.content))

    async def test_certificate_error_never_disables_verification(self):
        import ssl
        options = []
        def handler(request):
            raise httpx.ConnectError("certificate", request=request) from ssl.SSLError("invalid certificate")
        real_client = httpx.AsyncClient
        def client(**kw):
            options.append(kw)
            return real_client(transport=httpx.MockTransport(handler), **kw)
        with patch.object(web_tools.httpx, "AsyncClient", side_effect=client):
            result = await web_tools.web_fetch("https://example.test/read-only")
        self.assertEqual(len(options), 1)
        self.assertTrue(options[0].get("verify", True))
        self.assertEqual(result.metadata["error_category"], "certificate_error")

    async def test_invalid_content_is_not_retried(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(200, content=b"binary", headers={"content-type": "application/octet-stream"})
        real_client = httpx.AsyncClient
        with patch.object(web_tools.httpx, "AsyncClient", side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)):
            result = await web_tools.web_fetch("https://example.test/file")
        self.assertEqual(len(calls), 1)
        self.assertEqual(result.metadata["error_category"], "unsupported_input_or_content")

    async def test_cancel_is_not_retried(self):
        import asyncio
        calls = []
        def handler(request):
            calls.append(request)
            raise asyncio.CancelledError()
        real_client = httpx.AsyncClient
        with patch.object(web_tools.httpx, "AsyncClient", side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)):
            with self.assertRaises(asyncio.CancelledError):
                await web_tools.web_fetch("https://example.test/read-only")
        self.assertEqual(len(calls), 1)

    async def test_search_authentication_failure_stops_provider(self):
        from unittest.mock import AsyncMock, Mock
        request=httpx.Request("GET","https://example.test/search")
        provider=Mock();provider.search=AsyncMock(side_effect=httpx.HTTPStatusError("unauthorized",request=request,response=httpx.Response(401,request=request)))
        with patch.object(web_tools,"get_search_provider",return_value=provider):
            result=await web_tools.web_search("synthetic query")
        provider.search.assert_awaited_once()
        self.assertEqual(result.state,"error")
        self.assertEqual(result.metadata["error_category"],"authentication_or_permission")
        self.assertIn("Do not retry via curl",str(result.content))

    async def test_provider_configuration_failure_does_not_count_a_request(self):
        with patch.object(web_tools, "get_search_provider", side_effect=ValueError("synthetic missing config")):
            result = await web_tools.web_search("synthetic query")
        self.assertEqual(result.state, "error")
        self.assertEqual(result.metadata["provider_calls"], 0)
        self.assertFalse(result.metadata["automatic_retry_allowed"])
