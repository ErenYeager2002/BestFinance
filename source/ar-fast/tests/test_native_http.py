"""The same operator HTTP boundary used by the existing finance page."""
import io
import json
import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

import httpx
import jwt

TEMP = tempfile.TemporaryDirectory(prefix="bestfinance-native-test-")
ROOT = Path(TEMP.name)
SERVICE = Path(__file__).resolve().parents[1]
CORE = Path(os.environ.get("BESTFINANCE_TEST_CORE", SERVICE / "vendor/financial-core"))
os.environ.update({
    "BESTFINANCE_AR_CORE_ROOT": str(CORE),
    "FINANCIAL_PROJECT_ROOT": str(CORE),
    "FINANCIAL_DATA_DIR": str(ROOT / "data"),
    "FINANCIAL_SKILL_DIR": str(CORE / "skills"),
    "FINANCIAL_DATABASE_URL": f"sqlite:///{ROOT / 'data/native.db'}",
    "FINANCIAL_ENV": "test", "FINANCIAL_NETWORK_POLICY_MODE": "internal",
    "BESTFINANCE_AR_KEY_FILE": str(ROOT / "engine.key"),
})
KEY = b"native-http-test-signing-key-32bytes-minimum"
(ROOT / "engine.key").write_bytes(KEY)


def ticket(subject="alice", role="user", **overrides):
    now = int(time.time())
    claims = {"iss": "bestfinance-hub", "aud": "bestfinance-ar-fast", "sub": subject,
              "username": subject, "role": role, "iat": now, "exp": now + 30}
    claims.update(overrides)
    headers = {"Authorization": "Bearer " + jwt.encode(claims, KEY, algorithm="HS256")}
    if not overrides:
        headers["X-Test-Renew-Identity"] = "1"
    return headers


async def renew_assertion(request):
    # The real Hub mints a new assertion per request. Long Linux test runs must
    # do the same; intentional expired/audience-invalid fixtures stay unchanged.
    if request.headers.pop("X-Test-Renew-Identity", None):
        claims = jwt.decode(request.headers["Authorization"].removeprefix("Bearer "),
            KEY, algorithms=["HS256"], audience="bestfinance-ar-fast", issuer="bestfinance-hub",
            options={"verify_exp":False})
        now=int(time.time())
        claims.update(iat=now,exp=now+30)
        request.headers["Authorization"]="Bearer "+jwt.encode(claims,KEY,algorithm="HS256")


def native_client(**kwargs):
    return httpx.AsyncClient(event_hooks={"request":[renew_assertion]}, **kwargs)


class NativeHTTPTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        from bestfinance_ar.bootstrap import migrate
        from bestfinance_ar.app import create_app
        migrate()
        cls.app = create_app()

    async def test_native_login_uses_bestfinance_identity_without_legacy_binding(self):
        async with native_client(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            self.assertEqual((await client.get("/api/ar-fast/connection")).status_code, 401)
            response = await client.get("/api/ar-fast/connection", headers=ticket())
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["user"]["username"], "alice")
            self.assertEqual(response.json()["mode"], "native")
            self.assertTrue(response.json()["connected"])
            self.assertEqual((await client.post("/api/ar-fast/connection", headers=ticket(), json={"username":"old","password":"unused"})).status_code, 405)
            self.assertEqual((await client.get("/api/auth/session", headers=ticket())).status_code, 404)

    async def test_only_admin_can_configure_credentials_for_explicitly_bound_user(self):
        async with native_client(transport=httpx.ASGITransport(app=self.app), base_url="http://test") as client:
            alice = ticket("config-alice")
            admin = ticket("config-admin", "admin")
            await client.get("/api/ar-fast/connection", headers=alice)
            self.assertEqual((await client.put("/api/ar-fast/configuration", headers=alice,
                json={"account":"test-account", "password":"test-secret"})).status_code, 403)
            users = await client.get("/api/ar-fast/administration/users", headers=admin)
            self.assertEqual(users.status_code, 200, users.text)
            owner = next(user["user_id"] for user in users.json() if user["username"] == "config-alice")
            response = await client.put(f"/api/ar-fast/administration/users/{owner}/configuration", headers=admin,
                json={"account":"test-account", "password":"test-secret"})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn("test-secret", response.text)
            state = await client.get("/api/ar-fast/configuration", headers=alice)
            self.assertTrue(state.json()["configured"])
            self.assertNotIn("test-account", state.text)
            self.assertEqual((await client.get("/api/ar-fast/administration/users", headers=alice)).status_code, 403)
            other = await client.get("/api/ar-fast/configuration", headers=ticket("config-bob"))
            self.assertFalse(other.json()["configured"])

    async def upload(self, client, headers, role, name):
        from openpyxl import Workbook
        book = Workbook()
        book.active.append(["测试列"])
        book.active.append(["合成材料"])
        stream = io.BytesIO()
        book.save(stream)
        book.close()
        result = await client.post("/api/ar-fast/uploads", headers=headers, data={"role": role},
            files={"upload":(name,stream.getvalue(),"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
        self.assertEqual(result.status_code,200,result.text)
        return result.json()["id"]

    async def configure(self, client, headers):
        response = await client.put("/api/ar-fast/configuration", headers=headers,
            json={"account": "synthetic-account", "password": "synthetic-secret"})
        self.assertEqual(response.status_code, 200, response.text)

    async def test_materials_and_batches_remain_private_and_submission_is_idempotent(self):
        async with native_client(transport=httpx.ASGITransport(app=self.app),base_url="http://test") as client:
            alice, bob = ticket("files-alice", "admin"), ticket("files-bob", "admin")
            await self.configure(client, alice)
            ledger = await self.upload(client,alice,"profit_loss_ledgers","2026年盈亏核算表.xlsx")
            flow = await self.upload(client,alice,"receipt_flow_table","2026年到账流转表.xlsx")
            own = await client.get("/api/ar-fast/materials",headers=alice)
            self.assertIn(ledger,own.text)
            other = await client.get("/api/ar-fast/materials",headers=bob)
            self.assertNotIn(ledger,other.text)
            self.assertEqual((await client.delete(f"/api/ar-fast/materials/{ledger}",headers=bob)).status_code,404)
            body={"request_id":str(uuid4()),"reconciliation_dates":["2026-09-18","2026-09-17"],
                "expected_material_set_id":own.json().get("material_set_id"),
                "files":{"profit_loss_ledgers":[ledger],"receipt_flow_table":[flow]},"rerun_successful_dates":True}
            started=await client.post("/api/ar-fast/batches",headers=alice,json=body)
            self.assertEqual(started.status_code,200,started.text)
            first=started.json()
            self.assertEqual(first["reconciliation_dates"],["2026-09-17","2026-09-18"])
            repeated=await client.post("/api/ar-fast/batches",headers=alice,json=body)
            self.assertEqual(repeated.json()["id"],first["id"])
            resolved = await client.get(f"/api/ar-fast/submissions/{body['request_id']}",headers=alice)
            self.assertEqual(resolved.json()["batch"]["id"],first["id"])
            self.assertEqual((await client.get(f"/api/ar-fast/submissions/{body['request_id']}",headers=bob)).status_code,404)
            self.assertEqual((await client.post("/api/ar-fast/batches",headers=bob,json=body)).status_code,409)
            batch_id=first["id"]
            owner=(await client.get("/api/ar-fast/connection",headers=alice)).json()["user"]["user_id"]
            revoke=await client.put(f"/api/ar-fast/administration/users/{owner}/permission",headers=alice,json={"enabled":False})
            self.assertEqual(revoke.status_code,409,revoke.text)
            self.assertTrue((await client.get("/api/ar-fast/configuration",headers=alice)).json()["can_run"])
            self.assertEqual((await client.get(f"/api/ar-fast/batches/{batch_id}",headers=bob)).status_code,404)
            self.assertEqual((await client.post(f"/api/ar-fast/batches/{batch_id}/actions/cancel",headers=bob)).status_code,404)
            self.assertEqual((await client.get(f"/api/ar-fast/batches/{batch_id}/files/{ledger}/download",headers=alice)).status_code,404)
            self.assertEqual((await client.post(f"/api/ar-fast/batches/{batch_id}/actions/cancel",headers=alice)).status_code,200)
            # Fixture represents an engine-registered artifact, not a financial run.
            from app.database import SessionLocal
            from app.models import WorkflowSession,FileRecord
            from app.workflow_service import _register_artifact, _workflow_storage_root
            with SessionLocal() as db:
                workflow=db.get(WorkflowSession,first["workflows"][-1]["id"])
                source=_workflow_storage_root(db,workflow)/"synthetic-result.xlsx"
                source.parent.mkdir(parents=True,exist_ok=True)
                original=b"synthetic workbook artifact"
                source.write_bytes(original)
                artifact=_register_artifact(db,workflow,source,"fixture")
                workflow.artifacts_json=json.dumps([artifact])
                record=db.get(FileRecord,artifact["file_id"])
                target=Path(record.stored_path)
                db.commit()
            url=f"/api/ar-fast/batches/{batch_id}/files/{artifact['file_id']}/download"
            delivered=await client.get(url,headers=alice)
            self.assertEqual(delivered.status_code,200,delivered.text)
            self.assertEqual(delivered.content,original)
            self.assertEqual(delivered.headers["X-Content-SHA256"],hashlib.sha256(original).hexdigest())
            self.assertEqual((await client.get(url,headers=bob)).status_code,404)
            target.write_bytes(b"x"*len(original))
            self.assertEqual((await client.get(url,headers=alice)).status_code,409)

    async def test_lost_core_response_is_uncertain_and_never_automatically_replayed(self):
        from app.main import app as core
        from bestfinance_ar.app import create_app
        class LoseResponse(httpx.AsyncBaseTransport):
            starts=0
            async def handle_async_request(inner,request):
                response=await httpx.ASGITransport(app=core,raise_app_exceptions=False).handle_async_request(request)
                if request.url.path == "/api/workflow-batches/start":
                    inner.starts+=1
                    await response.aread()
                    return httpx.Response(500,json={"detail":"synthetic response loss"})
                return response
        transport=LoseResponse()
        app=create_app(core_transport=transport)
        async with native_client(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
            headers=ticket("loss-admin","admin")
            await self.configure(client, headers)
            ledger=await self.upload(client,headers,"profit_loss_ledgers","2026年盈亏核算表.xlsx")
            flow=await self.upload(client,headers,"receipt_flow_table","2026年到账流转表.xlsx")
            body={"request_id":str(uuid4()),"reconciliation_dates":["2026-09-17"],"expected_material_set_id":None,
                  "files":{"profit_loss_ledgers":[ledger],"receipt_flow_table":[flow]}}
            self.assertEqual((await client.post("/api/ar-fast/batches",headers=headers,json=body)).status_code,500)
            self.assertEqual((await client.post("/api/ar-fast/batches",headers=headers,json=body)).status_code,409)
            self.assertEqual(transport.starts,1)
            pending=(await client.get("/api/ar-fast/submissions",headers=headers)).json()
            self.assertEqual(pending[0]["state"],"uncertain")
            batches=(await client.get("/api/ar-fast/batches",headers=headers)).json()
            self.assertEqual(len(batches),1)
            resolved=await client.post(f"/api/ar-fast/submissions/{body['request_id']}/resolve",headers=headers,json={"batch_id":batches[0]["id"]})
            self.assertEqual(resolved.status_code,200,resolved.text)
            replay=await client.post("/api/ar-fast/batches",headers=headers,json=body)
            self.assertEqual(replay.json()["id"],batches[0]["id"])
            self.assertEqual(transport.starts,1)
            await client.post(f"/api/ar-fast/batches/{batches[0]['id']}/actions/cancel",headers=headers)

    async def test_new_employees_require_explicit_admin_tool_authorization(self):
        async with native_client(transport=httpx.ASGITransport(app=self.app),base_url="http://test") as client:
            employee,admin=ticket("grant-employee"),ticket("grant-admin","admin")
            identity=(await client.get("/api/ar-fast/connection",headers=employee)).json()["user"]
            self.assertFalse((await client.get("/api/ar-fast/configuration",headers=employee)).json()["can_run"])
            url=f"/api/ar-fast/administration/users/{identity['user_id']}/permission"
            self.assertEqual((await client.put(url,headers=employee,json={"enabled":True})).status_code,403)
            self.assertEqual((await client.put(url,headers=admin,json={"enabled":True})).status_code,200)
            await self.upload(client,employee,"profit_loss_ledgers","2026权限测试.xlsx")
            self.assertEqual((await client.put(url,headers=admin,json={"enabled":False})).status_code,200)
            self.assertEqual((await client.get("/api/ar-fast/materials",headers=employee)).status_code,403)

    async def test_expired_or_wrong_audience_assertion_is_rejected(self):
        async with native_client(transport=httpx.ASGITransport(app=self.app),base_url="http://test") as client:
            self.assertEqual((await client.get("/api/ar-fast/connection",headers=ticket(exp=int(time.time())-1))).status_code,401)
            self.assertEqual((await client.get("/api/ar-fast/connection",headers=ticket(aud="other"))).status_code,401)
            self.assertEqual((await client.post("/api/ar-fast/batches",headers={**ticket(),"Origin":"http://untrusted.example"},json={})).status_code,403)


if __name__ == "__main__":
    unittest.main()
