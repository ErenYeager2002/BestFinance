import tempfile
import asyncio
import threading
from unittest.mock import patch
from dataclasses import replace
import httpx
import unittest
from pathlib import Path

from qwenpaw.hub.auth import HubAuthService
from qwenpaw.hub.credentials import TenantCredentialVault
from qwenpaw.hub.control_app import create_hub_app
from qwenpaw.hub.service import RuntimeService
from qwenpaw.hub.registry import RuntimeRegistry
from qwenpaw.hub.models import RuntimeSpec, RuntimeState
from qwenpaw.hub.provisioner import (
    RuntimeProvisioner,
    RuntimeProvisionerAvailability,
)


class AccountDeletionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.vault = TenantCredentialVault(root / "control.db", root / ".vault_key")
        self.auth = HubAuthService(root / "control.db", self.vault)
        self.admin = self.auth.create_user(
            username="admin", password="test-password", role="admin"
        )
        self.employee = self.auth.create_user(
            username="employee", password="test-password"
        )

    def test_deleted_account_cannot_login_or_reuse_its_token(self):
        _, token = self.auth.authenticate("employee", "test-password")
        other = self.auth.create_user(username="other", password="test-password")
        _, other_token = self.auth.authenticate("other", "test-password")
        self.auth.begin_user_deletion(
            self.employee.user_id,
            actor_user_id=self.admin.user_id,
            username="employee",
        )
        self.auth.delete_user(
            self.employee.user_id,
            actor_user_id=self.admin.user_id,
            username="employee",
        )
        self.assertIsNone(self.auth.get_user(self.employee.user_id))
        self.assertIsNone(self.auth.verify_token(token))
        with self.assertRaises(PermissionError):
            self.auth.authenticate("employee", "test-password")
        self.assertEqual(self.auth.verify_token(other_token).user_id, other.user_id)
        replacement = self.auth.create_user(
            username="employee", password="test-password"
        )
        self.assertNotEqual(replacement.user_id, self.employee.user_id)
        self.assertIsNone(self.auth.verify_token(token))


class TestProvisioner(RuntimeProvisioner):
    name = "local"
    security_level = "test-isolated"

    def preflight(self, root_dir):
        return RuntimeProvisionerAvailability(True)

    def start(self, record, credentials):
        return replace(record, state=RuntimeState.RUNNING, port=19001)

    def stop(self, record):
        return replace(record, state=RuntimeState.STOPPED, pid=None)

    def status(self, record):
        return record

    def close(self):
        pass


class UserDeletionHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.vault = TenantCredentialVault(
            self.root / "control.db", self.root / "secrets/.vault_key"
        )
        self.auth = HubAuthService(self.root / "control.db", self.vault)
        self.admin = self.auth.create_user(
            username="admin", password="test-password", role="admin"
        )
        self.employee = self.auth.create_user(
            username="employee", password="test-password"
        )
        self.other = self.auth.create_user(username="other", password="test-password")
        self.service = RuntimeService(
            root_dir=self.root,
            registry=RuntimeRegistry(self.root / "control.db"),
            provisioners={"local": TestProvisioner()},
            credential_provider=lambda _: {},
        )
        self.addCleanup(self.service.close)
        self.record = self.service.create(
            RuntimeSpec(
                runtime_id="employee-runtime",
                tenant_id="personal-" + self.employee.user_id,
                owner_user_id=self.employee.user_id,
            )
        )
        self.other_record = self.service.create(
            RuntimeSpec(
                runtime_id="other-runtime",
                tenant_id="personal-" + self.other.user_id,
                owner_user_id=self.other.user_id,
            )
        )
        (self.record.working_dir / "chat.txt").write_text("private chat")
        (self.record.backup_dir / "backup.txt").write_text("private backup")
        (self.other_record.working_dir / "chat.txt").write_text("other chat")
        self.upstream_requests = []
        self.running_tasks = 0
        self.running_tools = 0

        async def upstream(request):
            self.upstream_requests.append((request.method, request.url.path))
            if request.url.path == "/api/agents":
                return httpx.Response(200, json={"agents": [{"id": "default"}]})
            if request.url.path == "/api/agents/default/agent-status":
                return httpx.Response(
                    200,
                    json={
                        "status": "running" if self.running_tasks else "idle",
                        "running_task_count": self.running_tasks,
                        "running_tool_call_count": self.running_tools,
                    },
                )
            raise AssertionError(f"Unexpected upstream request {request.method} {request.url.path}")

        self.app = create_hub_app(
            service=self.service,
            auth_service=self.auth,
            proxy_transport=httpx.MockTransport(upstream),
        )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        )
        self.addAsyncCleanup(self.client.aclose)

    def headers(self, user):
        return {"Authorization": "Bearer " + self.auth.create_token(user)}

    async def delete(self, target=None, actor=None, username="employee"):
        user = target or self.employee
        return await self.client.request(
            "DELETE",
            "/api/hub/admin/users/" + user.user_id,
            headers=self.headers(actor or self.admin),
            json={"username": username},
        )

    async def test_admin_deletes_only_target_private_runtime_data(self):
        response = await self.delete()
        self.assertEqual(response.status_code, 204, response.text)
        self.assertFalse(self.record.working_dir.parent.exists())
        self.assertEqual(
            (self.other_record.working_dir / "chat.txt").read_text(),
            "other chat",
        )
        listed = await self.client.get(
            "/api/hub/admin/users", headers=self.headers(self.admin)
        )
        self.assertNotIn(self.employee.user_id, str(listed.json()))
        self.assertIn(self.other.user_id, str(listed.json()))

    async def test_permission_confirmation_and_self_guards_precede_cleanup(
        self,
    ):
        self.assertEqual((await self.delete(actor=self.employee)).status_code, 403)
        self.assertEqual(
            (await self.delete(target=self.admin, username="admin")).status_code,
            409,
        )
        self.assertEqual((await self.delete(username="other")).status_code, 409)
        self.assertEqual(self.upstream_requests, [])
        self.assertTrue(self.record.working_dir.exists())
        self.assertTrue(self.auth.has_enabled_admin())

    async def test_failed_cleanup_is_explicit_and_can_be_retried(self):
        original = self.app.state.auth_service
        original.begin_user_deletion(
            self.employee.user_id,
            actor_user_id=self.admin.user_id,
            username="employee",
        )
        with patch("qwenpaw.hub.user_deletion.shutil.rmtree", side_effect=OSError):
            response = await self.delete()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIsNotNone(self.auth.get_user(self.employee.user_id))
        update = await self.client.patch(
            "/api/hub/admin/users/" + self.employee.user_id,
            headers=self.headers(self.admin),
            json={"disabled": False},
        )
        self.assertEqual(update.status_code, 409)
        self.assertEqual((await self.delete()).status_code, 204)

    async def test_personal_root_symlink_cannot_delete_another_user(self):
        import shutil

        root = self.record.working_dir.parent
        shutil.rmtree(root)
        root.symlink_to(self.other_record.working_dir.parent, target_is_directory=True)
        response = await self.delete()
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(
            (self.other_record.working_dir / "chat.txt").read_text(),
            "other chat",
        )
        self.assertFalse(self.auth.get_user(self.employee.user_id).disabled)

    async def test_default_directory_owned_by_another_account_is_never_removed(
        self,
    ):
        collision = self.service.create(
            RuntimeSpec(
                runtime_id="personal-" + self.employee.user_id[:24],
                tenant_id="other-collision-tenant",
                owner_user_id=self.other.user_id,
            )
        )
        (collision.working_dir / "protected.txt").write_text("other private data")
        response = await self.delete()
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(
            (collision.working_dir / "protected.txt").read_text(),
            "other private data",
        )

    async def test_retired_routes_do_not_start_or_proxy_to_a_runtime(self):
        with patch.object(self.service, "list", side_effect=AssertionError):
            for headers in ({}, self.headers(self.admin)):
                for prefix in (
                    "/ar-fast",
                    "/console/ar-fast",
                    "/api/ar-fast",
                    "/internal/ar-review",
                    "/api/internal/ar-review",
                ):
                    for suffix in ("", "/", "/one/two"):
                        path = prefix + suffix
                        for method in ("GET", "HEAD", "POST", "DELETE", "OPTIONS"):
                            with self.subTest(path=path, method=method):
                                result = await self.client.request(method, path, headers=headers)
                                self.assertEqual(result.status_code, 410, result.text)
        self.assertEqual(self.upstream_requests, [])

    async def test_user_deletion_cleans_previously_removed_runtime_storage(
        self,
    ):
        retired = self.service.create(
            RuntimeSpec(
                runtime_id="retired-employee-runtime",
                tenant_id="retired-employee-tenant",
                owner_user_id=self.employee.user_id,
            )
        )
        (retired.working_dir / "private.txt").write_text("retained private chat")
        self.service.delete(retired.runtime_id)
        self.assertTrue(retired.working_dir.exists())
        result = await self.delete()
        self.assertEqual(result.status_code, 204, result.text)
        self.assertFalse(retired.working_dir.parent.exists())

    async def test_inflight_user_request_prevents_deletion(self):
        started = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()
        original = self.service.list_page

        def slow_list(**kwargs):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise TimeoutError("runtime list request did not complete")
            return original(**kwargs)

        with patch.object(self.service, "list_page", slow_list):
            task = asyncio.create_task(
                self.client.get("/api/hub/runtimes", headers=self.headers(self.employee))
            )
            try:
                await asyncio.wait_for(started.wait(), 3)
                result = await self.delete()
                self.assertEqual(result.status_code, 409, result.text)
                self.assertFalse(self.auth.get_user(self.employee.user_id).disabled)
            finally:
                release.set()
                response = await task
        self.assertEqual(response.status_code, 200, response.text)

    async def test_idle_running_runtime_can_be_deleted(self):
        await self.service.execute("start", self.record.runtime_id)
        response = await self.delete()
        self.assertEqual(response.status_code, 204, response.text)

    async def test_offloaded_tool_prevents_deletion(self):
        await self.service.execute("start", self.record.runtime_id)
        self.running_tools = 1
        response = await self.delete()
        self.assertEqual(response.status_code, 409, response.text)
        self.assertFalse(self.auth.get_user(self.employee.user_id).disabled)

    async def test_running_chat_prevents_deletion(self):
        self.service.registry.save(
            replace(self.record, state=RuntimeState.RUNNING, port=19001)
        )
        self.running_tasks = 1
        result = await self.delete()
        self.assertEqual(result.status_code, 409, result.text)
        self.assertFalse(self.auth.get_user(self.employee.user_id).disabled)

    async def test_mid_cleanup_failure_revokes_login_and_retries_safely(self):
        token = self.headers(self.employee)
        with patch.object(self.auth, "delete_user", side_effect=OSError):
            failed = await self.delete()
        self.assertEqual(failed.status_code, 503, failed.text)
        self.assertIn("账号已停用", failed.text)
        self.assertEqual(
            (await self.client.get("/api/hub/me", headers=token)).status_code, 401
        )
        listed = await self.client.get(
            "/api/hub/admin/users", headers=self.headers(self.admin)
        )
        stored = next(
            user
            for user in listed.json()["items"]
            if user["user_id"] == self.employee.user_id
        )
        self.assertTrue(stored["metadata"]["deletion_pending"])
        self.assertEqual((await self.delete()).status_code, 204)


class RuntimeActivityTests(unittest.IsolatedAsyncioTestCase):
    async def test_agent_status_includes_offloaded_tool_activity(self):
        from types import SimpleNamespace as NS
        from unittest.mock import AsyncMock, patch
        from starlette.requests import Request
        from qwenpaw.app.routers.agent_status import get_agent_status

        entries = [
            NS(ctx=NS(agent_id="default"), status="offloaded"),
            NS(ctx=NS(agent_id="default"), status="completed"),
            NS(ctx=NS(agent_id="other"), status="running"),
        ]
        app = NS(
            state=NS(app_services=NS(tool_coordinator=NS(list_entries=lambda: entries)))
        )
        request = Request(
            {"type": "http", "app": app, "path_params": {"agentId": "default"}}
        )
        workspace = NS(
            task_tracker=NS(
                get_global_status=AsyncMock(
                    return_value={
                        "status": "idle",
                        "running_task_count": 0,
                        "last_run_at": None,
                        "last_finish_at": None,
                    }
                )
            )
        )
        for enabled in (True, False):
            with patch(
                "qwenpaw.app.routers.agent_status.load_config",
                return_value=NS(agents=NS(profiles={"default": NS(enabled=enabled)})),
            ), patch(
                "qwenpaw.app.routers.agent_status.get_agent_for_request",
                AsyncMock(return_value=workspace),
            ):
                status = await get_agent_status(request)
            self.assertEqual(status.running_tool_call_count, 1)


if __name__ == "__main__":
    unittest.main()
