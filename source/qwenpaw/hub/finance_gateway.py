"""Authenticated finance routes owned by Hub, independent of personal runtimes."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTasks

MAX_BODY_BYTES = 101 * 1024 * 1024


def _assertion(user, key: bytes) -> str:
    def encode(value):
        return base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode()).rstrip(b"=")

    now = int(time.time())
    body = encode({"alg": "HS256", "typ": "JWT"}) + b"." + encode({
        "iss": "bestfinance-hub", "aud": "bestfinance-ar-fast", "sub": user.user_id,
        "username": user.username, "role": user.role, "iat": now, "exp": now + 30,
    })
    signature = base64.urlsafe_b64encode(hmac.new(key, body, hashlib.sha256).digest()).rstrip(b"=")
    return (body + b"." + signature).decode()


def install_finance_routes(app, require_user, root_dir: Path, *, base_url=None,
                           key_file=None, transport=None):
    """Mount before the generic /api proxy; never start an Agent to run finance."""
    destination = base_url or os.environ.get("BESTFINANCE_AR_URL", "http://127.0.0.1:18019")
    parsed = urlsplit(destination)
    if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port != 18019
            or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment):
        raise ValueError("BestFinance business service must use its fixed loopback endpoint")
    key_path = Path(key_file or root_dir / "secrets/finance-engine.key")

    @app.api_route("/api/ar-fast/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "HEAD"],
                   include_in_schema=False)
    async def finance_request(path: str, request: Request, user=Depends(require_user)):
        if path.startswith("administration/hub-users/"):
            raise HTTPException(404, "请通过管理员用户管理确认并删除账号。")
        if user.disabled:
            raise HTTPException(403, "当前账号已停用。")
        if not key_path.is_file() or key_path.is_symlink():
            raise HTTPException(503, "本机核销服务尚未配置完成。")
        key = key_path.read_bytes()
        if len(key) < 32:
            raise HTTPException(503, "本机核销服务配置不正确。")
        declared = request.headers.get("content-length")
        if declared:
            try:
                size = int(declared)
            except ValueError:
                raise HTTPException(400, "请求大小不正确。") from None
            if size < 0 or size > MAX_BODY_BYTES:
                raise HTTPException(413, "上传文件不能超过 100 MB。")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BODY_BYTES:
                raise HTTPException(413, "上传文件不能超过 100 MB。")
            body.extend(chunk)
        headers = {"Authorization": "Bearer " + _assertion(user, key)}
        for name in ("content-type", "origin"):
            if name in request.headers:
                headers[name] = request.headers[name]
        client = httpx.AsyncClient(transport=transport, trust_env=False,
                                  follow_redirects=False, timeout=120)
        try:
            upstream = await client.send(client.build_request(
                request.method, destination + "/api/ar-fast/" + path,
                params=request.query_params, content=bytes(body), headers=headers), stream=True)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            await client.aclose()
            raise HTTPException(503, "本机核销服务未连接，本次请求尚未发出。") from None
        except httpx.HTTPError:
            await client.aclose()
            raise HTTPException(502, "核销服务连接中断，请查询原任务状态，不要重复提交。") from None
        response_headers = {name: value for name, value in upstream.headers.items()
                            if name.lower() in {"content-type", "content-encoding", "content-disposition", "content-length",
                                                "x-content-sha256", "cache-control"}}
        background = BackgroundTasks()
        background.add_task(upstream.aclose)
        background.add_task(client.aclose)
        return StreamingResponse(upstream.aiter_raw(), status_code=upstream.status_code,
                                 headers=response_headers, background=background)
