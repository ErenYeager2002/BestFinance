"""Administrator deletion of one identity and its private workspaces."""

from collections import defaultdict
from urllib.parse import quote
import shutil
import json

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from .database import connect_hub_database
from .finance_gateway import _assertion
from .models import RuntimeStartPolicy, RuntimeState


class DeleteUserBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64)


class UserDeletionCoordinator:
    def __init__(self, service, auth, vault, transport=None):
        self.service = service
        self.auth = auth
        self.vault = vault
        self.transport = transport
        self.blocked = set()
        self.inflight = defaultdict(int)

    def begin_request(self, user_id):
        if user_id in self.blocked:
            raise HTTPException(409, "管理员正在删除该账号，请稍后重试。")
        self.inflight[user_id] += 1

    def end_request(self, user_id):
        self.inflight[user_id] -= 1
        if not self.inflight[user_id]:
            self.inflight.pop(user_id, None)

    def retained_storage(self, user_id):
        entries = []
        base = self.service.root_dir / "runtimes"
        for marker in base.glob("*/.retained-owner.json"):
            if marker.is_symlink() or marker.parent.is_symlink():
                raise ValueError("个人运行目录存在不安全的归属记录。")
            value = json.loads(marker.read_text(encoding="utf-8"))
            if not isinstance(value, dict) or not isinstance(
                value.get("tenant_id"), str
            ):
                raise ValueError("个人运行目录归属记录不完整。")
            if value.get("owner_user_id") == user_id:
                entries.append((marker.parent.name, value["tenant_id"]))
        return entries

    def runtime_roots(self, user_id, records):
        base = self.service.root_dir / "runtimes"
        if base.is_symlink() or base.resolve() != base:
            raise ValueError("个人运行目录不安全，未删除。")
        paths = {base / ("personal-" + user_id[:24])}
        paths.update(base / name for name, _ in self.retained_storage(user_id))
        for record in records:
            path = base / record.runtime_id
            expected = (
                path / "working",
                path / "secrets",
                path / "backups",
                path / "logs/app.log",
            )
            actual = (
                record.working_dir,
                record.secret_dir,
                record.backup_dir,
                record.log_file,
            )
            if actual != expected or path.parent != base:
                raise ValueError("个人运行目录与用户归属不一致，未删除。")
            paths.add(path)
        for path in paths:
            if path.is_symlink() or path.resolve() != path:
                raise ValueError("个人运行目录包含不安全的链接，未删除。")
        with connect_hub_database(self.service.registry.database_path) as db:
            for path in paths:
                if db.execute(
                    "SELECT 1 FROM runtimes WHERE runtime_id = ? "
                    "AND owner_user_id != ?",
                    (path.name, user_id),
                ).fetchone():
                    raise ValueError("个人运行目录属于其他用户，未删除。")
            tenants = {record.tenant_id for record in records}
            tenants.update(
                tenant for _, tenant in self.retained_storage(user_id)
            )
            for tenant in tenants:
                if db.execute(
                    "SELECT 1 FROM runtimes WHERE tenant_id = ? "
                    "AND owner_user_id != ?",
                    (tenant, user_id),
                ).fetchone():
                    raise ValueError(
                        "该用户的运行租户与其他用户共享，未删除。"
                    )
        return sorted(paths)

    async def check_runtimes(self, records):
        for record in records:
            if self.service.active_operation(record.runtime_id):
                raise HTTPException(
                    409, "该用户的运行环境正在更新，请等待完成。"
                )
            if record.state is RuntimeState.STARTING:
                raise HTTPException(
                    409, "该用户的运行环境正在启动，请等待完成。"
                )
            if record.state is not RuntimeState.RUNNING:
                continue
            if record.host not in {"127.0.0.1", "::1", "localhost"}:
                raise HTTPException(409, "无法安全核实该用户的运行环境。")
            credentials = self.service.credential_provider(record)
            token = credentials.get("QWENPAW_RUNTIME_INTERNAL_TOKEN", "")
            headers = {"X-QwenPaw-Runtime-Token": token}
            base = f"http://{record.host}:{record.port}"
            async with httpx.AsyncClient(
                transport=self.transport,
                trust_env=False,
                timeout=10,
            ) as client:
                response = await client.get(
                    base + "/api/agents", headers=headers
                )
                if response.status_code != 200:
                    raise HTTPException(
                        409, "无法核实该用户的智能体状态，请稍后重试。"
                    )
                payload = response.json()
                agents = (
                    payload.get("agents")
                    if isinstance(payload, dict)
                    else None
                )
                if not isinstance(agents, list):
                    raise HTTPException(
                        409, "智能体状态返回不完整，未删除用户。"
                    )
                for agent in agents:
                    if (
                        not isinstance(agent, dict)
                        or not isinstance(agent.get("id"), str)
                        or not agent["id"]
                    ):
                        raise HTTPException(
                            409, "智能体状态返回不完整，未删除用户。"
                        )
                    response = await client.get(
                        base
                        + "/api/agents/"
                        + quote(agent["id"], safe="")
                        + "/agent-status",
                        headers=headers,
                    )
                    if response.status_code != 200:
                        raise HTTPException(
                            409, "无法核实该用户的聊天任务，请稍后重试。"
                        )
                    status = response.json()
                    if not isinstance(status, dict) or any(
                        type(status.get(key)) is not int or status[key] < 0
                        for key in (
                            "running_task_count",
                            "running_tool_call_count",
                        )
                    ):
                        raise HTTPException(
                            409, "聊天任务状态返回不完整，未删除用户。"
                        )
                    if (
                        status.get("status") not in {"idle", "disabled"}
                        or status["running_task_count"]
                        or status["running_tool_call_count"]
                    ):
                        raise HTTPException(
                            409,
                            "该用户还有运行中的聊天或后台工具任务，请先停止任务。",
                        )

    async def finance(self, method, user_id, admin):
        key_path = self.service.root_dir / "secrets/finance-engine.key"
        if not key_path.is_file() or key_path.is_symlink():
            raise HTTPException(503, "核销服务清理通道尚未配置，未删除用户。")
        key = key_path.read_bytes()
        if len(key) < 32:
            raise HTTPException(503, "核销服务清理通道配置不正确。")
        path = f"/api/ar-fast/administration/hub-users/{user_id}"
        if method == "GET":
            path += "/deletion-check"
        async with httpx.AsyncClient(
            transport=self.transport,
            trust_env=False,
            timeout=60,
        ) as client:
            response = await client.request(
                method,
                "http://127.0.0.1:18019" + path,
                headers={"Authorization": "Bearer " + _assertion(admin, key)},
            )
        if response.status_code != 200:
            detail = "核销材料清理未完成，请核实服务状态后重试。"
            if response.status_code == 409:
                detail = response.json().get("detail", detail)
            raise HTTPException(
                409 if response.status_code == 409 else 503,
                detail,
            )
        value = response.json()
        expected = "ready" if method == "GET" else "deleted"
        if value.get(expected) is not True:
            raise HTTPException(503, "核销服务未确认清理结果，不能完成删除。")

    async def delete(self, user_id, username, admin):
        target = await run_in_threadpool(
            self.auth.check_user_deletion,
            user_id,
            actor_user_id=admin.user_id,
            username=username,
        )
        if user_id in self.blocked or self.inflight.get(user_id, 0):
            raise HTTPException(409, "该用户还有正在处理的请求，请稍后重试。")
        self.blocked.add(user_id)
        frozen = bool(target.metadata.get("deletion_pending"))
        try:
            records = await run_in_threadpool(self.service.list, user_id)
            paths = self.runtime_roots(user_id, records)
            retained = self.retained_storage(user_id)
            await self.check_runtimes(records)
            await self.finance("GET", user_id, admin)
            await run_in_threadpool(
                self.auth.begin_user_deletion,
                user_id,
                actor_user_id=admin.user_id,
                username=username,
            )
            frozen = True
            for record in records:
                await self.service.execute(
                    "stop",
                    record.runtime_id,
                    start_policy=RuntimeStartPolicy.ADMIN_ONLY,
                )
                observed = await run_in_threadpool(
                    self.service.status,
                    record.runtime_id,
                )
                if (
                    observed.state
                    not in {
                        RuntimeState.STOPPED,
                        RuntimeState.CREATED,
                    }
                    or observed.pid is not None
                ):
                    raise HTTPException(
                        409, "个人运行环境尚未停止，不能清理文件。"
                    )
            await self.finance("DELETE", user_id, admin)
            self.runtime_roots(user_id, records)
            for path in paths:
                if path.exists():
                    await run_in_threadpool(shutil.rmtree, path)
            await run_in_threadpool(
                self.auth.delete_user,
                user_id,
                actor_user_id=admin.user_id,
                username=username,
                retained_runtimes=retained,
            )
            for tenant_id in {
                "personal-" + user_id,
                *(r.tenant_id for r in records),
                *(tenant for _, tenant in retained),
            }:
                self.vault.clear_tenant_cache(tenant_id)
        except HTTPException as exc:
            if frozen:
                exc.detail = (
                    "删除尚未完成，账号已停用；处理以下问题后重试删除："
                    + str(exc.detail)
                )
            raise
        except (OSError, httpx.HTTPError, ValueError) as exc:
            detail = "删除未完成，请核实运行环境和核销服务后重试。"
            if frozen:
                detail = "个人数据清理未完成，账号已停用，请重试删除。"
            elif isinstance(exc, ValueError):
                detail = str(exc)
            raise HTTPException(503 if frozen else 409, detail) from exc
        finally:
            self.blocked.discard(user_id)
