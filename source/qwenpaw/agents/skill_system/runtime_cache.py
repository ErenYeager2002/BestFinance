# -*- coding: utf-8 -*-
"""Runtime cache for parsed AgentScope skills."""

from __future__ import annotations

import logging
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import frontmatter
from agentscope.skill import Skill

from ...utils.file_snapshot_cache import FileSignature, get_file_snapshot_cache

logger = logging.getLogger(__name__)


def _input_excerpt(markdown: str) -> str:
    """Quote the first declared input section, without interpreting requirements."""
    selected_level = None
    fenced = False
    lines = []
    for line in markdown.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        heading = re.match(r"^(#{1,6})\s+(.+)", line)
        if heading:
            level, title = len(heading.group(1)), heading.group(2)
            if selected_level is not None:
                if level <= selected_level:
                    break
                lines.append(title)
            elif not re.search(r"输出|产物|交付|\boutputs?\b", title, re.I) and re.search(
                r"输入|(?:所需|必需|准备|确认|找齐).*材料|材料(?:清单|要求|准备)|\binputs?\b", title, re.I
            ):
                selected_level = level
            continue
        if selected_level is not None and line.strip():
            lines.append(line.strip())
    excerpt = " ".join(lines)
    if not excerpt:
        return "未单列输入清单；先读 SKILL.md 核对已有材料，不猜测缺项"
    if len(excerpt) > 500:
        excerpt = excerpt[:500] + "…（完整要求见 SKILL.md）"
    return "原文摘录：" + excerpt


@dataclass(frozen=True)
class _SkillRecord:
    name: str
    description: str
    markdown: str
    updated_at: float
    catalog_metadata: dict

    def to_agentscope(self, directory: Path) -> Skill:
        from .display_names import get_display_name
        from .registry import get_builtin_skills_dir
        from .revision import skill_revision
        from .store import read_json

        # Labels are mutable independently of SKILL.md; resolve on each load.
        is_packaged = directory.resolve().is_relative_to(get_builtin_skills_dir().resolve())
        manifest_path = directory.parent.parent / "skill.json"
        manifest = (
            read_json(manifest_path, {})
            if not is_packaged and manifest_path.is_file()
            else {}
        )
        entries = manifest.get("skills") if isinstance(manifest, dict) else None
        entry = entries.get(directory.name) if isinstance(entries, dict) else None
        metadata = entry.get("metadata") if isinstance(entry, dict) else None
        # Managed catalog IDs are directory names; imported frontmatter may differ.
        runtime_name = directory.name if isinstance(entry, dict) else self.name
        try:
            label = get_display_name(
                directory.name, self.catalog_metadata,
                entry=metadata if isinstance(metadata, dict) else {},
            )
        except (AttributeError, TypeError):
            logger.warning("Invalid optional label metadata for Skill %s", self.name)
            label = self.name
        inputs = self.catalog_metadata.get("inputs")
        if isinstance(inputs, list):
            inputs = "；".join(value for value in inputs if isinstance(value, str))
        if not isinstance(inputs, str) or not inputs.strip():
            inputs = _input_excerpt(self.markdown)
        if len(inputs) > 500:
            inputs = inputs[:500] + "…（完整要求见 SKILL.md）"
        description = (
            f"中文名称：{label}；技术名称：{runtime_name}\n"
            f"适用任务：{self.description}\n"
            f"必要材料：{inputs.strip()}\n"
            f"说明路径：{directory.absolute() / 'SKILL.md'}"
        )
        revision = skill_revision(directory)
        return Skill(
            name=runtime_name,
            description=description,
            dir=os.path.abspath(os.fspath(directory)),
            markdown=f"技能内容修订 {revision}\n\n{self.markdown}",
            updated_at=self.updated_at,
        )


@dataclass(frozen=True)
class _ParsedEntry:
    signature: FileSignature
    record: _SkillRecord | None
    byte_size: int


class RuntimeSkillCache:
    """Cache frontmatter and body parsed from runtime ``SKILL.md`` files."""

    def __init__(
        self,
        *,
        max_entries: int = 256,
        max_bytes: int = 32 * 1024 * 1024,
    ) -> None:
        if max_entries <= 0 or max_bytes <= 0:
            raise ValueError("cache limits must be positive")
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self._entries: OrderedDict[str, _ParsedEntry] = OrderedDict()
        self._bytes = 0
        self._lock = threading.RLock()

    def _parse(self, skill_dir: Path) -> _SkillRecord | None:
        skill_md = skill_dir / "SKILL.md"
        cache = get_file_snapshot_cache()
        snapshot = cache.get_bytes(skill_md)
        key = os.path.normcase(os.fspath(snapshot.path))
        with self._lock:
            entry = self._entries.get(key)
            if (
                snapshot.stable
                and entry is not None
                and entry.signature == snapshot.signature
            ):
                self._entries.move_to_end(key)
                return entry.record

            try:
                # Keep AgentScope LocalSkillLoader's strict UTF-8 contract.
                content = snapshot.data.decode("utf-8")
                content = content.replace("\r\n", "\n").replace("\r", "\n")
                post = frontmatter.loads(content)
                name = post.get("name")
                description = post.get("description")
                if not name or not description:
                    logger.warning(
                        "SKILL.md in %s is missing required fields "
                        "(name or description). Skipping.",
                        skill_dir,
                    )
                    record = None
                else:
                    record = _SkillRecord(
                        catalog_metadata={key: post[key] for key in ("display_name", "name_zh", "inputs") if key in post},
                        name=str(name),
                        description=str(description),
                        markdown=post.content,
                        updated_at=snapshot.signature.mtime_ns / 1_000_000_000,
                    )
            except Exception as exc:  # match upstream graceful behavior
                logger.warning(
                    "Failed to load skill from %s: %s",
                    skill_dir,
                    exc,
                )
                record = None

            # An unstable snapshot is safe for this call, but its signature
            # may describe different bytes. Do not reuse its parsed result.
            if not snapshot.stable:
                return record

            previous = self._entries.pop(key, None)
            if previous is not None:
                self._bytes -= previous.byte_size
            parsed = _ParsedEntry(
                signature=snapshot.signature,
                record=record,
                byte_size=snapshot.byte_size,
            )
            if parsed.byte_size <= self.max_bytes:
                self._entries[key] = parsed
                self._bytes += parsed.byte_size
                while (
                    len(self._entries) > self.max_entries
                    or self._bytes > self.max_bytes
                ):
                    _, evicted = self._entries.popitem(last=False)
                    self._bytes -= evicted.byte_size
            return record

    def load(self, skill_dirs: Iterable[str | Path]) -> list[Skill]:
        """Return fresh AgentScope values backed by cached parsed records."""
        skills: list[Skill] = []
        for raw_dir in skill_dirs:
            skill_dir = Path(raw_dir)
            try:
                record = self._parse(skill_dir)
                if record is not None:
                    skills.append(record.to_agentscope(skill_dir))
            except Exception as exc:  # match AgentScope's per-Skill isolation
                logger.warning(
                    "Failed to load skill from %s: %s",
                    skill_dir,
                    exc,
                )
                continue
        return skills

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._bytes = 0


_RUNTIME_SKILL_CACHE = RuntimeSkillCache()


def load_runtime_skills(skill_dirs: Iterable[str | Path]) -> list[Skill]:
    return _RUNTIME_SKILL_CACHE.load(skill_dirs)


__all__ = [
    "RuntimeSkillCache",
    "load_runtime_skills",
]
