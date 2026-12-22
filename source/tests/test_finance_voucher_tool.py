"""Isolated contract tests. No exchange with the live Hub or ERP."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import quote

import httpx
from agentscope.message import ToolResultState

from qwenpaw.agents.tools import finance_voucher as tool
from qwenpaw.runtime.prompt_contributors import ProtectedExecutionContractContributor


class VoucherClientTests(unittest.TestCase):
    job = "a" * 32
    payload = dict(company="甲骨易（北京）语言科技股份有限公司", start="2026-12-01", end="2026-12-04")

    def setUp(self):
        self.requests = []
        self.responses = []
        self.env = self.enterContext(patch.dict(os.environ, {
            "QWENPAW_HUB_ENDPOINT": "http://127.0.0.1:9910",
            "QWENPAW_RUNTIME_INTERNAL_TOKEN": "test-only",
            "QWENPAW_HUB_RUNTIME_ID": "rt-test",
        }))
        self.enterContext(patch("qwenpaw.app.agent_context.peek_current_agent_id", return_value="agent-test"))
        self.enterContext(patch.object(tool.asyncio, "sleep", new_callable=AsyncMock))
        client = httpx.AsyncClient

        def build(**kwargs):
            self.assertFalse(kwargs["trust_env"])
            self.assertFalse(kwargs["follow_redirects"])
            return client(transport=httpx.MockTransport(self.handle), **kwargs)

        self.enterContext(patch.object(tool.httpx, "AsyncClient", side_effect=build))

    def handle(self, request):
        self.requests.append(request)
        self.assertEqual(request.headers["Authorization"], "Bearer test-only")
        return self.responses.pop(0)

    def invoke(self, **kwargs):
        return asyncio.run(tool.run_finance_voucher(**kwargs))

    def test_registration_and_prompt(self):
        desc = tool.run_finance_voucher._tool_descriptor
        self.assertEqual(desc.requires_skills, ("bid-payment-kingdee-import",))
        prompt = ProtectedExecutionContractContributor().contribute_sync
        self.assertNotIn(desc.name, prompt(SimpleNamespace(extras={})))
        self.assertIn(desc.name, prompt(SimpleNamespace(extras={"finance_voucher_available": True})))

    def test_post_then_poll_once_and_emit_all_verified_files(self):
        names = ["凭证引入.xlsx", "复核.html"]
        files = [{"name": n, "url": "file:///__bestfinance_delivered__/" + "1" * 64 + "/" + quote(n)}
                 for n in names]
        self.responses = [
            httpx.Response(200, json={"job_id": self.job, "status": "queued"}),
            httpx.Response(200, json={"job_id": self.job, "status": "completed", "files": files}),
        ]
        result = self.invoke(**self.payload, kind="personal")
        self.assertEqual(result.state, ToolResultState.SUCCESS)
        self.assertEqual([b.name for b in result.content if b.type == "data"], names)
        self.assertEqual([r.method for r in self.requests], ["POST", "GET"])
        self.assertEqual(json.loads(self.requests[0].content), {
            **self.payload, "kind": "personal", "action": "generate", "agent_id": "agent-test",
        })
        self.assertEqual(self.requests[1].url.path, "/internal/finance-vouchers/rt-test/" + self.job)

    def test_invalid_requests_never_contact_hub(self):
        for extra in ({"start": "2026-12-05"}, {"end": "20261202"}, {"kind": "override"},
                      {"action": "exec"}, {"replaces": self.job}, {"job_id": "../"},
                      {"job_id": self.job}, {"bank_book": "../other.xlsx"}, {"pending_book": "input.py"}):
            result = self.invoke(**{**self.payload, **extra})
            self.assertEqual(result.state, ToolResultState.ERROR)
        self.env["QWENPAW_HUB_ENDPOINT"] = "https://untrusted.invalid"
        self.assertEqual(self.invoke(**self.payload).state, ToolResultState.ERROR)
        self.assertFalse(self.requests)

    def test_workbook_and_resume(self):
        self.responses = [httpx.Response(200, json={"job_id": self.job, "status": "running"}),
                          httpx.Response(200, json={"job_id": self.job, "status": "completed"})]
        with tempfile.TemporaryDirectory() as wd, patch.object(tool, "_WAIT_SECONDS", 0), \
                patch("qwenpaw.config.context.get_current_workspace_dir", return_value=Path(wd)):
            (Path(wd) / "流水.xlsx").touch()
            first = self.invoke(**self.payload, bank_book="流水.xlsx", action="preview", replaces="1" * 32)
            self.assertIn(self.job, first.content[0].text)
            self.assertEqual(json.loads(self.requests[0].content)["bank_book"], "流水.xlsx")
            self.assertEqual(self.invoke(job_id=self.job).state, ToolResultState.SUCCESS)
            self.assertEqual([r.method for r in self.requests], ["POST", "GET"])

    def test_reject_wrong_job_or_untrusted_download(self):
        self.responses = [
            httpx.Response(200, json={"job_id": "b" * 32, "status": "completed"}),
            httpx.Response(200, json={"job_id": self.job, "status": "completed",
                                      "files": [{"name": "file", "url": "file:///tmp/file"}]}),
            httpx.Response(503, text="test-only"),
        ]
        for _ in range(3):
            result = self.invoke(job_id=self.job)
            self.assertEqual(result.state, ToolResultState.ERROR)
            self.assertNotIn("test-only", result.content[0].text)
            self.assertIn(self.job, result.content[0].text)
