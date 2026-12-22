"""Project shared workflow rules into default and Codex agents.

Assigned agents inherit this marked block through resource projection.
"""
from pathlib import Path
import re

from .finance_config import atomic_write, safe_child
from .resource_assignments import read_json


WORKFLOW = """<!-- platform-workflow:start -->
## 平台任务执行流程

简单问答直接回答。执行类任务按以下顺序完成：
1. 明确用户目标，从已授权且启用的技能目录选择匹配技能；先读取选中技能的 SKILL.md，再运行其业务脚本。目标有实质歧义时先澄清。
2. 复用本次已有材料；需要系统连接时读取 FINANCE_CONFIG.md，按指定路径使用已有配置。纯本地转换只检查实际需要的材料，不要求接口凭据。
3. 执行技能已有的输入检查，确认必要参数、文件结构及输出位置；缺项尽量一次问齐，通过后直接继续。
4. 按技能业务规则执行。确定性计算与校验使用代码，保留用户授权边界；写入结果未知时先查询或回读，不能盲目重做。
5. 核对工具状态、退出码及产物。文件交付使用平台文件工具；结构检查通过只表示文件可交付，业务正确性仍以技能校验为准。
6. 回复说明已完成内容、真实结果文件、未完成事项及原因和必要的下一步。只有工具调用结束而没有结果证据时，明确说明尚未确认结果；不得为补总结重复执行业务工具。
<!-- platform-workflow:end -->"""


def project_agent_workflows(working: Path) -> None:
    """Update one managed section, preserving other workspace instructions."""
    working = Path(working)
    profiles = read_json(working / "config.json").get("agents", {}).get("profiles", {})
    for aid, profile in profiles.items():
        if not profile.get("enabled", True):
            continue
        workspace = Path(profile.get("workspace_dir") or "workspaces/" + aid)
        if not workspace.is_absolute():
            workspace = working / workspace
        if not workspace.resolve().is_relative_to(working.resolve()):
            raise ValueError("智能体工作区不在所属运行目录中")
        workspace = safe_child(working, workspace.relative_to(working).as_posix())
        config = read_json(safe_child(workspace, "agent.json"))
        if aid != "default" and config.get("backend", profile.get("backend")) != "codex":
            continue
        agents = safe_child(workspace, "AGENTS.md")
        original = agents.read_text(encoding="utf-8") if agents.exists() else ""
        pattern = r"<!-- platform-workflow:start -->.*?<!-- platform-workflow:end -->"
        if re.search(pattern, original, flags=re.DOTALL):
            updated = re.sub(pattern, lambda _: WORKFLOW, original, flags=re.DOTALL)
        else:
            updated = original + ("\n" if original.endswith("\n") else "\n\n") + WORKFLOW + "\n"
        if updated != original:
            atomic_write(agents, updated.encode("utf-8"))
