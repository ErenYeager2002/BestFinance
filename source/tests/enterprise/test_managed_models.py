# Central model/key isolation and live authorization contracts.
from __future__ import annotations

import json
import unittest

import test_permissions as fixtures


class ManagedModelApiTests(unittest.TestCase):
    setUp = fixtures.PermissionApiTests.setUp
    tearDown = fixtures.PermissionApiTests.tearDown
    headers = fixtures.PermissionApiTests.headers

    def test_employee_can_use_assigned_model_without_receiving_connection_secret(self):
        admin = self.headers(self.admin)
        employee = self.headers(self.employee)
        secret = "fixture-model-secret-not-for-employee"
        connected = self.client.post("/api/hub/admin/model-connections", headers=admin, json={
            "id": "deepseek", "revision": 0, "name": "DeepSeek", "protocol": "chat",
            "base_url": "https://provider.example.invalid/v1", "api_key": secret,
        })
        self.assertEqual(connected.status_code, 201, connected.text)
        self.assertNotIn(secret, connected.text)
        model = {"id": "finance-flash", "revision": 0, "name": "Finance Flash", "connection_id": "deepseek",
                 "upstream_model": "deepseek-flash", "user_ids": [self.employee.user_id]}
        published = self.client.post("/api/hub/admin/models", headers=admin, json=model)
        self.assertEqual(published.status_code, 201, published.text)
        own = self.client.get("/api/hub/me/models", headers=employee)
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual([item["id"] for item in own.json()["models"]], ["finance-flash"])
        self.assertNotIn(secret, own.text)
        self.assertNotIn("base_url", own.text)
        self.assertEqual(self.client.get("/api/hub/admin/model-connections", headers=employee).status_code, 403)
        self.assertEqual(self.client.get("/api/hub/me/models", headers=self.headers(self.peer)).json()["models"], [])
        infer = "/api/hub/inference/finance-flash/chat/completions"
        used = self.client.post(infer, headers=employee, json={
            "model": "finance-flash", "messages": [{"role": "user", "content": "Say ok"}],
        })
        self.assertEqual(used.status_code, 200, used.text)
        request = self.upstream_calls[-1]
        self.assertEqual(str(request.url), "https://provider.example.invalid/v1/chat/completions")
        self.assertEqual(request.headers["Authorization"], "Bearer " + secret)
        self.assertEqual(json.loads(request.content)["model"], "deepseek-flash")
        before = len(self.upstream_calls)
        peer = self.client.post(infer, headers=self.headers(self.peer), json={"messages": []})
        self.assertEqual(peer.status_code, 404)
        forged = self.client.post(infer, headers=employee, json={"model": "privileged-model", "messages": []})
        self.assertEqual(forged.status_code, 403)
        self.assertEqual(len(self.upstream_calls), before)
        model.update(revision=1, user_ids=[])
        revoked = self.client.put("/api/hub/admin/models/finance-flash", headers=admin, json=model)
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(self.client.post(infer, headers=employee, json={"messages": []}).status_code, 404)
        self.assertEqual(len(self.upstream_calls), before)



    def test_updated_multi_vendor_catalog_stays_pending_until_administrator_publishes_models(self):
        employee = self.headers(self.employee)
        path = "/api/hub/admin/model-candidates"
        self.assertEqual(self.client.get(path, headers=employee).status_code, 403)
        candidates = self.client.get(path, headers=self.headers(self.admin))
        self.assertEqual(candidates.status_code, 200, candidates.text)
        items = candidates.json()["items"]
        ids = {item["model"]["id"] for item in items}
        self.assertTrue({"deepseek-flash", "gpt-6.1-sol", "claude-sonnet-5-5", "gemini-3.8-flash", "qwen3.8-flash"}.issubset(ids))
        self.assertTrue(all(item["status"] == "pending" for item in items))
        active = self.client.get("/api/hub/me/models", headers=employee)
        self.assertEqual(active.json()["models"], [])


    def test_account_model_discovery_is_admin_only_pending_and_does_not_change_active_assignments(self):
        import httpx
        admin = self.headers(self.admin)
        self.client.post("/api/hub/admin/model-connections", headers=admin, json={
            "id": "account", "revision": 0, "name": "Account", "protocol": "chat",
            "base_url": "https://provider.example.invalid/v1", "api_key": "private-account-key",
        })
        self.upstream_response_factory = lambda request: httpx.Response(200, json={"data": [{"id": "new-model"}, {"id": "old-model"}]})
        endpoint = "/api/hub/admin/model-connections/account/discover"
        self.assertEqual(self.client.post(endpoint, headers=self.headers(self.employee)).status_code, 403)
        self.assertEqual(self.upstream_calls, [])
        discovered = self.client.post(endpoint, headers=admin)
        self.assertEqual(discovered.status_code, 200, discovered.text)
        self.assertEqual({item["model"]["id"] for item in discovered.json()["items"]}, {"new-model", "old-model"})
        self.assertTrue(all(item["status"] == "pending" for item in discovered.json()["items"]))
        self.assertNotIn("private-account-key", discovered.text)
        request = self.upstream_calls[-1]
        self.assertEqual(str(request.url), "https://provider.example.invalid/v1/models")
        self.assertEqual(request.headers["Authorization"], "Bearer private-account-key")
        self.assertEqual(self.client.get("/api/hub/admin/models", headers=admin).json(), [])
        self.assertEqual(self.client.get("/api/hub/me/models", headers=self.headers(self.employee)).json()["models"], [])
        candidates = self.client.get("/api/hub/admin/model-candidates", headers=admin).json()["items"]
        self.assertTrue(any(item["provider"] == "account" and item["model"]["id"] == "new-model" for item in candidates))
        self.upstream_response_factory = lambda request: httpx.Response(401, json={"error": "private-account-key"})
        failed = self.client.post(endpoint, headers=admin)
        self.assertEqual(failed.status_code, 502)
        self.assertNotIn("private-account-key", failed.text)
        self.assertTrue(any(item["model"]["id"] == "new-model" for item in self.client.get("/api/hub/admin/model-candidates", headers=admin).json()["items"]))

    def test_runtime_gateway_token_is_owner_bound_and_cannot_administer_or_ignore_revoke(self):
        from qwenpaw.hub.models import RuntimeSpec
        from qwenpaw.hub.credentials import TenantCredentialVault

        admin = self.headers(self.admin)
        connection = self.client.post("/api/hub/admin/model-connections", headers=admin, json={
            "id": "deepseek", "revision": 0, "name": "DeepSeek", "protocol": "chat",
            "base_url": "https://provider.example.invalid/v1", "api_key": "central-key",
        })
        self.assertEqual(connection.status_code, 201)
        model = {"id": "employee-model", "revision": 0, "name": "Employee model", "connection_id": "deepseek",
                 "upstream_model": "deepseek-flash", "user_ids": [self.employee.user_id]}
        self.client.post("/api/hub/admin/models", headers=admin, json=model)
        runtime = self.service.create(RuntimeSpec(runtime_id="owner-runtime", tenant_id="owner-runtime",
                                                   owner_user_id=self.employee.user_id))
        vault = TenantCredentialVault(self.service.registry.database_path, self.service.root_dir / "secrets" / ".vault_key")
        token = vault.get_or_create_runtime_secret(tenant_id=runtime.tenant_id, runtime_id=runtime.runtime_id,
                                                    name="BESTFINANCE_MODEL_GATEWAY_TOKEN")
        headers = {"Authorization": "Bearer " + token, "X-BestFinance-Runtime-Id": runtime.runtime_id}
        url = "/api/hub/inference/employee-model/chat/completions"
        used = self.client.post(url, headers=headers, json={"model": "employee-model", "messages": []})
        self.assertEqual(used.status_code, 200, used.text)
        self.assertEqual(self.client.get("/api/hub/admin/users", headers=headers).status_code, 401)
        forged = {**headers, "X-BestFinance-Runtime-Id": "other-runtime"}
        self.assertEqual(self.client.post(url, headers=forged, json={"messages": []}).status_code, 401)
        model.update(revision=1, user_ids=[])
        self.client.put("/api/hub/admin/models/employee-model", headers=admin, json=model)
        self.assertEqual(self.client.post(url, headers=headers, json={"messages": []}).status_code, 404)


    def test_protocol_streaming_tools_and_images_pass_through_without_key_or_model_override(self):
        import httpx

        wire = b'data: {"type":"tool_call","name":"lookup_invoice"}\n\ndata: [DONE]\n\n'

        class EventStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield wire[:20]
                yield wire[20:]

        self.upstream_response_factory = lambda request: httpx.Response(
            200, stream=EventStream(), headers={"content-type": "text/event-stream", "x-secret-header": "hidden"},
        )
        admin = self.headers(self.admin)
        for protocol, endpoint in [("chat", "chat/completions"), ("responses", "responses"), ("anthropic", "v1/messages")]:
            with self.subTest(protocol=protocol):
                self.client.post("/api/hub/admin/model-connections", headers=admin, json={
                    "id": protocol, "revision": 0, "name": protocol, "protocol": protocol,
                    "base_url": "https://provider.example.invalid/v1", "api_key": "central-secret",
                })
                self.client.post("/api/hub/admin/models", headers=admin, json={
                    "id": protocol, "revision": 0, "name": protocol, "connection_id": protocol,
                    "upstream_model": "upstream-" + protocol, "user_ids": [self.employee.user_id],
                })
                payload = {"model": protocol, "stream": True,
                           "tools": [{"type": "function", "name": "lookup_invoice", "parameters": {"type": "object"}}],
                           "input": [{"role": "user", "content": [{"type": "input_image", "image_url": "data:image/png;base64,fixture"}]}]}
                if protocol == "anthropic":
                    payload = {"model": protocol, "stream": True, "max_tokens": 64,
                               "tools": [{"name": "lookup_invoice", "input_schema": {"type": "object"}}],
                               "messages": [{"role": "user", "content": [{"type": "image", "source": {
                                   "type": "base64", "media_type": "image/png", "data": "fixture"}}]}]}
                elif protocol == "chat":
                    payload = {"model": protocol, "stream": True,
                               "tools": [{"type": "function", "function": {"name": "lookup_invoice", "parameters": {"type": "object"}}}],
                               "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,fixture"}}]}]}
                result = self.client.post(f"/api/hub/inference/{protocol}/{endpoint}",
                                          headers=self.headers(self.employee), json=payload)
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.content, wire)
                self.assertNotIn("x-secret-header", result.headers)
                body = json.loads(self.upstream_calls[-1].content)
                self.assertEqual(body["model"], "upstream-" + protocol)
                self.assertEqual(body["tools"], payload["tools"])
                history_key = "input" if protocol == "responses" else "messages"
                self.assertEqual(body[history_key], payload[history_key])
                if protocol == "responses":
                    self.assertIs(body["store"], False)
                if protocol == "anthropic":
                    self.assertEqual(str(self.upstream_calls[-1].url), "https://provider.example.invalid/v1/messages")
                    self.assertEqual(self.upstream_calls[-1].headers["x-api-key"], "central-secret")


if __name__ == "__main__":
    unittest.main()
