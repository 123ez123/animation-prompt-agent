import json

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.routers import settings as settings_router
from backend.app.routers.art_direction import _project_art_direction_skill_id
from backend.app.models import Base, Document


EXPECTED_NAMES = [
    "机甲少儿三维美术指导 Skill",
    "少儿竞速摩托车3D动画美术指导 Skill",
    "电影级真人实拍美术指导 Skill",
]


def test_art_direction_library_contains_requested_builtin_skills(tmp_path, monkeypatch):
    skill_file = tmp_path / "art_direction_skills.json"
    skill_file.write_text(json.dumps([
        {"id": "default", "name": "默认美术指导", "description": "旧版", "content": "旧版规则"},
        {"id": "unused", "name": "不再使用", "description": "", "content": ""},
    ], ensure_ascii=False), "utf-8")
    monkeypatch.setattr(settings_router, "ART_DIRECTION_SKILLS_FILE", skill_file)

    skills = settings_router._load_art_direction_skills()

    assert [item["name"] for item in skills] == EXPECTED_NAMES
    assert len(skills) == 3
    assert all(item["id"] != "default" for item in skills)
    assert json.loads(skill_file.read_text("utf-8")) == skills


def test_art_direction_skills_lock_style_without_rewriting_assets(tmp_path, monkeypatch):
    skill_file = tmp_path / "art_direction_skills.json"
    monkeypatch.setattr(settings_router, "ART_DIRECTION_SKILLS_FILE", skill_file)

    skills = settings_router._load_art_direction_skills()
    mecha = skills[0]["content"]
    racing = skills[1]["content"]
    live_action = skills[2]["content"]

    assert "8–12 岁" in mecha
    assert "禁止低幼化" in mecha
    assert "不得新增、删改或混合身份特征" in mecha
    assert "摩托车保留已确认车型" in racing
    assert "可信安全结构" in racing
    assert "不写分镜、机位、景别" in mecha
    assert "不写分镜、机位、景别" in racing
    assert "电影级真人实拍" in live_action
    assert "已确认角色身份、年龄、体貌、服装" in live_action
    assert "不写分镜、机位、景别、焦段" in live_action


def test_legacy_default_project_falls_back_to_mecha_skill():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        pid = "p_legacy_art_skill"
        db.add(Document(
            project_id=pid,
            kind="art_direction_skill",
            data=json.dumps({"skill_id": "default"}),
            version=1,
        ))
        db.commit()

        assert _project_art_direction_skill_id(db, pid) == settings_router.DEFAULT_ART_DIRECTION_SKILL_ID
    finally:
        db.close()
