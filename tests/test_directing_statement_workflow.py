"""导演讨论到分段导演阐述的关键边界测试，不调用外部模型。"""
from __future__ import annotations

import inspect
import shutil
from pathlib import Path

from PIL import Image

from backend.app.config import settings
from backend.app.models import Project
from backend.app.routers.ai import (
    _build_directing_reference_message,
    _directing_asset_errors,
    _normalize_directing_discussion,
    _normalize_generated_director_fields,
    _run_director_statement_generation,
    _run_prompt_generation,
)
from backend.app.routers.settings import list_video_prompt_skills, load_video_prompt_skill


def _episode(path: str = "") -> dict:
    return {
        "episode": {"director_overview": "整体保持克制的悬疑感。"},
        "assets": [{
            "id": "C01", "type": "character", "name": "林夏", "status": "ready",
            "path": path, "notes": "短发，黄色雨衣",
        }],
        "segments": [{
            "segment_id": "S01", "duration": 8, "scene": "泵站内 夜",
            "original_script_text": "林夏推开泵站铁门，停在门口。",
            "beat_goal": "建立她对陌生空间的戒备", "asset_ids": ["C01"],
        }],
    }


def test_directing_session_blocks_missing_visual_assets() -> None:
    data = _episode("")
    assert _directing_asset_errors(data) == ["C01「林夏」尚未生成或上传参考图"]


def test_directing_session_requires_at_least_one_visual_reference() -> None:
    data = _episode()
    data["assets"] = [{"id": "V01", "type": "sound", "status": "ready", "path": "/files/test/voice.mp3"}]
    data["segments"][0]["asset_ids"] = ["V01"]
    assert _directing_asset_errors(data) == ["当前分段没有可供导演查看的视觉资产，请先关联并生成角色、场景或道具参考图"]


def test_directing_discussion_receives_referenced_asset_image() -> None:
    pid = "unit_directing_discussion"
    root = Path(settings.data_dir) / "projects" / pid / "assets" / "characters"
    image_path = root / "C01.png"
    try:
        root.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (64, 64), "yellow").save(image_path)
        data = _episode(f"/files/{pid}/assets/characters/C01.png")
        project = Project(id=pid, name="测试", script_text="林夏进入废弃泵站。")
        messages = _build_directing_reference_message(
            pid=pid,
            project=project,
            episode_data=data,
            conversation=[{"role": "user", "content": "希望她先克制，后面再爆发。"}],
            selected_skill_id="",
            task="提出需要确认的问题。",
        )
        content = messages[1]["content"]
        text = "\n".join(item.get("text", "") for item in content if item.get("type") == "text")
        assert any(item.get("type") == "image_url" for item in content)
        assert "C01《林夏》" in text
        assert "希望她先克制" in text
        assert "提出需要确认的问题" in text
    finally:
        shutil.rmtree(Path(settings.data_dir) / "projects" / pid, ignore_errors=True)


def test_video_prompt_stage_no_longer_applies_directing_skill() -> None:
    source = inspect.getsource(_run_prompt_generation)
    assert "compose_prompt_skill" not in source
    assert "导演方法只参与“导演讨论 → 导演阐述”阶段" in source
    assert "get_project_visual_style(db, pid)" in source
    assert 'episode_data.get("episode", {}).get("visual_style"' not in source


def test_ai_directing_generation_only_writes_segment_statements() -> None:
    source = inspect.getsource(_run_director_statement_generation)

    assert 'segment["director_description"]' in source
    assert 'segment["director_fields"]' in source
    assert 'episode_data["episode"]["director_overview"]' not in source


def test_directing_discussion_is_normalized_for_structured_display() -> None:
    result = _normalize_directing_discussion(
        '{"summary":"先建立戒备感","observations":[{"asset_id":"C01","observation":"黄色雨衣在暗处很醒目"}],"ideas":["先固定镜头，再缓慢推进"],"questions":["是否保留环境雨声？"]}'
    )
    assert result["summary"] == "先建立戒备感"
    assert result["observations"] == [{"asset_id": "C01", "observation": "黄色雨衣在暗处很醒目"}]
    assert result["ideas"] == ["先固定镜头，再缓慢推进"]
    assert result["questions"] == ["是否保留环境雨声？"]


def test_generated_director_fields_normalize_natural_acting_to_restrained() -> None:
    fields = _normalize_generated_director_fields({
        "emotion_intent": "从紧张转为专注",
        "spatial_relationship": "孩子站在舞台中央",
        "camera_must_show": "四分位机位对切",
        "performance_scale": "自然。眼神先行，随后缓慢放松肩膀。",
    })

    assert fields["performance_scale"].startswith("自然克制。")


def test_generated_director_fields_reject_empty_required_field() -> None:
    import pytest

    with pytest.raises(ValueError, match="camera_must_show"):
        _normalize_generated_director_fields({
            "emotion_intent": "从紧张转为专注",
            "spatial_relationship": "孩子站在舞台中央",
            "camera_must_show": "",
            "performance_scale": "克制",
        })


def test_video_prompt_skills_offer_animation_and_live_action() -> None:
    skills = list_video_prompt_skills()
    assert {"animation", "live-action"}.issubset({skill["id"] for skill in skills})
    assert "实拍电影" in load_video_prompt_skill("live-action")
    # 未选择或旧项目的未知值一律回到已有的动画主 Skill。
    assert load_video_prompt_skill("unknown") == load_video_prompt_skill("animation")
