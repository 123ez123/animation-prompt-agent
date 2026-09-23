import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Project
from backend.app.routers import ai as ai_router
from backend.app.routers import settings as settings_router


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'skill-selection.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(Project(id="p_skill", owner_id="", name="Skill 测试项目"))
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _select(db, skill_id: str) -> None:
    db.add(Document(
        project_id="p_skill",
        kind="video_prompt_skill",
        data=json.dumps({"skill_id": skill_id}, ensure_ascii=False),
        version=1,
    ))
    db.commit()


def test_custom_video_skill_is_used_exactly(db, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings_router, "VIDEO_PROMPT_SKILLS_FILE", tmp_path / "video_prompt_skills.json")
    settings_router._save_custom_video_prompt_skills([{
        "id": "motorcycle-action",
        "name": "摩托车动作 Skill",
        "description": "摩托车追逐与机械表演",
        "content": "# 摩托车专用规则\n必须保持车辆结构、重心和行驶路线连续。",
        "built_in": False,
    }])
    _select(db, "motorcycle-action")

    skill_id, content = ai_router._require_video_prompt_skill(db, "p_skill")

    assert skill_id == "motorcycle-action"
    assert "摩托车专用规则" in content


def test_deleted_selected_skill_is_rejected_instead_of_falling_back(db, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings_router, "VIDEO_PROMPT_SKILLS_FILE", tmp_path / "video_prompt_skills.json")
    settings_router._save_custom_video_prompt_skills([])
    _select(db, "motorcycle-action")

    with pytest.raises(HTTPException) as exc_info:
        ai_router._require_video_prompt_skill(db, "p_skill")

    assert exc_info.value.status_code == 409
    assert "已不存在" in str(exc_info.value.detail)


def test_empty_selected_skill_is_rejected(db, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings_router, "VIDEO_PROMPT_SKILLS_FILE", tmp_path / "video_prompt_skills.json")
    settings_router._save_custom_video_prompt_skills([{
        "id": "motorcycle-action",
        "name": "摩托车动作 Skill",
        "description": "",
        "content": "   ",
        "built_in": False,
    }])
    _select(db, "motorcycle-action")

    with pytest.raises(HTTPException) as exc_info:
        ai_router._require_video_prompt_skill(db, "p_skill")

    assert exc_info.value.status_code == 503
    assert "内容为空" in str(exc_info.value.detail)


def test_legacy_project_without_selection_defaults_to_animation(db, monkeypatch) -> None:
    monkeypatch.setattr(settings_router, "load_skill_text", lambda: "# 默认动画规则")

    skill_id, content = ai_router._require_video_prompt_skill(db, "p_skill")

    assert skill_id == "animation"
    assert content == "# 默认动画规则"
