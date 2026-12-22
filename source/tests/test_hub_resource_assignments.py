import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from qwenpaw.hub import resource_assignments as module


class AssignmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir="/dev/shm")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "control.db"
        with sqlite3.connect(self.db) as db:
            db.execute(
                "CREATE TABLE hub_settings(key TEXT PRIMARY KEY,value_json TEXT,schema_version INTEGER,revision INTEGER,updated_at TEXT,updated_by_user_id TEXT)"
            )
        self.admin = SimpleNamespace(
            runtime_id="admin-runtime",
            owner_user_id="admin",
            working_dir=self.root / "admin/working",
            secret_dir=self.root / "admin/secrets",
        )
        self.user = SimpleNamespace(
            runtime_id="user-runtime",
            owner_user_id="user",
            working_dir=self.root / "user/working",
            secret_dir=self.root / "user/secrets",
        )
        self.users = {
            "admin": SimpleNamespace(
                is_admin=True, disabled=False, username="admin"
            ),
            "user": SimpleNamespace(
                is_admin=False, disabled=False, username="employee"
            ),
        }
        self.service = SimpleNamespace(
            registry=SimpleNamespace(database_path=self.db),
            list=lambda: [self.admin, self.user],
        )
        self.store = module.ResourceAssignments(
            self.service, SimpleNamespace(get_user=self.users.get)
        )
        for record in (self.admin, self.user):
            workspace = record.working_dir / "workspaces/default"
            module.write_json(
                workspace / "agent.json",
                {
                    "id": "default",
                    "name": record.owner_user_id,
                    "backend": "qwenpaw",
                    "workspace_dir": str(workspace),
                },
            )
            module.write_json(
                record.working_dir / "config.json",
                {
                    "agents": {
                        "profiles": {
                            "default": {
                                "workspace_dir": str(workspace),
                                "enabled": True,
                            }
                        }
                    }
                },
            )
            (workspace / "chat-history.txt").write_text(
                record.owner_user_id + " private history"
            )
        self.skill = self.admin.working_dir / "skill_pool/receivables"
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text(
            "---\nname: receivables\n---\nApproved work"
        )
        self.key = "admin-runtime:default"
        self.skill_key = "admin-runtime:receivables"

    def test_catalog_includes_only_admin_and_public_payload_excludes_secrets(
        self,
    ):
        catalog = self.store.public_catalog()
        self.assertEqual([i["id"] for i in catalog["agents"]], [self.key])
        serialized = json.dumps(catalog)
        self.assertNotIn("_profile", serialized)
        self.assertNotIn(str(self.root), serialized)

    def test_clear_user_registration_preserves_history_and_administrator(self):
        before = (self.admin.working_dir / "config.json").read_bytes()
        self.store.project(
            self.user, self.store.get("user"), self.store.catalog()
        )
        config = module.read_json(self.user.working_dir / "config.json")
        self.assertEqual(config["agents"]["profiles"], {})
        self.assertEqual(config["agents"]["active_agent"], "")
        self.assertTrue(
            (
                self.user.working_dir / "workspaces/default/chat-history.txt"
            ).exists()
        )
        self.assertEqual(
            before, (self.admin.working_dir / "config.json").read_bytes()
        )

    def test_assignment_has_independent_workspace_and_only_granted_skills(
        self,
    ):
        value = {
            "agents": [self.key],
            "skills": [self.skill_key],
            "revision": 1,
        }
        self.store.project(self.user, value, self.store.catalog())
        workspace = (
            self.user.working_dir / "workspaces" / module.managed_id(self.key)
        )
        self.assertFalse((workspace / "chat-history.txt").exists())
        self.assertTrue((workspace / "skills/receivables/SKILL.md").exists())
        (workspace / "my-chat.txt").write_text("user history")
        value["skills"] = []
        self.store.project(self.user, value, self.store.catalog())
        self.assertFalse((workspace / "skills/receivables").exists())
        self.assertEqual(
            (workspace / "my-chat.txt").read_text(), "user history"
        )

    def test_unknown_resource_and_symbolic_link_fail_before_projection(self):
        with self.assertRaises(module.AssignmentError):
            self.store.validate(
                {"agents": ["user-runtime:default"], "skills": []},
                self.store.catalog(),
            )
        (self.skill / "escape").symlink_to(
            self.admin.working_dir / "config.json"
        )
        with self.assertRaises(module.AssignmentError):
            self.store.project(
                self.user,
                {"agents": [self.key], "skills": [self.skill_key]},
                self.store.catalog(),
            )
        self.assertIn(
            "default",
            module.read_json(self.user.working_dir / "config.json")["agents"][
                "profiles"
            ],
        )

    def test_revision_conflict_does_not_overwrite_other_admins_assignment(
        self,
    ):
        first = self.store.save(
            "user", {"agents": [self.key], "skills": []}, 0, "admin"
        )
        with self.assertRaises(module.AssignmentError):
            self.store.save("user", {"agents": [], "skills": []}, 0, "admin")
        self.assertEqual(self.store.get("user"), first)

    def test_revocation_immediately_removes_allowed_agent(self):
        self.store.save(
            "user", {"agents": [self.key], "skills": []}, 0, "admin"
        )
        self.assertEqual(
            self.store.allowed_ids("user"), [module.managed_id(self.key)]
        )
        self.users["admin"].disabled = True
        self.assertEqual(self.store.allowed_ids("user"), [])

    def test_shared_login_does_not_copy_administrator_sessions(self):
        home = self.admin.working_dir / ".codex"
        module.write_json(
            home / "auth.json", {"test_authorization": "fixture only"}
        )
        (home / "sessions").mkdir()
        (home / "sessions/private.json").write_text("administrator history")
        self.store.sync_authorization(self.user, self.admin)
        self.assertFalse((self.user.working_dir / ".codex/auth.json").exists())
        self.assertFalse((self.user.working_dir / ".codex/sessions").exists())
        (home / "auth.json").unlink()
        self.store.sync_authorization(self.user, self.admin)
        self.assertFalse((self.user.working_dir / ".codex/auth.json").exists())

    def test_default_workflow_is_inherited_and_updated_by_assignment(self):
        from qwenpaw.hub.agent_workflow import project_agent_workflows
        from qwenpaw.agents.prompt import PromptBuilder
        project_agent_workflows(self.admin.working_dir)
        value = {"agents": [self.key], "skills": [], "revision": 1}
        self.store.project(self.user, value, self.store.catalog())
        workspace = self.user.working_dir / "workspaces" / module.managed_id(self.key)
        prompt = PromptBuilder(workspace).build()
        self.assertIn("<!-- platform-workflow:start -->", prompt)
        source = self.admin.working_dir / "workspaces/default/AGENTS.md"
        source.write_text(source.read_text() + "\nAdministrator custom rule\n")
        self.assertTrue(self.store.needs_projection(self.user, value, self.store.catalog()))
        self.store.project(self.user, value, self.store.catalog())
        prompt = PromptBuilder(workspace).build()
        self.assertEqual(prompt.count("<!-- platform-workflow:start -->"), 1)
        self.assertIn("Administrator custom rule", prompt)

    def test_admin_skill_update_invalidates_projected_configuration(self):
        value = {
            "agents": [self.key],
            "skills": [self.skill_key],
            "revision": 1,
        }
        self.store.project(self.user, value, self.store.catalog())
        self.assertFalse(
            self.store.needs_projection(self.user, value, self.store.catalog())
        )
        (self.skill / "SKILL.md").write_text("updated approved work")
        self.assertTrue(
            self.store.needs_projection(self.user, value, self.store.catalog())
        )


class ProjectionRegressionTests(unittest.TestCase):
    setUp = AssignmentTests.setUp
    def test_administrator_channel_and_dispatch_are_not_inherited(self):
        profile = self.admin.working_dir / "workspaces/default/agent.json"
        payload = module.read_json(profile)
        payload.update(channels={"telegram":{"enabled":True,"bot_token":"admin-secret"}},heartbeat={"enabled":True},last_dispatch={"target":"admin-only"},project_dir="/administrator/private")
        module.write_json(profile,payload)
        self.store.project(self.user,{"agents":[self.key],"skills":[],"revision":1},self.store.catalog())
        copied = module.read_json(self.user.working_dir / "workspaces" / module.managed_id(self.key) / "agent.json")
        self.assertNotIn("telegram",copied["channels"])
        self.assertFalse(copied["heartbeat"]["enabled"])
        self.assertIsNone(copied["last_dispatch"])
        self.assertNotIn("admin-secret",json.dumps(copied))

    def test_model_credential_rotation_requires_refresh(self):
        provider = self.admin.secret_dir / "providers/example.json"
        module.write_json(provider,{"api_key":"fixture-old"})
        value={"agents":[self.key],"skills":[],"revision":1}
        self.store.project(self.user,value,self.store.catalog())
        module.write_json(provider,{"api_key":"fixture-new"})
        self.assertTrue(self.store.needs_projection(self.user,value,self.store.catalog()))
        self.store.project(self.user,value,self.store.catalog())
        self.assertEqual(module.read_json(self.user.secret_dir / "providers/example.json")["api_key"],"fixture-new")

if __name__ == "__main__":
    unittest.main()
