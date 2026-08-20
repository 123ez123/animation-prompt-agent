from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.models import Base, User, UserSession
from backend.app.routers.auth import LoginBody, UserUpdate, login, update_user
from backend.app.services.auth import _hash_password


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
            login(LoginBody(username=user.username, password="password123"), Response(), db)
        assert error.value.status_code == 401
    finally:
        db.close()
        engine.dispose()
