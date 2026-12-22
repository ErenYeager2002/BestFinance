# -*- coding: utf-8 -*-
"""Administrator catalog and per-user resource assignments.

Only configuration and approved Skills are projected. Conversations, memory,
uploads, jobs and administrator workspace data are never copied to a user.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class AssignmentError(ValueError):
    """An assignment cannot be applied safely."""


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return {} if default is None else default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".assignment-next")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temporary.chmod(0o600)
    os.replace(temporary, path)


def safe_child(root: Path, name: str) -> Path:
    if not name or name in {".", ".."} or any(c in name for c in "/\\\0"):
        raise AssignmentError("资源名称无效")
    path = root / name
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise AssignmentError("资源路径超出允许范围")
    return path


def managed_id(source_key: str) -> str:
    return "assigned-" + hashlib.sha256(source_key.encode()).hexdigest()[:20]


class ResourceAssignments:
    def __init__(self, service, auth):
        self.service = service
        self.auth = auth
        self.database = service.registry.database_path

    def get(self, user_id: str) -> dict:
        with sqlite3.connect(self.database) as db:
            row = db.execute(
                "SELECT value_json, revision FROM hub_settings WHERE key = ?",
                ("resource_assignments:" + user_id,),
            ).fetchone()
        if row is None:
            return {"agents": [], "skills": [], "revision": 0}
        result = json.loads(row[0])
        result["revision"] = row[1]
        return result

    def save(
        self, user_id: str, value: dict, revision: int, actor: str
    ) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        key = "resource_assignments:" + user_id
        with sqlite3.connect(self.database) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT revision FROM hub_settings WHERE key = ?", (key,)
            ).fetchone()
            if (row[0] if row else 0) != revision:
                raise AssignmentError("分配已被其他管理员修改，请刷新后重试")
            data = {
                "agents": list(value["agents"]),
                "skills": list(value["skills"]),
            }
            db.execute(
                "INSERT INTO hub_settings(key,value_json,schema_version,revision,updated_at,updated_by_user_id) VALUES(?,?,1,?,?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,revision=excluded.revision,updated_at=excluded.updated_at,updated_by_user_id=excluded.updated_by_user_id",
                (key, json.dumps(data), revision + 1, now, actor),
            )
        return {**data, "revision": revision + 1}

    def catalog(self) -> dict:
        agents, skills = {}, {}
        for record in self.service.list():
            owner = self.auth.get_user(record.owner_user_id)
            if owner is None or not owner.is_admin or owner.disabled:
                continue
            working = record.working_dir
            config = read_json(working / "config.json")
            for agent_id, ref in (
                config.get("agents", {}).get("profiles", {}).items()
            ):
                workspace = Path(ref.get("workspace_dir", ""))
                if not workspace.resolve().is_relative_to(working.resolve()):
                    continue
                profile_path = workspace / "agent.json"
                if not profile_path.is_file():
                    continue
                profile = read_json(profile_path)
                key = record.runtime_id + ":" + agent_id
                backend = profile.get("backend", "qwenpaw")
                agents[key] = {
                    "id": key,
                    "runtime_id": record.runtime_id,
                    "agent_id": agent_id,
                    "name": profile.get("name") or agent_id,
                    "description": profile.get("description", ""),
                    "backend": backend,
                    "owner": owner.username,
                    "available": bool(ref.get("enabled", True))
                    and backend in {"qwenpaw", "codex"},
                    "_workspace": workspace,
                    "_profile": profile,
                    "_record": record,
                }
            pool = working / "skill_pool"
            manifest = read_json(pool / "skill.json").get("skills", {})
            if pool.is_dir():
                for directory in sorted(pool.iterdir()):
                    if (
                        directory.is_symlink()
                        or not directory.is_dir()
                        or not (directory / "SKILL.md").is_file()
                    ):
                        continue
                    item = manifest.get(directory.name, {})
                    from ..agents.skill_system.display_names import get_display_name
                    import frontmatter
                    try:
                        post = dict(frontmatter.loads((directory / "SKILL.md").read_text()).metadata)
                    except Exception:
                        post = {}
                    label = get_display_name(directory.name, post, working_dir=working)
                    key = record.runtime_id + ":" + directory.name
                    skills[key] = {
                        "id": key,
                        "name": item.get("name") or directory.name,
                        "display_name": label,
                        "directory": directory.name,
                        "description": str(item.get("description", ""))[:180],
                        "version": item.get("version", ""),
                        "owner": owner.username,
                        "runtime_id": record.runtime_id,
                        "_directory": directory,
                        "_entry": {**item, "display_name": label},
                    }
        return {"agents": agents, "skills": skills}

    def public_catalog(self, catalog: dict | None = None) -> dict:
        return {
            kind: [
                {k: v for k, v in entry.items() if not k.startswith("_")}
                for entry in entries.values()
            ]
            for kind, entries in (catalog or self.catalog()).items()
        }

    def validate(self, value: dict, catalog: dict) -> None:
        for kind in ("agents", "skills"):
            keys = value.get(kind)
            if (
                not isinstance(keys, list)
                or len(keys) > 200
                or any(not isinstance(k, str) for k in keys)
                or len(set(keys)) != len(keys)
            ):
                raise AssignmentError("分配列表无效")
            if any(k not in catalog[kind] for k in keys):
                raise AssignmentError("资源已移除或不属于管理员，请刷新列表")
        agents = [catalog["agents"][k] for k in value["agents"]]
        if any(not a["available"] for a in agents):
            raise AssignmentError(
                "请先启用管理员智能体；当前支持原生智能体与 ChatGPT/Codex 统一授权"
            )
        # Provider identifiers and third-party login are runtime-level settings.
        # Mixing multiple administrators' credentials would be ambiguous.
        if len({a["runtime_id"] for a in agents}) > 1:
            raise AssignmentError("同一用户的智能体请选择同一个管理员运行环境")
        names = [catalog["skills"][k]["directory"] for k in value["skills"]]
        if len(set(names)) != len(names):
            raise AssignmentError("不能同时分配同名 Skill 的多个来源")
        for key in value["skills"]:
            directory = catalog["skills"][key]["_directory"]
            for path in directory.rglob("*"):
                if path.is_symlink():
                    raise AssignmentError("Skill 包含符号链接，不能跨用户分发")

    def allowed_ids(self, user_id: str) -> list[str]:
        catalog = self.catalog()["agents"]
        return [
            managed_id(k)
            for k in self.get(user_id)["agents"]
            if k in catalog and catalog[k]["available"]
        ]

    def summaries(self, user_id: str) -> list[dict]:
        catalog = self.catalog()["agents"]
        return [
            {
                "id": managed_id(k),
                "name": catalog[k]["name"],
                "description": catalog[k]["description"],
                "backend": catalog[k]["backend"],
                "enabled": True,
                "pinned": False,
                "workspace_dir": "",
                "available_in_chat": True,
                "managed_by_app": "hub",
                "startup_status": None,
            }
            for k in self.get(user_id)["agents"]
            if k in catalog and catalog[k]["available"]
        ]

    def fingerprint(self, value: dict, catalog: dict) -> str:
        digest = hashlib.sha256(json.dumps(value, sort_keys=True).encode())
        for key in value["agents"]:
            item = catalog["agents"].get(key)
            if item is None:
                continue
            digest.update(
                json.dumps(item["_profile"], sort_keys=True).encode()
            )
            for name in ("AGENTS.md", "SOUL.md", "PROFILE.md", "BOOTSTRAP.md"):
                path = item["_workspace"] / name
                if path.is_file():
                    digest.update(path.read_bytes())
        # Include the credential/config version, never its value in responses.
        for runtime in {
            catalog["agents"][key]["runtime_id"]
            for key in value["agents"]
            if key in catalog["agents"]
        }:
            source = next(
                item["_record"]
                for item in catalog["agents"].values()
                if item["runtime_id"] == runtime
            )
            for path in sorted(source.secret_dir.rglob("*")):
                if path.is_file() and (
                    path.name == ".master_key"
                    or "providers" in path.relative_to(source.secret_dir).parts
                ):
                    digest.update(path.read_bytes())
        for key in value["skills"]:
            item = catalog["skills"].get(key)
            if item is None:
                continue
            digest.update(str(item.get("display_name", "")).encode())
            for path in sorted(item["_directory"].rglob("*")):
                if path.is_file():
                    stat = path.stat()
                    digest.update(
                        f"{path}:{stat.st_size}:{stat.st_mtime_ns}".encode()
                    )
        return digest.hexdigest()

    def needs_projection(self, record, value: dict, catalog: dict) -> bool:
        marker = read_json(record.working_dir / ".hub-resources.json")
        return marker.get("fingerprint") != self.fingerprint(value, catalog)

    def project(self, record, value: dict, catalog: dict) -> None:
        """Apply only while the target runtime is stopped. Marker is last.

        Failure leaves the marker stale, so the Hub refuses to start a partially
        projected runtime. Existing chat/memory directories are retained.
        """
        self.validate(value, catalog)
        working = record.working_dir
        config = read_json(working / "config.json")
        profiles = {}
        for key in value["agents"]:
            item = catalog["agents"][key]
            target_id = managed_id(key)
            workspace = safe_child(working / "workspaces", target_id)
            workspace.mkdir(parents=True, exist_ok=True)
            allowed_fields = {
                "name",
                "description",
                "backend",
                "backend_settings",
                "running",
                "llm_routing",
                "active_model",
                "fallback_models",
                "fallback_policy",
                "subagent_model",
                "thinking_level",
                "language",
                "approval_level",
                "system_prompt_files",
                "audio_mode",
                "template_id",
            }
            profile = json.loads(
                json.dumps(
                    {
                        key: val
                        for key, val in item["_profile"].items()
                        if key in allowed_fields
                    }
                )
            )
            profile["channels"] = {"console": {"enabled": True}}
            profile["heartbeat"] = {"enabled": False}
            profile["last_dispatch"] = None
            profile["project_dir"] = str(workspace)
            profile["mcp"] = {"clients": {}}
            profile.update(
                id=target_id, workspace_dir=str(workspace), name=item["name"]
            )
            # Never inherit administrator mail destinations or scheduled jobs.
            profile.pop("mail", None)
            write_json(workspace / "agent.json", profile)
            for name in ("AGENTS.md", "SOUL.md", "PROFILE.md", "BOOTSTRAP.md"):
                source = item["_workspace"] / name
                if source.is_file() and not source.is_symlink():
                    shutil.copy2(source, workspace / name)
            skill_root = workspace / "skills"
            skill_root.mkdir(exist_ok=True)
            selected = {
                catalog["skills"][k]["directory"] for k in value["skills"]
            }
            for existing in skill_root.iterdir():
                if existing.name not in selected:
                    if existing.is_symlink() or existing.is_file():
                        existing.unlink()
                    elif existing.is_dir():
                        shutil.rmtree(existing)
            entries = {}
            for skill_key in value["skills"]:
                skill = catalog["skills"][skill_key]
                target = safe_child(skill_root, skill["directory"])
                if target.exists():
                    shutil.rmtree(target)
                shutil.copytree(skill["_directory"], target)
                entries[skill["directory"]] = {
                    **skill["_entry"],
                    "enabled": True,
                    "channels": ["all"],
                }
            write_json(
                workspace / "skill.json",
                {
                    "schema_version": "workspace-skill-manifest.v1",
                    "version": value.get("revision", 0),
                    "skills": entries,
                },
            )
            profiles[target_id] = {
                "id": target_id,
                "workspace_dir": str(workspace),
                "enabled": True,
                "pinned": False,
            }
        agents_config = config.setdefault("agents", {})
        agents_config.update(
            profiles=profiles,
            agent_order=list(profiles),
            active_agent=next(iter(profiles), ""),
        )
        # User-owned defaults/config may reference former providers or Skills.
        config["channels"] = {"console": {"enabled": True}}
        config["mcp"] = {"clients": {}}
        config["last_dispatch"] = {}
        agents_config["defaults"] = {"heartbeat": {"enabled": False}}
        config["skill_paths"] = []
        config["acp"] = {}
        write_json(working / "config.json", config)
        source = (
            catalog["agents"][value["agents"][0]]["_record"]
            if value["agents"]
            else None
        )
        if source is not None:
            # Credentials stay server-side. Only model credentials are copied;
            # Hub tokens, browser sessions and administrator files are excluded.
            source_providers = source.secret_dir / "providers"
            target_providers = record.secret_dir / "providers"
            record.secret_dir.mkdir(parents=True, exist_ok=True)
            if target_providers.exists():
                shutil.rmtree(target_providers)
            if source_providers.is_dir():
                shutil.copytree(source_providers, target_providers)
            master = source.secret_dir / ".master_key"
            if master.is_file():
                shutil.copy2(master, record.secret_dir / ".master_key")
                (record.secret_dir / ".master_key").chmod(0o600)
        self.sync_authorization(record, source)
        write_json(
            working / ".hub-resources.json",
            {
                "fingerprint": self.fingerprint(value, catalog),
                "agents": list(profiles),
                "skills": [
                    catalog["skills"][k]["directory"] for k in value["skills"]
                ],
                "revision": value.get("revision", 0),
            },
        )

    def sync_authorization(self, record, source) -> None:
        """Employee Codex uses the inference gateway, never OAuth copies."""
        home = record.working_dir / ".codex"
        (home / "auth.json").unlink(missing_ok=True)
        (home / ".hub-auth-source").unlink(missing_ok=True)
