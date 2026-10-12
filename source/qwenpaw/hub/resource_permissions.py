# -*- coding: utf-8 -*-
"""Hub-managed resource authorization shared by HTTP and WebSocket proxies."""

from __future__ import annotations


class ResourceDenied(ValueError):
    """A personal account attempted an administrator-only operation."""


def authorize_user_request(
    method: str,
    path: str,
    agent_header: str,
    assigned_ids: list[str],
) -> str | None:
    """Fail closed for management APIs; return the validated runtime scope.

    The Hub calls this before starting a runtime. Explicit path and header
    scopes must agree. A missing scope selects only an assigned agent.
    """
    if (
        "%" in path
        or "\\" in path
        or any(part in {"", ".", ".."} for part in path.split("/"))
    ):
        raise ResourceDenied("请求路径无效")
    parts = path.split("/")
    selected = agent_header.strip()
    if parts[0] == "agents":
        if len(parts) == 1 and method == "GET":
            return None
        if len(parts) < 3:
            # Agent configuration may contain service credentials; employees
            # consume the safe summary, never the full editable profile.
            raise ResourceDenied("智能体由管理员统一管理")
        if selected and selected != parts[1]:
            raise ResourceDenied("智能体作用域不一致")
        selected = parts[1]
        parts = parts[2:]
    endpoint = "/".join(parts)
    # Required application bootstrap, without exposing secrets/configuration.
    if method == "GET" and endpoint in {
        "healthz",
        "version",
        "auth/status",
        "auth/verify",
        "settings/language",
        "settings/upload-limit",
        "settings/builtin-skill-language",
        "plugins",
        "plugins/frontend",
        "frontend-plugins",
        "harnesses",
    }:
        return None
    if not selected:
        selected = assigned_ids[0] if assigned_ids else ""
    if selected not in assigned_ids:
        raise ResourceDenied("尚未分配该智能体，请联系管理员")
    # Only execution/personal-data APIs are proxied. Future management APIs
    # must opt in explicitly instead of silently becoming employee-accessible.
    if parts[0] in {
        "chats",
        "console",
        "approval",
        "approvals",
        "checkpoints",
        "files",
        "agent-status",
        "agent-stats",
        "token-usage",
        "messages",
        "loops",
        "tool-calls",
    }:
        return selected
    if method == "GET" and endpoint in {
        "skills",
        "coding-mode",
        "models",
        "models/active",
    }:
        return selected
    raise ResourceDenied(
        "此配置由管理员统一管理，用户仅可使用已分配的智能体和 Skill"
    )
