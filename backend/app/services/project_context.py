"""Canonical project-level creative context shared by generation pipelines."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import Project


DEFAULT_ASSET_STYLE_SKILL_ID = "cinematic-stylized-3d"
LIVE_ACTION_ASSET_STYLE_SKILL_ID = "cinematic-live-action"
_ANIMATION_ONLY_ASSET_STYLE_IDS = {
    "cinematic-stylized-3d",
    "mecha-kids-stylized-3d",
}


def get_project_visual_style(db: Session, project_id: str) -> str:
    """Return the single authoritative visual-style value for a project.

    Episode documents may still contain a compatibility snapshot created by old
    versions. Generation code must not read it because it can become stale.
    """
    project = db.query(Project).filter_by(id=project_id).first()
    return str(project.visual_style or "").strip() if project else ""


def project_style_prefers_live_action(visual_style: str) -> bool:
    """Recognize an explicit project-level live-action medium declaration."""
    value = str(visual_style or "").lower().replace("_", "-")
    return any(token in value for token in ("真人", "实拍", "live-action", "live action", "photoreal"))


def resolve_asset_style_skill_id(project_visual_style: str, selected_skill_id: str = "") -> str:
    """Keep the project medium authoritative while preserving custom selections.

    Older projects silently inherited an animation-only default. When the project
    explicitly says live action, that legacy fallback is incompatible and must be
    replaced. A non-default/custom Skill remains untouched.
    """
    selected = str(selected_skill_id or "").strip()
    if project_style_prefers_live_action(project_visual_style) and (
        not selected or selected in _ANIMATION_ONLY_ASSET_STYLE_IDS
    ):
        return LIVE_ACTION_ASSET_STYLE_SKILL_ID
    return selected or DEFAULT_ASSET_STYLE_SKILL_ID
