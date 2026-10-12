"""Explicit per-user purge; financial execution algorithms remain unchanged."""

from pathlib import Path
import re
import shutil
import sqlite3

from fastapi import HTTPException
from sqlalchemy import delete, or_, select, tuple_, update

from .identity import IdentityBinding, current_user
from app.auth import require_admin
from app.auth_models import User, UserSession, UserSkillPermission
from app.database import Base, SessionLocal
from app import models
from app.scheduler import acquire_claim_lock
from app.settings import settings

CHILD_SCOPES = (
    (
        models.WorkflowMaterialSetFile,
        "material_set_id",
        models.WorkflowMaterialSet,
    ),
    (models.ModelProfile, "connection_id", models.ModelConnection),
    (models.ApprovalRecord, "run_id", models.RunRecord),
    (models.ApprovalRecord, "workflow_id", models.WorkflowSession),
    (models.RunExecutionSnapshot, "run_id", models.RunRecord),
    (models.RunEvent, "run_id", models.RunRecord),
    (models.RunModelAudit, "run_id", models.RunRecord),
    (models.FetchedBundleFile, "bundle_id", models.FetchedBundle),
    (models.WorkflowFetchedDataPreview, "workflow_id", models.WorkflowSession),
    (
        models.WorkflowFetchedDataPreviewArGroup,
        "preview_id",
        models.WorkflowFetchedDataPreview,
    ),
    (models.WorkflowMessage, "workflow_id", models.WorkflowSession),
    (models.WorkflowAction, "workflow_id", models.WorkflowSession),
)


def owner_paths(owner_id):
    if not re.fullmatch(r"[0-9a-f-]{36}", owner_id):
        raise HTTPException(409, "用户业务存储标识不正确，未删除。")
    base = settings.data_dir.resolve()
    paths = [
        base / name / owner_id
        for name in (
            "uploads",
            "runs",
            "workflows",
            "fetched-bundles",
            "avatars",
        )
    ]
    for path in paths:
        if path.is_symlink() or path.resolve() != path:
            raise HTTPException(409, "用户业务存储存在不安全的链接，未删除。")
    return paths


def assert_idle(db, owner_id):
    terminal = ("succeeded", "failed", "cancelled")
    for model, states in (
        (models.RunRecord, (*terminal, "timed_out")),
        (models.WorkflowSession, terminal),
        (models.WorkflowBatch, terminal),
        (models.TaskDiscoveryCheck, (*terminal, "timed_out")),
    ):
        if db.scalar(
            select(model.id)
            .where(
                model.owner_id == owner_id,
                model.state.not_in(states),
            )
            .limit(1)
        ):
            raise HTTPException(
                409, "该用户还有未结束的核销任务，请先完成或按流程取消。"
            )
    action = db.scalar(
        select(models.WorkflowAction.id)
        .join(models.WorkflowSession)
        .where(
            models.WorkflowSession.owner_id == owner_id,
            models.WorkflowAction.state.in_(
                ("queued", "running", "cancelling")
            ),
        )
        .limit(1)
    )
    if action:
        raise HTTPException(
            409, "该用户还有未结束的核销后台动作，请等待完成。"
        )


def selected_rows(db, table, condition):
    columns = list(table.primary_key.columns)
    return {
        tuple(row) for row in db.execute(select(*columns).where(condition))
    }


def row_condition(table, rows):
    return tuple_(*table.primary_key.columns).in_(sorted(rows))


def deletion_plan(db, owner_id):
    """Scope roots by owner, enumerate their reviewed dependent records."""
    scopes = {
        table: table.c.owner_id == owner_id
        for table in Base.metadata.tables.values()
        if "owner_id" in table.c and table is not IdentityBinding.__table__
    }
    for model in (UserSession, UserSkillPermission, models.SkillDedicatedUser):
        scopes[model.__table__] = model.__table__.c.user_id == owner_id
    scopes[models.ApprovalRecord.__table__] = (
        models.ApprovalRecord.requested_by == owner_id
    )
    for model, column, parent in CHILD_SCOPES:
        table, parent_table = model.__table__, parent.__table__
        condition = table.c[column].in_(
            select(parent_table.c.id).where(scopes[parent_table])
        )
        scopes[table] = (
            or_(scopes[table], condition) if table in scopes else condition
        )
    rows = {
        table: selected_rows(db, table, condition)
        for table, condition in scopes.items()
    }
    rows = {table: values for table, values in rows.items() if values}
    scopes = {
        table: row_condition(table, values) for table, values in rows.items()
    }
    identifiers = {
        value[0]
        for values in rows.values()
        for value in values
        if len(value) == 1
    }
    audit = models.AuditEvent.__table__
    audit_rows = selected_rows(
        db,
        audit,
        or_(
            audit.c.actor_id == owner_id, audit.c.resource_id.in_(identifiers)
        ),
    )
    if audit_rows:
        rows[audit] = audit_rows
        scopes[audit] = row_condition(audit, audit_rows)
    for table in Base.metadata.tables.values():
        for constraint in table.foreign_key_constraints:
            parent = constraint.referred_table
            if parent not in scopes:
                continue
            local = [element.parent for element in constraint.elements]
            remote = [element.column for element in constraint.elements]
            refers = tuple_(*local).in_(select(*remote).where(scopes[parent]))
            outside = (
                refers if table not in scopes else refers & ~scopes[table]
            )
            if db.execute(
                select(*table.primary_key.columns).where(outside).limit(1)
            ).first():
                raise HTTPException(
                    409,
                    "业务数据被其他用户或共享配置引用，未删除，请管理员核实。",
                )
    return scopes


def purge_rows(db, scopes):
    dependencies = {table: set() for table in scopes}
    for table, condition in scopes.items():
        for constraint in table.foreign_key_constraints:
            parent = constraint.referred_table
            if parent not in scopes:
                continue
            nullable = [
                element.parent
                for element in constraint.elements
                if element.parent.nullable
            ]
            if nullable:
                db.execute(
                    update(table)
                    .where(condition)
                    .values({column: None for column in nullable})
                )
            elif parent is not table:
                dependencies[table].add(parent)
    while dependencies:
        referenced = set().union(*dependencies.values())
        leaves = [table for table in dependencies if table not in referenced]
        if not leaves:
            raise HTTPException(409, "业务数据依赖关系无法安全清理，未删除。")
        for table in leaves:
            db.execute(delete(table).where(scopes[table]))
            dependencies.pop(table)


def purge_user(hub_user_id, *, execute=False):
    actor = current_user()
    require_admin(actor)
    journal = settings.data_dir / "submissions/submissions.sqlite3"
    with SessionLocal() as db:
        acquire_claim_lock(db)
        binding = db.get(IdentityBinding, hub_user_id)
        if binding is None:
            return {"deleted": True} if execute else {"ready": True}
        owner_id = binding.owner_id
        if owner_id == actor.user_id:
            raise HTTPException(409, "不能删除当前登录管理员的业务工作区。")
        assert_idle(db, owner_id)
        paths = owner_paths(owner_id)
        for stored in db.scalars(
            select(models.FileRecord.stored_path).where(
                models.FileRecord.owner_id == owner_id
            )
        ):
            target = Path(stored)
            if not any(
                target.resolve().is_relative_to(path) for path in paths
            ):
                raise HTTPException(
                    409, "材料文件不在该用户的个人目录内，未删除。"
                )
        if journal.exists():
            with sqlite3.connect(journal) as submissions:
                pending = submissions.execute(
                    "SELECT 1 FROM submissions WHERE user_id = ? "
                    "AND state IN ('pending', 'uncertain') LIMIT 1",
                    (owner_id,),
                ).fetchone()
                if pending:
                    raise HTTPException(
                        409, "该用户有启动结果待核实的核销提交，请先调查处置。"
                    )
        scopes = deletion_plan(db, owner_id)
        if not execute:
            return {"ready": True}
        purge_rows(db, scopes)
        stored_user = db.get(User, owner_id)
        if stored_user is None:
            raise HTTPException(409, "业务身份缺失，不能确认清理结果。")
        # Keep only an opaque revoked binding, so a previously issued assertion
        # cannot auto-provision the deleted identity again.
        stored_user.status = "deleted"
        stored_user.username = "deleted:" + owner_id
        stored_user.display_name = stored_user.password_hash = ""
        stored_user.clerk_user_id = stored_user.clerk_organization_id = None
        stored_user.avatar_storage_name = stored_user.avatar_content_type = (
            None
        )
        stored_user.avatar_updated_at = stored_user.locked_until = None
        stored_user.password_changed_at = None
        stored_user.failed_attempts = 0
        stored_user.must_change_password = False
        db.commit()
    if journal.exists():
        with sqlite3.connect(journal) as submissions:
            submissions.execute(
                "DELETE FROM submissions WHERE user_id = ?", (owner_id,)
            )
    owner_paths(owner_id)
    try:
        for path in paths:
            if path.exists():
                shutil.rmtree(path)
    except OSError as exc:
        raise HTTPException(
            503, "用户已停用，业务文件清理尚未完成，请重试删除。"
        ) from exc
    return {"deleted": True}
