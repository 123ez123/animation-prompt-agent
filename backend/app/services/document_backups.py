"""文档自动快照备份。

这个模块只做一件事：当 episode/prompts/storyboard 这类 JSON 文档被覆盖前，
把旧内容写到 data/projects/{project_id}/backups/{kind}/ 里，方便误操作后找回。
"""
from __future__ import annotations

import re
from datetime import datetime

from sqlalchemy import event, inspect

from ..models import Document
from .storage import project_data_dir

_REGISTERED = False
_MAX_BACKUPS_PER_KIND = 80


def _safe_kind(kind: str) -> str:
    return re.sub(r"[^0-9a-zA-Z_-]+", "-", kind).strip("-") or "document"


def backup_document_snapshot(project_id: str, kind: str, version: int, data: str) -> None:
    """保存单个文档旧版本。

    备份失败不能影响用户保存，所以调用方会吞掉异常。
    """
    backup_dir = project_data_dir(project_id) / "backups" / _safe_kind(kind)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = backup_dir / f"v{int(version or 0):04d}-{stamp}.json"
    path.write_text(data, encoding="utf-8")

    # 控制备份数量，防止长期使用后无限增长。
    backups = sorted(backup_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[_MAX_BACKUPS_PER_KIND:]:
        try:
            old.unlink()
        except OSError:
            pass


def register_document_backup_events() -> None:
    """注册 SQLAlchemy 事件：Document.data 更新前自动备份旧内容。"""
    global _REGISTERED
    if _REGISTERED:
        return
    _REGISTERED = True

    @event.listens_for(Document, "before_update")
    def _backup_before_update(_mapper, _connection, target: Document) -> None:
        history = inspect(target).attrs.data.history
        if not history.has_changes() or not history.deleted:
            return
        old_data = history.deleted[0]
        if not isinstance(old_data, str) or not old_data:
            return
        try:
            backup_document_snapshot(
                project_id=str(target.project_id),
                kind=str(target.kind),
                version=int(target.version or 0),
                data=old_data,
            )
        except OSError:
            # 备份失败不阻断保存；用户当前操作优先完成。
            pass
