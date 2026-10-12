"""Administrator-only business configuration; secrets never leave the service."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .identity import IdentityBinding, current_user, SKILL_ID
from app.auth import UserContext, require_admin
from app.auth_models import User, UserSkillPermission
from app.database import SessionLocal
from app.models import WorkflowSession, WorkflowAction
from app.audit_service import record_audit
from app.service_credential_service import get_service_credential_status, save_service_credential


class CredentialBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=4096)


class PermissionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


def target_context(db, owner_id):
    stored = db.scalar(select(User).join(IdentityBinding, IdentityBinding.owner_id == User.id)
                       .where(User.id == owner_id, User.status == "active"))
    if stored is None:
        raise HTTPException(404, "该用户尚未开通 BestFinance 核销工作区。")
    return UserContext(user_id=stored.id, display_name=stored.display_name, role=stored.role,
                       department_id=stored.department_id, username=stored.display_name,
                       auth_provider="bestfinance")


def configuration_router():
    router = APIRouter()

    from .user_deletion import purge_user

    @router.get("/administration/hub-users/{hub_user_id}/deletion-check")
    def check_user_deletion(hub_user_id: str):
        return purge_user(hub_user_id)

    @router.delete("/administration/hub-users/{hub_user_id}")
    def delete_user_data(hub_user_id: str):
        return purge_user(hub_user_id, execute=True)

    @router.get("/configuration")
    def configuration():
        with SessionLocal() as db:
            user = current_user()
            value = get_service_credential_status(db, user, "zhiyun").model_dump()
            permission = db.scalar(select(UserSkillPermission).where(
                UserSkillPermission.user_id == user.user_id, UserSkillPermission.skill_id == SKILL_ID))
            value["can_run"] = bool(permission and permission.can_run)
            value["can_upload"] = bool(permission and permission.can_upload)
            return value

    def save(owner_id, body):
        actor = current_user()
        require_admin(actor)
        with SessionLocal() as db:
            target = target_context(db, owner_id)
            value = save_service_credential(db, target, "zhiyun", body.account, body.password)
            record_audit(db, actor=actor, action="bestfinance.zhiyun.configure",
                         resource_type="user", resource_id=target.user_id,
                         details={"target_owner_id": target.user_id})
            db.commit()
            return value

    @router.put("/configuration")
    def save_own_configuration(body: CredentialBody):
        return save(current_user().user_id, body)

    @router.get("/administration/users")
    def users():
        require_admin(current_user())
        with SessionLocal() as db:
            values = db.scalars(select(User).join(IdentityBinding, IdentityBinding.owner_id == User.id)
                                .where(User.status != "deleted")
                                .order_by(User.created_at)).all()
            permissions = {item.user_id: item for item in db.scalars(select(UserSkillPermission).where(
                UserSkillPermission.skill_id == SKILL_ID)).all()}
            return [{"user_id": value.id, "username": value.display_name,
                     "enabled": bool(permissions.get(value.id) and permissions[value.id].can_run),
                     "configured": get_service_credential_status(db, UserContext(
                         user_id=value.id, display_name=value.display_name, role=value.role,
                         department_id=value.department_id), "zhiyun").configured}
                    for value in values]

    @router.put("/administration/users/{owner_id}/configuration")
    def save_user_configuration(owner_id: str, body: CredentialBody):
        return save(owner_id, body)

    @router.put("/administration/users/{owner_id}/permission")
    def save_permission(owner_id: str, body: PermissionBody):
        actor = current_user()
        require_admin(actor)
        with SessionLocal() as db:
            target = target_context(db, owner_id)
            permission = db.scalar(select(UserSkillPermission).where(
                UserSkillPermission.user_id == target.user_id, UserSkillPermission.skill_id == SKILL_ID))
            if permission is None:
                raise HTTPException(409, "用户工具权限记录缺失，请检查工作区。")
            if not body.enabled:
                active = db.scalar(select(WorkflowSession.id).where(
                    WorkflowSession.owner_id == target.user_id,
                    WorkflowSession.skill_id == SKILL_ID,
                    WorkflowSession.state.not_in(("succeeded", "failed", "cancelled"))).limit(1))
                action = db.scalar(select(WorkflowAction.id).join(WorkflowSession).where(
                    WorkflowSession.owner_id == target.user_id, WorkflowSession.skill_id == SKILL_ID,
                    WorkflowAction.state.in_(("queued", "running"))).limit(1))
                if active or action:
                    raise HTTPException(409, "该用户仍有未结束的核销任务或调查，请先完成或按流程取消，再撤销授权。")
            permission.can_run = permission.can_upload = permission.can_create_draft = body.enabled
            record_audit(db, actor=actor, action="bestfinance.ar.permission", resource_type="user",
                         resource_id=target.user_id, details={"enabled":body.enabled})
            db.commit()
            return {"enabled":body.enabled}

    return router
