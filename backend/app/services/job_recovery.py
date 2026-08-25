"""持久化后台任务的恢复基础设施。

任务的实时状态放在 Job.result，重启所需的不可变输入放在 Job.resume_data。
两者分离后，进程重启不会再把正在运行的任务直接误判为失败。
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from ..models import Job


RECOVERABLE_STATUSES = ("pending", "running", "recovering")


def set_resume_data(job: Job, payload: dict[str, Any]) -> None:
    """保存重启后重新调度所需输入；调用方随后自行 commit。"""
    job.resume_data = json.dumps(payload, ensure_ascii=False)


def get_resume_data(job: Job) -> dict[str, Any]:
    try:
        value = json.loads(job.resume_data or "{}")
    except (TypeError, json.JSONDecodeError):
        value = {}
    return value if isinstance(value, dict) else {}


def mark_recovering(db: Session, job: Job, message: str = "服务恢复后正在继续任务…") -> None:
    """保留 running 兼容前端轮询，同时以 stage 明确展示恢复状态。"""
    job.status = "running"
    try:
        result = json.loads(job.result or "{}")
    except (TypeError, json.JSONDecodeError):
        result = {}
    result.update({"stage": "recovering", "message": message})
    job.result = json.dumps(result, ensure_ascii=False)
    job.error = ""
    db.commit()
