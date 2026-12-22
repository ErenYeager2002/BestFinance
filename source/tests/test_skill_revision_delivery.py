"""Personal runtime skill selection and revision reporting; no live service required."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock
from qwenpaw.agents.skill_system.revision import skill_revision, invoked_revision
from qwenpaw.agents.skill_system.runtime_cache import RuntimeSkillCache
from qwenpaw.runtime.builtin_commands import _skill_fallback_handler
from qwenpaw.runtime.slash_command_registry import SlashCommandRegistry
from agentscope.message import Msg, TextBlock


class SkillRevisionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.skill = self.root / "skills" / "example"
        self.skill.mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("---\nname: example\ndescription: example skill\n---\n业务步骤")
        self.ctx = SimpleNamespace(workspace=SimpleNamespace(workspace_dir=self.root), request=SimpleNamespace(channel="console"),
                                   extras={}, input_msgs=[Msg(name="user",role="user",content=[TextBlock(text="处理")])])

    def test_browser_builtin_never_creates_lock_in_package(self):
        (self.root/"skill.json").write_text("{}")
        def check_path(path, default):
            if Path(path).is_relative_to(self.root):
                self.fail("read-only package manifest opened for locking")
            return default
        with patch("qwenpaw.agents.skill_system.registry.get_builtin_skills_dir", return_value=self.root/"skills"), \
             patch("qwenpaw.agents.skill_system.store.read_json", side_effect=check_path):
            result=RuntimeSkillCache().load([self.skill])
        self.assertEqual(len(result),1)
        self.assertFalse((self.root/".skill.json.lock").exists())

    async def test_same_version_different_config_and_exact_request(self):
        before=skill_revision(self.skill)
        (self.skill/"rules.txt").write_text("new")
        after=skill_revision(self.skill)
        self.assertNotEqual(before,after)
        with patch("qwenpaw.agents.skill_system.registry.resolve_effective_skills",return_value=["example"]):
            result=await _skill_fallback_handler("/example 处理",self.ctx)
        self.assertIsNone(result)
        self.assertEqual(self.ctx.extras["invoked_skill"], {"name":"example","revision":after})
        result=SimpleNamespace(state="success",content=[TextBlock(text=f"技能内容修订 {after}\n\n正文")])
        self.assertEqual(invoked_revision(SimpleNamespace(name="Skill",input='{"skill":"example"}'),result)["revision"],after)

    async def test_exact_declared_trigger_alias(self):
        md = self.skill/"SKILL.md"
        md.write_text(md.read_text().replace("example skill", "当用户说「合并台账 / 应收合并」时使用"))
        with patch("qwenpaw.agents.skill_system.registry.resolve_effective_skills",return_value=["example"]):
            result=await _skill_fallback_handler("/[应收合并] 处理",self.ctx)
        self.assertIsNone(result)
        self.assertEqual(self.ctx.extras["invoked_skill"]["name"], "example")

    async def test_missing_mcp_has_specific_message(self):
        def resolve(ws, channel, unavailable=None):
            unavailable["mailbox"]="MCP server not configured: qwenpawmail"
            return []
        with patch("qwenpaw.agents.skill_system.registry.resolve_effective_skills",side_effect=resolve):
            result=await _skill_fallback_handler("/mailbox 处理",self.ctx)
        self.assertIn("qwenpawmail",result.get_text_content())

    async def test_deliberate_natural_request_and_ordinary_message(self):
        reg=SlashCommandRegistry()
        reg._fallback=AsyncMock(return_value="selected")
        self.assertEqual(await reg.dispatch("使用应收合并技能处理本周数据",self.ctx),"selected")
        reg._fallback.assert_awaited_once_with("/[应收合并] 处理本周数据",self.ctx)
        self.assertIsNone(await reg.dispatch("整理本周应收",self.ctx))


if __name__ == "__main__":
    unittest.main()
