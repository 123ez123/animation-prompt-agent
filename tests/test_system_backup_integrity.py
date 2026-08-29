import json
import hashlib
import sqlite3
import threading
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import launcher
from backend.app.models import Base, Job, Project
from backend.app.routers.admin_system import _running_jobs
from backend.app.services import system_control


def _valid_db(path: Path, marker: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    try:
        db.execute("CREATE TABLE marker (value TEXT NOT NULL)")
        db.execute("INSERT INTO marker(value) VALUES (?)", (marker,))
        db.commit()
    finally:
        db.close()


def _marker(path: Path) -> str:
    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT value FROM marker").fetchone()[0]
    finally:
        db.close()


def _write_v2_backup(path: Path, backup_id: str, mode: str, db_path: Path, files: dict[str, bytes] | None = None) -> None:
    manifest = {
        "id": backup_id,
        "app": "animation-prompt-agent",
        "format": 2,
        "mode": mode,
        "database_sha256": hashlib.sha256(db_path.read_bytes()).hexdigest(),
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.write(db_path, "data/app.db")
        for name, content in (files or {}).items():
            archive.writestr(f"data/{name}", content)


def test_corrupt_backup_is_rejected_before_current_data_is_replaced(tmp_path, monkeypatch):
    root = tmp_path / "app"
    system = root / ".platform"
    backups = root / ".platform_backups"
    current_db = root / "data" / "app.db"
    _valid_db(current_db, "current-data-must-survive")
    backups.mkdir(parents=True)
    backup_id = "backup-corrupt"
    with zipfile.ZipFile(backups / f"{backup_id}.zip", "w") as archive:
        archive.writestr("manifest.json", json.dumps({
            "id": backup_id,
            "app": "animation-prompt-agent",
            "format": 1,
            "mode": "full",
        }))
        archive.writestr("data/app.db", b"not-a-sqlite-database")

    monkeypatch.setattr(launcher, "ROOT", root)
    monkeypatch.setattr(launcher, "SYSTEM_DIR", system)
    monkeypatch.setattr(launcher, "BACKUP_DIR", backups)

    with pytest.raises(RuntimeError, match="数据库完整性"):
        launcher.restore_backup(backup_id)

    with sqlite3.connect(current_db) as db:
        assert db.execute("SELECT value FROM marker").fetchone()[0] == "current-data-must-survive"


def test_interrupted_restore_recovers_previous_data_before_validating_next_backup(tmp_path, monkeypatch):
    root = tmp_path / "app"
    system = root / ".platform"
    backups = root / ".platform_backups"
    previous_db = system / "restore-previous-data" / "app.db"
    _valid_db(previous_db, "must-recover-after-process-crash")
    backups.mkdir(parents=True)
    backup_id = "backup-corrupt-after-crash"
    with zipfile.ZipFile(backups / f"{backup_id}.zip", "w") as archive:
        archive.writestr("manifest.json", "{}")
        archive.writestr("data/app.db", b"not-a-database")

    monkeypatch.setattr(launcher, "ROOT", root)
    monkeypatch.setattr(launcher, "SYSTEM_DIR", system)
    monkeypatch.setattr(launcher, "BACKUP_DIR", backups)

    with pytest.raises(RuntimeError):
        launcher.restore_backup(backup_id)

    assert _marker(root / "data" / "app.db") == "must-recover-after-process-crash"
    assert not (system / "restore-previous-data").exists()


def test_restore_rejects_manifest_from_another_application(tmp_path, monkeypatch):
    root = tmp_path / "app"
    system = root / ".platform"
    backups = root / ".platform_backups"
    _valid_db(root / "data" / "app.db", "current")
    staged_db = tmp_path / "foreign.db"
    _valid_db(staged_db, "foreign")
    backups.mkdir(parents=True)
    backup_id = "backup-foreign"
    with zipfile.ZipFile(backups / f"{backup_id}.zip", "w") as archive:
        archive.writestr("manifest.json", json.dumps({
            "id": backup_id,
            "app": "another-application",
            "format": 1,
            "mode": "full",
        }))
        archive.write(staged_db, "data/app.db")

    monkeypatch.setattr(launcher, "ROOT", root)
    monkeypatch.setattr(launcher, "SYSTEM_DIR", system)
    monkeypatch.setattr(launcher, "BACKUP_DIR", backups)

    with pytest.raises(RuntimeError, match="备份清单"):
        launcher.restore_backup(backup_id)


def test_restore_rejects_v3_backup_with_missing_declared_media(tmp_path, monkeypatch):
    root = tmp_path / "app"
    system = root / ".platform"
    backups = root / ".platform_backups"
    current_db = root / "data" / "app.db"
    _valid_db(current_db, "current-must-survive")
    backup_db = tmp_path / "backup.db"
    _valid_db(backup_db, "restored")
    backup_id = "backup-missing-media"
    backups.mkdir(parents=True)
    manifest = {
        "id": backup_id,
        "app": "animation-prompt-agent",
        "format": 3,
        "mode": "full",
        "database_sha256": hashlib.sha256(backup_db.read_bytes()).hexdigest(),
        "files": [
            {"path": "data/app.db", "size": backup_db.stat().st_size, "crc32": "00000000"},
            {"path": "data/projects/p1/missing.png", "size": 12, "crc32": "00000000"},
        ],
    }
    with zipfile.ZipFile(backups / f"{backup_id}.zip", "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.write(backup_db, "data/app.db")

    monkeypatch.setattr(launcher, "ROOT", root)
    monkeypatch.setattr(launcher, "SYSTEM_DIR", system)
    monkeypatch.setattr(launcher, "BACKUP_DIR", backups)

    with pytest.raises(RuntimeError, match="文件清单"):
        launcher.restore_backup(backup_id)

    assert _marker(current_db) == "current-must-survive"


def test_failed_archive_write_never_publishes_partial_backup(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    snapshot = tmp_path / "snapshot.db"
    destination = tmp_path / "backups" / "backup-atomic.zip"
    destination.parent.mkdir()
    _valid_db(snapshot, "snapshot")
    media = data_dir / "projects" / "p1" / "frame.png"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"frame")
    original_write = zipfile.ZipFile.write

    def fail_on_media(self, filename, arcname=None, *args, **kwargs):
        if Path(filename) == media:
            assert not destination.exists()
            raise OSError("simulated disk write failure")
        return original_write(self, filename, arcname, *args, **kwargs)

    monkeypatch.setattr(zipfile.ZipFile, "write", fail_on_media)

    with pytest.raises(OSError, match="simulated disk write failure"):
        system_control._publish_backup_archive(
            backup_id="backup-atomic",
            mode="full",
            created_at="2026-08-29T12:00:00",
            snapshot_path=snapshot,
            data_dir=data_dir,
            destination=destination,
        )

    assert not destination.exists()
    assert not destination.with_suffix(".zip.tmp").exists()


def test_backup_slot_is_reserved_before_worker_thread_starts(tmp_path, monkeypatch):
    class DeferredThread:
        def __init__(self, *, target, **_kwargs):
            self.target = target

        def start(self):
            return None

    monkeypatch.setattr(system_control, "SYSTEM_DIR", tmp_path / ".platform")
    monkeypatch.setattr(system_control, "BACKUP_STATUS_FILE", tmp_path / ".platform" / "backup-status.json")
    monkeypatch.setattr(system_control, "_backup_lock", threading.Lock())
    monkeypatch.setattr(system_control, "_backup_reservation", threading.Lock(), raising=False)
    monkeypatch.setattr(system_control.threading, "Thread", DeferredThread)

    system_control.create_backup_async("core", "admin", "Admin")
    with pytest.raises(RuntimeError, match="已有备份任务"):
        system_control.create_backup_async("core", "admin", "Admin")


def test_v3_backup_round_trip_restores_database_and_media(tmp_path, monkeypatch):
    root = tmp_path / "app"
    system = root / ".platform"
    backups = root / ".platform_backups"
    source_data = tmp_path / "backup-source"
    snapshot = tmp_path / "snapshot.db"
    current_db = root / "data" / "app.db"
    _valid_db(snapshot, "restored-v3")
    _valid_db(current_db, "current")
    media = source_data / "projects" / "p1" / "frame.png"
    media.parent.mkdir(parents=True)
    media.write_bytes(b"complete-media")
    backups.mkdir(parents=True)
    backup_id = "backup-v3-round-trip"
    destination = backups / f"{backup_id}.zip"
    system_control._publish_backup_archive(
        backup_id=backup_id,
        mode="full",
        created_at="2026-08-29T12:00:00",
        snapshot_path=snapshot,
        data_dir=source_data,
        destination=destination,
    )

    monkeypatch.setattr(launcher, "ROOT", root)
    monkeypatch.setattr(launcher, "SYSTEM_DIR", system)
    monkeypatch.setattr(launcher, "BACKUP_DIR", backups)
    launcher.restore_backup(backup_id)

    assert _marker(current_db) == "restored-v3"
    assert (root / "data" / "projects" / "p1" / "frame.png").read_bytes() == b"complete-media"


def test_failed_directory_swap_rolls_back_original_data(tmp_path, monkeypatch):
    root = tmp_path / "app"
    system = root / ".platform"
    backups = root / ".platform_backups"
    current_db = root / "data" / "app.db"
    backup_db = tmp_path / "backup.db"
    _valid_db(current_db, "original")
    _valid_db(backup_db, "replacement")
    backup_id = "backup-swap-failure"
    backups.mkdir(parents=True)
    _write_v2_backup(backups / f"{backup_id}.zip", backup_id, "full", backup_db)
    original_replace = Path.replace

    def fail_install(self, target):
        if self == system / "restore-staging" / "data" and Path(target) == root / "data":
            raise OSError("simulated directory swap failure")
        return original_replace(self, target)

    monkeypatch.setattr(launcher, "ROOT", root)
    monkeypatch.setattr(launcher, "SYSTEM_DIR", system)
    monkeypatch.setattr(launcher, "BACKUP_DIR", backups)
    monkeypatch.setattr(Path, "replace", fail_install)

    with pytest.raises(OSError, match="simulated directory swap failure"):
        launcher.restore_backup(backup_id)

    assert _marker(current_db) == "original"
    assert not (system / "restore-previous-data").exists()


@pytest.mark.parametrize("mode", ["core", "full"])
def test_valid_backup_restore_is_atomic_and_core_preserves_current_media(tmp_path, monkeypatch, mode):
    root = tmp_path / "app"
    system = root / ".platform"
    backups = root / ".platform_backups"
    current_db = root / "data" / "app.db"
    _valid_db(current_db, "current")
    current_media = root / "data" / "projects" / "p1" / "current.png"
    current_media.parent.mkdir(parents=True)
    current_media.write_bytes(b"current-media")
    backup_db = tmp_path / f"{mode}.db"
    _valid_db(backup_db, "restored")
    backup_id = f"backup-valid-{mode}"
    backups.mkdir(parents=True)
    _write_v2_backup(
        backups / f"{backup_id}.zip",
        backup_id,
        mode,
        backup_db,
        {"projects/p1/from-backup.png": b"backup-media"} if mode == "full" else None,
    )

    monkeypatch.setattr(launcher, "ROOT", root)
    monkeypatch.setattr(launcher, "SYSTEM_DIR", system)
    monkeypatch.setattr(launcher, "BACKUP_DIR", backups)

    launcher.restore_backup(backup_id)

    assert _marker(current_db) == "restored"
    assert current_media.exists() is (mode == "core")
    assert (root / "data" / "projects" / "p1" / "from-backup.png").exists() is (mode == "full")
    assert not (system / "restore-staging").exists()
    assert not (system / "restore-previous-data").exists()


@pytest.mark.parametrize("status", [
    "created", "submitting", "accepted", "polling", "provider_succeeded",
    "downloading", "persisting", "pending", "running", "reconciling",
    "cancel_requested", "recovering",
])
def test_backup_restore_gate_counts_every_active_durable_phase(tmp_path, status):
    engine = create_engine(f"sqlite:///{tmp_path / 'gate.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Project(id="p_gate", owner_id="", name="恢复门禁"))
    db.add(Job(id=f"j_{status}", project_id="p_gate", kind="render_storyboard", status=status))
    db.add(Job(id=f"j_unknown_{status}", project_id="p_gate", kind="render_storyboard", status="unknown"))
    db.commit()

    assert _running_jobs(db) == 1


def test_admin_ui_blocks_every_data_control_while_jobs_are_active():
    source = Path("frontend/src/pages/AdminSystemPage.tsx").read_text("utf-8")
    assert "const hasRunningJobs = Number(current?.running_jobs || 0) > 0" in source
    assert "disabled={!current?.launcher.online || hasRunningJobs}" in source
    assert source.count("disabled={hasRunningJobs}") >= 2
    assert "任务结束前暂停备份、恢复和重启" in source
