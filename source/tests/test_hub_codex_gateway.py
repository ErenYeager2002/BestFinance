import asyncio
import json
import gzip
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, HTTPException
import test_hub_resource_assignments as fixtures
module = fixtures.module
from qwenpaw.hub.codex_gateway import CodexGateway
from qwenpaw.hub.resource_routes import ResourceController


class GatewayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        fixtures.AssignmentTests.setUp(self)
        profile = self.admin.working_dir / "workspaces/default/agent.json"
        data = module.read_json(profile)
        data.update(backend="codex", backend_settings={"model":"admin-model"})
        module.write_json(profile, data)
        self.users["user"].user_id = "user"
        self.users["admin"].user_id = "admin"
        self.user.tenant_id = "tenant"
        self.service.get = lambda key: self.user if key == self.user.runtime_id else self.admin
        self.service.before_start = None
        self.vault = SimpleNamespace(get_runtime_secret=lambda **kw: "runtime-fixture")
        self.resources = ResourceController(self.service, SimpleNamespace(get_user=self.users.get), self.vault)
        self.resources.store = self.store
        self.gateway = CodexGateway(self.resources)
        self.value = self.store.save("user", {"agents":[self.key], "skills":[]},0,"admin")
        self.aid = module.managed_id(self.key)

    async def test_only_assigned_runtime_can_use_administrator_authorization(self):
        for token, aid in [("Bearer hub-user-token", self.aid),("Bearer runtime-fixture","default")]:
            with self.assertRaises(HTTPException):
                self.gateway.authorize("user-runtime", aid, token)
        user, item = self.gateway.authorize("user-runtime", self.aid,"Bearer runtime-fixture")
        self.assertEqual(item["id"],self.key)
        self.store.save("user",{"agents":[],"skills":[]},1,"admin")
        with self.assertRaises(HTTPException):
            self.gateway.authorize("user-runtime",self.aid,"Bearer runtime-fixture")

    async def test_gateway_keeps_oauth_private_uses_current_login_and_admin_model(self):
        app=FastAPI(); self.gateway.install(app)
        current={"access_token":"admin-access-one","account_id":"account-one"}
        async def authorization(_): return dict(current)
        self.gateway.authorization=authorization
        received=[]
        def upstream(request):
            received.append((str(request.url),dict(request.headers),json.loads(request.content)))
            return httpx.Response(200,headers={"content-type":"text/event-stream", "content-encoding":"gzip"},stream=httpx.ByteStream(gzip.compress(b'data: {"ok":true}\n\n')))
        client_class=httpx.AsyncClient
        client=client_class(transport=httpx.ASGITransport(app=app),base_url="http://test")
        try:
            with patch("qwenpaw.hub.codex_gateway.httpx.AsyncClient", side_effect=lambda **kw:client_class(transport=httpx.MockTransport(upstream))):
                for number in (1,2):
                    current.update(access_token=f"admin-access-{number}",account_id=f"account-{number}")
                    response=await client.post(f"/api/hub/internal/codex/user-runtime/{self.aid}/responses",headers={"Authorization":"Bearer runtime-fixture"},json={"model":"user-override","input":[]})
                    self.assertEqual(response.status_code,200,response.text)
                    self.assertNotIn("admin-access",response.text)
                    self.assertIn('data: {"ok":true}',response.text)
                    self.assertEqual(received[-1][1]["authorization"],f"Bearer admin-access-{number}")
                    self.assertEqual(received[-1][2]["model"],"admin-model")
                self.assertEqual(self.resources.inflight["user"],0)
                self.assertTrue(all(r[0]=="https://chatgpt.com/backend-api/codex/responses" for r in received))
                self.gateway.authorization=AsyncMock(side_effect=HTTPException(409,"管理员退出登录"))
                response=await client.post(f"/api/hub/internal/codex/user-runtime/{self.aid}/responses",headers={"Authorization":"Bearer runtime-fixture"},json={})
                self.assertEqual(response.status_code,409)
                self.assertEqual(len(received),2)
                self.assertEqual(self.resources.inflight["user"],0)
        finally:await client.aclose()

if __name__=="__main__":unittest.main()
