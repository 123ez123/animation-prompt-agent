import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Project
from backend.app.routers import settings as settings_router


def test_animation_skill_name_and_description_are_editable(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_router, "SKILL_FILE", tmp_path / "prompt_skill.md")
    monkeypatch.setattr(settings_router, "VIDEO_PROMPT_SKILL_META_FILE", tmp_path / "video_prompt_skill_meta.json")
    monkeypatch.setattr(settings_router, "VIDEO_PROMPT_SKILLS_FILE", tmp_path / "video_prompt_skills.json")
    settings_router._clear_skill_cache()
    try:
        saved = settings_router.update_video_prompt_skill("animation", settings_router.VideoPromptSkillDoc(
            id="animation",
            name="机甲动画视频提示词",
            description="机甲战斗与连续性",
            content="# 新动画规则\n必须保持身份和动作连续。",
            built_in=True,
        ))
        listed = settings_router.list_video_prompt_skills()[0]

        assert saved.name == "机甲动画视频提示词"
        assert listed["name"] == "机甲动画视频提示词"
        assert listed["description"] == "机甲战斗与连续性"
        assert "新动画规则" in listed["content"]
    finally:
        settings_router._clear_skill_cache()


def test_delete_custom_video_skill_falls_projects_back_to_animation(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_router, "VIDEO_PROMPT_SKILLS_FILE", tmp_path / "video_prompt_skills.json")
    settings_router._save_custom_video_prompt_skills([{
        "id": "custom-racing",
        "name": "竞速",
        "description": "",
        "content": "# 竞速规则",
        "built_in": False,
    }])
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        db.add(Project(id="p_video_skill_delete", owner_id="", name="删除测试"))
        db.add(Document(
            project_id="p_video_skill_delete",
            kind="video_prompt_skill",
            data=json.dumps({"skill_id": "custom-racing"}),
            version=1,
        ))
        db.commit()

        result = settings_router.delete_video_prompt_skill("custom-racing", db)
        doc = db.query(Document).filter_by(project_id="p_video_skill_delete", kind="video_prompt_skill").one()

        assert result == {"ok": True, "fallback_id": "animation", "fallback_count": 1}
        assert json.loads(doc.data)["skill_id"] == "animation"
        assert doc.version == 2
        assert all(item["id"] != "custom-racing" for item in settings_router.list_video_prompt_skills())
    finally:
        db.close()


def test_built_in_video_skills_cannot_be_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_router, "VIDEO_PROMPT_SKILLS_FILE", tmp_path / "video_prompt_skills.json")
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        for skill_id in ("animation", "live-action"):
            with pytest.raises(HTTPException) as exc_info:
                settings_router.delete_video_prompt_skill(skill_id, db)
            assert exc_info.value.status_code == 400
    finally:
        db.close()


def test_video_prompt_skill_editor_exposes_name_and_custom_delete_controls():
    source = (Path(__file__).parents[1] / "frontend/src/components/settings/VideoPromptSkillManager.tsx").read_text("utf-8")

    assert "Skill 名称" in source
    assert "setDraft({ ...draft, name: event.target.value })" in source
    assert "deleteVideoPromptSkill" in source
    assert "!draft.built_in" in source
