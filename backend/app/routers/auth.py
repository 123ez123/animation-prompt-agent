"""账号登录与管理员用户管理。"""
from __future__ import annotations

import secrets
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import User, UserSession
from ..services.auth import DUMMY_PASSWORD_HASH, ROLES, _hash_password, create_session, current_user, public_user, require_admin, verify_password
from ..services.login_security import login_rate_limiter
from ..services.operation_logs import add_operation_log

router = APIRouter(prefix="/api/auth", tags=["auth"])

class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)

class UserCreate(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=8, max_length=128)
    role: Literal["director", "producer", "artist", "asset_artist", "viewer"] = "producer"

class UserUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    password: str | None = Field(default=None, min_length=8, max_length=128)
    role: Literal["admin", "director", "producer", "artist", "asset_artist", "viewer"] | None = None
    active: bool | None = None

@router.post("/login")
def login(body: LoginBody, request: Request, response: Response, db: Session = Depends(get_db)):
    username = body.username.strip()
    client_ip = request.client.host if request.client else "unknown"
    retry_after = login_rate_limiter.retry_after(username, client_ip)
    if retry_after:
        raise HTTPException(429, "登录尝试过多，请稍后再试", headers={"Retry-After": str(retry_after)})

    user = db.query(User).filter(User.username == username).first()
    password_valid = verify_password(body.password, user.password_hash if user else DUMMY_PASSWORD_HASH)
    if not user or not user.active or not password_valid:
        login_rate_limiter.record_failure(username, client_ip)
        add_operation_log(
            db,
            action="auth.login.failed",
            status="warning",
            message="登录失败",
            detail={"username": username, "client_ip": client_ip},
        )
        db.commit()
        raise HTTPException(401, "账号或密码不正确")
    login_rate_limiter.record_success(username)
    result = create_session(db, user)
    add_operation_log(db, action="auth.login", message="登录平台", detail={"client_ip": client_ip}, actor_id=user.id, actor_name=user.name)
    db.commit()
    response.set_cookie(
        "animation_session",
        result["token"],
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        max_age=30 * 24 * 3600,
        path="/",
    )
    return result

@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else request.cookies.get("animation_session", "")
    if token:
        db.query(UserSession).filter(UserSession.token == token).delete()
        db.commit()
    response = Response(content='{"ok":true}', media_type="application/json")
    response.delete_cookie("animation_session")
    return response

@router.get("/me")
def me(user: User = Depends(current_user)):
    return {"user": public_user(user)}

@router.get("/users")
def list_users(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    return {"users": [public_user(item) for item in db.query(User).order_by(User.created_at.asc()).all()]}

@router.post("/users", status_code=201)
def create_user(body: UserCreate, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    if db.query(User).filter(User.username == body.username.strip()).first():
        raise HTTPException(400, "账号已存在")
    user = User(id=f"user_{secrets.token_hex(6)}", username=body.username.strip(), name=body.name.strip(), password_hash=_hash_password(body.password), role=body.role)
    db.add(user)
    add_operation_log(db, action="admin.user.create", message=f"创建用户：{user.name}", detail={"user_id": user.id, "role": user.role}, actor_id=admin.id, actor_name=admin.name)
    db.commit()
    return {"user": public_user(user)}

@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UserUpdate, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user: raise HTTPException(404, "用户不存在")
    if user.id == admin.id and body.active is False: raise HTTPException(400, "不能停用当前管理员账号")
    if user.id == admin.id and body.role is not None and body.role != "admin": raise HTTPException(400, "不能取消当前唯一管理员的管理员角色")
    if body.role == "admin" and user.id != admin.id: raise HTTPException(400, "系统只允许一个管理员")
    if body.name is not None: user.name = body.name.strip()
    password_changed = bool(body.password)
    if body.password:
        user.password_hash = _hash_password(body.password)
        db.query(UserSession).filter(UserSession.user_id == user.id).delete(synchronize_session=False)
    if body.role is not None: user.role = body.role
    if body.active is not None:
        user.active = 1 if body.active else 0
        if not user.active: db.query(UserSession).filter(UserSession.user_id == user.id).delete()
    user.updated_at = datetime.now().isoformat(timespec="seconds")
    add_operation_log(db, action="admin.user.update", message=f"更新用户：{user.name}", detail={"user_id": user.id, "role": user.role, "active": bool(user.active), "password_changed": password_changed}, actor_id=admin.id, actor_name=admin.name)
    db.commit()
    return {"user": public_user(user)}
