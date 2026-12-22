"""Model-visible catalog preserves Skill identity and refreshes labels."""
import json
import asyncio
from agentscope.tool import Toolkit
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from qwenpaw.agents.skill_system.runtime_cache import RuntimeSkillCache


class CatalogTests(unittest.TestCase):
    def test_label_update_without_skill_change_and_lazy_body(self):
        with tempfile.TemporaryDirectory() as temporary:
            working = Path(temporary)
            skill = working / "workspaces/default/skills/example"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: example\ndescription: 转换用户提供的表格，不调用接口。\n"
                "inputs: 源序时账与目标模板\n---\n完整业务说明只在选中后读取。", encoding="utf-8")
            labels = working / "skill_pool/display_names.json"
            labels.parent.mkdir()
            labels.write_text(json.dumps({"example": {"source": "manual", "display_name": "序时账转换"}}))
            cache = RuntimeSkillCache()
            with patch("qwenpaw.agents.skill_system.display_names._path", return_value=labels):
                first = cache.load([skill])[0]
                self.assertEqual(first.name, "example")
                self.assertIn("序时账转换", first.description)
                self.assertIn("源序时账与目标模板", first.description)
                self.assertIn(str(skill / "SKILL.md"), first.description)
                self.assertNotIn("完整业务说明", first.description)
                self.assertIn("完整业务说明", first.markdown)
                labels.write_text(json.dumps({"example": {"source": "manual", "display_name": "指定模板填写"}}))
                second = cache.load([skill])[0]
                self.assertIn("指定模板填写", second.description)
                self.assertNotIn("序时账转换", second.description)

    def test_catalog_only_contains_supplied_skills(self):
        with tempfile.TemporaryDirectory() as temporary:
            working = Path(temporary)
            for name in ["allowed", "disabled"]:
                directory = working / name
                directory.mkdir()
                (directory / "SKILL.md").write_text(
                    f"---\nname: {name}\ndescription: 简短用途\nname_zh: 中文名称\n---\n说明", encoding="utf-8")
            loaded = RuntimeSkillCache().load([working / "allowed"])
            self.assertEqual([item.name for item in loaded], ["allowed"])
            self.assertIn("中文名称", loaded[0].description)

    def test_input_excerpt_tracks_skill_updates_without_executing_commands(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "example"
            directory.mkdir()
            document = directory / "SKILL.md"
            document.write_text("---\nname: example\ndescription: 合并台账\n---\n"
                "# 合并\n## 1. 找齐三个输入\n需要：源台账、上一版回填源、销售维护表。\n"
                "```bash\npython merge.py --write\n```\n## 2. 写入\n不应出现在目录中的业务细节", encoding="utf-8")
            cache = RuntimeSkillCache()
            first = cache.load([directory])[0]
            self.assertIn("源台账、上一版回填源、销售维护表", first.description)
            self.assertNotIn("python merge.py", first.description)
            self.assertNotIn("不应出现在目录", first.description)
            document.write_text(document.read_text().replace("上一版回填源", "本期对照台账"))
            self.assertIn("本期对照台账", cache.load([directory])[0].description)

    def test_actual_toolkit_prompt_has_catalog_not_business_body(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "example"
            directory.mkdir()
            (directory / "SKILL.md").write_text(
                "---\nname: example\nname_zh: 指定模板填写\n"
                "description: 仅填写本地模板，不需要金蝶接口凭据\n"
                "inputs: [源表, 用户模板]\n---\n只能在选中后读取的业务步骤", encoding="utf-8")
            toolkit = Toolkit(skills_or_loaders=RuntimeSkillCache().load([directory]))
            prompt = asyncio.run(toolkit.get_skill_instructions())
            self.assertIn("指定模板填写", prompt)
            self.assertIn("<name>example</name>", prompt)
            self.assertIn("源表；用户模板", prompt)
            self.assertIn("不需要金蝶接口凭据", prompt)
            self.assertNotIn("只能在选中后读取的业务步骤", prompt)

    def test_nested_input_sections_and_output_sections(self):
        from qwenpaw.agents.skill_system.runtime_cache import _input_excerpt
        excerpt = _input_excerpt("## 输出材料\n输出报告\n## 输入材料\n### 必需文件\n源表、模板\n### 可选文件\n对照表\n## 执行\n不应摘录")
        self.assertIn("源表、模板", excerpt)
        self.assertIn("对照表", excerpt)
        self.assertNotIn("输出报告", excerpt)
        self.assertNotIn("不应摘录", excerpt)

    def test_declared_inputs_are_bounded(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "example"
            directory.mkdir()
            (directory / "SKILL.md").write_text("---\nname: example\ndescription: 用途\ninputs: " + "材料" * 1000 + "\n---\n完整说明", encoding="utf-8")
            description = RuntimeSkillCache().load([directory])[0].description
            self.assertLess(len(description), 900)
            self.assertIn("完整要求见 SKILL.md", description)

    def test_malformed_optional_labels_do_not_break_other_skills(self):
        with tempfile.TemporaryDirectory() as temporary:
            working = Path(temporary)
            labels = working / "display_names.json"
            labels.write_text('{"broken": null}')
            dirs = []
            for name in ["broken", "valid"]:
                directory = working / "skills" / name
                directory.mkdir(parents=True)
                (directory / "SKILL.md").write_text(f"---\nname: {name}\ndescription: 用途\n---\n说明", encoding="utf-8")
                dirs.append(directory)
            (working / "skill.json").write_text('{"skills": null}')
            with patch("qwenpaw.agents.skill_system.display_names._path", return_value=labels):
                loaded = RuntimeSkillCache().load(dirs)
            self.assertEqual([skill.name for skill in loaded], ["broken", "valid"])


    def test_hub_assignment_and_disable_refresh_actual_prompt(self):
        from qwenpaw.agents.skill_system import registry
        with tempfile.TemporaryDirectory() as temporary:
            working = Path(temporary)
            workspace = working / "workspaces/default"
            directories = workspace / "skills"
            manifest = {"skills": {}}
            for name in ("allowed", "unassigned", "disabled", "other_channel"):
                directory = directories / name
                directory.mkdir(parents=True)
                (directory / "SKILL.md").write_text(
                    f"---\nname: {name}\ndescription: 本地转换\n---\n说明", encoding="utf-8")
                manifest["skills"][name] = {
                    "enabled": name != "disabled",
                    "channels": ["feishu"] if name == "other_channel" else ["all"],
                }
            policy = working / ".hub-resources.json"
            policy.write_text(json.dumps({"skills": ["allowed", "disabled", "other_channel"]}))
            cache = RuntimeSkillCache()
            def visible():
                names = registry.resolve_effective_skills(workspace, "console")
                toolkit = Toolkit(skills_or_loaders=cache.load([directories / name for name in names]))
                return names, asyncio.run(toolkit.get_skill_instructions())
            with patch.dict("os.environ", {"QWENPAW_HUB_MANAGED": "1"}), \
                 patch("qwenpaw.constant.WORKING_DIR", str(working)), \
                 patch.object(registry, "read_skill_manifest", return_value=manifest):
                names, prompt = visible()
                self.assertEqual(names, ["allowed"])
                self.assertIn("<name>allowed</name>", prompt)
                for name in ("unassigned", "disabled", "other_channel"):
                    self.assertNotIn(f"<name>{name}</name>", prompt)
                policy.write_text(json.dumps({"skills": []}))
                names, prompt = visible()
                self.assertEqual(names, [])
                self.assertIsNone(prompt)
                policy.write_text(json.dumps({"skills": ["allowed"]}))
                manifest["skills"]["allowed"]["enabled"] = False
                names, prompt = visible()
                self.assertEqual(names, [])
                self.assertIsNone(prompt)


if __name__ == "__main__":
    unittest.main()
