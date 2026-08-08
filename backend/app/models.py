"""SQLAlchemy ORM 模型。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Column, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = "projects"

    id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    visual_style = Column(String, default="")
    target_model = Column(String, default="Seedance 2.0")
    script_text = Column(Text, default="")
    created_at = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))


class Document(Base):
    __tablename__ = "documents"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # 'episode' | 'prompts' | 'storyboard'
    data = Column(Text, nullable=False)     # JSON string
    version = Column(Integer, default=1)
    updated_at = Column(String, default=lambda: datetime.now().isoformat(timespec="seconds"))


class Job(Base):
    __tablename__ = "jobs"

    id = Column(String, primary_key=True)
    project_id = Column(String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # 'analyze' | 'generate_prompts' | 'render_storyboard'
    runninghub_task_id = Column(String, default="")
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
