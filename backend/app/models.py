"""SQLAlchemy ORM 模型。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Column, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = "projects"

    id = Column(String, primary_key=True)
    # 项目属于一个账号。管理员可以跨账号管理，普通用户只能访问自己的项目。
    owner_id = Column(String, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, default="", index=True)
    # 项目所在文件夹。空字符串表示未分类，避免旧项目迁移后出现空值判断混乱。
    folder_id = Column(String, default="", index=True)
    name = Column(String, nullable=False)
    visual_style = Column(String, default="")
    target_model = Column(String, default="Seedance 2.0")
    script_text = Column(Text, default="")
    created_at = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))
    # 软删除标记：空字符串表示正常项目；有时间表示已进入回收状态。
    deleted_at = Column(String, default="")


class ProjectFolder(Base):
    __tablename__ = "project_folders"

    id = Column(String, primary_key=True)
    owner_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, default="", index=True)
    name = Column(String, nullable=False)
    created_at = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True)
    username = Column(String, nullable=False, unique=True, index=True)
    name = Column(String, nullable=False)
    password_hash = Column(String, nullable=False)
    # admin | director | producer | artist | asset_artist | viewer
    role = Column(String, nullable=False, default="producer")
    active = Column(Integer, nullable=False, default=1)
    created_at = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))


class UserSession(Base):
    __tablename__ = "user_sessions"

    token = Column(String, primary_key=True)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    expires_at = Column(String, nullable=False)
    created_at = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        Index("ux_documents_project_kind", "project_id", "kind", unique=True),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # 'episode' | 'prompts' | 'storyboard'
    data = Column(Text, nullable=False)     # JSON string
    version = Column(Integer, default=1)
    updated_at = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index(
            "ux_jobs_client_request",
            "project_id",
            "kind",
            "client_request_id",
            unique=True,
            sqlite_where=text("client_request_id <> ''"),
            postgresql_where=text("client_request_id <> ''"),
        ),
        Index(
            "ux_jobs_active_submission",
            "project_id",
            "kind",
            "request_fingerprint",
            unique=True,
            sqlite_where=text(
                "request_fingerprint <> '' AND status IN "
                "('created','submitting','accepted','polling','provider_succeeded','downloading',"
                "'persisting','pending','running','unknown','reconciling','cancel_requested','recovering')"
            ),
            postgresql_where=text(
                "request_fingerprint <> '' AND status IN "
                "('created','submitting','accepted','polling','provider_succeeded','downloading',"
                "'persisting','pending','running','unknown','reconciling','cancel_requested','recovering')"
            ),
        ),
    )

    id = Column(String, primary_key=True)
    project_id = Column(String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # 'analyze' | 'generate_prompts' | 'render_storyboard'
    runninghub_task_id = Column(String, default="")
    # Stable submission identity.  These nullable-compatible fields let old
    # SQLite databases start unchanged while new requests can be deduplicated
    # across page reloads and lost HTTP responses.
    client_request_id = Column(String, default="", index=True)
    request_fingerprint = Column(String, default="", index=True)
    provider = Column(String, default="")
    reconcile_attempts = Column(Integer, default=0)
    reconciled_at = Column(String, default="")
    # 可恢复任务的不可变输入快照。进程重启后不能依赖 asyncio 内存参数，
    # 必须由此字段重新调度，且不得覆盖 result 中的实时进度。
    resume_data = Column(Text, default="")
    status = Column(String, default="pending")  # pending|running|success|failed
    result = Column(Text, default="")  # JSON
    error = Column(Text, default="")
    created_at = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String, nullable=False)  # 'user' | 'assistant'
    content = Column(Text, nullable=False)
    created_at = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))


class OperationLog(Base):
    __tablename__ = "operation_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(String, ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True)
    actor_id = Column(String, nullable=True, index=True)
    actor_name = Column(String, default="系统")
    action = Column(String, nullable=False)
    status = Column(String, default="success")  # success | failed | warning | running
    message = Column(String, default="")
    detail = Column(Text, default="")           # JSON string，记录少量上下文，不放 API Key
    created_at = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))
