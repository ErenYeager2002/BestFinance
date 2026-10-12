import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "resource_permissions",
    Path(__file__).parents[1] / "qwenpaw/hub/resource_permissions.py",
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ResourcePermissionTests(unittest.TestCase):
    def allowed(
        self, method, path, header="assigned-one", grants=("assigned-one",)
    ):
        return module.authorize_user_request(
            method, path, header, list(grants)
        )

    def test_assigned_chat_and_upload_are_available(self):
        self.assertEqual(self.allowed("POST", "console/chat"), "assigned-one")
        self.assertEqual(
            self.allowed("POST", "agents/assigned-one/console/upload"),
            "assigned-one",
        )

    def test_unassigned_old_agent_and_conflicting_scope_are_rejected(self):
        for path, header in [
            ("console/chat", "default"),
            ("agents/assigned-one/console/chat", "default"),
            ("agents/old/chats", "old"),
        ]:
            with self.subTest(path=path), self.assertRaises(
                module.ResourceDenied
            ):
                self.allowed("POST", path, header)

    def test_empty_grant_never_falls_back_to_default(self):
        with self.assertRaises(module.ResourceDenied):
            self.allowed("POST", "console/chat", "", ())

    def test_management_cannot_be_called_through_legacy_or_scoped_routes(self):
        for method, path in [
            ("POST", "agents"),
            ("DELETE", "agents/assigned-one"),
            ("PATCH", "agents/assigned-one/model-settings"),
            ("POST", "skills/pool/import"),
            ("POST", "agents/assigned-one/skills/enable"),
            ("GET", "providers"),
            ("POST", "harnesses/codex/login"),
            ("PUT", "agents/assigned-one/config"),
            ("POST", "backup/restore"),
            ("POST", "api-action/config"),
        ]:
            with self.subTest(path=path), self.assertRaises(
                module.ResourceDenied
            ):
                self.allowed(method, path)

    def test_encoded_and_normalization_bypasses_are_rejected(self):
        for path in [
            "agents/assigned-one/../old/console/chat",
            "agents%2fold/console/chat",
            "agents//assigned-one/console/chat",
            "console/chat%2f..%2fconfig",
        ]:
            with self.subTest(path=path), self.assertRaises(
                module.ResourceDenied
            ):
                self.allowed("POST", path)

    def test_global_read_only_bootstrap_does_not_require_an_agent(self):
        self.assertIsNone(self.allowed("GET", "healthz", "", ()))

    def test_first_assigned_agent_is_used_when_header_is_missing(self):
        self.assertEqual(self.allowed("GET", "chats", ""), "assigned-one")


if __name__ == "__main__":
    unittest.main()
