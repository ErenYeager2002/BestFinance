"""Publish immutable, owner-scoped chat output outside personal runtime mounts."""
import hashlib
import hmac
import os
import re
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import anyio
from fastapi import Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse

from ..services.artifact_validation import validate_artifact


def owner_directory(hub_root, user_id):
    return hub_root / "delivered-files" / hashlib.sha256(user_id.encode()).hexdigest()


def check_name(name):
    if (not name or name in {".", ".."} or Path(name).name != name
            or any(c in name for c in "/\\") or any(ord(c) < 32 for c in name)
            or len(name.encode("utf-8")) > 255):
        raise HTTPException(400, "附件名称无效")


def commit_delivery(staged, root, digest, name):
    # Only the Hub can write these directories. Publish with no possible overwrite.
    validate_artifact(staged, name)
    directory = root / digest
    directory.mkdir(mode=0o700, exist_ok=True)
    try:
        os.link(staged, directory / name)
    except FileExistsError:
        pass


def install_delivery_routes(app, service, auth, vault, deletion, require_user):
    def runtime_owner(runtime_id, authorization):
        try:
            record = service.get(runtime_id)
        except KeyError:
            raise HTTPException(403, "运行环境未授权") from None
        expected = vault.get_runtime_secret(tenant_id=record.tenant_id,
            runtime_id=runtime_id, name="QWENPAW_RUNTIME_INTERNAL_TOKEN")
        if not expected or not hmac.compare_digest(
            authorization.encode(), ("Bearer " + expected).encode()
        ):
            raise HTTPException(403, "运行环境未授权")
        user = auth.get_user(record.owner_user_id)
        if not user or user.disabled:
            raise HTTPException(403, "账号不可用")
        return user

    from .finance_runner import install_finance_runner
    from .finance_artifacts import assert_not_manual_voucher
    finance = install_finance_runner(app, service, runtime_owner, deletion)

    @app.post("/internal/deliveries/{runtime_id}", include_in_schema=False)
    async def publish(runtime_id: str, name: str, request: Request):
        user = await run_in_threadpool(runtime_owner, runtime_id, request.headers.get("authorization", ""))
        check_name(name)
        limit = app.state.hub_config.control_plane.proxy.max_request_size_bytes
        deletion.begin_request(user.user_id)
        try:
            root = owner_directory(service.root_dir, user.user_id)
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=root, prefix=".upload-") as stage:
                staged = Path(stage) / "payload"
                digest = hashlib.sha256()
                size = 0
                async with await anyio.open_file(staged, "xb") as out:
                    async for part in request.stream():
                        size += len(part)
                        if size > limit:
                            raise HTTPException(413, "附件超过平台文件传输上限")
                        digest.update(part)
                        await out.write(part)
                    await out.flush()
                    await run_in_threadpool(os.fsync, out.wrapped.fileno())
                fingerprint = digest.hexdigest()
                try:
                    await run_in_threadpool(assert_not_manual_voucher, staged, name)
                    await run_in_threadpool(commit_delivery, staged, root, fingerprint, name)
                except HTTPException as exc:
                    if exc.status_code == 409:
                        await run_in_threadpool(finance.blocked_delivery, user.user_id)
                    raise
                except (ValueError, KeyError, RuntimeError, zipfile.BadZipFile, ElementTree.ParseError):
                    raise HTTPException(422, "文件结构校验未通过，附件未交付") from None
                return {"sha256": fingerprint, "size": size, "name": name}
        finally:
            deletion.end_request(user.user_id)

    @app.api_route("/api/files/preview/__bestfinance_delivered__/{digest}/{name}",
                   methods=["GET", "HEAD"])
    async def download(digest: str, name: str, user=Depends(require_user)):
        check_name(name)
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise HTTPException(404, "附件不存在")
        path = owner_directory(service.root_dir, user.user_id) / digest / name
        if not path.is_file():
            raise HTTPException(404, "附件不存在")
        return FileResponse(path, filename=name, headers={"Cache-Control": "private, no-store"})
