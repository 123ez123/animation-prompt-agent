"""本地账号、会话与项目租户隔离。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import Project, User, UserSession

ROLES = {"admin", "director", "producer", "artist", "asset_artist", "viewer"}
OLD_ROLE_MAP = {"boss": "viewer", "artist": "artist", "asset_artist": "asset_artist", "director": "director", "producer": "producer", "admin": "producer"}
CODEX_TEST_USERNAME = "codex_test"
CODEX_TEST_PASSWORD = "CodexTest2026!"


def now() -> datetime:
    return datetime.now()


def _hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=16384, r=8, p=1, dklen=64).hex()
    return f"scrypt:{salt}:{digest}"


# Unknown and inactive accounts still perform one real scrypt verification so
# response timing cannot cheaply reveal which usernames exist.
DUMMY_PASSWORD_HASH = _hash_password(secrets.token_urlsafe(24))


def verify_password(password: str, stored: str) -> bool:
    try:
        method, salt, expected = stored.split(":", 2)
        if method != "scrypt":
            return False
        actual = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=16384, r=8, p=1, dklen=64).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def public_user(user: User) -> dict:
    return {"id": user.id, "username": user.username, "name": user.name, "role": user.role, "active": bool(user.active), "created_at": user.created_at, "updated_at": user.updated_at}


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    if settings.auth_dev_bypass:
        user = db.query(User).filter(User.role == "admin", User.active == 1).order_by(User.created_at.asc()).first()
        if user:
            from .operation_logs import set_operation_actor
            set_operation_actor(user.id, user.name)
            return user
        raise HTTPException(503, "开发者模式未找到管理员账号")
    header = request.headers.get("Authorization", "")
    token = header[7:].strip() if header.startswith("Bearer ") else request.cookies.get("animation_session", "")
    if not token:
        raise HTTPException(401, "请先登录")
    session = db.query(UserSession).filter(UserSession.token == token, UserSession.expires_at > now().isoformat()).first()
    if not session:
        raise HTTPException(401, "登录已过期，请重新登录")
    user = db.query(User).filter(User.id == session.user_id, User.active == 1).first()
    if not user:
        raise HTTPException(401, "账号已停用")
    from .operation_logs import set_operation_actor
    set_operation_actor(user.id, user.name)
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "仅管理员可访问此功能")
    return user


def can_access_project(db: Session, project_id: str, user: User) -> bool:
    project = db.query(Project).filter(Project.id == project_id).first()
    return bool(project and (user.role == "admin" or project.owner_id == user.id))


def create_session(db: Session, user: User) -> dict:
    current = now()
    db.query(UserSession).filter(
        UserSession.user_id == user.id,
        UserSession.expires_at <= current.isoformat(),
    ).delete(synchronize_session=False)
    active_sessions = (
        db.query(UserSession)
        .filter(UserSession.user_id == user.id)
        .order_by(UserSession.created_at.desc(), UserSession.token.desc())
        .all()
    )
    # Retain nine existing devices so the newly issued session keeps the
    # per-account total bounded at ten.
    for stale_session in active_sessions[9:]:
        db.delete(stale_session)
    token = f"sess_{secrets.token_urlsafe(32)}"
    expires = current + timedelta(days=30)
    db.add(UserSession(token=token, user_id=user.id, expires_at=expires.isoformat()))
    db.commit()
    return {"token": token, "expires_at": expires.isoformat(), "user": public_user(user)}


def create_bootstrap_admin(db: Session) -> User:
    """Create the first administrator without any source-known password."""
    password = settings.bootstrap_admin_password
    if len(password) < 12:
        raise RuntimeError("全新安装必须设置至少 12 位的 BOOTSTRAP_ADMIN_PASSWORD")
    admin = User(
        id="user_admin",
        username="admin",
        name="管理员",
        password_hash=_hash_password(password),
        role="admin",
    )
    db.add(admin)
    return admin


def migrate_legacy_users(db: Session) -> None:
    """一次性复制旧项目用户。仅 admin 账号保留管理员，测试账号不导入。"""
    if not db.query(User).count():
        legacy = Path(r"D:\codex\shot-review-platform-windows-deploy\projects\.auth\shot-review-auth.sqlite")
        if legacy.exists():
            source = sqlite3.connect(str(legacy))
            source.row_factory = sqlite3.Row
            try:
                rows = source.execute("SELECT id, username, name, password_hash, role, active, created_at, updated_at FROM users").fetchall()
                for row in rows:
                    username = str(row["username"] or "")
                    if username.startswith("__codex_") or username.startswith("codex_") or not username:
                        continue
                    role = "admin" if username == "admin" else OLD_ROLE_MAP.get(str(row["role"]), "producer")
                    db.add(User(id=str(row["id"]), username=username, name=str(row["name"] or username), password_hash=str(row["password_hash"]), role=role, active=int(row["active"]), created_at=str(row["created_at"]), updated_at=str(row["updated_at"])))
            finally:
                source.close()
            # 先落库再检查默认账号，避免 SQLAlchemy 的待写入对象与查询结果不同步。
            db.flush()
        if not db.query(User).filter(User.role == "admin").first():
            create_bootstrap_admin(db)

    test_user = db.query(User).filter(User.username == CODEX_TEST_USERNAME).first()
    if settings.enable_codex_test_account:
        if not test_user:
            db.add(User(id="user_codex_test", username=CODEX_TEST_USERNAME, name="Codex 测试账号", password_hash=_hash_password(CODEX_TEST_PASSWORD), role="producer"))
    elif test_user:
        test_user.active = 0
        db.query(UserSession).filter(UserSession.user_id == test_user.id).delete(synchronize_session=False)
    db.commit()
