"""文档读写路由（版本化保存）。"""
from __future__ import annotations

import json
import time
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Document, Project
from ..schemas import DocumentResponse, DocumentSave
from ..services.operation_logs import add_operation_log
from ..services.provenance import stable_fingerprint

router = APIRouter(prefix="/api/projects/{pid}/documents", tags=["documents"])


@router.delete("/prompts/{segment_id}")
def delete_prompt_card(pid: str, segment_id: str, db: Session = Depends(get_db)):
    prompt_doc = db.query(Document).filter_by(project_id=pid, kind="prompts").first()
    if not prompt_doc:
        raise HTTPException(404, "提示词文档不存在")
    data = json.loads(prompt_doc.data)
    prompts = list(data.get("prompts") or [])
    removed = next((item for item in prompts if str(item.get("segment_id")) == segment_id), None)
    if not removed:
        raise HTTPException(404, "提示词卡片不存在")
    data["prompts"] = [item for item in prompts if str(item.get("segment_id")) != segment_id]
    data["deleted_segment_ids"] = list(dict.fromkeys([*(data.get("deleted_segment_ids") or []), segment_id]))
    prompt_doc.data = json.dumps(data, ensure_ascii=False)
    prompt_doc.version = (prompt_doc.version or 0) + 1

    storyboard_doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    if storyboard_doc:
        try:
            storyboard = json.loads(storyboard_doc.data)
            changed = False
            for node in storyboard.get("nodes", []):
                node_data = node.get("data") or {}
                node_segment = str(node_data.get("segmentId") or node.get("id") or "")
                if node.get("type") == "storyboardNode" and node_segment == segment_id:
                    node_data["preview"] = ""
                    node_data["prompt"] = ""
                    node["data"] = node_data
                    changed = True
            if changed:
                storyboard_doc.data = json.dumps(storyboard, ensure_ascii=False)
                storyboard_doc.version = (storyboard_doc.version or 0) + 1
        except (TypeError, json.JSONDecodeError):
            pass
    add_operation_log(db, project_id=pid, action="prompt.card.delete", message=f"删除提示词卡片：{segment_id}", detail={"segment_id": segment_id})
    db.commit()
    return {"ok": True, "version": prompt_doc.version, "segment_id": segment_id}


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
    payload = body.data
    if body.kind == "episode" and isinstance(payload, dict):
        payload = {**payload, "episode": {**(payload.get("episode") or {})}}
        previous: dict = {}
        if doc:
            try:
                previous = json.loads(doc.data)
            except (TypeError, json.JSONDecodeError):
                previous = {}
        previous_episode = previous.get("episode") or {}
        next_episode = payload["episode"]
        previous_overview = str(previous_episode.get("director_overview") or "")
        next_overview = str(next_episode.get("director_overview") or "")
        if next_overview != previous_overview:
            had_confirmation = bool(previous_episode.get("director_overview_confirmed_hash"))
            next_episode.update({
                "director_overview_status": "needs_reconfirm" if had_confirmation else "draft",
                "director_overview_source": (
                    "ai_edited" if previous_episode.get("director_overview_source") in {"ai", "ai_edited"} else "manual"
                ),
                "director_overview_version": int(previous_episode.get("director_overview_version") or 0) + 1,
                "director_overview_draft_hash": stable_fingerprint({"text": next_overview.strip()}),
            })
            # 保留上一版确认快照和确认信息，供审计与后续差异比较；当前文本只有
            # 重新点击确认后才会获得新的 confirmed_hash。
            for key in (
                "director_overview_confirmed_hash",
                "director_overview_confirmed_text",
                "director_overview_confirmed_at",
                "director_overview_confirmed_by",
                "director_overview_confirmed_by_name",
            ):
                if previous_episode.get(key) and key not in next_episode:
                    next_episode[key] = previous_episode[key]
    # 普通编辑保存提示词时，前端可能只提交 prompts。保留服务端已有的删除墓碑，
    # 避免已删除卡片在无限画布重新加载时被剧本兜底内容“复活”。
    if body.kind == "prompts" and doc and isinstance(payload, dict) and "deleted_segment_ids" not in payload:
        try:
            previous = json.loads(doc.data)
        except (TypeError, json.JSONDecodeError):
            previous = {}
        if isinstance(previous, dict) and previous.get("deleted_segment_ids"):
            payload = {**payload, "deleted_segment_ids": previous["deleted_segment_ids"]}
    data_str = json.dumps(payload, ensure_ascii=False)

    if doc:
        if body.version != doc.version:
            raise HTTPException(409, f"版本冲突：客户端版本 {body.version}，服务端版本 {doc.version}")
        doc.data = data_str
        doc.version = doc.version + 1
        doc.updated_at = datetime.now().isoformat(timespec="seconds")
    else:
        doc = Document(project_id=pid, kind=body.kind, data=data_str, version=1)
        db.add(doc)

    # 提示词页的手工编辑必须成为下游画布的唯一事实来源。否则重新进入画布时
    # 节点仍携带旧的 prompt 快照，构图/视频会悄悄使用旧文字。
    if body.kind == "prompts":
        _sync_prompts_to_storyboard(pid, payload, db)

    add_operation_log(
        db,
        project_id=pid,
        action="document.save",
        message=f"保存文档：{body.kind}",
        detail={"kind": body.kind, "next_version": doc.version},
    )
    db.commit()
    return {"ok": True, "version": doc.version}


def _sync_prompts_to_storyboard(pid: str, data: object, db: Session) -> None:
    if not isinstance(data, dict):
        return
    prompt_by_segment = {
        str(item.get("segment_id")): str(item.get("prompt") or "")
        for item in data.get("prompts", [])
        if isinstance(item, dict) and item.get("segment_id") and isinstance(item.get("prompt"), str)
    }
    if not prompt_by_segment:
        return
    storyboard_doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    if not storyboard_doc:
        return
    try:
        storyboard_data = json.loads(storyboard_doc.data)
    except (TypeError, json.JSONDecodeError):
        return
    changed = False
    updated_at = int(time.time() * 1000)
    for node in storyboard_data.get("nodes", []):
        node_data = node.get("data") if isinstance(node, dict) else None
        if not isinstance(node_data, dict):
            continue
        segment_id = str(node_data.get("segmentId") or node.get("id") or "")
        prompt = prompt_by_segment.get(segment_id)
        if prompt is None or node_data.get("prompt") == prompt:
            continue
        node_data["prompt"] = prompt
        # 分镜节点显示 preview，视频节点读取 prompt；两者一起更新保证一致。
        node_data["preview"] = prompt
        node_data["promptUpdatedAt"] = updated_at
        changed = True
    if changed:
        storyboard_doc.data = json.dumps(storyboard_data, ensure_ascii=False)
        storyboard_doc.version += 1
        storyboard_doc.updated_at = datetime.now().isoformat(timespec="seconds")


def _check_project(pid: str, db: Session):
    exists = db.query(Project).filter(
        Project.id == pid,
        or_(Project.deleted_at == "", Project.deleted_at.is_(None)),
    ).first()
    if not exists:
        raise HTTPException(404, "项目不存在")
