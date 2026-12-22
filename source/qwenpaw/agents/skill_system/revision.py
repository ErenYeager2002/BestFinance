"""Content revision of a deployable Skill, independent of its display version."""
from functools import lru_cache
import hashlib
import json
import re
from pathlib import Path

from ...hub.shared_skills import package_files
from ...utils.file_snapshot_cache import FileSignature


@lru_cache(maxsize=4096)
def _file_digest(path: Path, signature: FileSignature) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if FileSignature.from_stat(path.stat()) != signature:
        raise OSError("技能文件在读取期间发生变化，请重新加载")
    return digest.hexdigest()


def skill_revision(root: Path) -> str:
    files = package_files(root)
    if "SKILL.md" not in files:
        raise FileNotFoundError("缺少 SKILL.md")
    entries = [
        (rel, _file_digest(path, FileSignature.from_stat(path.stat())))
        for rel, path in sorted(files.items())
    ]
    encoded = json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()

def invoked_revision(call, result):
    """Revision returned by the actual Skill viewer (including natural-language selection)."""
    if call.name != "Skill" or getattr(result, "state", None) != "success":
        return None
    args = call.input
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    if not isinstance(args, dict) or not isinstance(args.get("skill"), str):
        return None
    for block in getattr(result, "content", ()):
        match = re.match(r"技能内容修订 ([0-9a-f]{64})\n\n", getattr(block, "text", ""))
        if match:
            return {"name": args["skill"], "revision": match[1]}
    return None
