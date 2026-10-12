"""Native operator API adapted from finance-ar-fast 0.1.2; no legacy login or network hop."""
import asyncio
from contextlib import contextmanager
import hashlib
import json
import sqlite3
import tempfile
import re
from datetime import date, datetime
from pathlib import Path
import os
from urllib.parse import quote
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, HTTPException, Request, File, Form, UploadFile, Query
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field

from types import SimpleNamespace
from .identity import current_user

SKILL_ID = "ar-hexiao-daily-lab"

def gateway_url(path):
    return "http://financial-core/api" + path



class FinanceConnectError(HTTPException):
    """Connection establishment failed before any HTTP request was sent."""
    def __init__(self):
        super().__init__(503, "核销服务未连接，请检查连接后重新提交；本次请求尚未发出。")


def resource_id(value):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise HTTPException(422, "资源标识不正确。")
    return value


class StartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    reconciliation_dates: list[date] = Field(min_length=1, max_length=31)
    expected_material_set_id: str | None
    files: dict[str, list[str]]
    rerun_successful_dates: bool = False


class SupplementBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reconciliation_date: date
    ar_ids: list[str] = Field(default_factory=list, max_length=50)
    so_ids: list[str] = Field(default_factory=list, max_length=50)


class ResolveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: str = Field(min_length=1, max_length=128)


class RecoveryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    failed_action_id: str = Field(min_length=1, max_length=128)
    checkpoint_fingerprint: str = Field(min_length=1, max_length=256)


class AbandonBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checkpoint_fingerprint: str = Field(min_length=1, max_length=256)


class FinanceService:
    def __init__(self, directory, transport=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.transport = transport
        self.lock = asyncio.Lock()
        self.journal_path = self.directory / "submissions.sqlite3"
        with self.journal() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS submissions
                (request_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, digest TEXT NOT NULL,
                 state TEXT NOT NULL, batch_id TEXT, message TEXT, created_at TEXT NOT NULL, payload TEXT NOT NULL)""")
        self.journal_path.chmod(0o600)

    @contextmanager
    def journal(self):
        db = sqlite3.connect(self.journal_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    async def credentials(self):
        user = current_user()
        return SimpleNamespace(public={"user_id": user.user_id, "username": user.username},
                               secrets={"cookies": "{}"})

    async def call(self, method, path, *, record=None, anonymous=False, **kwargs):
        if record is None and not anonymous:
            record = await self.credentials()
        cookies = json.loads(record.secrets["cookies"]) if record else {}
        async with httpx.AsyncClient(transport=self.transport, timeout=60,
                                    trust_env=False, follow_redirects=False, cookies=cookies) as client:
            try:
                response = await client.request(method, gateway_url(path), **kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                raise FinanceConnectError() from None
            except httpx.HTTPError:
                raise HTTPException(502, "无法连接财务执行服务；未自动重试，请刷新任务列表核对状态。") from None
        if response.status_code >= 300:
            try:
                detail = response.json().get("detail", "财务服务请求失败。")
            except (ValueError, AttributeError):
                detail = "财务服务请求失败。"
            raise HTTPException(response.status_code if response.status_code >= 400 else 502, detail)
        return response

    async def account(self):
        user = current_user()
        return await self.credentials(), {"user_id": user.user_id, "username": user.username,
            "display_name": user.display_name, "role": user.role, "auth_provider": "bestfinance"}

    async def batch(self, batch_id, record):
        resource_id(batch_id)
        value = (await self.call("GET", f"/workflow-batches/{batch_id}", record=record)).json()
        if value.get("owner_id") != record.public["user_id"] or value.get("skill_id") != SKILL_ID:
            raise HTTPException(404, "找不到当前账号的极速版批次。")
        return value

    async def workflow(self, workflow_id, record):
        resource_id(workflow_id)
        value = (await self.call("GET", f"/workflows/{workflow_id}", record=record)).json()
        if value.get("owner_id") != record.public["user_id"] or value.get("skill_id") != SKILL_ID:
            raise HTTPException(404, "找不到当前账号的极速版日期任务。")
        return value

    async def download(self, batch_id, file_id):
        resource_id(file_id)
        record, _ = await self.account()
        batch = await self.batch(batch_id, record)
        ids = {item.get("file_id") for workflow in batch.get("workflows", []) for item in workflow.get("artifacts", [])}
        if file_id not in ids:
            raise HTTPException(404, "该文件不属于当前账号的批次产出。")
        info = (await self.call("GET", f"/files/{file_id}", record=record)).json()
        if info.get("skill_id") != SKILL_ID or not re.fullmatch("[0-9a-f]{64}", info.get("sha256", "")):
            raise HTTPException(409, "结果文件元数据不完整。")
        expected_size = info.get("size_bytes")
        if not isinstance(expected_size, int) or not 0 <= expected_size <= 2 * 1024 ** 3:
            raise HTTPException(409, "结果文件大小不正确。")
        temporary = tempfile.TemporaryFile(dir=self.directory)
        try:
            digest, size = hashlib.sha256(), 0
            async with httpx.AsyncClient(transport=self.transport, timeout=120, trust_env=False,
                    follow_redirects=False, cookies=json.loads(record.secrets["cookies"])) as client:
                async with client.stream("GET", gateway_url(f"/files/{file_id}/download")) as response:
                    if response.status_code != 200:
                        raise HTTPException(response.status_code if response.status_code >= 400 else 502,
                                            "文件下载失败，文件可能已被后续成功任务替换。")
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > expected_size:
                            raise HTTPException(409, "下载文件大小与登记不一致。")
                        digest.update(chunk)
                        temporary.write(chunk)
            if size != expected_size or digest.hexdigest() != info["sha256"]:
                raise HTTPException(409, "下载文件校验失败，未交付损坏或不一致的文件。")
            temporary.seek(0)
        except BaseException:
            temporary.close()
            raise
        def chunks():
            while chunk := temporary.read(64 * 1024):
                yield chunk
        name = str(info.get("name", "result.xlsx"))
        return StreamingResponse(chunks(), media_type=info.get("content_type", "application/octet-stream"),
            headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe=""),
                     "Content-Length": str(size), "X-Content-SHA256": info["sha256"], "Cache-Control": "no-store"},
            background=BackgroundTask(temporary.close))

    async def start(self, body):
        async with self.lock:
            record, _ = await self.account()
            dates = sorted(set(body.reconciliation_dates))
            today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
            if dates[-1] > today or (dates[-1] - dates[0]).days > 30:
                raise HTTPException(422, "核销日期不能晚于今天，跨度不能超过 31 天。")
            roles = {"profit_loss_ledgers", "receipt_flow_table"}
            if set(body.files) != roles or len(body.files["receipt_flow_table"]) != 1 or not body.files["profit_loss_ledgers"]:
                raise HTTPException(422, "至少选择一份盈亏表和唯一一份到账流转表。")
            if any(not value or len(value) > 128 or not all(c.isalnum() or c in "-_" for c in value)
                   for entries in body.files.values() for value in entries):
                raise HTTPException(422, "材料文件标识不正确。")
            payload = {"skill_id": SKILL_ID, "execution_mode": "workflow",
                "reconciliation_dates": [item.isoformat() for item in dates],
                "expected_material_set_id": body.expected_material_set_id or "",
                "files": body.files, "replace_roles": sorted(roles),
                "rerun_successful_dates": body.rerun_successful_dates,
                "rerun_reason": "BestFinance 用户在创建任务页明确选择重新核销所选成功日期" if body.rerun_successful_dates else ""}
            digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            request_id = str(body.request_id)
            user_id = record.public["user_id"]
            with self.journal() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM submissions WHERE request_id=?", (request_id,)).fetchone()
                if row:
                    if row["user_id"] != user_id or row["digest"] != digest:
                        raise HTTPException(409, "此提交编号已用于其他账号或材料，不允许重用。")
                    if row["state"] != "started":
                        raise HTTPException(409, row["message"] or "上次启动状态待核实，请刷新任务列表，不能自动重提。")
                    batch_id = row["batch_id"]
                else:
                    unresolved = db.execute("SELECT 1 FROM submissions WHERE user_id=? AND state IN ('pending','uncertain')",
                                            (user_id,)).fetchone()
                    if unresolved:
                        raise HTTPException(409, "存在启动状态待核实的提交，请先在任务列表核实，不要重复启动。")
                    db.execute("INSERT INTO submissions VALUES (?,?,?,'pending',NULL,NULL,?,?)",
                               (request_id, user_id, digest, datetime.now(ZoneInfo("UTC")).isoformat(), json.dumps(payload)))
                    batch_id = None
            if batch_id:
                return await self.batch(batch_id, record)
            try:
                value = (await self.call("POST", "/workflow-batches/start", record=record, json=payload)).json()
                if value.get("owner_id") != user_id or value.get("skill_id") != SKILL_ID or not value.get("id"):
                    raise HTTPException(502, "任务响应不完整；请刷新任务列表核实，不能重新启动。")
            except HTTPException as exc:
                definitive = isinstance(exc, FinanceConnectError) or (400 <= exc.status_code < 500 and exc.status_code not in {408, 429})
                with self.journal() as db:
                    db.execute("UPDATE submissions SET state=?,message=? WHERE request_id=?",
                               ("rejected" if definitive else "uncertain", str(exc.detail), request_id))
                raise
            except (ValueError, TypeError, AttributeError):
                with self.journal() as db:
                    db.execute("UPDATE submissions SET state='uncertain',message=? WHERE request_id=?",
                               ("任务响应无法解析，请刷新任务列表核实。", request_id))
                raise HTTPException(502, "任务响应无法解析，请刷新任务列表核实。") from None
            with self.journal() as db:
                db.execute("UPDATE submissions SET state='started',batch_id=? WHERE request_id=?", (value["id"], request_id))
            return value


def build_router(directory, *, transport=None):
    service = FinanceService(directory, transport)

    async def guard(request: Request):
        origin = request.headers.get("origin")
        if origin and origin not in set(os.environ.get("BESTFINANCE_TRUSTED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(",")):
            raise HTTPException(403, "不允许的页面来源。")

    from fastapi import Depends
    router = APIRouter(dependencies=[Depends(guard)])

    @router.get("/connection")
    async def connection():
        try:
            _, user = await service.account()
        except HTTPException as exc:
            if exc.status_code == 401:
                return {"connected": False, "message": str(exc.detail)}
            raise
        return {"connected": True, "mode": "native", "user": user,
                "data_migrated": os.environ.get("BESTFINANCE_AR_DATA_MIGRATED") == "true"}

    @router.get("/materials")
    async def materials(candidate_page: int = Query(1, ge=1)):
        record, _ = await service.account()
        return (await service.call("GET", "/workflows/reusable-files", record=record,
            params={"skill_id": SKILL_ID, "candidate_page": candidate_page})).json()

    @router.post("/uploads")
    async def upload(upload: UploadFile = File(...), role: str = Form(...)):
        if role not in {"profit_loss_ledgers", "receipt_flow_table"}:
            raise HTTPException(422, "材料类别不正确。")
        if Path(upload.filename or "").suffix.lower() not in {".xlsx", ".xlsm", ".xls"}:
            raise HTTPException(422, "请上传 Excel 工作簿。")
        if upload.size is None or upload.size > 100 * 1024 ** 2:
            raise HTTPException(413, "材料文件不能超过原平台的 100 MB 限制。")
        record, _ = await service.account()
        value = (await service.call("POST", "/files", record=record,
            data={"skill_id": SKILL_ID, "role": role},
            files={"upload": (upload.filename, upload.file, upload.content_type or "application/octet-stream")})).json()
        value.pop("download_url", None)
        return value

    @router.delete("/materials/{file_id}")
    async def remove_material(file_id: str):
        resource_id(file_id)
        record, _ = await service.account()
        return (await service.call("DELETE", "/workflows/reusable-files", record=record,
            params={"skill_id": SKILL_ID, "file_id": file_id})).json()

    @router.get("/material-state")
    async def material_state():
        record, _ = await service.account()
        return (await service.call("GET", "/workflows/material-edit-state", record=record,
            params={"skill_id": SKILL_ID})).json()

    @router.get("/material-versions")
    async def material_versions():
        return (await service.call("GET", "/workflows/material-sets", params={"skill_id": SKILL_ID})).json()

    @router.post("/material-versions/{version_id}/restore")
    async def restore_material(version_id: str):
        resource_id(version_id)
        async with service.lock:
            return (await service.call("POST", f"/workflows/material-sets/{version_id}/restore",
                                       params={"skill_id": SKILL_ID})).json()

    @router.post("/batches")
    async def start_batch(body: StartBody):
        return await service.start(body)

    @router.get("/batches")
    async def batches(limit: int = 20, offset: int = 0):
        record, _ = await service.account()
        size = min(max(limit, 1), 50)
        page = (await service.call("GET", "/task-center", record=record,
            params={"page": max(offset, 0) // size + 1, "page_size": size,
                    "item_type": "workflow_batch", "skill_id": SKILL_ID})).json()
        ids = [resource_id(item["reference_id"]) for item in page.get("items", [])
               if item.get("reference_type") == "workflow_batch" and item.get("skill_id") == SKILL_ID]
        reads = asyncio.Semaphore(4)
        async def read_batch(batch_id):
            async with reads:
                return await service.call("GET", f"/workflow-batches/{batch_id}", record=record)
        values = await asyncio.gather(*(read_batch(batch_id) for batch_id in ids))
        values = [response.json() for response in values]
        return [value for value in values if value.get("owner_id") == record.public["user_id"] and value.get("skill_id") == SKILL_ID]

    @router.get("/batches/{batch_id}")
    async def batch(batch_id: str):
        record, _ = await service.account()
        return await service.batch(batch_id, record)

    @router.get("/batches/{batch_id}/files/{file_id}/download")
    async def download(batch_id: str, file_id: str):
        try:
            return await service.download(batch_id, file_id)
        except httpx.HTTPError:
            raise HTTPException(502, "下载连接中断，请稍后重试下载。") from None

    @router.get("/batches/{batch_id}/fetched-data")
    async def fetched_data(batch_id: str, reconciliation_date: date, dataset: str = "ar_groups",
                           offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                           query: str = Query("", max_length=200), issues_only: bool = False):
        record, _ = await service.account()
        await service.batch(batch_id, record)
        return (await service.call("GET", f"/workflow-batches/{batch_id}/fetched-data", record=record,
            params={"reconciliation_date": reconciliation_date.isoformat(), "dataset": dataset,
                    "offset": offset, "limit": limit, "query": query, "issues_only": str(issues_only).lower()})).json()

    @router.get("/batches/{batch_id}/result-details")
    async def results(batch_id: str, category: str = Query("all", pattern="^(all|written|skipped|hold|conflict|exception)$"),
                      offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=50),
                      reconciliation_date: date | None = None):
        record, _ = await service.account()
        batch = await service.batch(batch_id, record)
        path = f"/workflow-batches/{batch_id}/result-details"
        if reconciliation_date is not None:
            workflows = [item for item in batch.get("workflows", [])
                         if item.get("reconciliation_date") == reconciliation_date.isoformat()]
            if len(workflows) != 1:
                raise HTTPException(404, "该日期没有唯一对应的批次任务。")
            workflow_id = resource_id(workflows[0]["id"])
            path = f"/workflows/{workflow_id}/result-details"
        return (await service.call("GET", path, record=record,
            params={"category": category, "offset": offset, "limit": limit})).json()

    @router.post("/batches/{batch_id}/actions/{action}")
    async def batch_action(batch_id: str, action: str):
        paths = {"cancel": "cancel", "retry": "retry", "confirm-data": "fetched-data/confirm"}
        if action not in paths:
            raise HTTPException(404, "不存在此操作。")
        async with service.lock:
            record, _ = await service.account()
            value = await service.batch(batch_id, record)
            if action == "retry" and not (value.get("can_retry") and value.get("state") == "failed"):
                raise HTTPException(409, value.get("retry_block_reason") or "原工作流当前不允许恢复。")
            return (await service.call("POST", f"/workflow-batches/{batch_id}/{paths[action]}", record=record)).json()

    @router.post("/batches/{batch_id}/supplement")
    async def supplement(batch_id: str, body: SupplementBody):
        async with service.lock:
            record, _ = await service.account()
            await service.batch(batch_id, record)
            return (await service.call("POST", f"/workflow-batches/{batch_id}/fetched-data/supplement",
                record=record, json=body.model_dump(mode="json"))).json()

    @router.get("/workflows/{workflow_id}")
    async def workflow(workflow_id: str):
        record, _ = await service.account()
        return await service.workflow(workflow_id, record)

    @router.post("/workflows/{workflow_id}/confirm-write")
    async def confirm_write(workflow_id: str):
        async with service.lock:
            record, _ = await service.account()
            await service.workflow(workflow_id, record)
            return (await service.call("POST", f"/workflows/{workflow_id}/confirm", record=record,
                json={"kind": "apply"})).json()

    @router.get("/workflows/{workflow_id}/execution")
    async def execution(workflow_id: str):
        record, _ = await service.account()
        await service.workflow(workflow_id, record)
        return (await service.call("GET", f"/workflows/{workflow_id}/execution", record=record)).json()

    @router.get("/workflows/{workflow_id}/abandonment")
    async def abandonment(workflow_id: str):
        record, _ = await service.account()
        await service.workflow(workflow_id, record)
        return (await service.call("GET", f"/workflows/{workflow_id}/execution/abandon", record=record)).json()

    @router.post("/workflows/{workflow_id}/execution/{action}")
    async def recovery(workflow_id: str, action: str, body: RecoveryBody):
        if action not in {"recover", "investigate"}:
            raise HTTPException(404, "不存在此恢复操作。")
        async with service.lock:
            record, _ = await service.account()
            await service.workflow(workflow_id, record)
            return (await service.call("POST", f"/workflows/{workflow_id}/execution/{action}",
                record=record, json=body.model_dump())).json()

    @router.post("/workflows/{workflow_id}/abandonment")
    async def abandon(workflow_id: str, body: AbandonBody):
        async with service.lock:
            record, _ = await service.account()
            await service.workflow(workflow_id, record)
            return (await service.call("POST", f"/workflows/{workflow_id}/execution/abandon",
                record=record, json=body.model_dump())).json()

    @router.get("/submissions")
    async def submissions():
        record, _ = await service.account()
        with service.journal() as db:
            rows = db.execute("SELECT * FROM submissions WHERE user_id=? AND state IN ('pending','uncertain') ORDER BY created_at DESC",
                              (record.public["user_id"],)).fetchall()
        return [{"request_id": row["request_id"], "state": row["state"], "message": row["message"],
                 "created_at": row["created_at"], "dates": json.loads(row["payload"])["reconciliation_dates"]} for row in rows]

    @router.get("/submissions/{request_id}")
    async def submission(request_id: UUID):
        record, _ = await service.account()
        with service.journal() as db:
            row = db.execute("SELECT * FROM submissions WHERE request_id=? AND user_id=?",
                             (str(request_id),record.public["user_id"])).fetchone()
        if row is None:
            raise HTTPException(404, "未收到该提交，可使用原提交编号再次发送。")
        return {"request_id":row["request_id"],"state":row["state"],"message":row["message"],
                "batch": await service.batch(row["batch_id"],record) if row["state"] == "started" else None}

    @router.post("/submissions/{request_id}/resolve")
    async def resolve(request_id: UUID, body: ResolveBody):
        async with service.lock:
            record, _ = await service.account()
            with service.journal() as db:
                row = db.execute("SELECT * FROM submissions WHERE request_id=? AND user_id=?",
                                 (str(request_id), record.public["user_id"])).fetchone()
            if not row:
                raise HTTPException(404, "不存在本账号的待核实提交。")
            value = await service.batch(body.batch_id, record)
            payload = json.loads(row["payload"])
            first = next(iter(value.get("workflows", [])), {})
            selected = {role: sorted(entry.get("file_id", "") if isinstance(entry, dict) else entry for entry in entries)
                        for role, entries in first.get("files", {}).items() if isinstance(entries, list)}
            expected = {role: sorted(entries) for role, entries in payload["files"].items()}
            try:
                created = datetime.fromisoformat(value["created_at"].replace("Z", "+00:00"))
                started = datetime.fromisoformat(row["created_at"])
                # Core timestamps are UTC; SQLite drops tzinfo on readback.
                # PostgreSQL keeps it. This conversion is local to the adapter.
                if created.tzinfo is None:
                    from app.database import engine
                    if engine.dialect.name == "sqlite":
                        created = created.replace(tzinfo=ZoneInfo("UTC"))
                time_matches = created.tzinfo is not None and (created - started).total_seconds() >= -120
            except (KeyError, TypeError, ValueError):
                time_matches = False
            # expected_material_set_id guards the pre-start version; selecting new
            # files legitimately creates a new snapshot. Exact input IDs identify it.
            if (not time_matches or value.get("reconciliation_dates") != payload["reconciliation_dates"] or
                    any(selected.get(role) != ids for role, ids in expected.items())):
                raise HTTPException(409, "所选批次的日期、原输入材料或创建时间不能完整对应本次提交；请联系管理员核实，不会清除保护。")
            with service.journal() as db:
                db.execute("UPDATE submissions SET state='started',batch_id=?,message=NULL WHERE request_id=? AND user_id=?",
                           (body.batch_id, str(request_id), record.public["user_id"]))
            return value

    return router
