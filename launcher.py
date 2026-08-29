#!/usr/bin/env python3
"""External Windows-safe process supervisor for web restart and backup restore."""
from __future__ import annotations

import json
import hashlib
import shutil
import sqlite3
import subprocess
import sys
import time
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SYSTEM_DIR = ROOT / ".platform"
BACKUP_DIR = ROOT / ".platform_backups"
CONTROL_FILE = SYSTEM_DIR / "control.json"
STATUS_FILE = SYSTEM_DIR / "launcher-status.json"
LOCK_FILE = SYSTEM_DIR / "launcher.lock"
SERVER_LOG = SYSTEM_DIR / "server.log"


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text("utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), "utf-8")
    temp.replace(path)


def update_status(child: subprocess.Popen | None, **extra) -> None:
    previous = read_json(STATUS_FILE)
    write_json(STATUS_FILE, {
        **previous,
        "launcher": "animation-platform-launcher",
        "running": True,
        "launcher_pid": __import__("os").getpid(),
        "backend_pid": child.pid if child and child.poll() is None else None,
        "updated_at": now(),
        **extra,
    })


def stop_child(child: subprocess.Popen) -> None:
    if child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=15)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=5)


def start_child() -> subprocess.Popen:
    SYSTEM_DIR.mkdir(parents=True, exist_ok=True)
    log = SERVER_LOG.open("a", encoding="utf-8")
    try:
        return subprocess.Popen(
            [sys.executable, str(ROOT / "run.py")],
            cwd=str(ROOT),
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    finally:
        log.close()


def safe_extract(archive: zipfile.ZipFile, destination: Path) -> None:
    resolved = destination.resolve()
    for member in archive.infolist():
        target = (destination / member.filename).resolve()
        if target != resolved and resolved not in target.parents:
            raise RuntimeError("备份包含不安全路径")
    archive.extractall(destination)


def validate_manifest(manifest: object, backup_id: str) -> dict:
    if not isinstance(manifest, dict):
        raise RuntimeError("备份清单无效")
    if manifest.get("app") != "animation-prompt-agent":
        raise RuntimeError("备份清单不属于当前平台")
    if manifest.get("mode") not in {"core", "full"}:
        raise RuntimeError("备份清单模式无效")
    if manifest.get("format") not in {1, 2, 3}:
        raise RuntimeError("备份清单版本不受支持")
    if str(manifest.get("id") or "") != backup_id:
        raise RuntimeError("备份清单 ID 与文件不一致")
    return manifest


def validate_archive_inventory(archive: zipfile.ZipFile, manifest: dict) -> None:
    if int(manifest.get("format") or 0) < 3:
        return
    declared = manifest.get("files")
    if not isinstance(declared, list) or not declared:
        raise RuntimeError("备份文件清单无效")

    expected: dict[str, tuple[int, str]] = {}
    for item in declared:
        if not isinstance(item, dict):
            raise RuntimeError("备份文件清单无效")
        path = str(item.get("path") or "")
        try:
            size = int(item.get("size"))
        except (TypeError, ValueError) as exc:
            raise RuntimeError("备份文件清单无效") from exc
        crc32 = str(item.get("crc32") or "").lower()
        valid_crc32 = len(crc32) == 8 and all(character in "0123456789abcdef" for character in crc32)
        if not path.startswith("data/") or path.endswith("/") or size < 0 or path in expected or not valid_crc32:
            raise RuntimeError("备份文件清单无效")
        expected[path] = (size, crc32)

    actual: dict[str, tuple[int, str]] = {}
    for info in archive.infolist():
        if info.is_dir() or info.filename == "manifest.json":
            continue
        if info.filename in actual:
            raise RuntimeError("备份文件清单存在重复路径")
        actual[info.filename] = (info.file_size, f"{info.CRC:08x}")

    if expected.keys() != actual.keys():
        raise RuntimeError("备份文件清单与压缩包内容不一致")
    for path, (size, crc32) in expected.items():
        actual_size, actual_crc32 = actual[path]
        if size != actual_size or crc32 != actual_crc32:
            raise RuntimeError(f"备份文件清单校验失败：{path}")


def validate_sqlite_database(path: Path) -> None:
    try:
        connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            result = connection.execute("PRAGMA integrity_check").fetchone()
            if not result or str(result[0]).lower() != "ok":
                raise RuntimeError(f"数据库完整性检查失败：{result[0] if result else '无结果'}")
            connection.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
        finally:
            connection.close()
    except (sqlite3.DatabaseError, OSError) as exc:
        raise RuntimeError(f"数据库完整性检查失败：{exc}") from exc


def recover_interrupted_restore() -> None:
    """Repair the only ambiguous state left by a process crash during data swap."""
    current_data = ROOT / "data"
    staging = SYSTEM_DIR / "restore-staging"
    previous = SYSTEM_DIR / "restore-previous-data"

    if previous.exists():
        if current_data.exists():
            # The restored directory was already installed; only cleanup was
            # interrupted. The current directory is the completed new state.
            shutil.rmtree(previous)
        else:
            # The process stopped after moving current data out of the way but
            # before installing the validated restore. Put the known-good data
            # back before validating or attempting any later restore.
            current_data.parent.mkdir(parents=True, exist_ok=True)
            previous.replace(current_data)
    shutil.rmtree(staging, ignore_errors=True)


def restore_backup(backup_id: str) -> None:
    recover_interrupted_restore()
    backup_path = BACKUP_DIR / f"{Path(backup_id).stem}.zip"
    if not backup_path.exists():
        raise RuntimeError("备份文件不存在")
    staging = SYSTEM_DIR / "restore-staging"
    previous = SYSTEM_DIR / "restore-previous-data"
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(previous, ignore_errors=True)
    staging.mkdir(parents=True)
    current_data = ROOT / "data"
    swapped = False
    try:
        with zipfile.ZipFile(backup_path) as archive:
            if "manifest.json" not in archive.namelist() or "data/app.db" not in archive.namelist():
                raise RuntimeError("备份格式无效")
            broken_member = archive.testzip()
            if broken_member:
                raise RuntimeError(f"备份文件校验失败：{broken_member}")
            try:
                manifest = validate_manifest(json.loads(archive.read("manifest.json")), backup_id)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise RuntimeError("备份清单无效") from exc
            validate_archive_inventory(archive, manifest)
            safe_extract(archive, staging)
        restored_data = staging / "data"
        restored_db = restored_data / "app.db"
        validate_sqlite_database(restored_db)
        expected_hash = str(manifest.get("database_sha256") or "")
        if int(manifest.get("format") or 0) >= 2:
            actual_hash = hashlib.sha256(restored_db.read_bytes()).hexdigest()
            if not expected_hash or actual_hash != expected_hash:
                raise RuntimeError("备份数据库摘要校验失败")

        # 核心备份不包含大型媒体。恢复时以当前 data 为底，再覆盖数据库和配置，
        # 绝不能因为恢复核心备份而删除项目图片、声音或视频。
        if manifest.get("mode") == "core" and current_data.exists():
            merged = staging / "merged-data"
            shutil.copytree(current_data, merged)
            for item in restored_data.rglob("*"):
                relative = item.relative_to(restored_data)
                target = merged / relative
                if item.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, target)
            shutil.rmtree(restored_data)
            merged.replace(restored_data)

        try:
            if current_data.exists():
                current_data.replace(previous)
            restored_data.replace(current_data)
            swapped = True
        except Exception:
            if current_data.exists() and previous.exists():
                shutil.rmtree(current_data, ignore_errors=True)
            if not current_data.exists() and previous.exists():
                previous.replace(current_data)
            raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        if swapped:
            shutil.rmtree(previous, ignore_errors=True)


def main() -> int:
    SYSTEM_DIR.mkdir(parents=True, exist_ok=True)
    lock_handle = LOCK_FILE.open("a+b")
    lock_handle.seek(0)
    lock_handle.write(b"0")
    lock_handle.flush()
    try:
        if sys.platform == "win32":
            import msvcrt
            lock_handle.seek(0)
            msvcrt.locking(lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("平台启动器已经在运行，本次启动已取消。")
        lock_handle.close()
        return 2
    child: subprocess.Popen | None = None
    last_request = ""
    try:
        try:
            recover_interrupted_restore()
        except Exception as exc:
            message = f"检测到未完成的恢复，但自动恢复旧数据失败：{exc}"
            print(message)
            update_status(None, running=False, recovery_error=message)
            return 1
        while True:
            if child is None or child.poll() is not None:
                child = start_child()
                update_status(child, started_at=now())
            request = read_json(CONTROL_FILE)
            request_id = str(request.get("request_id", ""))
            if request_id and request_id != last_request and request.get("status") == "pending":
                last_request = request_id
                request["status"] = "running"
                request["started_at"] = now()
                write_json(CONTROL_FILE, request)
                stop_child(child)
                child = None
                try:
                    if request.get("action") == "restore":
                        restore_backup(str(request.get("backup_id", "")))
                    elif request.get("action") != "restart":
                        raise RuntimeError("不支持的控制操作")
                    request["status"] = "done"
                    request["finished_at"] = now()
                    request["audit_recorded"] = False
                    write_json(CONTROL_FILE, request)
                    child = start_child()
                    update_status(child, last_restart_at=now(), last_request_id=request_id)
                except Exception as exc:
                    request["status"] = "failed"
                    request["error"] = str(exc)[:500]
                    request["finished_at"] = now()
                    write_json(CONTROL_FILE, request)
            update_status(child)
            time.sleep(2)
    except KeyboardInterrupt:
        return 0
    finally:
        if child:
            stop_child(child)
        update_status(None, running=False, stopped_at=now())
        lock_handle.close()


if __name__ == "__main__":
    raise SystemExit(main())
