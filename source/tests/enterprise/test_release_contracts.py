from pathlib import Path
import json
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

class ReleaseContractTests(unittest.IsolatedAsyncioTestCase):
    def test_unsupported_avatar_configuration_grant_is_not_advertised(self):
        from pydantic import ValidationError
        from qwenpaw.hub.permissions import ConfigurationGrants
        with self.assertRaises(ValidationError):
            ConfigurationGrants(agents=["avatar"])

    async def test_published_prompt_is_passed_to_external_harness_after_request_controls(self):
        from qwenpaw.app.workspace.workspace import Workspace
        from qwenpaw.config.config import AgentProfileConfig
        captured = []
        class Harness:
            async def stream(self, **kwargs):
                captured.append(kwargs)
                if False:
                    yield None
        profile = AgentProfileConfig(id="fixture", name="Fixture", backend="codex",
            system_prompt_files=["AGENTS.md"], system_prompts={"AGENTS.md": "PUBLISHED_INSTRUCTIONS_FIXTURE"})
        workspace = Workspace.__new__(Workspace)
        workspace.agent_id = "fixture"
        workspace.workspace_dir = Path("/tmp")
        workspace._harness_runtime = Harness()
        request = SimpleNamespace(request_context={"backend_controls": {"_managed_instructions": "untrusted"}}, session_id="chat", user_id="user", channel="console")
        with patch("qwenpaw.app.workspace.workspace.load_agent_config", return_value=profile):
            async for item in workspace.stream_query(request):
                pass
        self.assertIn("PUBLISHED_INSTRUCTIONS_FIXTURE", captured[0]["settings"]["_managed_instructions"])
        self.assertNotEqual(captured[0]["settings"]["_managed_instructions"], "untrusted")

    async def test_codex_uses_published_instructions_on_start_and_existing_chat(self):
        from qwenpaw.harnesses.codex.adapter import CodexAdapter
        class Client:
            def __init__(self):
                self.calls = []
            async def request(self, name, params):
                self.calls.append((name, params))
                return {"thread": {"id": "fixture-thread"}}
        with tempfile.TemporaryDirectory() as directory:
            client = Client()
            adapter = CodexAdapter(Path(directory), client=client)
            await adapter._thread_for_session(client, "chat", Path(directory), {"_managed_instructions": "first"})
            await adapter._thread_for_session(client, "chat", Path(directory), {"_managed_instructions": "second"})
            self.assertEqual(client.calls[0][1]["developerInstructions"], "first")
            self.assertEqual(client.calls[-1][0], "thread/resume")
            self.assertEqual(client.calls[-1][1]["developerInstructions"], "second")
