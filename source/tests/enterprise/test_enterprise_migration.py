# Existing runtime migration must preserve independent users, agents and files.
from __future__ import annotations

import json
from pathlib import Path
import unittest
import test_permissions as fixtures
from qwenpaw.hub.models import RuntimeSpec


class EnterpriseMigrationTests(unittest.TestCase):
    setUp = fixtures.PermissionApiTests.setUp
    tearDown = fixtures.PermissionApiTests.tearDown

    def legacy_runtime(self, suffix="legacy"):
        record = self.service.create(RuntimeSpec(runtime_id=suffix, tenant_id=suffix, owner_user_id=self.employee.user_id))
        root = record.working_dir
        root.mkdir(parents=True, exist_ok=True)
        refs = {}
        for agent_id in ("default", "QwenPaw_QA_Agent_0.2"):
            workspace = root / "workspaces" / agent_id
            workspace.mkdir(parents=True)
            refs[agent_id] = {"id": agent_id, "workspace_dir": str(workspace), "enabled": True}
            (workspace / "agent.json").write_text(json.dumps({"id": agent_id, "name": agent_id, "workspace_dir": str(workspace),
                "system_prompt_files": ["AGENTS.md"], "backend": "codex" if agent_id != "default" else "qwenpaw",
                "backend_settings": {"model": "gpt-fixture"} if agent_id != "default" else {}}))
            (workspace / "AGENTS.md").write_text("Keep " + agent_id + " independent.")
            skill = workspace / "skills" / "invoice"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: invoice\ndescription: Invoice reports\n---\nVersion " + agent_id)
            (workspace / "skill.json").write_text(json.dumps({"skills": {"invoice": {"enabled": True}}}))
            (workspace / "chats.json").write_text("existing conversation")
        (root / "config.json").write_text(json.dumps({"agents": {"active_agent": "QwenPaw_QA_Agent_0.2", "profiles": refs}}))
        return record

    def test_migration_preserves_ids_default_prompts_skill_versions_and_all_source_files(self):
        from qwenpaw.hub.enterprise_migration import prepare_runtime_migration, apply_runtime_migration
        record = self.legacy_runtime()
        before = {str(p.relative_to(record.working_dir)): p.read_bytes() for p in record.working_dir.rglob("*") if p.is_file()}
        plan = prepare_runtime_migration(record)
        report = apply_runtime_migration(plan, self.app.state.managed_agents, self.app.state.managed_skill_pool, self.admin.user_id)
        agents = self.app.state.managed_agents.available(self.employee.user_id)
        self.assertEqual(agents["default_agent_id"], "QwenPaw_QA_Agent_0.2")
        self.assertEqual({item["id"] for item in agents["agents"]}, {"default", "QwenPaw_QA_Agent_0.2"})
        _, profile, _ = self.app.state.managed_agents.personal(self.employee.user_id, "QwenPaw_QA_Agent_0.2")
        self.assertEqual(profile["system_prompts"]["AGENTS.md"], "Keep QwenPaw_QA_Agent_0.2 independent.")
        self.assertEqual(profile["backend_settings"]["model"], "gpt-fixture")
        skills = self.app.state.managed_skill_pool
        first = skills.available(self.employee.user_id, "default")[0]
        second = skills.available(self.employee.user_id, "QwenPaw_QA_Agent_0.2")[0]
        self.assertNotEqual(first["version"], second["version"])
        self.assertEqual(report["agents"], 2)
        after = {str(p.relative_to(record.working_dir)): p.read_bytes() for p in record.working_dir.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_unassigned_pool_skill_remains_admin_owned_and_actual_mcp_disable_is_preserved(self):
        from dataclasses import replace
        from qwenpaw.config.config import AgentProfileConfig
        from qwenpaw.drivers.adapters.mcp_legacy_config import legacy_mcp_client_to_driver
        from qwenpaw.drivers.storage import dump_card
        from qwenpaw.hub.enterprise_migration import prepare_runtime_migration, apply_runtime_migration
        record = self.legacy_runtime()
        pool = record.working_dir / "skill_pool" / "dormant"
        pool.mkdir(parents=True)
        (pool / "SKILL.md").write_text("---\nname: dormant\ndescription: Unassigned report\n---\nDormant")
        workspace = record.working_dir / "workspaces/default"
        path = workspace / "agent.json"
        profile = json.loads(path.read_text())
        profile["mcp"] = {"clients": {"sample": {"name": "sample", "enabled": True, "transport": "stdio", "command": "/bin/true"}}}
        path.write_text(json.dumps(profile))
        validated = AgentProfileConfig.model_validate(profile)
        card, _ = legacy_mcp_client_to_driver("sample", validated.mcp.clients["sample"])
        directory = workspace / "drivers/mcp"
        directory.mkdir(parents=True)
        dump_card(replace(card, enabled=False), directory / "sample.yaml")
        plan = prepare_runtime_migration(record)
        apply_runtime_migration(plan, self.app.state.managed_agents, self.app.state.managed_skill_pool, self.admin.user_id)
        self.assertIn("dormant", {item["name"] for item in self.app.state.managed_skill_pool.list()})
        self.assertNotIn("dormant", {item["name"] for item in self.app.state.managed_skill_pool.available(self.employee.user_id, "default")})
        _, migrated, _ = self.app.state.managed_agents.personal(self.employee.user_id, "default")
        self.assertFalse(migrated["mcp"]["clients"]["sample"]["enabled"])

    def test_changed_input_is_rejected_before_any_assignment_or_publication(self):
        from qwenpaw.hub.enterprise_migration import prepare_runtime_migration, apply_runtime_migration
        record = self.legacy_runtime()
        plan = prepare_runtime_migration(record)
        (record.working_dir / "workspaces/default/AGENTS.md").write_text("Changed concurrently")
        with self.assertRaisesRegex(ValueError, "changed"):
            apply_runtime_migration(plan, self.app.state.managed_agents, self.app.state.managed_skill_pool, self.admin.user_id)
        self.assertEqual(self.app.state.managed_agents.list(), [])
        self.assertEqual(self.app.state.managed_skill_pool.list(), [])

    def test_shared_legacy_model_key_is_centralized_without_exposing_or_changing_source(self):
        import base64
        from cryptography.fernet import Fernet
        from qwenpaw.hub.enterprise_migration import prepare_model_migration, apply_model_migration
        first = self.legacy_runtime()
        from qwenpaw.hub.models import RuntimeSpec
        second = self.service.create(RuntimeSpec(runtime_id="peer-model", tenant_id="peer-model", owner_user_id=self.peer.user_id))
        raw_key = bytes(range(32))
        cipher = Fernet(base64.urlsafe_b64encode(raw_key))
        secret = "fixture-shared-model-key"
        before = {}
        for record in (first, second):
            directory = record.secret_dir / "providers" / "builtin"
            directory.mkdir(parents=True, exist_ok=True)
            (record.secret_dir / ".master_key").write_text(raw_key.hex())
            provider = directory / "deepseek.json"
            provider.write_text(json.dumps({"id": "deepseek", "name": "DeepSeek", "base_url": "https://api.deepseek.com",
                "chat_model": "OpenAIChatModel", "api_key": "ENC:" + cipher.encrypt(secret.encode()).decode(),
                "models": [{"id": "deepseek-chat", "name": "Existing model", "supports_image": False}]}))
            before[str(provider)] = provider.read_bytes()
        plan = prepare_model_migration([first, second])
        report = apply_model_migration(plan, self.app.state.managed_models)
        self.assertEqual(report["connections"], 1)
        self.assertNotIn(secret, repr(plan))
        self.assertNotIn(secret, json.dumps(report))
        models = self.app.state.managed_models
        self.assertEqual(len(models.connections()), 1)
        self.assertNotIn(secret, json.dumps(models.connections()))
        first_id = models.available(self.employee.user_id)["models"][0]["id"]
        self.assertEqual(models.available(self.peer.user_id)["models"][0]["id"], first_id)
        _, connection = models.authorized(self.employee.user_id, first_id)
        self.assertEqual(models.credential(connection), secret)
        self.assertEqual(plan.slots[self.employee.user_id][("deepseek", "deepseek-chat")]["model"], first_id)
        self.assertEqual(before, {name: Path(name).read_bytes() for name in before})

    def test_existing_responses_connection_migrates_with_the_installed_provider_name(self):
        from qwenpaw.hub.enterprise_migration import prepare_model_migration
        record = self.legacy_runtime()
        directory = record.secret_dir / "providers/builtin"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "response.json").write_text(json.dumps({"id": "responses", "base_url": "https://example.invalid/v1",
            "chat_model": "OpenAIResponseModel", "api_key": "fixture-key", "models": [{"id": "fixture-model"}]}))
        plan = prepare_model_migration([record])
        self.assertEqual(next(iter(plan.connections.values()))["protocol"], "responses")

    def test_changed_actual_mcp_credentials_stop_migration_instead_of_restoring_old_key(self):
        import yaml
        from qwenpaw.config.config import AgentProfileConfig
        from qwenpaw.drivers.adapters.mcp_legacy_config import legacy_mcp_client_to_driver
        from qwenpaw.drivers.storage import dump_card
        from qwenpaw.hub.enterprise_migration import prepare_runtime_migration
        record = self.legacy_runtime()
        workspace = record.working_dir / "workspaces/default"
        path = workspace / "agent.json"
        profile = json.loads(path.read_text())
        profile["mcp"] = {"clients": {"sample": {"name": "sample", "enabled": True, "transport": "stdio", "command": "/bin/true", "env": {"API_TOKEN": "old-fixture"}}}}
        path.write_text(json.dumps(profile))
        client = AgentProfileConfig.model_validate(profile).mcp.clients["sample"]
        card, credential = legacy_mcp_client_to_driver("sample", client)
        cards = workspace / "drivers/mcp"
        cards.mkdir(parents=True)
        dump_card(card, cards / "sample.yaml")
        (workspace / "credentials.yaml").write_text(yaml.safe_dump({"version": 1, "credentials": {credential.ref: {
            "kind": credential.kind, "public": credential.public, "secrets": {"API_TOKEN": "rotated-fixture"}}}}))
        with self.assertRaisesRegex(ValueError, "credential"):
            prepare_runtime_migration(record)

    def test_missing_assigned_skill_is_reported_without_silent_removal(self):
        from qwenpaw.hub.enterprise_migration import prepare_runtime_migration
        record = self.legacy_runtime()
        (record.working_dir / "workspaces/default/skills/invoice/SKILL.md").unlink()
        with self.assertRaisesRegex(ValueError, "skill"):
            prepare_runtime_migration(record)


if __name__ == "__main__":
    unittest.main()
