"""One administrator skill catalog; private working data stays per runtime."""

from __future__ import annotations

import hashlib
import json
import os
from copy import deepcopy
import stat
import uuid
from pathlib import Path

from .resource_assignments import read_json, write_json

IGNORED = {
    "工作区",
    "__pycache__",
    ".pytest_cache",
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "input",
    "output",
    "outputs",
}


def package_files(root: Path) -> dict[str, Path]:
    result = {}
    for current, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [
            n
            for n in dirs
            if n not in IGNORED and not (Path(current) / n).is_symlink()
        ]
        for name in names:
            p = Path(current) / name
            if (
                p.is_symlink()
                or name.startswith(".env")
                or name.endswith((".pyc", ".log", ".key", ".pem", ".local.json"))
        or name in {"smtp_config.json", "email_config.json"}
            ):
                continue
            result[p.relative_to(root).as_posix()] = p
    return result


def _catalog_snapshot(pool: Path, capture_contents=False):
    entries = read_json(pool / "skill.json").get("skills", {})
    snapshots = {}
    digest = hashlib.sha256()
    for name, entry in sorted(entries.items()):
        digest.update(name.encode())
        if capture_contents:
            snapshots[name] = {}
        for rel, p in sorted(package_files(pool / name).items()):
            data = p.read_bytes()
            if capture_contents:
                snapshots[name][rel] = (data, stat.S_IMODE(p.stat().st_mode))
            digest.update(rel.encode() + data)
        digest.update(
            json.dumps(
                {
                    k: entry.get(k)
                    for k in ("display_name", "tags", "version_text")
                },
                sort_keys=True,
            ).encode()
        )
    return entries, snapshots, digest.hexdigest()


def catalog_digest(pool: Path) -> str:
    return _catalog_snapshot(pool)[2]


def _workspace_paths(working: Path, profiles: dict) -> dict:
    paths = {}
    for agent_id, ref in profiles.items():
        workspace = Path(ref.get("workspace_dir", "")).resolve()
        if not workspace.is_relative_to(working.resolve()) or not workspace.is_dir():
            raise ValueError(f"Invalid workspace for {agent_id}")
        paths[agent_id] = workspace.relative_to(working.resolve()).as_posix()
    return paths


def _workspace_ids(working: Path, paths: dict) -> dict:
    result = {}
    for key in set(paths.values()):
        info = (working / key).stat()
        result[key] = [info.st_dev, info.st_ino]
    return result


def _skill_path(target: Path, rel: str) -> Path:
    path = target / rel
    if path.is_symlink() or not path.resolve().is_relative_to(target.resolve()):
        raise ValueError("Skill file escapes private workspace")
    return path


def _hash_file(path: Path):
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    return "directory" if path.exists() else None


def _local_changes(target, incoming, baseline, managed, installed):
    changed = []
    observed = {}
    for rel in set(incoming) | set(managed) | set(baseline or {}):
        actual = _hash_file(_skill_path(target, rel))
        observed[rel] = actual
        if baseline is not None and rel in baseline:
            if actual not in (baseline[rel], incoming.get(rel)):
                changed.append(rel)
        elif rel in incoming:
            if actual is not None and actual != incoming[rel]:
                changed.append(rel)
            elif actual is None and installed and rel in managed:
                changed.append(rel)
        elif actual is not None:
            # Without old hashes, an obsolete file may contain a private edit.
            changed.append(rel)
    return sorted(changed), observed


def _apply_package(working, workspace_key, name, target, files, incoming, observed, managed):
    updates = [rel for rel in files if observed.get(rel) != incoming[rel]]
    removed = [rel for rel in managed if rel not in files and observed.get(rel) is not None]
    if not updates and not removed:
        return
    archive = working / ".shared-skill-backups" / uuid.uuid4().hex / workspace_key / name
    before = {}
    for rel in updates + removed:
        dest = _skill_path(target, rel)
        if _hash_file(dest) != observed.get(rel):
            raise ValueError("工作区技能在同步期间发生变化，已保留本地修改")
        if dest.is_file():
            old = dest.read_bytes()
            mode = stat.S_IMODE(dest.stat().st_mode)
            if hashlib.sha256(old).hexdigest() != observed[rel]:
                raise ValueError("工作区技能在同步期间发生变化，已保留本地修改")
            previous = archive / "previous" / rel
            previous.parent.mkdir(parents=True, exist_ok=True)
            previous.write_bytes(old)
            previous.chmod(mode)
            before[rel] = (old, mode)
        else:
            before[rel] = None
    for rel in updates:
        data, mode = files[rel]
        staged = archive / "staged" / rel
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(data)
        staged.chmod(mode)
    completed = {}
    try:
        for rel in updates + removed:
            dest = _skill_path(target, rel)
            if _hash_file(dest) != observed.get(rel):
                raise ValueError("工作区技能在同步期间发生变化，已保留本地修改")
            if rel in incoming:
                dest.parent.mkdir(parents=True, exist_ok=True)
                (archive / "staged" / rel).replace(dest)
                completed[rel] = incoming[rel]
            else:
                retired = archive / "removed" / rel
                retired.parent.mkdir(parents=True, exist_ok=True)
                dest.replace(retired)
                completed[rel] = None
    except Exception:
        for rel, written_hash in reversed(list(completed.items())):
            dest = _skill_path(target, rel)
            # Never undo a colleague's edit made after our replacement.
            if _hash_file(dest) != written_hash:
                continue
            if before[rel] is None:
                retained = archive / "reverted" / rel
                retained.parent.mkdir(parents=True, exist_ok=True)
                dest.replace(retained)
            else:
                data, mode = before[rel]
                restored = archive / "restore" / rel
                restored.parent.mkdir(parents=True, exist_ok=True)
                restored.write_bytes(data)
                restored.chmod(mode)
                dest.parent.mkdir(parents=True, exist_ok=True)
                restored.replace(dest)
        raise


def needs_sync(working: Path, pool: Path) -> bool:
    if not (pool / "skill.json").exists():
        return False
    local = working / "skill_pool"
    if not local.is_symlink() or local.resolve() != pool.resolve():
        return True
    stamp = read_json(working / ".shared-skills.json")
    profiles = (
        read_json(working / "config.json")
        .get("agents", {})
        .get("profiles", {})
    )
    paths = _workspace_paths(working, profiles)
    return stamp.get("sync_incomplete", False) or stamp.get("schema_version") != 2 or stamp.get(
        "workspace_paths"
    ) != paths or stamp.get("workspace_ids") != _workspace_ids(working, paths) or stamp.get("digest") != catalog_digest(pool) or stamp.get(
        "agents"
    ) != sorted(profiles)


class SharedSkillSyncBusy(ValueError):
    """The publishing source changed while taking a consistent snapshot."""


def synchronize(working: Path, pool: Path) -> None:
    from qwenpaw.hub.runtime_file_lock import runtime_file_lock
    import time

    with runtime_file_lock(working.parent):
        for attempt in range(3):
            try:
                return _synchronize_locked(working, pool)
            except SharedSkillSyncBusy:
                if attempt == 2:
                    raise
                time.sleep(0.1)


def _synchronize_locked(working: Path, pool: Path) -> None:
    """Called only while this runtime is stopped, under its operation lock."""
    if not (pool / "skill.json").exists():
        return
    entries, snapshots, start_digest = _catalog_snapshot(pool, capture_contents=True)
    local = working / "skill_pool"
    if local.is_symlink():
        if local.resolve() != pool.resolve():
            raise ValueError("Skill pool points to an unexpected location")
    else:
        if local.exists():
            # Migration must merge all administrator packages before linking.
            for name in read_json(local / "skill.json").get("skills", {}):
                if not (pool / name / "SKILL.md").is_file():
                    raise ValueError(f"Unmerged administrator skill: {name}")
            backup = working / ".skill-pool-before-sharing"
            if backup.exists():
                raise ValueError(
                    "Previous private skill pool backup already exists"
                )
            local.rename(backup)
        local.symlink_to(pool, target_is_directory=True)
    profiles = (
        read_json(working / "config.json")
        .get("agents", {})
        .get("profiles", {})
    )
    stamp = read_json(working / ".shared-skills.json")
    prior = stamp.get("files", {})
    workspace_paths = _workspace_paths(working, profiles)
    workspace_ids = _workspace_ids(working, workspace_paths)
    baselines = deepcopy(stamp.get("baselines", {}))
    managed_files = deepcopy(stamp.get("managed_files", {}))
    preserved = deepcopy(stamp.get("preserved", {}))
    for key, identity in workspace_ids.items():
        if stamp.get("workspace_ids") and stamp["workspace_ids"].get(key) != identity:
            baselines.pop(key, None)
            managed_files.pop(key, None)
            preserved.pop(key, None)
    processed = set()
    current_files = {}

    def checkpoint():
        # Retain the previous digest until the entire catalog pass succeeds.
        write_json(working / ".shared-skills.json", {
            **stamp,
            "sync_incomplete": True,
            "workspace_paths": workspace_paths,
            "workspace_ids": workspace_ids,
            "baselines": baselines,
            "managed_files": managed_files,
            "preserved": preserved,
        })

    if catalog_digest(pool) != start_digest:
        raise SharedSkillSyncBusy("共享技能在同步期间发生变化，请稍后重试")
    for agent_id, ref in profiles.items():
        workspace = Path(ref.get("workspace_dir", ""))
        workspace_key = workspace_paths[agent_id]
        # Multiple profiles can refer to the same physical workspace.
        if workspace_key in processed:
            continue
        processed.add(workspace_key)
        baselines.setdefault(workspace_key, {})
        managed_files.setdefault(workspace_key, {})
        preserved.setdefault(workspace_key, {})
        manifest_path = workspace / "skill.json"
        manifest = read_json(manifest_path)
        skills = manifest.setdefault("skills", {})
        for name, entry in entries.items():
            target = workspace / "skills" / name
            if target.is_symlink() or not target.resolve().is_relative_to(workspace.resolve()):
                raise ValueError(
                    "Shared skill cannot replace an external workspace link"
                )
            files = snapshots[name]
            incoming = {rel: hashlib.sha256(data).hexdigest() for rel, (data, _) in files.items()}
            current_files[name] = sorted(files)
            same_workspace = not stamp.get("workspace_ids") or stamp["workspace_ids"].get(workspace_key) == workspace_ids[workspace_key]
            baseline = stamp.get("baselines", {}).get(workspace_key, {}).get(name) if same_workspace else None
            managed = stamp.get("managed_files", {}).get(workspace_key, {}).get(name, prior.get(name, [])) if same_workspace else []
            installed = name in skills or baseline is not None
            # A genuinely new empty workspace has no old package to protect.
            if not installed and not target.exists():
                managed = []
            changed, observed = _local_changes(target, incoming, baseline, managed, installed)
            if changed:
                if baseline is not None:
                    baselines[workspace_key][name] = baseline
                managed_files[workspace_key][name] = list(managed)
                preserved[workspace_key][name] = {
                    "reason": "local_changes" if baseline is not None else "unverified_existing_files",
                    "files": changed,
                }
                continue
            _apply_package(working, workspace_key, name, target, files, incoming, observed, managed)
            baselines[workspace_key][name] = incoming
            managed_files[workspace_key][name] = sorted(files)
            preserved[workspace_key].pop(name, None)
            old = skills.get(name, {})
            skills[name] = {
                **old,
                "enabled": old.get("enabled", True),
                "channels": old.get("channels", ["all"]),
                "source": entry.get("source", "customized"),
                "metadata": entry,
                "tags": entry.get("tags", []),
                "installed_from": entry.get("installed_from", ""),
            }
            write_json(manifest_path, manifest)
            checkpoint()
        # Shared catalog deletion removes callable registration, never task files.
        for name in set(prior) - set(entries):
            skills.pop(name, None)
        write_json(manifest_path, manifest)
    if catalog_digest(pool) != start_digest:
        raise SharedSkillSyncBusy("共享技能在同步期间发生变化，请稍后重试")
    write_json(
        working / ".shared-skills.json",
        {
            "schema_version": 2,
            "digest": start_digest,
            "agents": sorted(profiles),
            "workspace_paths": workspace_paths,
            "workspace_ids": workspace_ids,
            "files": current_files,
            "baselines": baselines,
            "managed_files": managed_files,
            "preserved": preserved,
        },
    )
