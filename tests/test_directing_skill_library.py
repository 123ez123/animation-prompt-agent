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
