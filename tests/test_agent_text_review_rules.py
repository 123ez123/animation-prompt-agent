"""导演助手粘贴文本检查的只读边界。"""
from __future__ import annotations

from backend.app.routers.chat import build_text_review_system_prompt


def test_video_prompt_review_preserves_production_tokens() -> None:
    prompt = build_text_review_system_prompt("video_prompt")
    assert "不读取、不修改项目数据" in prompt
    assert "时长" in prompt
    assert "@image/@voice/@资产引用" in prompt
    assert "不要输出 JSON" in prompt
    assert "修订版：" in prompt


def test_director_statement_review_points_out_conflicts() -> None:
    prompt = build_text_review_system_prompt("director_statement")
    assert "不读取、不修改项目数据" in prompt
    assert "存在矛盾时" in prompt
