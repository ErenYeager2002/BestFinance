import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from qwenpaw.runtime.prompt_contributors import WorkspacePromptFilesContributor

from qwenpaw.agents.prompt import PromptBuilder
from qwenpaw.hub.agent_workflow import project_agent_workflows


class AgentWorkflowTests(unittest.TestCase):
    def test_default_workflow_survives_repeat_projection_and_prompt_loading(self):
        with tempfile.TemporaryDirectory() as temporary:
            working = Path(temporary)
            workspace = working / "workspaces/default"
            workspace.mkdir(parents=True)
            (working / "config.json").write_text(json.dumps({"agents": {"profiles": {
                "default": {"workspace_dir": str(workspace)},
                "specialist": {"workspace_dir": str(working / "workspaces/specialist")},
            }}}))
            original = "# Existing instructions\nKeep customer wording.\n<!-- finance-config:start -->\nRead FINANCE_CONFIG.md\n<!-- finance-config:end -->\n"
            agents = workspace / "AGENTS.md"
            agents.write_text(original)
            project_agent_workflows(working)
            first = agents.read_text()
            project_agent_workflows(working)
            self.assertEqual(first, agents.read_text())
            self.assertTrue(first.startswith(original))
            self.assertFalse((working / "workspaces/specialist/AGENTS.md").exists())
            prompt = PromptBuilder(workspace).build()
            self.assertEqual(prompt.count("<!-- platform-workflow:start -->"), 1)
            self.assertIn("SKILL.md", prompt)
            self.assertIn("FINANCE_CONFIG.md", prompt)
            self.assertIn("已完成", prompt)

    def test_shared_prompt_entry_reads_projected_workflow(self):
        with tempfile.TemporaryDirectory() as temporary:
            working = Path(temporary)
            (working / "config.json").write_text(json.dumps({"agents": {"profiles": {"default": {}}}}))
            project_agent_workflows(working)
            ctx = SimpleNamespace(workspace_dir=working / "workspaces/default", extras={})
            prompt = WorkspacePromptFilesContributor().contribute_sync(ctx)
            self.assertIn("<!-- platform-workflow:start -->", prompt)
            self.assertIn("SKILL.md", prompt)

    def test_external_and_symlink_workspaces_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary, tempfile.TemporaryDirectory() as outside:
            working = Path(temporary)
            (working / "escape").symlink_to(outside, target_is_directory=True)
            for workspace in [outside, str(working / "escape")]:
                with self.subTest(workspace=workspace):
                    (working / "config.json").write_text(json.dumps({"agents": {"profiles": {
                        "default": {"workspace_dir": workspace}
                    }}}))
                    with self.assertRaises(ValueError):
                        project_agent_workflows(working)
            self.assertFalse((Path(outside) / "AGENTS.md").exists())

    def test_disabled_default_does_not_create_instructions(self):
        with tempfile.TemporaryDirectory() as temporary:
            working = Path(temporary)
            (working / "config.json").write_text(json.dumps({"agents": {"profiles": {
                "default": {"enabled": False}
            }}}))
            project_agent_workflows(working)
            self.assertFalse((working / "workspaces").exists())

    def test_codex_workspace_receives_rules_for_native_agents_md_loading(self):
        with tempfile.TemporaryDirectory() as temporary:
            working = Path(temporary)
            workspace = working / "workspaces/gpt"
            workspace.mkdir(parents=True)
            (workspace / "agent.json").write_text(json.dumps({"backend": "codex"}))
            (working / "config.json").write_text(json.dumps({"agents": {"profiles": {
                "gpt": {"workspace_dir": str(workspace)}
            }}}))
            project_agent_workflows(working)
            self.assertTrue((workspace / "AGENTS.md").exists())
            self.assertIn("<!-- platform-workflow:start -->", (workspace / "AGENTS.md").read_text())


if __name__ == "__main__":
    unittest.main()
