# Authenticated enterprise permission contracts; no real runtime or finance IO.
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import httpx
from fastapi.testclient import TestClient

from qwenpaw.hub.auth import HubAuthService
from qwenpaw.hub.config import HubConfig
from qwenpaw.hub.control_app import create_hub_app
from qwenpaw.hub.credentials import TenantCredentialVault
from qwenpaw.hub.models import RuntimeState
from qwenpaw.hub.provisioner import (
    RuntimeProvisioner,
    RuntimeProvisionerAvailability,
)
from qwenpaw.hub.registry import RuntimeRegistry
from qwenpaw.hub.service import RuntimeService


class IsolatedTestProvisioner(RuntimeProvisioner):
    name = "local"
    security_level = "isolated"

    def preflight(self, root_dir):
        return RuntimeProvisionerAvailability(available=True)

    def start(self, record, credentials):
        return replace(record, state=RuntimeState.RUNNING, pid=4242)

    def stop(self, record):
        return replace(record, state=RuntimeState.STOPPED, pid=None)

    def status(self, record):
        return record

    def close(self):
        pass


class TestResponseStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'{"ok": true}'


class PermissionApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        registry = RuntimeRegistry(root / "control.db")
        vault = TenantCredentialVault(registry.database_path, root / "secrets" / ".vault_key")
        self.auth = HubAuthService(registry.database_path, vault)
        self.admin = self.auth.create_user(
            username="administrator", password="test-only-password", role="admin",
        )
        self.employee = self.auth.create_user(
            username="employee", password="test-only-password",
        )
        self.peer = self.auth.create_user(
            username="peer", password="test-only-password",
        )
        self.upstream_calls = []

        def upstream(request):
            self.upstream_calls.append(request)
            if hasattr(self, "upstream_response_factory"):
                return self.upstream_response_factory(request)
            return httpx.Response(200, stream=TestResponseStream(), headers={"content-type": "application/json"})

        def credentials(record):
            return {"QWENPAW_RUNTIME_INTERNAL_TOKEN": vault.get_or_create_runtime_secret(
                tenant_id=record.tenant_id, runtime_id=record.runtime_id,
                name="QWENPAW_RUNTIME_INTERNAL_TOKEN",
            )}

        service = RuntimeService(
            root_dir=root, registry=registry,
            provisioners={"local": IsolatedTestProvisioner()},
            credential_provider=credentials,
            hub_config=HubConfig(),
        )
        self.service = service
        self.app = create_hub_app(
            service=service, auth_service=self.auth,
            proxy_transport=httpx.MockTransport(upstream),
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.service.close()
        self.temp.cleanup()

    def headers(self, user):
        return {"Authorization": "Bearer " + self.auth.create_token(user)}

    def test_employee_cannot_add_pool_skill_or_start_runtime_for_it(self):
        response = self.client.post(
            "/api/skills/pool/create", headers=self.headers(self.employee),
            json={"name": "unauthorized", "content": "test"},
        )
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(self.upstream_calls, [])
        self.assertEqual(self.service.list(self.employee.user_id), [])


    def test_administrator_can_grant_tools_configuration_to_one_employee(self):
        endpoint = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        grant = self.client.put(
            endpoint, headers=self.headers(self.admin),
            json={"revision": 0, "configuration": {"runtime": ["tools"]}},
        )
        self.assertEqual(grant.status_code, 200, grant.text)
        own = self.client.get(
            "/api/hub/me/permissions", headers=self.headers(self.employee),
        )
        self.assertEqual(own.json()["configuration"]["runtime"], ["tools"])
        allowed = self.client.patch(
            "/api/tools/Bash/toggle", headers=self.headers(self.employee),
            json={"enabled": True},
        )
        self.assertEqual(allowed.status_code, 200, allowed.text)
        denied = self.client.patch(
            "/api/tools/Bash/toggle", headers=self.headers(self.peer),
            json={"enabled": True},
        )
        self.assertEqual(denied.status_code, 403, denied.text)


    def test_employee_configuration_reads_and_writes_are_denied_by_default(self):
        cases = [
            ("GET", "/api/skills/pool"),
            ("POST", "/api/skills"),
            ("POST", "/api/skills/upload"),
            ("POST", "/api/skills/hub/install/start"),
            ("PUT", "/api/skills/save"),
            ("POST", "/api/agents/default/skills/pool/create"),
            ("GET", "/api/agents/default"),
            ("POST", "/api/agents"),
            ("PUT", "/api/agents/default"),
            ("GET", "/api/models"),
            ("PUT", "/api/models/openai/config"),
            ("GET", "/api/config/acp"),
            ("GET", "/api/agents/default/config/acp"),
            ("GET", "/api/envs"),
            ("GET", "/api/mcp"),
            ("GET", "/api/plugins"),
            ("GET", "/api/local-models/config"),
            ("GET", "/api/workspace/running-config"),
            ("PUT", "/api/workspace/running-config"),
            ("GET", "/api/workspace/system-prompt-files"),
            ("GET", "/api/tools"),
            ("POST", "/api/fork/agent"),
            ("POST", "/api/backups/old/restore"),
        ]
        for method, url in cases:
            with self.subTest(method=method, url=url):
                response = self.client.request(
                    method, url, headers=self.headers(self.employee),
                )
                self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(self.upstream_calls, [])


    def test_revocation_is_immediate_for_existing_token_and_stale_save_is_rejected(self):
        endpoint = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        admin_headers = self.headers(self.admin)
        employee_headers = self.headers(self.employee)
        grant = self.client.put(endpoint, headers=admin_headers, json={
            "revision": 0, "configuration": {"runtime": ["tools"]},
        })
        self.assertEqual(grant.json()["revision"], 1)
        self.assertEqual(self.client.get("/api/tools", headers=employee_headers).status_code, 200)
        revoke = self.client.put(endpoint, headers=admin_headers, json={
            "revision": 1, "configuration": {},
        })
        self.assertEqual(revoke.json()["revision"], 2)
        self.assertEqual(self.client.get("/api/tools", headers=employee_headers).status_code, 403)
        stale = self.client.put(endpoint, headers=admin_headers, json={
            "revision": 1, "configuration": {"runtime": ["tools"]},
        })
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(self.client.get("/api/tools", headers=employee_headers).status_code, 403)
        self_grant = self.client.put(endpoint, headers=employee_headers, json={
            "revision": 2, "configuration": {"runtime": ["tools"]},
        })
        self.assertEqual(self_grant.status_code, 403, self_grant.text)

    def test_employee_websocket_cannot_enter_configuration_route(self):
        from starlette.websockets import WebSocketDisconnect
        with self.assertRaises(WebSocketDisconnect) as caught:
            with self.client.websocket_connect(
                "/api/agents/default/config/acp", headers=self.headers(self.employee),
            ):
                pass
        self.assertEqual(caught.exception.code, 4403)


    def test_only_administrator_can_publish_a_versioned_central_skill(self):
        body = {
            "name": "invoice-report", "revision": 0,
            "content": "---\nname: invoice-report\ndescription: Summarize invoices\n---\nRead uploaded invoice files.\n".replace("\n", "\n"),
            "scripts": {"summarize.py": "print('invoice report')\n"},
        }
        created = self.client.post(
            "/api/hub/admin/skills", headers=self.headers(self.admin), json=body,
        )
        self.assertEqual(created.status_code, 201, created.text)
        published = created.json()
        self.assertEqual(published["name"], "invoice-report")
        self.assertEqual(len(published["version"]), 64)
        self.assertEqual(published["revision"], 1)
        listed = self.client.get(
            "/api/hub/admin/skills", headers=self.headers(self.admin),
        )
        self.assertEqual([v["name"] for v in listed.json()["items"]], ["invoice-report"])
        employee = self.client.get(
            "/api/hub/admin/skills", headers=self.headers(self.employee),
        )
        self.assertEqual(employee.status_code, 403, employee.text)


    def test_skill_assignment_pins_version_and_is_isolated_between_employees(self):
        admin = self.headers(self.admin)
        body = {
            "name": "invoice-report", "revision": 0,
            "content": "---\nname: invoice-report\ndescription: Summarize invoices\n---\nVersion one\n",
        }
        first = self.client.post("/api/hub/admin/skills", headers=admin, json=body)
        self.assertEqual(first.status_code, 201, first.text)
        version = first.json()["version"]
        endpoint = f"/api/hub/admin/users/{self.employee.user_id}/skills"
        assigned = self.client.put(endpoint, headers=admin, json={
            "revision": 0, "skills": [{"name": "invoice-report", "version": version, "enabled": True}],
        })
        self.assertEqual(assigned.status_code, 200, assigned.text)
        own = self.client.get("/api/hub/me/skills", headers=self.headers(self.employee))
        self.assertEqual([v["name"] for v in own.json()["items"]], ["invoice-report"])
        peer = self.client.get("/api/hub/me/skills", headers=self.headers(self.peer))
        self.assertEqual(peer.json()["items"], [])
        body.update(revision=1, content=body["content"].replace("Version one", "Version two"))
        second = self.client.post("/api/hub/admin/skills", headers=admin, json=body)
        self.assertEqual(second.status_code, 201, second.text)
        self.assertNotEqual(second.json()["version"], version)
        own = self.client.get("/api/hub/me/skills", headers=self.headers(self.employee))
        self.assertEqual(own.json()["items"][0]["version"], version)
        revoked = self.client.put(endpoint, headers=admin, json={"revision": 1, "skills": []})
        self.assertEqual(revoked.status_code, 200, revoked.text)
        own = self.client.get("/api/hub/me/skills", headers=self.headers(self.employee))
        self.assertEqual(own.json()["items"], [])


    def test_global_skill_disable_hides_it_and_invalid_assignment_preserves_previous_grants(self):
        admin = self.headers(self.admin)
        body = {
            "name": "invoice-report", "revision": 0,
            "content": "---\nname: invoice-report\ndescription: Summarize invoices\n---\nUse uploaded invoices.\n",
        }
        created = self.client.post("/api/hub/admin/skills", headers=admin, json=body)
        self.assertEqual(created.status_code, 201, created.text)
        endpoint = f"/api/hub/admin/users/{self.employee.user_id}/skills"
        grants = [{"name": "invoice-report", "version": created.json()["version"]}]
        self.assertEqual(self.client.put(endpoint, headers=admin, json={"revision": 0, "skills": grants}).status_code, 200)
        invalid = self.client.put(endpoint, headers=admin, json={
            "revision": 1, "skills": [{"name": "missing", "version": "a" * 64}],
        })
        self.assertEqual(invalid.status_code, 422, invalid.text)
        current = self.client.get(endpoint, headers=admin).json()
        self.assertEqual(current["revision"], 1)
        self.assertEqual(current["skills"][0]["name"], "invoice-report")
        disabled = self.client.patch("/api/hub/admin/skills/invoice-report", headers=admin, json={"revision": 1, "enabled": False})
        self.assertEqual(disabled.status_code, 200, disabled.text)
        own = self.client.get("/api/hub/me/skills", headers=self.headers(self.employee))
        self.assertEqual(own.json()["items"], [])
        forbidden = self.client.patch("/api/hub/admin/skills/invoice-report", headers=self.headers(self.employee), json={"revision": 2, "enabled": True})
        self.assertEqual(forbidden.status_code, 403)


    def test_even_administrator_must_publish_skills_through_central_pool(self):
        for url in ["/api/skills", "/api/skills/upload", "/api/skills/pool/create", "/api/agents/default/skills/save"]:
            with self.subTest(url=url):
                response = self.client.post(url, headers=self.headers(self.admin), json={})
                self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.upstream_calls, [])

    def test_unknown_hub_route_never_falls_through_to_personal_runtime(self):
        response = self.client.post(
            "/api/hub/admin/nonexistent-configuration", headers=self.headers(self.admin), json={},
        )
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(self.upstream_calls, [])


    def test_pool_preserves_binary_files_and_limits_file_reads_to_administrator(self):
        import base64
        admin = self.headers(self.admin)
        raw = bytes([0, 1, 254, 255])
        body = {
            "name": "invoice-report", "revision": 0,
            "content": "---\nname: invoice-report\ndescription: Summarize invoices\n---\nUse uploaded invoices.\n",
            "binary_files": {"references/sample.bin": base64.b64encode(raw).decode("ascii")},
        }
        created = self.client.post("/api/hub/admin/skills", headers=admin, json=body)
        self.assertEqual(created.status_code, 201, created.text)
        version = created.json()["version"]
        endpoint = f"/api/hub/admin/skills/invoice-report/versions/{version}/files/references/sample.bin"
        downloaded = self.client.get(endpoint, headers=admin)
        self.assertEqual(downloaded.status_code, 200, downloaded.text)
        self.assertEqual(downloaded.content, raw)
        forbidden = self.client.get(endpoint, headers=self.headers(self.employee))
        self.assertEqual(forbidden.status_code, 403)



    def test_repository_credentials_are_admin_only_and_never_projected_into_runtime(self):
        from qwenpaw.hub.credentials import TenantCredentialVault
        endpoint = "/api/hub/admin/skill-repositories/gitee/credential"
        secret = "fixture-only-token-do-not-echo"
        employee_headers = self.headers(self.employee)
        self.assertEqual(self.client.put(endpoint, headers=employee_headers, json={
            "username": "test-owner", "token": secret,
        }).status_code, 403)
        saved = self.client.put(endpoint, headers=self.headers(self.admin), json={
            "username": "test-owner", "token": secret,
        })
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json(), {"configured": True})
        status = self.client.get(endpoint, headers=self.headers(self.admin))
        self.assertEqual(status.json(), {"configured": True})
        self.assertNotIn(secret, status.text)
        vault = TenantCredentialVault(self.service.registry.database_path,
                                     self.service.root_dir / "secrets/.vault_key")
        self.assertNotIn(secret, str(vault.resolve_environment(
            tenant_id="personal-" + self.employee.user_id,
            runtime_id="personal-test",
        )))
        self.assertEqual(self.client.get(endpoint, headers=employee_headers).status_code, 403)
        self.assertEqual(self.client.delete(endpoint, headers=self.headers(self.admin)).status_code, 204)
        self.assertEqual(self.client.get(endpoint, headers=self.headers(self.admin)).json(), {"configured": False})



    def test_repository_import_is_admin_only_and_failure_keeps_published_version(self):
        from unittest.mock import Mock
        from qwenpaw.hub.repository_skills import FetchedSkill, RepositoryImportError
        from qwenpaw.hub.managed_skills import SkillPublication
        publication = SkillPublication(
            name="invoice-report", revision=0, content="---\nname: invoice-report\ndescription: Summarize invoices\n---\nUse invoices.\n",
        )
        importer = Mock()
        importer.fetch.return_value = FetchedSkill(publication, {
            "type": "repository", "provider": "gitee", "commit": "a" * 40,
            "url": "https://gitee.com/example/finance-skills.git", "ref": "main", "subdir": "skills/invoice-report",
        })
        self.app.state.repository_skill_importer = importer
        endpoint = "/api/hub/admin/skills/import"
        body = {"url": "https://gitee.com/example/finance-skills/tree/main/skills/invoice-report"}
        denied = self.client.post(endpoint, headers=self.headers(self.employee), json=body)
        self.assertEqual(denied.status_code, 403)
        importer.fetch.assert_not_called()
        secret = "fixture-private-import-token"
        self.client.put("/api/hub/admin/skill-repositories/gitee/credential", headers=self.headers(self.admin),
                        json={"username": "fixture-owner", "token": secret})
        created = self.client.post(endpoint, headers=self.headers(self.admin), json={**body, "use_credential": True})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(importer.fetch.call_args.kwargs["token"], secret)
        version = created.json()["version"]
        self.assertNotIn(secret, created.text)
        importer.fetch.side_effect = RepositoryImportError("Repository could not be read")
        failed = self.client.post(endpoint, headers=self.headers(self.admin), json={**body, "revision": 1})
        self.assertEqual(failed.status_code, 422, failed.text)
        current = self.client.get("/api/hub/admin/skills", headers=self.headers(self.admin)).json()["items"]
        self.assertEqual(current[0]["version"], version)
        self.assertEqual(current[0]["revision"], 1)

    def test_zip_upload_preserves_nested_binary_and_rejects_traversal_without_pool_changes(self):
        import io
        import zipfile
        def archive(unsafe=False):
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as zipped:
                zipped.writestr("invoice-report/SKILL.md", "---\nname: invoice-report\ndescription: Summarize invoices\n---\nUse invoices.\n")
                zipped.writestr("invoice-report/references/sample.bin", bytes([0, 255, 128]))
                if unsafe:
                    zipped.writestr("../outside", "untrusted")
            return buffer.getvalue()
        endpoint = "/api/hub/admin/skills/upload"
        employee = self.client.post(endpoint, headers=self.headers(self.employee),
                                   files={"file": ("skill.zip", archive(), "application/zip")})
        self.assertEqual(employee.status_code, 403)
        created = self.client.post(endpoint, headers=self.headers(self.admin),
                                  files={"file": ("skill.zip", archive(), "application/zip")})
        self.assertEqual(created.status_code, 201, created.text)
        version = created.json()["version"]
        downloaded = self.client.get(f"/api/hub/admin/skills/invoice-report/versions/{version}/files/references/sample.bin",
                                     headers=self.headers(self.admin))
        self.assertEqual(downloaded.content, bytes([0, 255, 128]))
        failed = self.client.post(endpoint, headers=self.headers(self.admin), data={"revision": "1"},
                                 files={"file": ("skill.zip", archive(True), "application/zip")})
        self.assertEqual(failed.status_code, 422, failed.text)
        current = self.client.get("/api/hub/admin/skills", headers=self.headers(self.admin)).json()["items"]
        self.assertEqual(current[0]["version"], version)
        self.assertEqual(current[0]["revision"], 1)



    def test_employee_file_editor_and_language_routes_cannot_change_managed_configuration(self):
        headers = self.headers(self.employee)
        for method, path in [
            ("PUT", "/api/workspace/file-content?root=workspace&path=agent.json"),
            ("GET", "/api/workspace/file-content?root=workspace&path=agent.json"),
            ("PUT", "/api/workspace/code-files/agent.json"),
            ("PUT", "/api/agents/default/workspace/code-files/skills/invoice-report/SKILL.md"),
            ("PUT", "/api/workspace/language"),
        ]:
            with self.subTest(path=path):
                response = self.client.request(method, path, headers=headers, json={"content": "{}", "language": "en"})
                self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(self.upstream_calls, [])
        permission_url = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        self.client.put(permission_url, headers=self.headers(self.admin),
                        json={"revision": 0, "configuration": {"agents": ["language"]}})
        response = self.client.put("/api/workspace/language", headers=headers, json={"language": "en"})
        self.assertEqual(response.status_code, 403)
        ordinary = self.client.put("/api/workspace/file-content?path=reports/notes.txt", headers=headers, json={"content": "Notes"})
        self.assertEqual(ordinary.status_code, 200, ordinary.text)



    def test_revision_conflicts_are_visible_in_administrator_audit(self):
        admin = self.headers(self.admin)
        endpoint = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        first = self.client.put(endpoint, headers=admin, json={"revision": 0, "configuration": {}})
        self.assertEqual(first.status_code, 200)
        conflict = self.client.put(endpoint, headers=admin, json={"revision": 0, "configuration": {"runtime": ["tools"]}})
        self.assertEqual(conflict.status_code, 409)
        audit = self.client.get("/api/hub/admin/audit?action=configuration.conflict", headers=admin)
        self.assertEqual(audit.status_code, 200, audit.text)
        self.assertEqual(audit.json()["total"], 1)
        event = audit.json()["items"][0]
        self.assertEqual(event["actor_user_id"], self.admin.user_id)
        self.assertEqual(event["resource_id"], endpoint)
        self.assertEqual(event["outcome"], "conflict")


    def test_generic_editors_enforce_effective_agent_prompt_permissions(self):
        admin = self.headers(self.admin)
        employee = self.headers(self.employee)
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "prompted", "revision": 0,
            "configuration": {"name": "Prompted", "system_prompt_files": ["custom/policy.md", "AGENTS.md"]},
        }).json()
        assigned = self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "default_agent_id": "default", "agents": [
                {"id": "default", "template_id": "prompted", "version": template["version"]},
            ],
        })
        self.assertEqual(assigned.status_code, 200, assigned.text)
        for url in ["/api/workspace/file-content?root=workspace&path=AGENTS.md",
                    "/api/workspace/code-files/SOUL.md", "/api/workspace/code-files/PROFILE.md",
                    "/api/workspace/file-content?root=workspace&path=custom/policy.md",
                    "/api/agents/default/workspace/code-files/custom/policy.md"]:
            with self.subTest(url=url):
                denied = self.client.put(url, headers=employee, json={"content": "Bypass"})
                self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(self.upstream_calls, [])
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/permissions", headers=admin,
                        json={"revision": 0, "configuration": {"agents": ["system_prompt_files"]}})
        permitted = self.client.put("/api/workspace/file-content?root=workspace&path=custom/policy.md",
                                    headers=employee, json={"content": "Permitted"})
        self.assertEqual(permitted.status_code, 200, permitted.text)


    def test_runtime_policy_is_published_on_start_and_refreshed_after_grant_revocation(self):
        import json

        employee = self.headers(self.employee)
        started = self.client.get("/api/chats", headers=employee)
        self.assertEqual(started.status_code, 200, started.text)
        runtime = self.service.list(self.employee.user_id)[0]
        policy = self.service.root_dir / "enterprise" / "runtimes" / runtime.runtime_id / "private" / "policy.json"
        self.assertTrue(policy.exists(), "Personal runtime started without server-owned policy")
        document = json.loads(policy.read_text())
        self.assertEqual(document["owner_user_id"], self.employee.user_id)
        self.assertEqual(document["configuration"]["runtime"], [])
        url = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        granted = self.client.put(url, headers=self.headers(self.admin),
                                  json={"revision": 0, "configuration": {"runtime": ["tools"]}})
        self.assertEqual(granted.status_code, 200, granted.text)
        self.assertEqual(json.loads(policy.read_text())["configuration"]["runtime"], ["tools"])
        revoked = self.client.put(url, headers=self.headers(self.admin),
                                  json={"revision": 1, "configuration": {}})
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(json.loads(policy.read_text())["configuration"]["runtime"], [])


    def test_unrelated_runtime_publish_failure_reports_pending_without_misreporting_saved_permissions(self):
        from qwenpaw.hub.models import RuntimeSpec

        admin = self.headers(self.admin)
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "peer-template", "revision": 0, "configuration": {"name": "Peer"},
        }).json()
        self.client.put(f"/api/hub/admin/users/{self.peer.user_id}/agents", headers=admin, json={
            "revision": 0, "default_agent_id": "existing", "agents": [
                {"id": "existing", "template_id": "peer-template", "version": template["version"]},
            ],
        })
        runtime = self.service.create(RuntimeSpec(runtime_id="broken-peer", tenant_id="broken-peer",
                                                   owner_user_id=self.peer.user_id))
        runtime.working_dir.joinpath("workspaces").mkdir()
        runtime.working_dir.joinpath("workspaces", "existing").write_text("conflicting legacy file")
        url = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        saved = self.client.put(url, headers=admin,
                                json={"revision": 0, "configuration": {"runtime": ["tools"]}})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["revision"], 1)
        self.assertEqual(self.client.get("/api/hub/me/permissions", headers=self.headers(self.employee)).json()["configuration"]["runtime"], ["tools"])
        status = self.client.get("/api/hub/admin/configuration-status", headers=admin)
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json()["pending"][0]["runtime_id"], "broken-peer")
        self.assertEqual(self.client.get("/api/hub/admin/configuration-status", headers=self.headers(self.employee)).status_code, 403)
        blocked = self.client.get("/api/chats", headers=self.headers(self.peer))
        self.assertEqual(blocked.status_code, 503, blocked.text)
        runtime.working_dir.joinpath("workspaces", "existing").unlink()
        self.client.put(url, headers=admin, json={"revision": 1, "configuration": {}})
        self.assertEqual(self.client.get("/api/hub/admin/configuration-status", headers=admin).json()["pending"], [])

    def test_saved_grant_survives_real_policy_directory_write_failure_and_fences_new_actions(self):
        import os
        from qwenpaw.hub.models import RuntimeSpec

        runtime = self.service.create(RuntimeSpec(runtime_id="readonly-policy", tenant_id="readonly-policy",
                                                   owner_user_id=self.employee.user_id))
        employee = self.headers(self.employee)
        self.assertEqual(self.client.get("/api/chats", headers=employee).status_code, 200)
        private = self.service.root_dir / "enterprise" / "runtimes" / runtime.runtime_id / "private"
        os.chmod(private, 0o500)
        url = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        try:
            saved = self.client.put(url, headers=self.headers(self.admin),
                json={"revision": 0, "configuration": {"runtime": ["tools"]}})
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(saved.json()["revision"], 1)
            status = self.client.get("/api/hub/admin/configuration-status", headers=self.headers(self.admin)).json()
            self.assertEqual(status["pending"][0]["runtime_id"], "readonly-policy")
            self.assertEqual(self.client.get("/api/tools", headers=employee).status_code, 503)
        finally:
            os.chmod(private, 0o700)
        self.client.put(url, headers=self.headers(self.admin), json={"revision": 1, "configuration": {}})
        self.assertEqual(self.client.get("/api/hub/admin/configuration-status", headers=self.headers(self.admin)).json()["pending"], [])

    def test_personal_credential_configuration_requires_fresh_environment_grant(self):
        admin, employee = self.headers(self.admin), self.headers(self.employee)
        body = {"scope": "tenant", "name": "EXAMPLE_PERSONAL_KEY", "value": "isolated-test-secret"}
        for method, url, data in [("GET", "/api/hub/credentials", None),
                                  ("PUT", "/api/hub/credentials", body),
                                  ("DELETE", "/api/hub/credentials/tenant/EXAMPLE_PERSONAL_KEY", None)]:
            response = self.client.request(method, url, headers=employee, json=data)
            self.assertEqual(response.status_code, 403, response.text)
        grant_url = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        granted = self.client.put(grant_url, headers=admin, json={"revision": 0, "configuration": {"runtime": ["environment"]}})
        self.assertEqual(granted.status_code, 200, granted.text)
        stored = self.client.put("/api/hub/credentials", headers=employee, json=body)
        self.assertEqual(stored.status_code, 204, stored.text)
        visible = self.client.get("/api/hub/credentials", headers=employee)
        self.assertEqual(visible.status_code, 200, visible.text)
        self.assertEqual(visible.json()["total"], 1)
        self.assertNotIn(body["value"], visible.text)
        self.assertEqual(self.client.get("/api/hub/credentials", headers=self.headers(self.peer)).status_code, 403)
        revoked = self.client.put(grant_url, headers=admin, json={"revision": 1, "configuration": {}})
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(self.client.get("/api/hub/credentials", headers=employee).status_code, 403)
        self.assertEqual(self.client.delete("/api/hub/credentials/tenant/EXAMPLE_PERSONAL_KEY", headers=employee).status_code, 403)
        self.assertEqual(self.client.get("/api/hub/credentials", headers=admin).status_code, 200)

    def test_runtime_config_save_requires_fresh_named_grants_and_revision(self):
        from qwenpaw.hub.models import RuntimeSpec

        runtime = self.service.create(RuntimeSpec(runtime_id="config-save", tenant_id="config-save",
                                                   owner_user_id=self.employee.user_id))
        self.client.get("/api/chats", headers=self.headers(self.employee))
        token = self.app.state.managed_models.vault.get_runtime_secret(
            tenant_id=runtime.tenant_id, runtime_id=runtime.runtime_id, name="BESTFINANCE_CONFIGURATION_TOKEN")
        headers = {"Authorization": "Bearer " + str(token), "X-BestFinance-Runtime-Id": runtime.runtime_id}
        body = {"revision": 0, "fields": {"tools": {"builtin_tools": {"read_file": {"name": "read_file", "enabled": False}}}}}
        denied = self.client.patch("/api/hub/runtime/configuration", headers=headers, json=body)
        self.assertEqual(denied.status_code, 403, denied.text)
        grant_url = f"/api/hub/admin/users/{self.employee.user_id}/permissions"
        self.client.put(grant_url, headers=self.headers(self.admin),
            json={"revision": 0, "configuration": {"runtime": ["tools"]}})
        saved = self.client.patch("/api/hub/runtime/configuration", headers=headers, json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["revision"], 1)
        own = self.client.get("/api/hub/me/runtime-configuration", headers=self.headers(self.employee))
        self.assertFalse(own.json()["fields"]["tools"]["builtin_tools"]["read_file"]["enabled"])
        conflict = self.client.patch("/api/hub/runtime/configuration", headers=headers, json=body)
        self.assertEqual(conflict.status_code, 409)
        self.client.put(grant_url, headers=self.headers(self.admin), json={"revision": 1, "configuration": {}})
        self.assertEqual(self.client.patch("/api/hub/runtime/configuration", headers=headers,
            json={**body, "revision": 1}).status_code, 403)
        self.assertEqual(self.client.get("/api/hub/me/runtime-configuration", headers=self.headers(self.employee)).status_code, 403)


if __name__ == "__main__":
    unittest.main()
