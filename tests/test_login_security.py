from fastapi import HTTPException, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from backend.app.models import Base, OperationLog, User, UserSession
from backend.app.routers.auth import LoginBody, login
from backend.app.services.auth import _hash_password, create_session
from backend.app.services import auth as auth_service
from backend.app.services.login_security import LoginRateLimiter, login_rate_limiter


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


def test_repeated_failures_lock_account_without_affecting_unrelated_account() -> None:
    limiter = LoginRateLimiter(account_limit=5, ip_limit=20, window_seconds=900)
    for second in range(5):
        assert limiter.retry_after("worker", "10.0.0.1", now=float(second)) == 0
        limiter.record_failure("worker", "10.0.0.1", now=float(second))

    assert limiter.retry_after("worker", "10.0.0.2", now=5.0) > 0
    assert limiter.retry_after("another-worker", "10.0.0.2", now=5.0) == 0


def test_success_clears_account_failures_and_window_expiry_unlocks_ip() -> None:
    limiter = LoginRateLimiter(account_limit=2, ip_limit=3, window_seconds=60)
    limiter.record_failure("worker", "10.0.0.1", now=0.0)
    limiter.record_failure("worker", "10.0.0.1", now=1.0)
    assert limiter.retry_after("worker", "10.0.0.1", now=2.0) > 0

    limiter.record_success("worker")
    assert limiter.retry_after("worker", "10.0.0.2", now=2.0) == 0

    limiter.record_failure("a", "10.0.0.9", now=3.0)
    limiter.record_failure("b", "10.0.0.9", now=4.0)
    limiter.record_failure("c", "10.0.0.9", now=5.0)
    assert limiter.retry_after("new", "10.0.0.9", now=6.0) > 0
    assert limiter.retry_after("new", "10.0.0.9", now=66.0) == 0


def test_https_login_sets_hardened_cookie_and_failed_login_is_audited() -> None:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    login_rate_limiter.reset()
    try:
        user = User(id="user-1", username="worker", name="Worker", password_hash=_hash_password("correct-password"), role="producer", active=1)
        db.add(user)
        db.commit()

        try:
            login(LoginBody(username="worker", password="wrong-password"), _request("https"), Response(), db)
            raise AssertionError("invalid credentials unexpectedly succeeded")
        except HTTPException as exc:
            assert exc.status_code == 401
            assert exc.detail == "账号或密码不正确"

        failed = db.query(OperationLog).filter_by(action="auth.login.failed").one()
        assert failed.status == "warning"
        assert "password" not in failed.detail.lower()

        response = Response()
        login(LoginBody(username="worker", password="correct-password"), _request("https"), response, db)
        cookie = response.headers["set-cookie"].lower()
        assert "httponly" in cookie
        assert "secure" in cookie
        assert "samesite=lax" in cookie
        assert "path=/" in cookie
    finally:
        login_rate_limiter.reset()
        db.close()
        engine.dispose()


def test_fresh_install_requires_explicit_strong_admin_password(monkeypatch) -> None:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        create_admin = getattr(auth_service, "create_bootstrap_admin", None)
        assert callable(create_admin)

        monkeypatch.setattr(auth_service.settings, "bootstrap_admin_password", "")
        try:
            create_admin(db)
            raise AssertionError("missing bootstrap password unexpectedly succeeded")
        except RuntimeError as exc:
            assert "BOOTSTRAP_ADMIN_PASSWORD" in str(exc)

        monkeypatch.setattr(auth_service.settings, "bootstrap_admin_password", "strong-admin-password")
        admin = create_admin(db)
        assert admin.username == "admin"
        assert auth_service.verify_password("strong-admin-password", admin.password_hash)
        assert not auth_service.verify_password("admin123", admin.password_hash)
    finally:
        db.close()
        engine.dispose()


def test_new_login_prunes_expired_and_caps_parallel_sessions() -> None:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        user = User(id="user-1", username="worker", name="Worker", password_hash=_hash_password("correct-password"), role="producer", active=1)
        db.add(user)
        for index in range(12):
            db.add(UserSession(
                token=f"old-{index}",
                user_id=user.id,
                expires_at="2000-01-01T00:00:00" if index == 0 else "2999-01-01T00:00:00",
                created_at=f"2026-01-01T00:00:{index:02d}",
            ))
        db.commit()

        result = create_session(db, user)

        sessions = db.query(UserSession).filter_by(user_id=user.id).all()
        assert len(sessions) == 10
        assert all(item.expires_at > "2000-01-01T00:00:00" for item in sessions)
        assert any(item.token == result["token"] for item in sessions)
    finally:
        db.close()
        engine.dispose()
