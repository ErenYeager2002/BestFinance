from pathlib import Path
from types import SimpleNamespace as Bag
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from qwenpaw.hub.finance_store import FinanceStore
from qwenpaw.hub.finance_runner import install_finance_runner, read_scoped


class FinanceGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = FinanceStore(self.root)
        package = self.root / "input"
        (package / "scripts").mkdir(parents=True)
        for f in ("scripts/vouchers.py", "scripts/personal_validation.py",
                  "scripts/kingdee_api.py", "scripts/approved_job.py", "SKILL.md"):
            (package / f).write_text("sample")
        self.a = self.store.register_checked(package, "1.0.0")
        (package / "SKILL.md").write_text("updated")
        self.b = self.store.register_checked(package, "1.0.1")
        self.store.activate(self.a, "admin")
        self.params = dict(agent_id="default",company="甲骨易",kind="personal",
                           start="2026-12-18",end="2026-12-18",action="generate")

    def test_pin_and_rollback(self):
        job, new = self.store.begin("owner","personal-1",self.params)
        self.assertTrue(new)
        self.store.activate(self.b, "admin", self.a)
        self.assertEqual(job["digest"], self.a)
        with self.assertRaises(ValueError):
            self.store.activate(self.a,"admin",self.a)
        self.store.activate(self.a,"admin",self.b)
        file = self.store.packages / self.b / "SKILL.md"
        file.chmod(0o600)
        file.write_text("tampered")
        with self.assertRaises(ValueError):
            self.store.activate(self.b, "admin", self.a)

    def test_ownership_idempotency_and_recovery(self):
        job, _ = self.store.begin("owner","personal-1",self.params)
        self.assertFalse(self.store.begin("owner","personal-1",self.params)[1])
        with self.assertRaises(ValueError):
            self.store.begin("owner","personal-1",dict(self.params, kind="bid"))
        with self.assertRaises(ValueError):
            self.store.receipt("other","personal-1",job["job_id"])
        self.store.recover()
        self.assertEqual(self.store.receipt("owner","personal-1",job["job_id"])["status"],"failed")
        issue = self.store.list_issues()[0]
        self.assertEqual(self.store.set_issue_status(issue["id"],"resolved","a")["status"],"resolved")
        self.store.forget_user("owner")
        self.assertFalse(self.store.list_issues())

    def test_no_unguarded_reissue(self):
        job, _ = self.store.begin("owner","personal-1",self.params)
        self.store.finish(job,"completed","ok")
        req = dict(self.params,replaces=job["job_id"])
        with self.assertRaises(ValueError):
            self.store.begin("owner","personal-1",req)
        req["action"]="preview"
        with self.assertRaises(ValueError):
            self.store.begin("other","personal-2",req)
        self.assertTrue(self.store.begin("owner","personal-1",req)[1])

    def test_input_is_scoped(self):
        (self.root / "link").symlink_to(self.root / "input",target_is_directory=True)
        with self.assertRaises(OSError):
            read_scoped(self.root,"link/SKILL.md",999)
        with self.assertRaises(ValueError):
            read_scoped(self.root,"../SKILL.md",99)

    def test_real_http_contract(self):
        app=FastAPI()
        app.state.hub_config=Bag(control_plane=Bag(proxy=Bag(max_request_size_bytes=200000)))
        service=Bag(root_dir=self.root,get=lambda rid:Bag(owner_user_id="u",working_dir=self.root))
        def auth(rid, token):
            if token != "Bearer test": raise HTTPException(403)
            return Bag(user_id="u")
        no_op=lambda user:None
        store=install_finance_runner(app,service,auth,Bag(begin_request=no_op,end_request=no_op))
        route="/internal/finance-vouchers/personal-1"
        with TestClient(app) as api:
            self.assertEqual(api.post(route,json=self.params).status_code,403)
            api.headers.update({"authorization":"Bearer test"})
            for extra in (dict(ignore_posted=True),dict(voucher_no=93),dict(snapshot="old.json"),
                          dict(pending_book="../a.xlsx"),dict(bank_book="/tmp/a.xlsx")):
                self.assertEqual(api.post(route,json={**self.params,**extra}).status_code,422)
            self.assertEqual(api.post(route,json=self.params).status_code,409)
            def mock_process(store,root,work,job,limit):
                store.finish(job,"completed","ok")
            with patch("qwenpaw.hub.finance_runner.check_access"),patch("qwenpaw.hub.finance_runner.process",mock_process):
                res=api.post(route,json=self.params)
                self.assertEqual(res.status_code,200,res.text)
                for _ in range(8):
                    receipt=api.get(route+"/"+res.json()["job_id"]).json()
                    if receipt["status"]=="completed":break
                self.assertEqual(receipt["status"],"completed")
                self.assertEqual(receipt["digest"],self.a)
