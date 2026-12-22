"""Administrator-only finance issue triage and validated release selection."""
from __future__ import annotations

import re
from typing import Literal

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from .finance_store import FinanceStore


class IssueUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["open", "resolved"]


class ReleaseSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    expected_active_digest: str | None = Field(pattern=r"^[a-f0-9]{64}$")


_CREDENTIAL = re.compile(
    r"password|passwd|secret|token|bearer|authorization|cookie|api[_ -]?key|"
    r"app[_ -]?key|private key|access[_ -]?key|https?://|密码|密钥|口令",
    re.IGNORECASE,
)


def _public_issue(row, usernames):
    # Never serialize raw request bodies, script output, or future store columns.
    issue = {key: row[key] for key in (
        "id", "job_id", "user_id", "skill", "version", "kind", "status",
        "created_at", "updated_at",
    )}
    message = str(row.get("message") or "")
    issue["message"] = (
        "详情可能包含敏感信息，已隐藏。" if _CREDENTIAL.search(message) else message[:1200]
    )
    issue["username"] = usernames.get(row["user_id"], "")
    return issue


def install_finance_issues(app, service, auth, require_admin, audit):
    store = FinanceStore(service.root_dir)

    def overview():
        users = {user.user_id: user.username for user in auth.list_users()}
        releases = [
            {k: row[k] for k in ("skill", "digest", "version", "active", "created_at")}
            for row in store.releases()
        ]
        return {
            "items": [_public_issue(row, users) for row in store.list_issues(limit=200)],
            "releases": releases,
        }

    @app.get("/api/hub/admin/finance/issues")
    async def list_issues(response: Response, _=Depends(require_admin)):
        response.headers["Cache-Control"] = "no-store"
        return await run_in_threadpool(overview)

    @app.patch("/api/hub/admin/finance/issues/{issue_id}", status_code=204)
    async def update_issue(issue_id: int, body: IssueUpdate, user=Depends(require_admin)):
        try:
            await run_in_threadpool(store.set_issue_status, issue_id, body.status, user.user_id)
        except ValueError as exc:
            raise HTTPException(404, "找不到此问题，请刷新后重试。") from exc
        await audit(user, "finance_issue.update", "finance_issue", str(issue_id),
                    {"status": body.status})
        return Response(status_code=204)

    @app.post("/api/hub/admin/finance/releases/activate", status_code=204)
    async def switch_release(body: ReleaseSwitch, user=Depends(require_admin)):
        try:
            await run_in_threadpool(
                store.activate, body.digest, user.user_id,
                expected_active_digest=body.expected_active_digest,
            )
        except ValueError as exc:
            raise HTTPException(409, "当前版本已变更或目标版本未通过校验，请刷新后重试。") from exc
        await audit(user, "finance_release.activate", "finance_release", body.digest,
                    {"previous_digest": body.expected_active_digest})
        return Response(status_code=204)
