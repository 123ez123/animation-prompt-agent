"""项目管理路由。"""
from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Document, Project
from ..schemas import ProjectCreate, ProjectResponse
from ..services.asset_library import normalize_series_id

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _pid() -> str:
    return f"p_{secrets.token_hex(4)}"


@router.get("")
def list_projects(db: Session = Depends(get_db)) -> list[ProjectResponse]:
    projects = db.query(Project).order_by(Project.created_at.desc()).all()
    return [
        ProjectResponse(
            id=p.id,
            name=p.name,
            visual_style=p.visual_style or "",
            target_model=p.target_model or "Seedance 2.0",
            script_text=p.script_text or "",
            created_at=p.created_at or "",
        )
        for p in projects
    ]


@router.post("", status_code=201)
def create_project(body: ProjectCreate, db: Session = Depends(get_db)) -> ProjectResponse:
    pid = _pid()
    project = Project(
        id=pid,
        name=body.name,
        visual_style=body.visual_style,
        target_model=body.target_model,
        script_text=body.script,
    )
    db.add(project)
    db.flush()  # 确保 project 写入后才能创建关联的 document
    series_id = normalize_series_id(body.name)

    # 创建初始 episode 文档
    import json
    ep_data = {
        "project": {"name": body.name, "visual_style": body.visual_style, "series_id": series_id},
        "episode": {
            "episode_id": "EP001",
            "series_id": series_id,
            "project_name": body.name,
            "theme": "",
            "summary": "",
            "director_overview": "",
            "visual_style": body.visual_style,
            "target_model": body.target_model,
            "review_status": "pending",
        },
        "workflow": {"phase": "script_analysis", "approvals": {"preproduction": False}},
        "analysis": {
            "scenes": [], "characters": [], "props": [], "vehicles": [],
            "estimated_total_duration_sec": 0, "duration_method": "",
            "animatic_validation_items": [],
        },
        "assets": [],
        "segments": [],
    }
    doc = Document(project_id=pid, kind="episode", data=json.dumps(ep_data, ensure_ascii=False), version=1)
    db.add(doc)
    db.commit()

    return ProjectResponse(
        id=project.id,
        name=project.name,
        visual_style=project.visual_style or "",
        target_model=project.target_model or "Seedance 2.0",
        script_text=project.script_text or "",
        created_at=project.created_at or "",
    )


@router.get("/{pid}")
def get_project(pid: str, db: Session = Depends(get_db)) -> ProjectResponse:
    p = db.query(Project).filter_by(id=pid).first()
    if not p:
        raise HTTPException(404, "项目不存在")
    return ProjectResponse(
        id=p.id,
        name=p.name,
        visual_style=p.visual_style or "",
        target_model=p.target_model or "Seedance 2.0",
        script_text=p.script_text or "",
        created_at=p.created_at or "",
    )


@router.delete("/{pid}")
def delete_project(pid: str, db: Session = Depends(get_db)):
    p = db.query(Project).filter_by(id=pid).first()
    if not p:
        raise HTTPException(404, "项目不存在")
    db.delete(p)
    db.commit()
    return {"ok": True}
