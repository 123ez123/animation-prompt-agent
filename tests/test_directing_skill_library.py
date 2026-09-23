"""导演方法 Skill 的规则边界测试。"""
from __future__ import annotations

import backend.app.routers.settings as settings_router


def test_directing_skill_is_optional_and_main_skill_stays_first(monkeypatch, tmp_path) -> None:
    """未选择时不附加内容；选择后只能作为主 Skill 后的次级规则。"""
    monkeypatch.setattr(settings_router, "DIRECTING_SKILLS_FILE", tmp_path / "directing_skills.json")
    base_skill = "# 主 Seedance Skill\n资产、时长和输出结构不可改变。"

    assert settings_router.compose_prompt_skill(base_skill) == base_skill

    combined = settings_router.compose_prompt_skill(base_skill, "kids-3d-animation-director")
    assert combined.startswith(base_skill)
    assert "# 少儿 3D 动画导演 Skill" in combined
    assert "原因—行动—结果" in combined
    assert "预备—主动作—结果—恢复" in combined
    assert "短促快速推近" in combined
    assert "快速拉远/后撤" in combined
    assert "倾听、思考和反应" in combined
    assert "禁止无目的乱瞟或长时间死鱼眼" in combined
    assert "情绪和疲劳具有惯性" in combined
    assert "同一分段原则上最多使用一次" in combined
    assert "可选导演方法（次级规则）" in combined
    assert "一律以主 Seedance Skill 和剧情事实为准" in combined


def test_builtin_directing_skills_include_live_action_racing_and_mecha(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings_router, "DIRECTING_SKILLS_FILE", tmp_path / "directing_skills.json")

    skills = settings_router.list_directing_skills()
    by_id = {item.id: item for item in skills}

    assert set(by_id) == {
        "kids-3d-animation-director",
        "cinematic-live-action-director",
        "kids-motorcycle-racing-director",
        "kids-mecha-action-director",
    }
    assert "真实演员" in by_id["cinematic-live-action-director"].content
    assert "调度先由演员关系产生" in by_id["cinematic-live-action-director"].content
    assert "禁止无动机漂移" in by_id["cinematic-live-action-director"].content
    assert "FPV" in by_id["kids-motorcycle-racing-director"].content
    assert "FOV" in by_id["kids-motorcycle-racing-director"].content
    assert "前景" in by_id["kids-motorcycle-racing-director"].content
    assert "重量感" in by_id["kids-mecha-action-director"].content
    assert "风趣幽默" in by_id["kids-mecha-action-director"].content


def test_existing_directing_skill_file_is_migrated_with_new_builtins(monkeypatch, tmp_path) -> None:
    import json

    path = tmp_path / "directing_skills.json"
    path.write_text(json.dumps([settings_router._BUILTIN_DIRECTING_SKILLS[0]], ensure_ascii=False), "utf-8")
    monkeypatch.setattr(settings_router, "DIRECTING_SKILLS_FILE", path)

    skills = settings_router.list_directing_skills()

    assert [item.id for item in skills] == [
        "kids-3d-animation-director",
        "cinematic-live-action-director",
        "kids-motorcycle-racing-director",
        "kids-mecha-action-director",
    ]


def test_video_prompt_skill_library_reads_custom_skill(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings_router, "VIDEO_PROMPT_SKILLS_FILE", tmp_path / "video_prompt_skills.json")
    settings_router._save_custom_video_prompt_skills([
        {"id": "custom-live", "name": "自定义实拍", "description": "测试", "content": "# 自定义实拍规则"},
    ])

    skills = settings_router.list_video_prompt_skills()
    assert skills[0]["id"] == "animation"
    assert any(item["id"] == "custom-live" for item in skills)
    assert settings_router.load_video_prompt_skill("custom-live") == "# 自定义实拍规则"


def test_animation_skill_falls_back_to_backend_prompt_file_when_no_override(monkeypatch, tmp_path) -> None:
    """data/prompt_skill.md 未创建时，动画主 Skill 仍必须可读，不能静默为空。"""
    monkeypatch.setattr(settings_router, "SKILL_FILE", tmp_path / "prompt_skill.md")
    settings_router._clear_skill_cache()
    try:
        skill = settings_router.load_video_prompt_skill("animation")
        assert len(skill) > 1000
        assert "Seedance 2.0" in skill
    finally:
        settings_router._clear_skill_cache()
