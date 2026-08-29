from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app import main
from backend.app.config import settings
from backend.app.database import get_db
from backend.app.models import Base, Document, OperationLog, Project, User, UserSession
from backend.app.services import auth as auth_service
from backend.app.services.auth import migrate_legacy_users
from backend.app.services.operation_logs import set_operation_actor


def _isolated_app(monkeypatch, tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'tenant-boundary.db'}",
        connect_args={"check_same_thread": False},
    )
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(engine)

    with session_factory() as db:
        owner = User(
            id="user_owner",
            username="owner",
            name="Owner",
            password_hash="unused",
            role="producer",
        )
        outsider = User(
            id="user_outsider",
            username="outsider",
            name="Outsider",
            password_hash="unused",
            role="producer",
        )
        db.add_all([owner, outsider])
        db.add(Project(id="legacy_project", owner_id=owner.id, name="Private project"))
        db.add(Document(project_id="legacy_project", kind="episode", data='{"secret":"private"}', version=1))
        db.add(
            UserSession(
                token="outsider-token",
                user_id=outsider.id,
                expires_at=(datetime.now() + timedelta(hours=1)).isoformat(),
            )
        )
        db.add(
            UserSession(
                token="owner-token",
                user_id=owner.id,
                expires_at=(datetime.now() + timedelta(hours=1)).isoformat(),
            )
        )
        db.commit()

    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(main, "SessionLocal", session_factory)
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    main.app.dependency_overrides[get_db] = override_db
    client = TestClient(main.app)
    client.cookies.set("animation_session", "outsider-token")
    return client, engine, session_factory


def test_non_prefixed_project_document_still_enforces_tenant_boundary(monkeypatch, tmp_path) -> None:
    client, engine, _ = _isolated_app(monkeypatch, tmp_path)
    try:
        response = client.get("/api/projects/legacy_project/documents?kind=episode")
        assert response.status_code == 404
        assert response.json()["detail"] == "项目不存在或无权访问"
    finally:
        main.app.dependency_overrides.clear()
        engine.dispose()


def test_non_prefixed_project_file_still_enforces_tenant_boundary(monkeypatch, tmp_path) -> None:
    client, engine, _ = _isolated_app(monkeypatch, tmp_path)
    private_file = settings.data_dir / "projects" / "legacy_project" / "private.txt"
    private_file.parent.mkdir(parents=True, exist_ok=True)
    private_file.write_text("private", encoding="utf-8")
    try:
        response = client.get("/files/legacy_project/private.txt")
        assert response.status_code == 404
        assert response.json()["detail"] == "项目不存在或无权访问"
    finally:
        main.app.dependency_overrides.clear()
        engine.dispose()


def test_project_mutation_audit_log_records_authenticated_actor(monkeypatch, tmp_path) -> None:
    client, engine, session_factory = _isolated_app(monkeypatch, tmp_path)
    client.cookies.set("animation_session", "owner-token")
    set_operation_actor(None, "系统")
    try:
        response = client.put(
            "/api/projects/legacy_project/documents",
            json={"kind": "episode", "data": {"updated": True}, "version": 1},
        )
        assert response.status_code == 200
        with session_factory() as db:
            entry = db.query(OperationLog).filter_by(action="document.save").one()
            assert entry.actor_id == "user_owner"
            assert entry.actor_name == "Owner"
    finally:
        main.app.dependency_overrides.clear()
        engine.dispose()


def test_builtin_test_account_is_disabled_unless_explicitly_enabled(monkeypatch, tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'accounts.db'}")
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(engine)
    with session_factory() as db:
        db.add(
            User(
                id="user_admin",
                username="admin",
                name="Admin",
                password_hash="custom-password-hash",
                role="admin",
            )
        )
        db.add(
            User(
                id="user_codex_test",
                username=auth_service.CODEX_TEST_USERNAME,
                name="Built-in test account",
                password_hash="known-password-hash",
                role="producer",
                active=1,
            )
        )
        db.add(
            UserSession(
                token="test-session",
                user_id="user_codex_test",
                expires_at=(datetime.now() + timedelta(hours=1)).isoformat(),
            )
        )
        db.commit()
        monkeypatch.setattr(auth_service.settings, "enable_codex_test_account", False, raising=False)

        migrate_legacy_users(db)

        test_user = db.query(User).filter_by(username=auth_service.CODEX_TEST_USERNAME).one()
        assert test_user.active == 0
        assert db.query(UserSession).filter_by(user_id=test_user.id).count() == 0
