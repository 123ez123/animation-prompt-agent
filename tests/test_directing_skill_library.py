"""导演方法 Skill 的规则边界测试。"""
from __future__ import annotations

import backend.app.routers.settings as settings_router


def test_directing_skill_is_optional_and_main_skill_stays_first(monkeypatch, tmp_path) -> None:
    """未选择时不附加内容；选择后只能作为主 Skill 后的次级规则。"""
    monkeypatch.setattr(settings_router, "DIRECTING_SKILLS_FILE", tmp_path / "directing_skills.json")
    base_skill = "# 主 Seedance Skill\n资产、时长和输出结构不可改变。"

    assert settings_router.compose_prompt_skill(base_skill) == base_skill

    combined = settings_router.compose_prompt_skill(base_skill, "kinetic-pursuit")
    assert combined.startswith(base_skill)
    assert "# 动感追踪调度" in combined
    assert "可选导演方法（次级规则）" in combined
    assert "一律以主 Seedance Skill 和剧情事实为准" in combined


def test_video_prompt_skill_library_reads_custom_skill(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(settings_router, "VIDEO_PROMPT_SKILLS_FILE", tmp_path / "video_prompt_skills.json")
    settings_router._save_custom_video_prompt_skills([
        {"id": "custom-live", "name": "自定义实拍", "description": "测试", "content": "# 自定义实拍规则"},
    ])

    skills = settings_router.list_video_prompt_skills()
    assert skills[0]["id"] == "animation"
    assert any(item["id"] == "custom-live" for item in skills)
    assert settings_router.load_video_prompt_skill("custom-live") == "# 自定义实拍规则"
