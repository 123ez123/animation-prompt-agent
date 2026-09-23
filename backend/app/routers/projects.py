"""项目管理路由。"""
from __future__ import annotations

import secrets
import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Document, Project, ProjectFolder, User
from ..services.auth import current_user
from ..schemas import ProjectCreate, ProjectFolderCreate, ProjectFolderResponse, ProjectResponse, ProjectUpdate
from ..services.asset_library import normalize_series_id
from ..services.operation_logs import add_operation_log

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _pid() -> str:
    return f"p_{secrets.token_hex(4)}"


def _project_thumbnail(pid: str, db: Session) -> str:
    """从项目资产里找第一张 ready 图片，作为项目列表缩略图。声音资产不参与封面。"""
    doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not doc:
        return ""
    try:
        data = json.loads(doc.data)
    except json.JSONDecodeError:
        return ""
    for asset in data.get("assets", []):
        if asset.get("type") == "sound":
            continue
        path = str(asset.get("path", "")).strip()
        if asset.get("status") == "ready" and path:
            return path
    return ""


def _project_response(project: Project, db: Session) -> ProjectResponse:
    return ProjectResponse(
        id=project.id,
        folder_id=project.folder_id or "",
        name=project.name,
        visual_style=project.visual_style or "",
        target_model=project.target_model or "Seedance 2.0",
        script_text=project.script_text or "",
        created_at=project.created_at or "",
        thumbnail_url=_project_thumbnail(project.id, db),
        deleted_at=project.deleted_at or "",
    )


def _active_projects(db: Session, user: User | None = None):
    """只查询未删除项目。旧数据库里 deleted_at 可能为 NULL，所以同时兼容空值。"""
    query = db.query(Project).filter(or_(Project.deleted_at == "", Project.deleted_at.is_(None)))
    return query if not user or user.role == "admin" else query.filter(Project.owner_id == user.id)


def _deleted_projects(db: Session, user: User | None = None):
    query = db.query(Project).filter(Project.deleted_at != "", Project.deleted_at.is_not(None))
    return query if not user or user.role == "admin" else query.filter(Project.owner_id == user.id)


def _folder_response(folder: ProjectFolder) -> ProjectFolderResponse:
    return ProjectFolderResponse(
        id=folder.id,
        name=folder.name,
        created_at=folder.created_at or "",
    )


@router.get("")
def list_projects(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[ProjectResponse]:
    projects = _active_projects(db, user).order_by(Project.created_at.desc()).all()
    return [_project_response(p, db) for p in projects]


@router.get("/folders")
def list_project_folders(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[ProjectFolderResponse]:
    folders = db.query(ProjectFolder).filter(ProjectFolder.owner_id == user.id).order_by(ProjectFolder.created_at.asc()).all()
    return [_folder_response(folder) for folder in folders]


@router.post("/folders", status_code=201)
def create_project_folder(body: ProjectFolderCreate, db: Session = Depends(get_db), user: User = Depends(current_user)) -> ProjectFolderResponse:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "文件夹名称不能为空")
    exists = db.query(ProjectFolder).filter(ProjectFolder.name == name, ProjectFolder.owner_id == user.id).first()
    if exists:
        raise HTTPException(400, "文件夹名称已存在")

    folder = ProjectFolder(id=f"f_{secrets.token_hex(4)}", name=name, owner_id=user.id)
    db.add(folder)
    add_operation_log(
        db,
        action="project_folder.create",
        message=f"新建项目文件夹：{name}",
        detail={"folder_id": folder.id},
    )
    db.commit()
    return _folder_response(folder)


@router.delete("/folders/{folder_id}")
def delete_project_folder(folder_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    folder = db.query(ProjectFolder).filter_by(id=folder_id, owner_id=user.id).first()
    if not folder:
        raise HTTPException(404, "文件夹不存在")

    moved_count = db.query(Project).filter(Project.folder_id == folder_id, Project.owner_id == user.id).update({"folder_id": ""})
    folder_name = folder.name
    db.delete(folder)
    add_operation_log(
        db,
        action="project_folder.delete",
        message=f"删除项目文件夹：{folder_name}",
        detail={"folder_id": folder_id, "moved_projects": moved_count},
    )
    db.commit()
    return {"ok": True, "moved_projects": moved_count}


@router.post("", status_code=201)
def create_project(body: ProjectCreate, db: Session = Depends(get_db), user: User = Depends(current_user)) -> ProjectResponse:
    pid = _pid()
    project = Project(
        id=pid, owner_id=user.id,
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
            "director_overview_status": "draft",
            "director_overview_source": "",
            "director_overview_version": 0,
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
    add_operation_log(
        db,
        project_id=pid,
        action="project.create",
        message=f"创建项目：{body.name}",
        detail={"target_model": body.target_model, "visual_style": body.visual_style},
    )
    db.commit()

    return _project_response(project, db)


@router.get("/trash")
def list_deleted_projects(db: Session = Depends(get_db), user: User = Depends(current_user)) -> list[ProjectResponse]:
    """回收站列表。当前前端未展示，主要用于误删后的人工恢复。"""
    projects = _deleted_projects(db, user).order_by(Project.deleted_at.desc()).all()
    return [_project_response(p, db) for p in projects]


@router.get("/{pid}")
def get_project(pid: str, db: Session = Depends(get_db), user: User = Depends(current_user)) -> ProjectResponse:
    p = _active_projects(db, user).filter(Project.id == pid).first()
    if not p:
        raise HTTPException(404, "项目不存在")
    return _project_response(p, db)


@router.patch("/{pid}")
def update_project(pid: str, body: ProjectUpdate, db: Session = Depends(get_db), user: User = Depends(current_user)) -> ProjectResponse:
    p = _active_projects(db, user).filter(Project.id == pid).first()
    if not p:
        raise HTTPException(404, "项目不存在")

    if body.name is not None:
        new_name = body.name.strip()
        if not new_name:
            raise HTTPException(400, "项目名称不能为空")
        p.name = new_name

        # 项目名也存在 episode 文档里；这里同步更新，避免首页和项目内部显示不一致。
        doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if doc:
            try:
                data = json.loads(doc.data)
                data.setdefault("project", {})["name"] = new_name
                data.setdefault("episode", {})["project_name"] = new_name
                doc.data = json.dumps(data, ensure_ascii=False)
            except json.JSONDecodeError:
                pass
        add_operation_log(
            db,
            project_id=pid,
            action="project.rename",
            message=f"重命名项目：{p.name}",
            detail={"name": new_name},
        )

    if body.folder_id is not None:
        folder_id = body.folder_id.strip()
        if folder_id:
            folder = db.query(ProjectFolder).filter_by(id=folder_id, owner_id=user.id).first()
            if not folder:
                raise HTTPException(404, "文件夹不存在")
        p.folder_id = folder_id
        add_operation_log(
            db,
            project_id=pid,
            action="project.move_folder",
            message=f"移动项目到文件夹：{folder_id or '未分类'}",
            detail={"folder_id": folder_id},
        )

    if body.visual_style is not None:
        visual_style = body.visual_style.strip()
        p.visual_style = visual_style

        # Project.visual_style is authoritative. These legacy fields remain a
        # compatibility snapshot for old exports/clients, never a generation input.
        doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if doc:
            try:
                data = json.loads(doc.data)
                data.setdefault("project", {})["visual_style"] = visual_style
                data.setdefault("episode", {})["visual_style"] = visual_style
                doc.data = json.dumps(data, ensure_ascii=False)
                doc.version = (doc.version or 0) + 1
            except json.JSONDecodeError:
                pass
        add_operation_log(
            db,
            project_id=pid,
            action="project.visual_style.update",
            message="更新项目视觉风格",
            detail={"visual_style": visual_style},
        )

    db.commit()
    db.refresh(p)
    return _project_response(p, db)


@router.post("/{pid}/restore")
def restore_project(pid: str, db: Session = Depends(get_db), user: User = Depends(current_user)) -> ProjectResponse:
    p = _deleted_projects(db, user).filter(Project.id == pid).first()
    if not p:
        raise HTTPException(404, "回收站中未找到项目")
    p.deleted_at = ""
    add_operation_log(db, project_id=pid, action="project.restore", message=f"恢复项目：{p.name}")
    db.commit()
    db.refresh(p)
    return _project_response(p, db)


@router.delete("/{pid}")
def delete_project(pid: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    p = _active_projects(db, user).filter(Project.id == pid).first()
    if not p:
        raise HTTPException(404, "项目不存在")
    # 软删除：不物理删除项目、文档和素材文件，只从正常列表隐藏。
    p.deleted_at = datetime.now().isoformat(timespec="seconds")
    add_operation_log(db, project_id=pid, action="project.delete", message=f"移入回收站：{p.name}")
    db.commit()
    return {"ok": True}
