"""Trusted Hub assertions, explicit identity bindings, and request-scoped principals."""
import contextvars
from dataclasses import replace
import os
import re
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import jwt
from fastapi import HTTPException
from sqlalchemy import ForeignKey, String, select
from sqlalchemy.orm import Mapped, mapped_column

from . import runtime  # Configure the vendored core first.
from app.auth import UserContext
from app.auth_models import User, UserSkillPermission
from app.database import Base, SessionLocal
from app.scheduler import acquire_claim_lock

SKILL_ID = "ar-hexiao-daily-lab"
PRINCIPAL = contextvars.ContextVar("bestfinance_ar_principal", default=None)
NAMESPACE = UUID("fb966217-f599-427c-99bc-b88200f668df")


class IdentityBinding(Base):
    __tablename__ = "bestfinance_identities"
    hub_user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id"), unique=True)


def signing_key():
    path = Path(os.environ["BESTFINANCE_AR_KEY_FILE"])
    key = path.read_bytes()
    if path.is_symlink() or len(key) < 32:
        raise RuntimeError("BestFinance 核销服务密钥配置不正确。")
    return key


def authenticate(authorization: str):
    try:
        prefix, token = authorization.split(" ", 1)
        if prefix != "Bearer" or len(token) > 4096:
            raise ValueError
        claims = jwt.decode(token, signing_key(), algorithms=["HS256"],
                            audience="bestfinance-ar-fast", issuer="bestfinance-hub",
                            options={"require": ["sub", "iat", "exp", "aud", "iss"]})
        subject, username, role = claims["sub"], claims["username"], claims["role"]
        if (not isinstance(subject, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", subject)
                or not isinstance(username, str) or not 1 <= len(username) <= 128
                or role not in {"admin", "user"}
                or type(claims["iat"]) is not int or type(claims["exp"]) is not int
                or not 0 < claims["exp"] - claims["iat"] <= 45):
            raise ValueError
    except (ValueError, KeyError, TypeError, jwt.PyJWTError):
        raise HTTPException(401, "BestFinance 身份验证失败，请重新登录。") from None
    with SessionLocal() as db:
        acquire_claim_lock(db)
        binding = db.get(IdentityBinding, subject)
        if binding is None:
            owner_id = str(uuid5(NAMESPACE, subject))
            stored = User(id=owner_id, username="bestfinance:" + owner_id,
                          display_name=username, password_hash="!bestfinance-login-only",
                          role="finance_user",
                          status="active", must_change_password=False, department_id="finance")
            db.add(stored)
            db.flush()
            db.add(IdentityBinding(hub_user_id=subject, owner_id=owner_id))
            db.add(UserSkillPermission(id=str(uuid4()), user_id=owner_id, skill_id=SKILL_ID,
                                      can_run=role == "admin", can_upload=role == "admin", can_create_draft=role == "admin",
                                      requires_approval=False))
        else:
            stored = db.get(User, binding.owner_id, populate_existing=True)
            if stored is None or stored.status != "active":
                raise HTTPException(403, "当前账号的核销权限已停用。")
            stored.role = "finance_user"
            stored.display_name = username
        db.commit()
        return UserContext(user_id=stored.id, display_name=username,
                           role="skill_admin" if role == "admin" else "finance_user",
                           department_id=stored.department_id, username=username,
                           auth_provider="bestfinance")


def current_user():
    user = PRINCIPAL.get()
    if user is None:
        raise HTTPException(401, "需要 BestFinance 登录。")
    return user


def operator_user():
    # Every business workspace is personal, including the administrator's.
    # Administrator capabilities live only on the explicit management routes.
    return replace(current_user(), role="finance_user")
