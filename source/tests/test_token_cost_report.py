import json
from pathlib import Path
import tempfile
import unittest
from fastapi import FastAPI, Header
from fastapi.testclient import TestClient
from qwenpaw.hub.auth import HubAuthService
from qwenpaw.hub.credentials import TenantCredentialVault
from qwenpaw.hub.registry import RuntimeRegistry
from qwenpaw.hub.models import RuntimeRecord, RuntimeState
from qwenpaw.hub.token_cost import install_token_usage_routes

class TokenCostReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        db=self.root/"control.db"
        self.auth=HubAuthService(db,TenantCredentialVault(db,self.root/"key"))
        self.admin=self.auth.create_user(username="admin",password="test-password",role="admin")
        self.alice=self.auth.create_user(username="alice",password="test-password")
        self.bob=self.auth.create_user(username="bob",password="test-password")
        registry=RuntimeRegistry(db)
        for user,n in [(self.admin,11),(self.alice,23),(self.bob,47)]:
            w=self.root/user.user_id;w.mkdir()
            (w/"token_usage.json").write_text(json.dumps({"2026-10-12":{"default\x1funknown\x1funknown-model":{"provider_id":"unknown","model_name":"unknown-model","prompt_tokens":n,"completion_tokens":2,"call_count":1,"agent_id":"default"}}}))
            registry.create(RuntimeRecord(runtime_id=user.user_id,tenant_id="personal-"+user.user_id,owner_user_id=user.user_id,provisioner="local",host="127.0.0.1",port=19000,state=RuntimeState.STOPPED,working_dir=w,secret_dir=w/"secrets",backup_dir=w/"backup",log_file=w/"log"))
        app=FastAPI()
        def require_user(x_test_user: str=Header()):return self.auth.get_user(x_test_user)
        install_token_usage_routes(app,require_user,registry,self.auth,self.root/"prices")
        self.client=TestClient(app);self.addCleanup(self.client.close)
        self.params={"start_date":"2026-10-12","end_date":"2026-10-12"}

    def get(self,user,**params):
        return self.client.get("/api/hub/token-usage/report",headers={"X-Test-User":user.user_id},params={**self.params,**params})

    def test_personal_data_isolation_and_admin_selection(self):
        own=self.get(self.alice);self.assertEqual(own.status_code,200,own.text)
        data=own.json();self.assertEqual([r["prompt_tokens"] for r in data["records"]],[23])
        self.assertEqual([u["user_id"] for u in data["users"]],[self.alice.user_id])
        self.assertNotIn("official_cost",data["records"][0])
        for target in [self.bob.user_id,self.admin.user_id,"all"]:
            self.assertEqual(self.get(self.alice,user_id=target).status_code,403)
        everyone=self.get(self.admin,user_id="all").json()
        self.assertEqual(sorted(r["prompt_tokens"] for r in everyone["records"]),[11,23,47])
        self.assertEqual(len(everyone["users"]),3)
        self.assertEqual(self.get(self.admin,user_id=self.bob.user_id).json()["records"][0]["prompt_tokens"],47)
