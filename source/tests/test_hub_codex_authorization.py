import asyncio
import base64
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from qwenpaw.harnesses.codex.adapter import CodexAdapter
from qwenpaw.harnesses.codex.app_server import CodexAppServerError


def token(exp, label):
    payload=base64.urlsafe_b64encode(json.dumps({"exp":exp,"label":label}).encode()).decode().rstrip("=")
    return "fixture."+payload+".signature"


class SharedAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_employee_requests_refresh_once_in_admin_then_follow_login_logout(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp); path=home/"auth.json"
            old=token(time.time()-1,"expired");fresh=token(time.time()+3600,"refreshed")
            def save(value,account="first"):
                path.write_text(json.dumps({"tokens":{"access_token":value,"account_id":account,"refresh_token":"administrator-only"}}))
            save(old)
            async def refresh(method,params):
                self.assertEqual((method,params),("account/read",{"refreshToken":True}))
                await asyncio.sleep(.01);save(fresh)
                return {"account":{"type":"chatgpt"}}
            client=SimpleNamespace(start=AsyncMock(),request=AsyncMock(side_effect=refresh))
            with patch.dict(os.environ,{"CODEX_HOME":tmp,"QWENPAW_HUB_MANAGED":"0"}):
                adapter=CodexAdapter(state_dir=home/"state",client=client)
                results=await asyncio.gather(adapter.shared_authorization(),adapter.shared_authorization())
                self.assertEqual([r["access_token"] for r in results],[fresh,fresh])
                self.assertEqual(client.request.await_count,1)
                self.assertTrue(all(set(r)=={"access_token","account_id"} for r in results))
                next_login=token(time.time()+3600,"new-login");save(next_login,"second")
                self.assertEqual((await adapter.shared_authorization())["account_id"],"second")
                path.unlink()
                with self.assertRaises(CodexAppServerError):await adapter.shared_authorization()

    async def test_employee_cannot_read_administrator_authorization(self):
        with patch.dict(os.environ,{"QWENPAW_HUB_MANAGED":"1"}):
            adapter=CodexAdapter.__new__(CodexAdapter)
            with self.assertRaises(CodexAppServerError):await adapter.shared_authorization()

if __name__=="__main__":unittest.main()
