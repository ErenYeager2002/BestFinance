"""Stream a console attachment to the authenticated Hub's append-only store."""
import hashlib
import os
from urllib.parse import quote

import anyio
import httpx

from ..utils.http import is_loopback_url


async def publish_delivery(path):
    endpoint = os.environ.get("QWENPAW_HUB_ENDPOINT", "").rstrip("/")
    token = os.environ.get("QWENPAW_RUNTIME_INTERNAL_TOKEN", "")
    runtime_id = os.environ.get("QWENPAW_HUB_RUNTIME_ID", "")
    if not runtime_id or not token or not is_loopback_url(endpoint):
        raise ValueError("附件归档服务连接不可用")
    fingerprint = hashlib.sha256()

    async def content():
        async with await anyio.open_file(path, "rb") as file:
            before = os.fstat(file.wrapped.fileno())
            while block := await file.read(1024 * 1024):
                fingerprint.update(block)
                yield block
            after = os.fstat(file.wrapped.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("交付期间文件发生变更，请重新交付")

    try:
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False,
                timeout=httpx.Timeout(180, connect=10)) as client:
            response = await client.post(
                endpoint + "/internal/deliveries/" + quote(runtime_id, safe=""),
                headers={"Authorization": "Bearer " + token},
                params={"name": path.name}, content=content())
            if response.status_code == 422:
                raise ValueError("文件结构校验未通过")
            if response.status_code == 413:
                raise ValueError("附件超过平台文件传输上限")
            response.raise_for_status()
            receipt = response.json()
    except httpx.HTTPError:
        raise ValueError("附件归档失败，未确认交付，请重试") from None
    digest = fingerprint.hexdigest()
    if not isinstance(receipt, dict) or receipt.get("sha256") != digest or receipt.get("name") != path.name:
        raise ValueError("附件归档回执不匹配")
    return "file:///__bestfinance_delivered__/" + digest + "/" + quote(path.name, safe="")
