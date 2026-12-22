# -*- coding: utf-8 -*-
"""Resource assignment API and idle-only runtime synchronization."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import replace

import httpx
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .resource_assignments import (
    AssignmentError,
    ResourceAssignments,
    read_json,
)
from .models import RuntimeState


class AssignmentBody(BaseModel):
    agents: list[str] = Field(max_length=200)
    skills: list[str] = Field(max_length=200)
    revision: int = Field(ge=0)


class ResourceController:
    def __init__(self, service, auth, vault):
        self.service = service
        self.auth = auth
        self.vault = vault
        self.store = ResourceAssignments(service, auth)
        self.locks = defaultdict(asyncio.Lock)
        self.changing = set()
        self.inflight = defaultdict(int)
        service.before_start = self.prepare_before_start

    def begin_request(self, user):
        if user.user_id in self.changing:
            raise HTTPException(409, "管理员正在更新配置，请稍后重试")
        self.inflight[user.user_id] += 1

    def end_request(self, user):
        self.inflight[user.user_id] = max(0, self.inflight[user.user_id] - 1)

    async def close_response(self, user, upstream, client):
        try:
            try:
                if upstream is not None:
                    await upstream.aclose()
            finally:
                await client.aclose()
        finally:
            self.end_request(user)

    def effective(self, value, catalog):
        return {
            **value,
            "agents": [
                key
                for key in value["agents"]
                if key in catalog["agents"]
                and catalog["agents"][key]["available"]
            ],
            "skills": [
                key for key in value["skills"] if key in catalog["skills"]
            ],
        }

    def prepare_before_start(self, record):
        user = self.auth.get_user(record.owner_user_id)
        if user is None:
            raise AssignmentError("运行环境没有有效用户")
        if user.is_admin:
            from .shared_skills import needs_sync, synchronize, SharedSkillSyncBusy

            pool = self.service.root_dir / "shared_skill_pool"
            if needs_sync(record.working_dir, pool):
                if record.state in {
                    RuntimeState.RUNNING,
                    RuntimeState.STARTING,
                }:
                    raise AssignmentError(
                        "共享技能待更新，请在空闲时重启运行环境"
                    )
                synchronize(record.working_dir, pool)
            return
        catalog = self.store.catalog()
        value = self.effective(self.store.get(user.user_id), catalog)
        if self.store.needs_projection(record, value, catalog):
            if record.state in {RuntimeState.RUNNING, RuntimeState.STARTING}:
                raise AssignmentError("资源未同步，请先安全停止运行环境")
            self.store.project(record, value, catalog)

    def project_stopped(self, record, value, catalog):
        def synchronize(current):
            if not self.store.needs_projection(current, value, catalog):
                return
            if current.state in {RuntimeState.RUNNING, RuntimeState.STARTING}:
                raise AssignmentError("运行环境已启动，请稍后重新分配")
            self.store.project(current, value, catalog)

        return self.service.synchronize_stopped_runtime(
            record.runtime_id, synchronize
        )

    async def assert_idle(self, record):
        if self.inflight[record.owner_user_id]:
            raise HTTPException(409, "用户请求仍在执行，请稍后保存分配")
        if self.service.active_operation(record.runtime_id):
            raise HTTPException(409, "用户运行环境正在切换，请稍后重试")
        if record.state is not RuntimeState.RUNNING:
            return
        token = self.vault.get_runtime_secret(
            tenant_id=record.tenant_id,
            runtime_id=record.runtime_id,
            name="QWENPAW_RUNTIME_INTERNAL_TOKEN",
        )
        config = await run_in_threadpool(
            read_json, record.working_dir / "config.json"
        )
        async with httpx.AsyncClient(timeout=15) as client:
            for aid, ref in (
                config.get("agents", {}).get("profiles", {}).items()
            ):
                # Disabled agents also report runtime-wide background imports.
                try:
                    response = await client.get(
                        f"http://127.0.0.1:{record.port}/api/agents/{aid}/agent-status",
                        headers={"X-QwenPaw-Runtime-Token": token or ""},
                    )
                    response.raise_for_status()
                    status = response.json()
                except (httpx.HTTPError, ValueError) as exc:
                    raise HTTPException(
                        409, "无法确认用户是否正在执行任务，本次未切换配置"
                    ) from exc
                if (
                    status.get("running_task_count", 0)
                    or status.get("running_tool_call_count", 0)
                    or status.get("pending_skill_install_count", 0)
                    or status.get("status") == "running"
                ):
                    raise HTTPException(
                        409, "用户正在执行任务，请任务结束后再保存分配"
                    )

    async def prepare(self, user, record):
        if hasattr(self, "finance"):
            record = await self.finance.prepare(user, record)
        if user.is_admin:
            from .shared_skills import needs_sync, synchronize, SharedSkillSyncBusy

            pool = self.service.root_dir / "shared_skill_pool"
            async with self.locks[user.user_id]:
                if not await run_in_threadpool(
                    needs_sync, record.working_dir, pool
                ):
                    return record
                try:
                    await self.assert_idle(record)
                except HTTPException as exc:
                    if exc.status_code == 409:
                        return record
                    raise
                running = record.state is RuntimeState.RUNNING
                prior_desired_state = record.desired_state
                if running:
                    record = await self.service.execute(
                        "stop", record.runtime_id
                    )

                def update_stopped(current):
                    if current.state in {
                        RuntimeState.RUNNING,
                        RuntimeState.STARTING,
                    }:
                        raise AssignmentError(
                            "运行环境已启动，本次未更新共享技能"
                        )
                    synchronize(current.working_dir, pool)

                try:
                    await run_in_threadpool(
                        self.service.synchronize_stopped_runtime,
                        record.runtime_id,
                        update_stopped,
                    )
                except (SharedSkillSyncBusy, OSError) as exc:
                    # Retain startup intent; a failed refresh is not an admin stop.
                    if running:
                        current = self.service.get(record.runtime_id)
                        self.service.registry.save(replace(
                            current, desired_state=prior_desired_state,
                            state=RuntimeState.FAILED, last_error=str(exc),
                        ))
                    raise HTTPException(
                        503, "技能同步暂未完成，请稍后重试；本次消息尚未提交模型"
                    ) from exc
                if running:
                    record = await self.service.execute(
                        "start", record.runtime_id
                    )
                return record
        async with self.locks[user.user_id]:
            catalog = await run_in_threadpool(self.store.catalog)
            value = self.effective(
                await run_in_threadpool(self.store.get, user.user_id), catalog
            )
            if not await run_in_threadpool(
                self.store.needs_projection, record, value, catalog
            ):
                return record
            self.changing.add(user.user_id)
            try:
                try:
                    await self.assert_idle(record)
                except HTTPException as exc:
                    if (
                        exc.status_code == 409
                        and record.state is RuntimeState.RUNNING
                    ):
                        # Keep stop, polling and stream reconnection available.
                        # Apply changed source content at the next idle boundary.
                        return record
                    raise
                running = record.state is RuntimeState.RUNNING
                if running:
                    record = await self.service.execute(
                        "stop", record.runtime_id
                    )
                record = await run_in_threadpool(
                    self.project_stopped, record, value, catalog
                )
                if running:
                    record = await self.service.execute(
                        "start", record.runtime_id
                    )
                return record
            finally:
                self.changing.discard(user.user_id)

    def install(
        self, app, require_user, require_admin, personal_runtime, record_audit
    ):
        from .token_cost import install_token_usage_routes

        install_token_usage_routes(
            app,
            require_user,
            self.service.registry,
            self.auth,
            self.service.root_dir / "official-pricing",
        )

        @app.get("/api/hub/me/resources")
        async def my_resources(user=Depends(require_user)):
            return {
                "managed": not user.is_admin,
                "agents": (
                    self.store.summaries(user.user_id)
                    if not user.is_admin
                    else []
                ),
                "skills": (
                    self.store.get(user.user_id)["skills"]
                    if not user.is_admin
                    else []
                ),
            }

        @app.get("/api/hub/admin/users/{user_id}/resources")
        async def user_resources(user_id: str, admin=Depends(require_admin)):
            target = self.auth.get_user(user_id)
            if target is None:
                raise HTTPException(404, "用户不存在")
            return {
                "user_id": user_id,
                "administrator": target.is_admin,
                "assignment": self.store.get(user_id),
                "catalog": await run_in_threadpool(self.store.public_catalog),
            }

        @app.put("/api/hub/admin/users/{user_id}/resources")
        async def update_resources(
            user_id: str, body: AssignmentBody, admin=Depends(require_admin)
        ):
            target = self.auth.get_user(user_id)
            if target is None:
                raise HTTPException(404, "用户不存在")
            if target.is_admin:
                raise HTTPException(409, "管理员直接管理自己的资源，无需分配")
            record = await personal_runtime(target)
            async with self.locks[user_id]:
                self.changing.add(user_id)
                try:
                    catalog = await run_in_threadpool(self.store.catalog)
                    value = body.model_dump()
                    await run_in_threadpool(
                        self.store.validate, value, catalog
                    )
                    await self.assert_idle(record)
                    value = await run_in_threadpool(
                        self.store.save,
                        user_id,
                        value,
                        body.revision,
                        admin.user_id,
                    )
                    running = record.state is RuntimeState.RUNNING
                    if running:
                        record = await self.service.execute(
                            "stop", record.runtime_id
                        )
                    record = await run_in_threadpool(
                        self.project_stopped, record, value, catalog
                    )
                    if running:
                        await self.service.execute("start", record.runtime_id)
                    await record_audit(
                        admin,
                        "resources.assign",
                        "user",
                        user_id,
                        {
                            "agents": len(value["agents"]),
                            "skills": len(value["skills"]),
                            "revision": value["revision"],
                        },
                    )
                    return {"assignment": value, "applied": True}
                except AssignmentError as exc:
                    raise HTTPException(409, str(exc)) from exc
                finally:
                    self.changing.discard(user_id)
