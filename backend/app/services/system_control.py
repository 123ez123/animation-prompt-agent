"""Administrator-only platform control, backup and launcher protocol."""
from __future__ import annotations

import json
import hashlib
import os
import shutil
import sqlite3
import threading
import zipfile
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from ..config import ROOT, settings

SYSTEM_DIR = ROOT / ".platform"
BACKUP_DIR = ROOT / ".platform_backups"
CONTROL_FILE = SYSTEM_DIR / "control.json"
STATUS_FILE = SYSTEM_DIR / "launcher-status.json"
BACKUP_STATUS_FILE = SYSTEM_DIR / "backup-status.json"
_backup_lock = threading.Lock()
_backup_reservation = threading.Lock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text("utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), "utf-8")
    temp.replace(path)


def launcher_status() -> dict:
    status = _read_json(STATUS_FILE)
    try:
        updated = datetime.fromisoformat(str(status.get("updated_at", "")))
        age = (datetime.now() - updated).total_seconds()
    except (ValueError, TypeError):
        age = 999999
    return {"online": bool(status.get("running") and age < 10), "status": status}


def control_request() -> dict:
    return _read_json(CONTROL_FILE)


def mark_control_audited(request: dict) -> None:
    request["audit_recorded"] = True
    _write_json(CONTROL_FILE, request)


def request_control(action: str, user_id: str, backup_id: str = "") -> dict:
    request = {
        "request_id": str(uuid4()),
        "action": action,
        "status": "pending",
        "requested_at": _now(),
        "requested_by": user_id,
    }
    if backup_id:
        request["backup_id"] = backup_id
    _write_json(CONTROL_FILE, request)
    return request


def backup_status() -> dict:
    return _read_json(BACKUP_STATUS_FILE)


def list_backups() -> list[dict]:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    result: list[dict] = []
    for path in BACKUP_DIR.glob("*.zip"):
        try:
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read("manifest.json"))
            result.append({
                "id": path.stem,
                "filename": path.name,
                "created_at": manifest.get("created_at", ""),
                "mode": manifest.get("mode", "core"),
                "size": path.stat().st_size,
            })
        except (OSError, KeyError, zipfile.BadZipFile, json.JSONDecodeError):
            continue
    return sorted(result, key=lambda item: item["created_at"], reverse=True)


def backup_path(backup_id: str) -> Path | None:
    safe_id = Path(backup_id).stem
    path = BACKUP_DIR / f"{safe_id}.zip"
    return path if path.exists() and path.parent == BACKUP_DIR else None


def _publish_backup_archive(
    *,
    backup_id: str,
    mode: str,
    created_at: str,
    snapshot_path: Path,
    data_dir: Path,
    destination: Path,
) -> None:
    """Build off-path, verify, then atomically publish one backup archive."""
    pending_destination = destination.with_suffix(destination.suffix + ".tmp")
    pending_destination.unlink(missing_ok=True)
    archived_files: list[dict] = []
    try:
        with zipfile.ZipFile(pending_destination, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.write(snapshot_path, "data/app.db")
            info = archive.getinfo("data/app.db")
            archived_files.append({"path": info.filename, "size": info.file_size, "crc32": f"{info.CRC:08x}"})
            for path in data_dir.rglob("*"):
                if not path.is_file() or path.name in {"app.db", "app.db-wal", "app.db-shm"}:
                    continue
                relative = path.relative_to(data_dir)
                if mode == "core" and relative.parts and relative.parts[0] in {"projects", "asset_library"}:
                    continue
                archive_name = (Path("data") / relative).as_posix()
                archive.write(path, archive_name)
                info = archive.getinfo(archive_name)
                archived_files.append({"path": info.filename, "size": info.file_size, "crc32": f"{info.CRC:08x}"})
            manifest = {
                "id": backup_id,
                "created_at": created_at,
                "mode": mode,
                "app": "animation-prompt-agent",
                "format": 3,
                "database_sha256": hashlib.sha256(snapshot_path.read_bytes()).hexdigest(),
                "files": archived_files,
            }
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        with zipfile.ZipFile(pending_destination) as archive:
            broken_member = archive.testzip()
            if broken_member:
                raise RuntimeError(f"备份文件校验失败：{broken_member}")
        pending_destination.replace(destination)
    finally:
        pending_destination.unlink(missing_ok=True)


def create_backup_async(mode: str, actor_id: str, actor_name: str) -> dict:
    if not _backup_reservation.acquire(blocking=False):
        raise RuntimeError("已有备份任务正在运行")
    backup_id = f"backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:6]}"
    initial = {"id": backup_id, "mode": mode, "status": "running", "progress": "准备备份", "created_at": _now()}
    try:
        _write_json(BACKUP_STATUS_FILE, initial)
    except Exception:
        _backup_reservation.release()
        raise

    def worker() -> None:
        from ..database import SessionLocal, ensure_schema_migrations
        from .operation_logs import add_operation_log

        def audit(action: str, message: str, status: str, detail: dict) -> None:
            try:
                ensure_schema_migrations()
                with SessionLocal() as db:
                    add_operation_log(db, action=action, status=status, message=message, detail=detail, actor_id=actor_id, actor_name=actor_name)
                    db.commit()
            except Exception:
                # 审计属于辅助链路，不能把已经完成的备份改判为失败。
                pass

        with _backup_lock:
            temp_dir = SYSTEM_DIR / f"backup-temp-{backup_id}"
            destination = BACKUP_DIR / f"{backup_id}.zip"
            try:
                BACKUP_DIR.mkdir(parents=True, exist_ok=True)
                temp_dir.mkdir(parents=True, exist_ok=True)
                _write_json(BACKUP_STATUS_FILE, {**initial, "progress": "正在创建数据库一致性快照"})
                source_db = sqlite3.connect(str(settings.data_dir / "app.db"))
                target_db = sqlite3.connect(str(temp_dir / "app.db"))
                try:
                    source_db.backup(target_db)
                finally:
                    target_db.close()
                    source_db.close()

                snapshot_path = temp_dir / "app.db"
                check_db = sqlite3.connect(str(snapshot_path))
                try:
                    integrity = check_db.execute("PRAGMA integrity_check").fetchone()
                finally:
                    check_db.close()
                if not integrity or str(integrity[0]).lower() != "ok":
                    raise RuntimeError(f"数据库快照完整性检查失败：{integrity[0] if integrity else '无结果'}")
                _write_json(BACKUP_STATUS_FILE, {**initial, "progress": "正在压缩备份文件"})
                _publish_backup_archive(
                    backup_id=backup_id,
                    mode=mode,
                    created_at=_now(),
                    snapshot_path=snapshot_path,
                    data_dir=settings.data_dir,
                    destination=destination,
                )
                final = {**initial, "status": "success", "progress": "备份完成", "finished_at": _now(), "size": destination.stat().st_size}
                _write_json(BACKUP_STATUS_FILE, final)
                audit("system.backup.complete", f"平台备份完成：{backup_id}", "success", {"mode": mode, "size": destination.stat().st_size})
            except Exception as exc:
                destination.unlink(missing_ok=True)
                _write_json(BACKUP_STATUS_FILE, {**initial, "status": "failed", "progress": "备份失败", "error": str(exc)[:500], "finished_at": _now()})
                audit("system.backup.failed", "平台备份失败", "failed", {"error": str(exc)[:300]})
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)
                _backup_reservation.release()

    thread = threading.Thread(target=worker, name=f"backup-{backup_id}", daemon=True)
    try:
        thread.start()
    except Exception:
        _backup_reservation.release()
        raise
    return initial
