from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError
from starlette.requests import Request
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.models import Base, User, UserSession
from backend.app.routers.auth import LoginBody, UserUpdate, login, update_user
from backend.app.services.auth import _hash_password


def _request(scheme: str = "http") -> Request:
    return Request({
        "type": "http",
        "method": "POST",
        "path": "/api/auth/login",
        "headers": [],
        "scheme": scheme,
        "server": ("testserver", 443 if scheme == "https" else 80),
        "client": ("127.0.0.1", 12345),
    })


def test_disabling_user_revokes_sessions_and_blocks_login() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        admin = User(
            id="admin",
            username="admin",
            name="管理员",
            password_hash=_hash_password("admin123"),
            role="admin",
            active=1,
        )
        user = User(
            id="user-1",
            username="disabled-user",
            name="停用测试用户",
            password_hash=_hash_password("password123"),
            role="producer",
            active=1,
        )
        db.add_all([admin, user])
        db.add(UserSession(
            token="existing-session",
            user_id=user.id,
            expires_at=(datetime.now() + timedelta(days=1)).isoformat(),
        ))
        db.commit()

        result = update_user(user.id, UserUpdate(active=False), admin=admin, db=db)

        assert result["user"]["active"] is False
        assert db.query(UserSession).filter_by(user_id=user.id).count() == 0
        with pytest.raises(HTTPException) as error:
            login(LoginBody(username=user.username, password="password123"), _request(), Response(), db)
        assert error.value.status_code == 401
    finally:
        db.close()
        engine.dispose()


def test_password_reset_revokes_every_existing_session() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        admin = User(id="admin", username="admin", name="管理员", password_hash=_hash_password("admin-password"), role="admin", active=1)
        user = User(id="user-1", username="worker", name="制作人员", password_hash=_hash_password("old-password"), role="producer", active=1)
        db.add_all([admin, user])
        db.add_all([
            UserSession(token="session-a", user_id=user.id, expires_at=(datetime.now() + timedelta(days=1)).isoformat()),
            UserSession(token="session-b", user_id=user.id, expires_at=(datetime.now() + timedelta(days=1)).isoformat()),
        ])
        db.commit()

        update_user(user.id, UserUpdate(password="new-password"), admin=admin, db=db)

        assert db.query(UserSession).filter_by(user_id=user.id).count() == 0
    finally:
        db.close()
        engine.dispose()


def test_login_payload_has_resource_safe_length_limits() -> None:
    with pytest.raises(ValidationError):
        LoginBody(username="u" * 65, password="valid-password")
    with pytest.raises(ValidationError):
        LoginBody(username="valid-user", password="p" * 129)


def test_only_admin_cannot_demote_self() -> None:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        admin = User(id="admin", username="admin", name="管理员", password_hash=_hash_password("admin-password"), role="admin", active=1)
        db.add(admin)
        db.commit()

        with pytest.raises(HTTPException) as error:
            update_user(admin.id, UserUpdate(role="producer"), admin=admin, db=db)
        assert error.value.status_code == 400
        assert admin.role == "admin"
    finally:
        db.close()
        engine.dispose()
