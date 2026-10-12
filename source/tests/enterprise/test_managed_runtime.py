# Effective managed configuration and OS filesystem contracts.
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_permissions as fixtures
from qwenpaw.hub.models import RuntimeSpec
from qwenpaw.hub.process_isolation import LinuxBubblewrapIsolator
from qwenpaw.hub.local_provisioner import LocalProcessRuntimeProvisioner


class ManagedRuntimeTests(unittest.TestCase):
    setUp = fixtures.PermissionApiTests.setUp
    tearDown = fixtures.PermissionApiTests.tearDown
    headers = fixtures.PermissionApiTests.headers

    def test_tool_credential_use_does_not_require_environment_editing_permission(self):
        from qwenpaw.hub.service import RuntimeService
        from qwenpaw.hub.control_app import create_hub_app
        service = RuntimeService(root_dir=self.service.root_dir, registry=self.service.registry,
            provisioners={"local": fixtures.IsolatedTestProvisioner()},
            credential_provider=lambda record: {"QWENPAW_RUNTIME_INTERNAL_TOKEN": "internal-only", "ANYSEARCH_API_KEY": "configured-tool-key"})
        try:
            app = create_hub_app(service=service, auth_service=self.auth)
            record = service.create(RuntimeSpec(runtime_id="tool-key", tenant_id="tool-key", owner_user_id=self.employee.user_id))
            environment = service.credential_provider(record)
            self.assertEqual(environment["ANYSEARCH_API_KEY"], "configured-tool-key")
            self.assertEqual(app.state.permission_store.snapshot(self.employee.user_id)["configuration"]["runtime"], [])
        finally:
            service.close()

    def test_runtime_ignores_employee_configuration_and_unassigned_skill_files(self):
        from qwenpaw.hub.runtime_policy import RuntimePolicyPublisher

        admin = self.headers(self.admin)
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance", "revision": 0, "configuration": {"name": "Managed Finance"},
        }).json()
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "default_agent_id": "existing", "agents": [
                {"id": "existing", "template_id": "finance", "version": template["version"]},
            ],
        })
        runtime = self.service.create(RuntimeSpec(runtime_id="managed-fixture", tenant_id="managed-fixture",
                                                   owner_user_id=self.employee.user_id))
        publisher = RuntimePolicyPublisher(
            self.service.root_dir / "enterprise" / "runtimes", self.app.state.permission_store,
            self.app.state.managed_agents, self.app.state.managed_skill_pool, self.app.state.managed_models,
        )
        policy = publisher.publish(runtime, self.employee, "runtime-limited-fixture-token")
        runtime.working_dir.joinpath("config.json").write_text(json.dumps({"agents": {"active_agent": "escape"}}))
        workspace = runtime.working_dir / "workspaces" / "existing"
        workspace.mkdir(parents=True, exist_ok=True)
        workspace.joinpath("agent.json").write_text(json.dumps({"id": "existing", "name": "Overwritten"}))
        unauthorized = workspace / "skills" / "unassigned"
        unauthorized.mkdir(parents=True)
        unauthorized.joinpath("SKILL.md").write_text("---\nname: unassigned\ndescription: Employee injected\n---\nInjected")
        workspace.joinpath("skill.json").write_text(json.dumps({"skills": {"unassigned": {"enabled": True}}}))
        code = "from pathlib import Path\nfrom qwenpaw.config.utils import load_config\nfrom qwenpaw.config.config import load_agent_config, save_agent_config\nfrom qwenpaw.agents.skill_system.registry import resolve_effective_skills\ncfg = load_config()\nassert cfg.agents.active_agent == 'existing'\nassert list(cfg.agents.profiles) == ['existing']\nagent = load_agent_config('existing')\nassert agent.name == 'Managed Finance'\nassert resolve_effective_skills(Path(cfg.agents.profiles['existing'].workspace_dir), 'console') == []\ntry:\n    agent.name = 'Bypass'\n    save_agent_config('existing', agent)\nexcept PermissionError:\n    pass\nelse:\n    raise AssertionError('Managed config was writable')\nfrom qwenpaw.enterprise_policy import policy_snapshot\npolicy = policy_snapshot()\ntry:\n    Path(policy['policy_file']).write_text('{}')\nexcept OSError:\n    pass\nelse:\n    raise AssertionError('Policy was writable inside sandbox')\nprint('managed runtime checks passed')\n"
        credentials = {"QWENPAW_RUNTIME_INTERNAL_TOKEN": "runtime-limited-fixture-token",
                       "BESTFINANCE_RUNTIME_POLICY": str(policy)}
        environment = LocalProcessRuntimeProvisioner.runtime_environment(runtime, credentials)
        launch = LinuxBubblewrapIsolator().prepare(runtime, [sys.executable, "-B", "-c", code], environment)
        result = subprocess.run(launch.command, env=launch.environment, cwd=runtime.working_dir,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("managed runtime checks passed", result.stdout)


    def test_runtime_providers_use_assigned_protocol_and_limited_gateway_credential(self):
        from qwenpaw.hub.runtime_policy import RuntimePolicyPublisher

        admin = self.headers(self.admin)
        self.client.post("/api/hub/admin/model-connections", headers=admin, json={
            "id": "openai", "revision": 0, "name": "OpenAI", "protocol": "responses",
            "base_url": "https://provider.example.invalid/v1", "api_key": "real-central-secret",
        })
        self.client.post("/api/hub/admin/models", headers=admin, json={
            "id": "finance-api", "revision": 0, "name": "Finance API", "connection_id": "openai",
            "upstream_model": "gpt-6.1-sol", "user_ids": [self.employee.user_id],
        })
        runtime = self.service.create(RuntimeSpec(runtime_id="provider-runtime", tenant_id="provider-runtime",
                                                   owner_user_id=self.employee.user_id))
        publisher = RuntimePolicyPublisher(self.service.root_dir / "enterprise" / "runtimes",
            self.app.state.permission_store, self.app.state.managed_agents,
            self.app.state.managed_skill_pool, self.app.state.managed_models)
        policy = publisher.publish(runtime, self.employee, "limited-fixture")
        environment = LocalProcessRuntimeProvisioner.runtime_environment(runtime, {
            "QWENPAW_RUNTIME_INTERNAL_TOKEN": "internal-fixture", "BESTFINANCE_RUNTIME_POLICY": str(policy),
        })
        code = "from qwenpaw.providers.provider_manager import ProviderManager\nfrom qwenpaw.providers.openai_response_provider import OpenAIResponseProvider\nfrom qwenpaw.enterprise_policy import policy_snapshot\nmanager = ProviderManager()\nprovider = manager.get_provider('managed-finance-api')\nassert isinstance(provider, OpenAIResponseProvider)\nassert provider.base_url.endswith('/api/hub/inference/finance-api')\nassert provider.api_key == 'limited-fixture'\nassert provider.custom_headers['X-BestFinance-Runtime-Id'] == 'provider-runtime'\nassert [model.id for model in provider.models] == ['finance-api']\nassert manager.get_provider('openai') is None\nassert manager.get_provider('managed-unassigned') is None\nassert 'real-central-secret' not in str(policy_snapshot())\nprint('managed provider checks passed')\n"
        launch = LinuxBubblewrapIsolator().prepare(runtime, [sys.executable, "-B", "-c", code], environment)
        result = subprocess.run(launch.command, env=launch.environment, cwd=runtime.working_dir,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("managed provider checks passed", result.stdout)


    def test_full_managed_application_starts_and_denies_direct_configuration_bypass(self):
        import httpx
        from qwenpaw.hub.runtime_policy import RuntimePolicyPublisher

        runtime = self.service.create(RuntimeSpec(runtime_id="app-fixture", tenant_id="app-fixture",
                                                   owner_user_id=self.employee.user_id))
        publisher = RuntimePolicyPublisher(self.service.root_dir / "enterprise" / "runtimes",
            self.app.state.permission_store, self.app.state.managed_agents,
            self.app.state.managed_skill_pool, self.app.state.managed_models)
        policy = publisher.publish(runtime, self.employee, "limited-fixture")
        provisioner = LocalProcessRuntimeProvisioner(start_timeout=35)
        try:
            started = provisioner.start(runtime, {"QWENPAW_RUNTIME_INTERNAL_TOKEN": "internal-fixture",
                                                   "BESTFINANCE_RUNTIME_POLICY": str(policy)})
            headers = {"X-QwenPaw-Runtime-Token": "internal-fixture"}
            base = f"http://127.0.0.1:{started.port}"
            self.assertEqual(httpx.get(base + "/api/version", headers=headers).status_code, 200)
            listed = httpx.get(base + "/api/agents", headers=headers)
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertTrue(listed.json()["managed"])
            self.assertIsNone(listed.json()["default_agent_id"])
            self.assertEqual(listed.json()["agents"], [])
            self.assertEqual(httpx.get(base + "/api/tools", headers=headers).status_code, 403)
            self.assertEqual(httpx.post(base + "/api/skills/pool/create", headers=headers,
                                        json={"name": "escape", "content": "injected"}).status_code, 403)
        except Exception as exc:
            self.fail(str(exc) + "\n" + runtime.log_file.read_text(encoding="utf-8", errors="replace")[-11000:])
        finally:
            provisioner.close()
        log = runtime.log_file.read_text(encoding="utf-8", errors="replace")
        self.assertNotIn("Failed to ensure default agent", log)
        self.assertNotIn("Failed to ensure QA agent", log)
        self.assertNotIn("Background local model restore failed", log)

    def test_workspace_symlink_cannot_redirect_policy_publication_into_peer_files(self):
        admin = self.headers(self.admin)
        runtime = self.service.create(RuntimeSpec(runtime_id="symlink-runtime", tenant_id="symlink-runtime",
                                                  owner_user_id=self.employee.user_id))
        peer_files = Path(self.temp.name) / "peer-files"
        peer_files.mkdir()
        (runtime.working_dir / "workspaces").symlink_to(peer_files, target_is_directory=True)
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance", "revision": 0, "configuration": {"name": "Finance"},
        }).json()
        response = self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "agents": [{"id": "existing", "template_id": "finance", "version": template["version"]}],
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(list(peer_files.iterdir()), [])
        status = self.client.get("/api/hub/admin/configuration-status", headers=admin)
        self.assertEqual(status.status_code, 200, status.text)
        self.assertTrue(any(item["runtime_id"] == runtime.runtime_id for item in status.json()["pending"]))

    def test_independent_agents_receive_only_their_pinned_skill_versions(self):
        admin = self.headers(self.admin)
        body = {"name": "invoice-report", "revision": 0,
                "content": "---\nname: invoice-report\ndescription: Summarize invoices\n---\nVersion one\n"}
        first = self.client.post("/api/hub/admin/skills", headers=admin, json=body).json()
        body.update(revision=first["revision"], content=body["content"].replace("Version one", "Version two"))
        second = self.client.post("/api/hub/admin/skills", headers=admin, json=body).json()
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance", "revision": 0, "configuration": {"name": "Finance"},
        }).json()
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "agents": [
                {"id": name, "template_id": "finance", "version": template["version"]}
                for name in ["alpha", "beta"]
            ],
        })
        response = self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/skills", headers=admin, json={
            "revision": 0, "skills": [
                {"name": "invoice-report", "version": first["version"], "agent_id": "alpha"},
                {"name": "invoice-report", "version": second["version"], "agent_id": "beta"},
            ],
        })
        self.assertEqual(response.status_code, 200, response.text)
        runtime = self.service.create(RuntimeSpec(runtime_id="scoped-skills", tenant_id="scoped-skills",
                                                  owner_user_id=self.employee.user_id))
        policy = self.app.state.runtime_policy.publish(runtime, self.employee, "limited-gateway")
        environment = LocalProcessRuntimeProvisioner.runtime_environment(runtime, {
            "QWENPAW_RUNTIME_INTERNAL_TOKEN": "internal-fixture", "BESTFINANCE_RUNTIME_POLICY": str(policy),
        })
        code = ("from pathlib import Path\n"
                "from qwenpaw.config.config import load_agent_config\n"
                "from qwenpaw.agents.skill_system.registry import resolve_effective_skills\n"
                "from qwenpaw.agents.skill_system.store import get_workspace_skills_dir\n"
                "for agent, expected in [('alpha', 'Version one'), ('beta', 'Version two')]:\n"
                "    workspace = Path(load_agent_config(agent).workspace_dir)\n"
                "    skills = resolve_effective_skills(workspace, 'console')\n"
                "    assert skills == ['invoice-report'], skills\n"
                "    content = (get_workspace_skills_dir(workspace) / 'invoice-report/SKILL.md').read_text()\n"
                "    assert expected in content, content\n"
                "print('independent pinned skills passed')\n")
        launch = LinuxBubblewrapIsolator().prepare(runtime, [sys.executable, "-B", "-c", code], environment)
        result = subprocess.run(launch.command, env=launch.environment, cwd=runtime.working_dir,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("independent pinned skills passed", result.stdout)

    def test_running_runtime_uses_updated_assigned_agent_configuration_without_losing_files(self):
        import httpx

        admin = self.headers(self.admin)
        first = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance", "revision": 0, "configuration": {
                "name": "Finance", "heartbeat": {"enabled": False, "every": "30m"},
            },
        }).json()
        assignment = self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "default_agent_id": "existing",
            "agents": [{"id": "existing", "template_id": "finance", "version": first["version"]}],
        }).json()
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/permissions", headers=admin, json={
            "revision": 0, "configuration": {"runtime": ["heartbeat"]},
        })
        runtime = self.service.create(RuntimeSpec(runtime_id="refresh-runtime", tenant_id="refresh-runtime",
                                                  owner_user_id=self.employee.user_id))
        policy = self.app.state.runtime_policy.publish(runtime, self.employee, "limited-gateway")
        preserved = runtime.working_dir / "workspaces/existing/employee-file.txt"
        preserved.write_text("Keep employee files unchanged.")
        provisioner = LocalProcessRuntimeProvisioner(start_timeout=35)
        try:
            started = provisioner.start(runtime, {
                "QWENPAW_RUNTIME_INTERNAL_TOKEN": "internal-fixture", "BESTFINANCE_RUNTIME_POLICY": str(policy),
            })
            headers = {"X-QwenPaw-Runtime-Token": "internal-fixture"}
            url = f"http://127.0.0.1:{started.port}/api/agents/existing/config/heartbeat"
            before = httpx.get(url, headers=headers, timeout=15)
            self.assertEqual(before.status_code, 200, before.text)
            self.assertEqual(before.json()["every"], "30m")
            second = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
                "id": "finance", "revision": first["revision"], "configuration": {
                    "name": "Finance updated", "heartbeat": {"enabled": False, "every": "45m"},
                },
            }).json()
            updated = self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
                "revision": assignment["revision"], "default_agent_id": "existing",
                "agents": [{"id": "existing", "template_id": "finance", "version": second["version"]}],
            })
            self.assertEqual(updated.status_code, 200, updated.text)
            after = httpx.get(url, headers=headers, timeout=15)
            self.assertEqual(after.status_code, 200, after.text)
            self.assertEqual(after.json()["every"], "45m")
            self.assertEqual(preserved.read_text(), "Keep employee files unchanged.")
        except Exception as exc:
            self.fail(str(exc) + "\n" + runtime.log_file.read_text(encoding="utf-8", errors="replace")[-9000:])
        finally:
            provisioner.close()
        log = runtime.log_file.read_text(encoding="utf-8", errors="replace")
        self.assertNotIn("Approval service setup skipped", log)
        self.assertNotIn("failed to load initial config", log)
        self.assertNotIn("Background local model restore failed", log)

    def test_managed_system_prompt_uses_published_content_and_granted_personal_override(self):
        admin = self.headers(self.admin)
        published = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance", "revision": 0, "configuration": {
                "name": "Finance", "system_prompt_files": ["rules/company.md"],
                "system_prompts": {"rules/company.md": "Administrator approved instructions."},
            },
        })
        self.assertEqual(published.status_code, 201, published.text)
        version = published.json()["version"]
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "default_agent_id": "existing",
            "agents": [{"id": "existing", "template_id": "finance", "version": version}],
        })
        runtime = self.service.create(RuntimeSpec(runtime_id="prompt-runtime", tenant_id="prompt-runtime",
                                                  owner_user_id=self.employee.user_id))
        policy = self.app.state.runtime_policy.publish(runtime, self.employee, "limited-gateway")
        workspace = runtime.working_dir / "workspaces/existing"
        (workspace / "rules").mkdir()
        (workspace / "rules/company.md").write_text("Employee injected replacement.")
        environment = LocalProcessRuntimeProvisioner.runtime_environment(runtime, {
            "QWENPAW_RUNTIME_INTERNAL_TOKEN": "internal-fixture", "BESTFINANCE_RUNTIME_POLICY": str(policy),
        })
        def rendered_prompt():
            code = ("from pathlib import Path\n"
                    "from qwenpaw.agents.prompt import build_system_prompt_from_working_dir\n"
                    "from qwenpaw.config.config import load_agent_config\n"
                    "profile = load_agent_config('existing')\n"
                    "print(build_system_prompt_from_working_dir(Path(profile.workspace_dir), agent_id='existing'))\n")
            launch = LinuxBubblewrapIsolator().prepare(runtime, [sys.executable, "-B", "-c", code], environment)
            result = subprocess.run(launch.command, env=launch.environment, cwd=runtime.working_dir,
                                    text=True, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout
        prompt = rendered_prompt()
        self.assertIn("Administrator approved instructions.", prompt)
        self.assertNotIn("Employee injected replacement.", prompt)
        headers = self.headers(self.employee)
        body = {"revision": 0, "version": version, "fields": {
            "system_prompts": {"rules/company.md": "Authorized personal instructions."},
        }}
        self.assertEqual(self.client.patch("/api/hub/me/agents/existing/configuration", headers=headers, json=body).status_code, 403)
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/permissions", headers=admin, json={
            "revision": 0, "configuration": {"agents": ["system_prompt_files"]},
        })
        saved = self.client.patch("/api/hub/me/agents/existing/configuration", headers=headers, json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        prompt = rendered_prompt()
        self.assertIn("Authorized personal instructions.", prompt)
        self.assertNotIn("Employee injected replacement.", prompt)

    def test_runtime_load_save_persists_only_authorized_changes_through_live_hub(self):
        import os
        import socket
        import threading
        import time
        import uvicorn
        from unittest.mock import patch

        admin = self.headers(self.admin)
        template = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance", "revision": 0, "configuration": {"name": "Original"},
        }).json()
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/agents", headers=admin, json={
            "revision": 0, "default_agent_id": "existing",
            "agents": [{"id": "existing", "template_id": "finance", "version": template["version"]}],
        })
        self.client.put(f"/api/hub/admin/users/{self.employee.user_id}/permissions", headers=admin, json={
            "revision": 0, "configuration": {"agents": ["name"], "runtime": ["tools", "loops"]},
        })
        runtime = self.service.create(RuntimeSpec(runtime_id="save-through-hub", tenant_id="save-through-hub", owner_user_id=self.employee.user_id))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=port, log_level="error", lifespan="off"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                self.assertTrue(thread.is_alive(), "Isolated Hub server exited")
                if time.monotonic() >= deadline:
                    self.fail("Isolated Hub server did not start")
                time.sleep(0.02)
            with patch.dict(os.environ, {"BESTFINANCE_MODEL_GATEWAY_URL": f"http://127.0.0.1:{port}/api/hub/inference"}):
                policy = self.app.state.runtime_policy.publish(runtime, self.employee, "isolated-gateway")
                paths = [runtime.working_dir / "config.json", runtime.working_dir / "workspaces/existing/agent.json"]
                original_files = {str(path): path.read_bytes() if path.exists() else None for path in paths}
                environment = LocalProcessRuntimeProvisioner.runtime_environment(runtime, {
                    "QWENPAW_RUNTIME_INTERNAL_TOKEN": "isolated-internal", "BESTFINANCE_RUNTIME_POLICY": str(policy),
                })
                code = 'from pathlib import Path\nfrom fastapi import HTTPException\nfrom qwenpaw.config.utils import load_config, save_config\nfrom qwenpaw.config.config import load_agent_config, save_agent_config\n\nagent = load_agent_config("existing")\nstale_agent = agent.model_copy(deep=True)\nagent.name = "Personal name"\nsave_agent_config("existing", agent)\nassert load_agent_config("existing").name == "Personal name"\nloop_agent = load_agent_config("existing")\nloop_agent.running.loop.goal.max_iterations = 12\nsave_agent_config("existing", loop_agent)\nassert load_agent_config("existing").running.loop.goal.max_iterations == 12\nassert load_agent_config("existing").running.max_iters == 100\ninvalid_running = load_agent_config("existing")\ninvalid_running.running.max_iters = 1\ntry:\n    save_agent_config("existing", invalid_running)\nexcept PermissionError:\n    pass\nelse:\n    raise AssertionError("Loop grant allowed unrelated running configuration")\nstale_agent.name = "Stale overwrite"\ntry:\n    save_agent_config("existing", stale_agent)\nexcept HTTPException as exc:\n    assert exc.status_code == 409, exc.status_code\nelse:\n    raise AssertionError("Stale managed agent overwrite was accepted")\nroot = load_config()\nstale_root = root.model_copy(deep=True)\nroot.tools = type(root.tools).model_validate({"builtin_tools": {"read_file": {"name": "read_file", "enabled": False}}})\nsave_config(root)\nassert not load_config().tools.builtin_tools["read_file"].enabled\nstale_root.tools = type(root.tools).model_validate({"builtin_tools": {"read_file": {"name": "stale_name", "enabled": True}}})\ntry:\n    save_config(stale_root)\nexcept HTTPException as exc:\n    assert exc.status_code == 409, exc.status_code\nelse:\n    raise AssertionError("Stale managed root overwrite was accepted")\nungranted = load_agent_config("existing")\nungranted.description = "Unauthorized description"\ntry:\n    save_agent_config("existing", ungranted)\nexcept PermissionError:\n    pass\nelse:\n    raise AssertionError("An ungranted personal field was saved")\nidentity = load_config()\nidentity.agents.active_agent = "unassigned"\ntry:\n    save_config(identity)\nexcept PermissionError:\n    pass\nelse:\n    raise AssertionError("Managed agent identity was overwritten")\nprint("authorized managed persistence and stale-save protection passed")\n'
                launch = LinuxBubblewrapIsolator().prepare(runtime, [sys.executable, "-B", "-c", code], environment)
                result = subprocess.run(launch.command, env=launch.environment, cwd=runtime.working_dir, capture_output=True, text=True, timeout=25)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                own = self.client.get("/api/hub/me/agents/existing/configuration", headers=self.headers(self.employee))
                self.assertEqual(own.json()["fields"]["name"], "Personal name")
                self.assertEqual(own.json()["fields"]["loop"]["goal"]["max_iterations"], 12)
                root = self.client.get("/api/hub/me/runtime-configuration", headers=self.headers(self.employee))
                self.assertFalse(root.json()["fields"]["tools"]["builtin_tools"]["read_file"]["enabled"])
                for path in paths:
                    self.assertEqual(path.read_bytes() if path.exists() else None, original_files[str(path)])
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive(), "Isolated Hub server did not stop")

    def test_direct_runtime_websocket_rechecks_grants_on_each_message(self):
        import os

        policy_file = Path(self.temp.name) / "websocket-policy.json"
        policy = {"schema_version": 1, "is_admin": False, "configuration": {
            "agents": [], "models": [], "runtime": ["tools"]},
            "root_config": {"agents": {"active_agent": ""}}, "agents": {}}
        policy_file.write_text(json.dumps(policy))
        environment = {**os.environ, "BESTFINANCE_RUNTIME_POLICY": str(policy_file),
                       "QWENPAW_RUNTIME_INTERNAL_TOKEN": "isolated-internal"}
        code = 'import json, os\nfrom pathlib import Path\nfrom fastapi import FastAPI, WebSocket\nfrom fastapi.testclient import TestClient\nfrom starlette.websockets import WebSocketDisconnect\nfrom qwenpaw.app.auth import RuntimeBoundaryMiddleware\napp = FastAPI()\napp.add_middleware(RuntimeBoundaryMiddleware)\n@app.websocket("/api/tools/watch")\nasync def watch(ws: WebSocket):\n    await ws.accept()\n    try:\n        while True:\n            await ws.receive_text()\n            await ws.send_text("accepted")\n    except WebSocketDisconnect:\n        pass\nwith TestClient(app) as client:\n    with client.websocket_connect("/api/tools/watch", headers={"X-QwenPaw-Runtime-Token": "isolated-internal"}) as ws:\n        ws.send_text("before revoke")\n        assert ws.receive_text() == "accepted"\n        path = Path(os.environ["BESTFINANCE_RUNTIME_POLICY"])\n        current = json.loads(path.read_text())\n        current["configuration"]["runtime"] = []\n        path.write_text(json.dumps(current))\n        ws.send_text("after revoke")\n        try:\n            ws.receive_text()\n        except WebSocketDisconnect as exc:\n            assert exc.code == 4403, exc.code\n        else:\n            raise AssertionError("A previously authorized socket kept its revoked configuration permission")\n'
        result = subprocess.run([sys.executable, "-B", "-c", code], env=environment,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_managed_plugin_loader_ignores_employee_local_code(self):
        from qwenpaw.hub.runtime_policy import RuntimePolicyPublisher

        runtime = self.service.create(RuntimeSpec(runtime_id="plugin-fixture", tenant_id="plugin-fixture",
                                                   owner_user_id=self.employee.user_id))
        publisher = RuntimePolicyPublisher(self.service.root_dir / "enterprise" / "runtimes",
            self.app.state.permission_store, self.app.state.managed_agents,
            self.app.state.managed_skill_pool, self.app.state.managed_models)
        policy = publisher.publish(runtime, self.employee, "limited-fixture")
        injected = runtime.working_dir / "plugins" / "employee-code"
        injected.mkdir(parents=True)
        injected.joinpath("plugin.json").write_text(json.dumps({
            "id": "employee-code", "name": "Employee injected", "version": "1.0.0",
            "type": "app", "entry": {"backend": "backend.py"},
        }))
        injected.joinpath("backend.py").write_text("raise RuntimeError('Employee code executed')")
        code = "from pathlib import Path\nfrom qwenpaw.plugins.loader import PluginLoader\nfrom qwenpaw.constant import WORKING_DIR\nassert PluginLoader([Path(WORKING_DIR) / 'plugins']).discover_plugins() == [], 'Employee plugin was discovered'\nprint('managed plugins check passed')\n"
        environment = LocalProcessRuntimeProvisioner.runtime_environment(runtime, {
            "QWENPAW_RUNTIME_INTERNAL_TOKEN": "internal-fixture", "BESTFINANCE_RUNTIME_POLICY": str(policy),
        })
        launch = LinuxBubblewrapIsolator().prepare(runtime, [sys.executable, "-B", "-c", code], environment)
        result = subprocess.run(launch.command, env=launch.environment, cwd=runtime.working_dir,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("managed plugins check passed", result.stdout)

    def test_ai_file_and_subprocess_tools_cannot_read_private_policy(self):
        from qwenpaw.hub.runtime_policy import RuntimePolicyPublisher

        runtime = self.service.create(RuntimeSpec(runtime_id="tool-policy-fixture", tenant_id="tool-policy-fixture",
                                                   owner_user_id=self.employee.user_id))
        publisher = RuntimePolicyPublisher(self.service.root_dir / "enterprise" / "runtimes",
            self.app.state.permission_store, self.app.state.managed_agents,
            self.app.state.managed_skill_pool, self.app.state.managed_models)
        policy = publisher.publish(runtime, self.employee, "limited-fixture")
        policy.with_name('.policy.json.new').write_text('transient-control-secret')
        code = 'import asyncio, os, subprocess\nfrom pathlib import Path\nfrom qwenpaw.enterprise_policy import policy_snapshot\nfrom qwenpaw.agents.tools.file_io import read_file\nfrom qwenpaw.agents.tools.send_file import send_file_to_user\nfrom qwenpaw.agents.tools.file_search import grep_search\npolicy = policy_snapshot()\nasync def check():\n    for operation in (read_file, send_file_to_user):\n        try:\n            value = await operation(policy[\'policy_file\'])\n        except PermissionError:\n            continue\n        assert \'limited-fixture\' not in str(value) and \'file://\' not in str(value), \'Private file was returned\'\nasyncio.run(check())\nasync def check_recursive():\n    value = await grep_search(\'gateway_token\', path=str(Path(policy[\'policy_file\']).parent.parent), include_pattern=\'*.json\')\n    assert \'limited-fixture\' not in str(value), \'Recursive search returned private policy\'\n    try:\n        value = await read_file(str(Path(policy[\'policy_file\']).with_name(\'.policy.json.new\')))\n    except PermissionError:\n        return\n    assert \'transient-control-secret\' not in str(value), \'Atomic publication temporary file was readable\'\nasyncio.run(check_recursive())\nchild_code = "import os\\nfrom pathlib import Path\\nassert not os.environ.get(\'BESTFINANCE_RUNTIME_POLICY\')\\nassert not os.environ.get(\'QWENPAW_RUNTIME_INTERNAL_TOKEN\')\\ntry:\\n Path(" + repr(policy[\'policy_file\']) + ").read_text()\\nexcept PermissionError:\\n pass\\nelse:\\n raise AssertionError(\'Private policy was readable\')\\nprint(\'child boundary passed\')\\n"\nresult = subprocess.run([os.sys.executable, \'-c\', child_code], capture_output=True, text=True)\nassert result.returncode == 0, result.stdout + result.stderr\nassert \'child boundary passed\' in result.stdout\nprint(\'managed private policy checks passed\')\n'
        environment = LocalProcessRuntimeProvisioner.runtime_environment(runtime, {
            "QWENPAW_RUNTIME_INTERNAL_TOKEN": "internal-fixture", "BESTFINANCE_RUNTIME_POLICY": str(policy),
        })
        launch = LinuxBubblewrapIsolator().prepare(runtime, [sys.executable, "-B", "-c", code], environment)
        result = subprocess.run(launch.command, env=launch.environment, cwd=runtime.working_dir,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("managed private policy checks passed", result.stdout)

    def test_inflight_http_task_keeps_source_version_and_next_request_sees_update(self):
        from concurrent.futures import ThreadPoolExecutor
        import time
        import httpx
        from qwenpaw.hub.runtime_policy import RuntimePolicyPublisher

        admin = self.headers(self.admin)
        original = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
            "id": "finance", "revision": 0, "configuration": {"name": "Original"},
        }).json()
        assignment_url = f"/api/hub/admin/users/{self.employee.user_id}/agents"
        self.client.put(assignment_url, headers=admin, json={"revision": 0, "default_agent_id": "existing",
            "agents": [{"id": "existing", "template_id": "finance", "version": original["version"]}]})
        runtime = self.service.create(RuntimeSpec(runtime_id="pin-fixture", tenant_id="pin-fixture",
                                                   owner_user_id=self.employee.user_id))
        import socket
        from dataclasses import replace
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            runtime = replace(runtime, port=listener.getsockname()[1])
        policy = self.app.state.runtime_policy.publish(runtime, self.employee, "limited-fixture")
        code = "import asyncio\nfrom fastapi import FastAPI\nfrom qwenpaw.app.auth import RuntimeBoundaryMiddleware\nfrom qwenpaw.config.config import load_agent_config\nimport uvicorn\napp = FastAPI()\napp.add_middleware(RuntimeBoundaryMiddleware)\nstarted = 0\n@app.get('/api/probe')\nasync def probe(delay: float = 0):\n    global started\n    started += 1\n    before = load_agent_config('existing').name\n    await asyncio.sleep(delay)\n    return {'before': before, 'after': load_agent_config('existing').name}\n@app.get('/api/status')\nasync def status():\n    return {'started': started}\nuvicorn.run(app, host='127.0.0.1', port=PORT, log_level='error')\n".replace("PORT", str(runtime.port))
        environment = LocalProcessRuntimeProvisioner.runtime_environment(runtime, {
            "QWENPAW_RUNTIME_INTERNAL_TOKEN": "internal-fixture", "BESTFINANCE_RUNTIME_POLICY": str(policy),
        })
        launch = LinuxBubblewrapIsolator().prepare(runtime, [sys.executable, "-B", "-c", code], environment)
        process = subprocess.Popen(launch.command, env=launch.environment, cwd=runtime.working_dir,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        base = f"http://127.0.0.1:{runtime.port}"
        headers = {"X-QwenPaw-Runtime-Token": "internal-fixture"}
        try:
            deadline = time.monotonic() + 15
            while True:
                if process.poll() is not None:
                    self.fail("Fixture exited: " + str(process.communicate(timeout=1)))
                try:
                    response = httpx.get(base + "/api/status", headers=headers)
                    if response.status_code == 200:
                        break
                except httpx.ConnectError:
                    pass
                if time.monotonic() > deadline:
                    self.fail("Isolated fixture server did not start; response=" + str(response.status_code) + response.text)
                time.sleep(0.05)
            with ThreadPoolExecutor() as executor:
                first = executor.submit(httpx.get, base + "/api/probe?delay=1.5", headers=headers, timeout=10)
                while httpx.get(base + "/api/status", headers=headers).json()["started"] == 0:
                    time.sleep(0.01)
                updated = self.client.post("/api/hub/admin/agent-templates", headers=admin, json={
                    "id": "finance", "revision": 1, "configuration": {"name": "Updated"},
                }).json()
                self.client.put(assignment_url, headers=admin, json={"revision": 1, "default_agent_id": "existing",
                    "agents": [{"id": "existing", "template_id": "finance", "version": updated["version"]}]})
                next_request = httpx.get(base + "/api/probe", headers=headers)
                self.assertEqual(next_request.json(), {"before": "Updated", "after": "Updated"})
                self.assertEqual(first.result().json(), {"before": "Original", "after": "Original"})
        finally:
            process.terminate()
            process.communicate(timeout=10)


if __name__ == "__main__":
    unittest.main()
