"""Read-only result scoping through the native operator HTTP boundary."""
import unittest
from unittest.mock import patch
from uuid import uuid5

import httpx

import test_native_http as native_http
from test_native_http import native_client, ticket


class ResultScopeTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        if not hasattr(native_http.NativeHTTPTests, "app"):
            native_http.NativeHTTPTests.setUpClass()
        cls.app = native_http.NativeHTTPTests.app

    async def test_date_selects_its_workflow_before_pagination_and_keeps_owner_guard(self):
        from bestfinance_ar.api import FinanceService
        from bestfinance_ar.identity import NAMESPACE
        calls = []
        owner = str(uuid5(NAMESPACE, "scope-alice"))
        batch = {"id":"batch-ui", "owner_id":owner, "skill_id":"ar-hexiao-daily-lab",
            "workflows":[{"id":"wf-first", "reconciliation_date":"2026-09-17"},
                         {"id":"wf-second", "reconciliation_date":"2026-09-18"}]}

        async def core_call(_service, method, path, **kwargs):
            calls.append((method,path,kwargs.get("params")))
            if path == "/workflow-batches/batch-ui":
                return httpx.Response(200,json=batch)
            return httpx.Response(200,json={"total":1,"groups":[],"dates":[]})

        with patch.object(FinanceService, "call", core_call):
            async with native_client(transport=httpx.ASGITransport(app=self.app),base_url="http://test") as client:
                response = await client.get("/api/ar-fast/batches/batch-ui/result-details?reconciliation_date=2026-09-18&category=hold&offset=20&limit=20",headers=ticket("scope-alice"))
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(calls[-1],("GET","/workflows/wf-second/result-details",{"category":"hold","offset":20,"limit":20}))
                response = await client.get("/api/ar-fast/batches/batch-ui/result-details",headers=ticket("scope-alice"))
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(calls[-1][1],"/workflow-batches/batch-ui/result-details")
                response = await client.get("/api/ar-fast/batches/batch-ui/result-details?reconciliation_date=2026-09-19",headers=ticket("scope-alice"))
                self.assertEqual(response.status_code,404)
                count=len(calls)
                response = await client.get("/api/ar-fast/batches/batch-ui/result-details?reconciliation_date=2026-09-18",headers=ticket("scope-bob"))
                self.assertEqual(response.status_code,404)
                self.assertEqual(len(calls),count+1,"Foreign batch must not read any result records")
