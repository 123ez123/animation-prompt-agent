"""操作日志查询路由。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import OperationLog, Project, User
from ..schemas import OperationLogResponse
from ..services.auth import current_user

router = APIRouter(prefix="/api/logs", tags=["logs"])


@router.get("")
def list_operation_logs(
    project_id: str | None = Query(default=None),
    limit: int = Query(default=120, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> list[OperationLogResponse]:
    query = db.query(OperationLog)
    if user.role != "admin":
        owned = db.query(Project.id).filter(Project.owner_id == user.id)
        query = query.filter(OperationLog.project_id.in_(owned))
    if project_id:
        query = query.filter(OperationLog.project_id == project_id)
    rows = query.order_by(OperationLog.id.desc()).limit(limit).all()
    result: list[OperationLogResponse] = []
    for row in rows:
        try:
            detail = json.loads(row.detail or "{}")
        except json.JSONDecodeError:
            detail = {}
        result.append(OperationLogResponse(
            id=row.id,
            project_id=row.project_id,
            actor_id=row.actor_id,
            actor_name=row.actor_name or "系统",
            action=row.action,
            status=row.status or "success",
            message=row.message or "",
            detail=detail,
            created_at=row.created_at or "",
        ))
    return result
