"""Pydantic 请求/响应模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


# ── 项目 ──

class ProjectCreate(BaseModel):
    name: str
    visual_style: str = ""
    target_model: str = "Seedance 2.0"
    script: str = ""


class ProjectUpdate(BaseModel):
    name: str | None = None
    folder_id: str | None = None
    visual_style: str | None = None


class ProjectResponse(BaseModel):
    id: str
    folder_id: str = ""
    name: str
    visual_style: str
    target_model: str
    script_text: str
    created_at: str
    thumbnail_url: str = ""
    deleted_at: str = ""


class ProjectFolderCreate(BaseModel):
    name: str


class ProjectFolderResponse(BaseModel):
    id: str
    name: str
    created_at: str


# ── 文档 ──

class DocumentResponse(BaseModel):
    id: int
    project_id: str
    kind: str
    data: dict[str, Any]
    version: int
    updated_at: str


class DocumentSave(BaseModel):
    kind: str
    data: dict[str, Any]
    version: int


# ── Job ──

class JobResponse(BaseModel):
    id: str
    kind: str
    status: str
    result: dict[str, Any] | None = None
    error: str | None = None
    created_at: str
    provider: str = ""
    provider_task_id: str = ""
    client_request_id: str = ""
    reconcile_attempts: int = 0


class JobListItem(BaseModel):
    """任务中心列表项：轻量返回，不含完整 result，只带进度摘要。"""
    id: str
    project_id: str
    kind: str
    status: str
    error: str | None = None
    progress: str | None = None
    result: dict[str, Any] | None = None
    created_at: str
    provider: str = ""
    provider_task_id: str = ""
    client_request_id: str = ""
    reconcile_attempts: int = 0


# ── Chat ──

class ChatRequest(BaseModel):
    message: str


class TextReviewRequest(BaseModel):
    text: str = ""
    text_type: str = "director_statement"  # director_statement | video_prompt


class TextReviewResponse(BaseModel):
    reply: str


class ChatAction(BaseModel):
    type: str
    segment_id: str | None = None
    asset_id: str | None = None
    field: str | None = None
    op: str | None = None
    value: Any = None


class ChatResponse(BaseModel):
    reply: str
    applied: list[dict[str, Any]] = []


class OperationLogResponse(BaseModel):
    id: int
    project_id: str | None = None
    actor_id: str | None = None
    actor_name: str = "系统"
    action: str
    status: str
    message: str
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: str
