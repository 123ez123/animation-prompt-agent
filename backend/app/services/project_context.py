"""Canonical project-level creative context shared by generation pipelines."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import Project


def get_project_visual_style(db: Session, project_id: str) -> str:
    """Return the single authoritative visual-style value for a project.

    Episode documents may still contain a compatibility snapshot created by old
    versions. Generation code must not read it because it can become stale.
    """
    project = db.query(Project).filter_by(id=project_id).first()
    return str(project.visual_style or "").strip() if project else ""
