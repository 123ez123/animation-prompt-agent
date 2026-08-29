from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import Job, User
from ..services.auth import require_admin
from ..services.operation_logs import add_operation_log
from ..services.job_submission import ACTIVE_STATUSES
from ..services.system_control import backup_path, backup_status, control_request, create_backup_async, launcher_status, list_backups, request_control

router = APIRouter(prefix="/api/admin/system", tags=["admin-system"], dependencies=[Depends(require_admin)])


class BackupCreate(BaseModel):
    mode: str = "core"


def _running_jobs(db: Session) -> int:
    # `unknown` is a stopped operator-review hold; every other durable active
    # phase can still mutate the database or media tree and must block control
    # operations that require a stable snapshot.
    return db.query(Job).filter(Job.status.in_(sorted(ACTIVE_STATUSES - {"unknown"}))).count()


@router.get("/status")
def status(db: Session = Depends(get_db)):
    return {
        "server_pid": os.getpid(),
        "launcher": launcher_status(),
        "control_request": control_request(),
        "backup_task": backup_status(),
        "running_jobs": _running_jobs(db),
        "security": {
            "auth_dev_bypass": settings.auth_dev_bypass,
            "login_required": not settings.auth_dev_bypass,
            "settings_admin_only": True,
            "tenant_isolation": True,
        },
    }


@router.post("/restart", status_code=202)
def restart(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    launcher = launcher_status()
    if not launcher["online"]:
        raise HTTPException(409, "当前不是由平台启动器运行，无法从网页安全重启")
    running = _running_jobs(db)
    if running:
        raise HTTPException(409, f"当前有 {running} 个生成任务运行中，请等待完成后再重启")
    request = request_control("restart", admin.id)
    add_operation_log(db, action="system.restart.request", status="running", message="管理员请求重启平台", detail={"request_id": request["request_id"]}, actor_id=admin.id, actor_name=admin.name)
    db.commit()
    return {"request": request, "message": "重启请求已发送，页面将在服务恢复后自动更新"}


@router.get("/backups")
def backups():
    return {"items": list_backups(), "task": backup_status()}


@router.post("/backups", status_code=202)
def create_backup(body: BackupCreate, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    mode = body.mode if body.mode in {"core", "full"} else "core"
    running = _running_jobs(db)
    if running:
        raise HTTPException(409, f"当前有 {running} 个生成任务运行中，请等待完成后再创建一致性备份")
    try:
        task = create_backup_async(mode, admin.id, admin.name)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    add_operation_log(db, action="system.backup.submit", status="running", message="提交平台备份", detail={"backup_id": task["id"], "mode": mode}, actor_id=admin.id, actor_name=admin.name)
    db.commit()
    return task


@router.get("/backups/{backup_id}/download")
def download_backup(backup_id: str):
    path = backup_path(backup_id)
    if not path:
        raise HTTPException(404, "备份不存在")
    return FileResponse(path, filename=path.name, media_type="application/zip")


@router.post("/backups/{backup_id}/restore", status_code=202)
def restore_backup(backup_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    if not backup_path(backup_id):
        raise HTTPException(404, "备份不存在")
    if not launcher_status()["online"]:
        raise HTTPException(409, "恢复需要平台启动器在线")
    running = _running_jobs(db)
    if running:
        raise HTTPException(409, f"当前有 {running} 个生成任务运行中，不能恢复备份")
    request = request_control("restore", admin.id, backup_id)
    add_operation_log(db, action="system.restore.request", status="running", message=f"请求恢复平台备份：{backup_id}", detail={"request_id": request["request_id"]}, actor_id=admin.id, actor_name=admin.name)
    db.commit()
    return {"request": request, "message": "恢复请求已发送，恢复完成后平台会自动启动"}
