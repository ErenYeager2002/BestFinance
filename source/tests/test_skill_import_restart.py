"""URL import must survive Hub shared-pool synchronization until result polling."""
import asyncio
import threading
import unittest
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi import Request
from qwenpaw.app.routers import skills, agent_status
from qwenpaw.hub import resource_routes, shared_skills
from qwenpaw.hub.models import RuntimeState


class SkillImportRestartTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        skills._hub_install_tasks.clear()
        skills._hub_install_runtime_tasks.clear()
        skills._hub_install_cancel_events.clear()
        self.installed = set()
        self.written, self.finish = asyncio.Event(), asyncio.Event()
        self.user = SimpleNamespace(user_id="fixture-user", is_admin=True)
        self.record = SimpleNamespace(
            runtime_id="fixture", owner_user_id="fixture-user", tenant_id="fixture",
            state=RuntimeState.RUNNING, working_dir=Path("/not-used/fixture"), port=1,
        )
        self.workspace = SimpleNamespace(
            workspace_dir=Path("/not-used/workspace"),
            task_tracker=SimpleNamespace(get_global_status=AsyncMock(return_value={
                "status": "idle", "running_task_count": 0,
            })),
        )
        self.config = SimpleNamespace(agents=SimpleNamespace(profiles={
            "default": SimpleNamespace(enabled=True),
        }))
        self.request = Request({
            "type": "http", "path_params": {"agentId": "default"},
            "app": SimpleNamespace(state=SimpleNamespace()),
        })
        async def install(**kwargs):
            self.installed.add("fixture-skill")
            self.written.set()
            await self.finish.wait()
            return SimpleNamespace(name="fixture-skill", enabled=True,
                                   source_url="https://example.invalid/skill", installed_from="fixture")
        async def status_response(request):
            result = await agent_status.get_agent_status(self.request)
            return httpx.Response(200, json=result.model_dump(mode="json"))
        real_client = httpx.AsyncClient
        self.patches = [
            patch.object(skills, "_request_workspace_dir", AsyncMock(return_value=self.workspace.workspace_dir)),
            patch.object(skills, "install_skill_from_hub", side_effect=install),
            patch.object(skills, "_translate_installed_names", AsyncMock()),
            patch.object(skills, "_cleanup_imported_skill"),
            patch.object(agent_status, "load_config", return_value=self.config),
            patch.object(agent_status, "get_agent_for_request", AsyncMock(return_value=self.workspace)),
            patch.object(resource_routes, "read_json", return_value={"agents": {"profiles": {"default": {}}}}),
            patch.object(resource_routes.httpx, "AsyncClient", side_effect=lambda **kw: real_client(
                transport=httpx.MockTransport(status_response), **kw)),
            patch.object(shared_skills, "needs_sync", return_value=True),
            patch.object(shared_skills, "synchronize"),
        ]
        for p in self.patches:
            p.start()
        self.controller = resource_routes.ResourceController.__new__(resource_routes.ResourceController)
        self.controller.inflight = defaultdict(int)
        self.controller.locks = defaultdict(asyncio.Lock)
        self.controller.changing = set()
        self.controller.vault = SimpleNamespace(get_runtime_secret=lambda **kw: "fixture")
        async def execute(action, runtime_id):
            if action == "stop":
                # Model the real process restart: files survive, module RAM does not.
                skills._hub_install_tasks.clear()
            return self.record
        self.controller.service = SimpleNamespace(
            root_dir=Path("/not-used"), active_operation=lambda _: False,
            execute=AsyncMock(side_effect=execute), synchronize_stopped_runtime=Mock(),
        )
        self.worker = None

    async def asyncTearDown(self):
        self.finish.set()
        if self.worker:
            await self.worker
        for p in reversed(self.patches):
            p.stop()
        skills._hub_install_tasks.clear()
        skills._hub_install_runtime_tasks.clear()
        skills._hub_install_cancel_events.clear()

    async def start_import(self):
        task = await skills.start_install_from_hub(
            skills.HubInstallRequest(bundle_url="https://example.invalid/skill"), self.request)
        self.worker = skills._hub_install_runtime_tasks[task.task_id]
        await self.written.wait()
        return task

    async def poll_through_hub(self, task_id):
        await self.controller.prepare(self.user, self.record)
        self.controller.begin_request(self.user)
        try:
            return await skills.get_hub_install_status(task_id)
        finally:
            self.controller.end_request(self.user)

    async def test_import_written_but_still_running_does_not_lose_status(self):
        task = await self.start_import()
        result = await self.poll_through_hub(task.task_id)
        self.assertIn("fixture-skill", self.installed)
        self.assertEqual(result.status, skills.HubInstallTaskStatus.IMPORTING)
        self.controller.service.execute.assert_not_awaited()

    async def test_completed_import_waits_for_terminal_poll_then_allows_sync(self):
        task = await self.start_import()
        self.finish.set()
        await self.worker
        result = await self.poll_through_hub(task.task_id)
        self.assertTrue(result.result["installed"])
        self.assertEqual(result.status, skills.HubInstallTaskStatus.COMPLETED)
        self.controller.service.execute.assert_not_awaited()
        await self.controller.prepare(self.user, self.record)
        self.controller.service.execute.assert_any_await("stop", "fixture")

    async def test_failed_import_reports_original_failure_before_sync(self):
        task = await self.start_import()
        self.finish.set()
        await self.worker
        await skills._hub_task_set_status(task.task_id, skills.HubInstallTaskStatus.FAILED, error="source unavailable")
        result = await self.poll_through_hub(task.task_id)
        self.assertEqual(result.error, "source unavailable")
        self.assertEqual(result.status, skills.HubInstallTaskStatus.FAILED)
        self.controller.service.execute.assert_not_awaited()

    async def test_terminal_response_in_flight_still_defers_sync(self):
        task = await self.start_import()
        self.finish.set()
        await self.worker
        await self.controller.prepare(self.user, self.record)
        self.controller.begin_request(self.user)
        try:
            result = await skills.get_hub_install_status(task.task_id)
            self.assertTrue(result.result["installed"])
            await self.controller.prepare(self.user, self.record)
            self.controller.service.execute.assert_not_awaited()
        finally:
            self.controller.end_request(self.user)
        await self.controller.prepare(self.user, self.record)
        self.controller.service.execute.assert_any_await("stop", "fixture")

    async def test_abandoned_terminal_result_expires(self):
        task = await self.start_import()
        self.finish.set()
        await self.worker
        task.updated_at -= skills._HUB_INSTALL_TASK_TTL_SECONDS + 1
        await self.controller.prepare(self.user, self.record)
        self.controller.service.execute.assert_any_await("stop", "fixture")

    async def test_disabled_agent_still_protects_runtime_import(self):
        await self.start_import()
        self.config.agents.profiles["default"].enabled = False
        resource_routes.read_json.return_value = {"agents": {"profiles": {"default": {"enabled": False}}}}
        await self.controller.prepare(self.user, self.record)
        self.controller.service.execute.assert_not_awaited()

    async def test_cancelled_worker_still_blocks_sync_until_cleanup(self):
        task = await self.start_import()
        await skills.cancel_hub_install(task.task_id)
        await self.poll_through_hub(task.task_id)
        await self.controller.prepare(self.user, self.record)
        self.controller.service.execute.assert_not_awaited()
        # Avoid real filesystem cleanup; this fixture never wrote a directory.
        with patch.object(skills, "_cleanup_imported_skill"):
            self.finish.set()
            await self.worker


if __name__ == "__main__":
    unittest.main(verbosity=2)
