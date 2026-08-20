"""操作日志工具。

日志只记录流程节点和必要上下文，不能记录 API Key、完整提示词、音频内容等敏感信息。
"""
from __future__ import annotations

import json
from contextvars import ContextVar
from typing import Any

from sqlalchemy.orm import Session

from ..models import OperationLog

_actor_context: ContextVar[tuple[str | None, str] | None] = ContextVar("operation_log_actor", default=None)


def set_operation_actor(user_id: str | None, user_name: str) -> None:
    _actor_context.set((user_id, user_name or "系统"))


def add_operation_log(
    db: Session,
    *,
    action: str,
    message: str,
    project_id: str | None = None,
    status: str = "success",
    detail: dict[str, Any] | None = None,
    actor_id: str | None = None,
    actor_name: str | None = None,
) -> None:
    """写入操作日志。

    日志写失败不应该阻断主业务，所以调用方通常不用捕获返回值。
    """
    try:
        contextual_actor = _actor_context.get()
        resolved_actor_id = actor_id if actor_id is not None else (contextual_actor[0] if contextual_actor else None)
        resolved_actor_name = actor_name or (contextual_actor[1] if contextual_actor else "系统")
        db.add(OperationLog(
            project_id=project_id,
            actor_id=resolved_actor_id,
            actor_name=resolved_actor_name,
            action=action,
            status=status,
            message=message,
            detail=json.dumps(detail or {}, ensure_ascii=False),
        ))
    except Exception:
        pass
