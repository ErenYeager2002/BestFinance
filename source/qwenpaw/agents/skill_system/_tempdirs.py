"""Skill staging directories compatible with Windows Hub isolation."""

from __future__ import annotations

import os
import tempfile
import uuid
from pathlib import Path


def create_skill_temp_dir(*, prefix: str, dir: str | Path | None = None) -> str:
    """Keep the user's inherited AppContainer ACL in Windows Hub runtimes.

    Python 3.13's mkdtemp uses mode 0700, which replaces inherited Windows
    ACLs and omits the AppContainer SID. Ordinary mkdir inherits the already
    provisioned user directory ACL; it does not grant new filesystem access.
    Other environments retain tempfile's original behavior.
    """
    if os.name != "nt" or not os.environ.get("QWENPAW_RUNTIME_INTERNAL_TOKEN"):
        return tempfile.mkdtemp(prefix=prefix, dir=dir)
    parent = Path(dir) if dir is not None else Path(
        os.environ["QWENPAW_WORKING_DIR"],
    ) / "tmp"
    for _ in range(100):
        candidate = parent / f"{prefix}{uuid.uuid4().hex}"
        try:
            candidate.mkdir(mode=0o777)
        except FileExistsError:
            continue
        return str(candidate)
    raise FileExistsError("Cannot allocate a unique skill staging directory")
