"""文档读写路由（版本化保存）。"""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Document, Project
from ..schemas import DocumentResponse, DocumentSave

router = APIRouter(prefix="/api/projects/{pid}/documents", tags=["documents"])


@router.get("")
def get_document(
    pid: str,
    kind: str = Query("episode"),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    _check_project(pid, db)
    doc = db.query(Document).filter_by(project_id=pid, kind=kind).first()
    if not doc:
        # 所有类型的文档不存在时都返回空数据，前端自行处理
        empty: dict = {"prompts": []} if kind == "prompts" else {}
        return DocumentResponse(id=0, project_id=pid, kind=kind, data=empty, version=0, updated_at="")
    return DocumentResponse(
        id=doc.id,
        project_id=doc.project_id,
        kind=doc.kind,
        data=json.loads(doc.data),
        version=doc.version,
        updated_at=doc.updated_at or "",
    )


@router.put("")
def save_document(pid: str, body: DocumentSave, db: Session = Depends(get_db)):
    _check_project(pid, db)
    doc = db.query(Document).filter_by(project_id=pid, kind=body.kind).first()
    data_str = json.dumps(body.data, ensure_ascii=False)

    if doc:
        if body.version != doc.version:
            raise HTTPException(409, f"版本冲突：客户端版本 {body.version}，服务端版本 {doc.version}")
        doc.data = data_str
        doc.version = doc.version + 1
        doc.updated_at = datetime.now().isoformat(timespec="seconds")
    else:
        doc = Document(project_id=pid, kind=body.kind, data=data_str, version=1)
        db.add(doc)

    db.commit()
    return {"ok": True, "version": doc.version}


def _check_project(pid: str, db: Session):
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
