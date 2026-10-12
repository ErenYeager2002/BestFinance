# -*- coding: utf-8 -*-
"""Read one Gitee skill through public Git when its API is rate limited."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import Any, Callable
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from urllib.parse import quote

from ...exceptions import SkillsError


def fetch_gitee_bundle(
    owner: str,
    repo: str,
    ref: str,
    root: str,
    *,
    max_bytes: int,
    max_entries: int,
    check_cancelled: Callable[[], None],
) -> tuple[dict[str, Any], str]:
    git = shutil.which("git")
    if not git:
        raise SkillsError(
            message="Gitee API is rate limited. Install Git on the server "
            "to enable repository download.",
        )
    environment = {
        key: value for key, value in os.environ.items()
        if not key.startswith("GIT_")
    }
    environment.update({
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ASKPASS": os.devnull,
        "GCM_INTERACTIVE": "never",
    })
    deadline = time.monotonic() + 120
    with tempfile.TemporaryDirectory(prefix="qwenpaw-gitee-") as temp:
        repository = Path(temp) / "repository"
        command = [
            git, "--literal-pathspecs", "--git-dir=" + str(repository),
            "-c", "credential.helper=",
            "-c", "core.hooksPath=" + os.devnull,
            "-c", "protocol.allow=never",
            "-c", "protocol.https.allow=always",
            "-c", "http.followRedirects=false",
        ]

        def run(*arguments: str) -> bytes:
            check_cancelled()
            with tempfile.TemporaryFile() as output, \
                    tempfile.TemporaryFile() as errors:
                process = subprocess.Popen(
                    command + list(arguments),
                    stdin=subprocess.DEVNULL, stdout=output, stderr=errors,
                    env=environment, cwd=temp,
                    start_new_session=os.name != "nt",
                    creationflags=(
                        subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                    ),
                )
                try:
                    while True:
                        try:
                            process.wait(timeout=0.1)
                        except subprocess.TimeoutExpired:
                            pass
                        check_cancelled()
                        if time.monotonic() >= deadline:
                            raise SkillsError(
                                message="Gitee repository download timed out.",
                            )
                        size = 0
                        for path in repository.rglob("*"):
                            try:
                                if path.is_file():
                                    size += path.stat().st_size
                            except FileNotFoundError:
                                continue
                        if (
                            size > max_bytes
                            or os.fstat(output.fileno()).st_size > max_bytes
                            or os.fstat(errors.fileno()).st_size > 64 * 1024
                        ):
                            raise SkillsError(
                                message="Gitee repository or skill is too "
                                "large to import.",
                            )
                        if process.returncode is not None:
                            break
                except BaseException:
                    if os.name != "nt":
                        with suppress(ProcessLookupError):
                            os.killpg(process.pid, signal.SIGKILL)
                    elif process.poll() is None:
                        process.kill()
                    process.wait(timeout=5)
                    raise
                if process.returncode:
                    raise SkillsError(
                        message="Gitee Git download failed. Check public "
                        "repository access and the selected branch.",
                    )
                output.seek(0)
                return output.read(max_bytes + 1)

        run("init", "--bare", "--quiet", "--template=", str(repository))
        revision = ref or "HEAD"
        if revision.startswith("-"):
            raise SkillsError(message="Invalid Gitee branch or revision.")
        run("check-ref-format", "--allow-onelevel", revision)
        url = f"https://gitee.com/{owner}/{repo}.git"
        run(
            "fetch", "--quiet", "--depth=1", "--no-tags",
            "--no-recurse-submodules", "--", url, revision,
        )
        commit = run(
            "rev-parse", "--verify", "FETCH_HEAD^{commit}",
        ).decode("ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
            raise SkillsError(message="Gitee returned an invalid revision.")
        paths = ("--", root) if root else ()
        tree = run("ls-tree", "-r", "-z", "-l", commit, *paths)
        entries = [entry for entry in tree.split(b"\0") if entry]
        if len(entries) > max_entries:
            raise SkillsError(message="Gitee skill has too many files.")
        files: dict[str, str | bytes] = {}
        total_bytes = 0
        prefix = root + "/" if root else ""
        for entry in entries:
            check_cancelled()
            try:
                metadata, encoded_path = entry.split(b"\t", 1)
                mode, kind, object_id, size = metadata.split()
                path = encoded_path.decode("utf-8")
                length = int(size)
            except (ValueError, UnicodeDecodeError) as error:
                raise SkillsError(
                    message="Gitee returned unsupported file metadata.",
                ) from error
            if mode not in {b"100644", b"100755"} or kind != b"blob":
                raise SkillsError(
                    message="Gitee skill contains a symlink or unsupported "
                    "entry.",
                )
            if (
                not path.startswith(prefix)
                or "\\" in path
                or any(
                    part in {"", ".", ".."} or ":" in part
                    for part in path.split("/")
                )
            ):
                raise SkillsError(message="Gitee returned an invalid path.")
            relative = path[len(prefix):]
            if not relative or relative in files:
                raise SkillsError(message="Gitee returned a duplicate path.")
            total_bytes += length
            if length < 0 or total_bytes > max_bytes:
                raise SkillsError(
                    message="Gitee skill is too large to import.",
                )
            raw = run("cat-file", "blob", object_id.decode("ascii"))
            if len(raw) != length:
                raise SkillsError(
                    message="Gitee returned incomplete file content.",
                )
            if relative == "SKILL.md":
                try:
                    files[relative] = raw.decode("utf-8-sig")
                except UnicodeDecodeError as error:
                    raise SkillsError(
                        message="Gitee SKILL.md must be UTF-8 text.",
                    ) from error
            else:
                files[relative] = raw
        if "SKILL.md" not in files:
            raise SkillsError(
                message="The selected Gitee directory has no SKILL.md. "
                "Use the link to the individual skill directory.",
            )
        source = f"https://gitee.com/{owner}/{repo}/tree/{commit}"
        if root:
            source += "/" + quote(root, safe="/")
        name = root.rsplit("/", 1)[-1] if root else repo
        return {"name": name, "files": files}, source
