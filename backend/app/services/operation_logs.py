"""操作日志工具。

日志只记录流程节点和必要上下文，不能记录 API Key、完整提示词、音频内容等敏感信息。
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from ..models import OperationLog


def add_operation_log(
    db: Session,
    *,
    action: str,
    message: str,
    project_id: str | None = None,
    status: str = "success",
    detail: dict[str, Any] | None = None,
) -> None:
    """写入操作日志。

    日志写失败不应该阻断主业务，所以调用方通常不用捕获返回值。
    """
    try:
        db.add(OperationLog(
            project_id=project_id,
            action=action,
            status=status,
            message=message,
            detail=json.dumps(detail or {}, ensure_ascii=False),
        ))
    except Exception:
        pass
