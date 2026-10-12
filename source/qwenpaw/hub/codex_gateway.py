# -*- coding: utf-8 -*-
"""Assigned Codex inference with administrator-owned OAuth credentials."""

from __future__ import annotations

import asyncio
import hmac
import json
from collections import defaultdict

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from .models import RuntimeState
from .resource_assignments import managed_id


class CodexGateway:
    def __init__(self, resources):
        self.resources = resources
        self.locks = defaultdict(asyncio.Lock)

    def authorize(self, runtime_id, agent_id, authorization):
        service = self.resources.service
        try:
            record = service.get(runtime_id)
        except KeyError as exc:
            raise HTTPException(403, "运行环境未授权") from exc
        expected = self.resources.vault.get_runtime_secret(
            tenant_id=record.tenant_id,
            runtime_id=runtime_id,
            name="QWENPAW_RUNTIME_INTERNAL_TOKEN",
        )
        if not expected or not hmac.compare_digest(
            authorization, "Bearer " + expected
        ):
            raise HTTPException(403, "运行环境未授权")
        user = self.resources.auth.get_user(record.owner_user_id)
        if user is None or user.disabled or user.is_admin:
            raise HTTPException(403, "用户不可用")
        catalog = self.resources.store.catalog()
        value = self.resources.store.get(user.user_id)
        item = next(
            (
                catalog["agents"].get(key)
                for key in value["agents"]
                if managed_id(key) == agent_id
            ),
            None,
        )
        if not item or not item["available"] or item["backend"] != "codex":
            raise HTTPException(403, "该智能体未分配或已撤销")
        return user, item

    async def authorization(self, item):
        source = item["_record"]
        async with self.locks[source.runtime_id]:
            source = self.resources.service.get(source.runtime_id)
            if source.state is not RuntimeState.RUNNING:
                source = await self.resources.service.execute(
                    "start", source.runtime_id
                )
            token = self.resources.vault.get_runtime_secret(
                tenant_id=source.tenant_id,
                runtime_id=source.runtime_id,
                name="QWENPAW_RUNTIME_INTERNAL_TOKEN",
            )
            async with httpx.AsyncClient(timeout=40) as client:
                response = await client.get(
                    f"http://127.0.0.1:{source.port}/api/harnesses/codex/shared-authorization",
                    headers={
                        "X-QwenPaw-Runtime-Token": token or "",
                        "X-Agent-Id": item["agent_id"],
                    },
                )
            if response.status_code != 200:
                raise HTTPException(
                    409, "管理员 Codex 授权不可用，请管理员重新登录"
                )
            data = response.json()
            if not data.get("access_token") or not data.get("account_id"):
                raise HTTPException(409, "管理员 Codex 授权不完整")
            return data

    def install(self, app):
        @app.post(
            "/api/hub/internal/codex/{runtime_id}/{agent_id}/{endpoint:path}"
        )
        async def inference(
            runtime_id: str, agent_id: str, endpoint: str, request: Request
        ):
            if endpoint not in {"responses", "responses/compact"}:
                raise HTTPException(404, "接口不存在")
            user, item = self.authorize(
                runtime_id, agent_id, request.headers.get("authorization", "")
            )
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 32 * 1024 * 1024:
                    raise HTTPException(413, "请求过大")
            try:
                payload = json.loads(body)
                if not isinstance(payload, dict):
                    raise ValueError()
            except (ValueError, UnicodeDecodeError) as exc:
                raise HTTPException(400, "请求格式无效") from exc
            model = item["_profile"].get("backend_settings", {}).get("model")
            if model:
                payload["model"] = model
            self.resources.begin_request(user)
            client = httpx.AsyncClient(timeout=httpx.Timeout(600, connect=30))
            upstream = None
            try:
                auth = await self.authorization(item)
                # Recheck assignment after awaiting authorization/startup.
                self.authorize(
                    runtime_id,
                    agent_id,
                    request.headers.get("authorization", ""),
                )
                headers = {
                    "Authorization": "Bearer " + auth["access_token"],
                    "ChatGPT-Account-Id": auth["account_id"],
                    "Content-Type": "application/json",
                    "Accept": request.headers.get(
                        "accept", "text/event-stream"
                    ),
                    "originator": "codex_cli_rs",
                }
                for name in (
                    "session_id",
                    "conversation_id",
                    "x-codex-turn-metadata",
                    "x-codex-turn-state",
                    "openai-beta",
                ):
                    if name in request.headers:
                        headers[name] = request.headers[name]
                upstream = await client.send(
                    client.build_request(
                        "POST",
                        "https://chatgpt.com/backend-api/codex/" + endpoint,
                        headers=headers,
                        json=payload,
                    ),
                    stream=True,
                )
            except BaseException as exc:
                try:
                    if upstream is not None:
                        await upstream.aclose()
                    await client.aclose()
                finally:
                    self.resources.end_request(user)
                if isinstance(exc, httpx.HTTPError):
                    raise HTTPException(502, "无法连接 ChatGPT 服务，请管理员检查网络出口") from exc
                raise

            async def stream():
                try:
                    async for chunk in upstream.aiter_bytes():
                        yield chunk
                finally:
                    await self.resources.close_response(user, upstream, client)

            headers = {
                key: value
                for key, value in upstream.headers.items()
                if key.lower()
                in {"content-type", "x-request-id", "x-codex-turn-state"}
            }
            headers["Cache-Control"] = "no-store"
            return StreamingResponse(
                stream(), status_code=upstream.status_code, headers=headers
            )
