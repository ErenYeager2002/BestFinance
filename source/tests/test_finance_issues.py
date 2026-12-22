"""Finance administration HTTP contract without a runtime, real accounts or jobs."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from qwenpaw.hub import finance_issues


class FinanceIssueRoutesTests(unittest.TestCase):
    issues = "/api/hub/admin/finance/issues"
    activate = "/api/hub/admin/finance/releases/activate"
    switch = {"digest": "b" * 64, "expected_active_digest": "a" * 64}

    def setUp(self):
        self.actor = SimpleNamespace(user_id="admin1", is_admin=True)
        self.store = Mock()
        self.audit = AsyncMock()
        self.auth = Mock()
        self.auth.list_users.return_value = [SimpleNamespace(user_id="u1", username="Test")]
        self.app = FastAPI()

        def require_admin():
            if not self.actor.is_admin:
                raise HTTPException(403)
            return self.actor

        with patch.object(finance_issues, "FinanceStore", return_value=self.store):
            finance_issues.install_finance_issues(
                self.app, SimpleNamespace(root_dir=None), self.auth, require_admin, self.audit,
            )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def test_admin_required_before_any_read_or_write(self):
        self.actor.is_admin = False
        self.assertEqual(self.client.get(self.issues).status_code, 403)
        self.assertEqual(self.client.patch(self.issues + "/1", json={"status": "open"}).status_code, 403)
        self.assertEqual(self.client.post(self.activate, json=self.switch).status_code, 403)
        self.assertFalse(self.store.mock_calls)
        self.auth.list_users.assert_not_called()
        self.audit.assert_not_awaited()

    def test_fields_are_filtered_and_response_is_not_cached(self):
        issue = dict(id=1, job_id="job", user_id="u1", skill="test", version="1",
                     kind="validation", message="费用未合并", status="open", created_at="t",
                     updated_at="t", raw_args="private-data")
        self.store.list_issues.return_value = [
            issue, dict(issue, id=2, user_id="deleted", message="password=private-data"),
        ]
        self.store.releases.return_value = [
            dict(skill="test", version="1", digest="a" * 64, active=True,
                 created_at="t", path="private-data"),
        ]
        response = self.client.get(self.issues)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private-data", response.text)
        self.assertEqual(response.json()["items"][0]["username"], "Test")
        self.assertEqual(response.json()["items"][0]["message"], "费用未合并")
        self.assertEqual(response.json()["items"][1]["username"], "")
        self.assertEqual(response.json()["releases"][0]["digest"], "a" * 64)

    def test_resolve_reopen_and_reject_arbitrary_changes(self):
        for status in ("resolved", "open"):
            response = self.client.patch(self.issues + "/1", json={"status": status})
            self.assertEqual(response.status_code, 204)
            self.store.set_issue_status.assert_called_with(1, status, "admin1")
            self.audit.assert_awaited_with(
                self.actor, "finance_issue.update", "finance_issue", "1", {"status": status},
            )
        for body in ({"status": "deleted"}, {"status": "open", "actor_id": "other"}):
            self.assertEqual(self.client.patch(self.issues + "/1", json=body).status_code, 422)
        self.assertEqual(self.store.set_issue_status.call_count, 2)
        self.store.set_issue_status.side_effect = ValueError("private-data")
        response = self.client.patch(self.issues + "/999", json={"status": "resolved"})
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("private-data", response.text)
        self.assertEqual(self.audit.await_count, 2)

    def test_switch_requires_the_current_digest_and_propagates_conflicts(self):
        for body in ({"digest": "b" * 64}, dict(self.switch, digest="../test"),
                     dict(self.switch, path="other")):
            self.assertEqual(self.client.post(self.activate, json=body).status_code, 422)
        self.store.activate.assert_not_called()
        self.store.activate.side_effect = ValueError("private-data")
        response = self.client.post(self.activate, json=self.switch)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("private-data", response.text)
        self.audit.assert_not_awaited()
        self.store.activate.side_effect = None
        for current in (None, "a" * 64):
            body = dict(self.switch, expected_active_digest=current)
            self.assertEqual(self.client.post(self.activate, json=body).status_code, 204)
            self.store.activate.assert_called_with("b" * 64, "admin1", expected_active_digest=current)
            self.audit.assert_awaited_with(
                self.actor, "finance_release.activate", "finance_release", "b" * 64,
                {"previous_digest": current},
            )
