from pathlib import Path

from backend.app.routers.assets import (
    _adapt_layout_render_language,
    _asset_identity_lock,
    _is_mechanical_or_nonhuman_character,
    _is_vehicle_character,
    _visual_style_prefers_2d,
    _visual_style_prefers_live_action,
)
from backend.app.services.project_context import resolve_asset_style_skill_id


ROOT = Path(__file__).resolve().parents[1]


def test_asset_identity_lock_keeps_human_identity_and_explicit_2d_style_first() -> None:
    asset = {"id": "C01", "type": "character", "name": "Lin", "notes": "young human engineer"}
    block = _asset_identity_lock(asset, "Stylized 2D animated feature")
    assert _visual_style_prefers_2d("Stylized 2D animated feature")
    assert "young human engineer" in block
    assert "不得改变物种" in block
    assert "二维动画制作资产" in block


def test_live_action_style_removes_3d_media_conflicts_without_changing_layout() -> None:
    project_style = "真人实拍风格"
    original = (
        "16:9 固定人类角色资产板，左侧约 38% 是头肩特写，右侧约 62% 是正侧背三视图。"
        "统一柔和棚拍灯光、PBR 布料材质、真实皮肤次表面散射、清晰三维体积、电影动画角色质感。"
        "必须是高端 3D 动画电影质感。"
    )

    adapted = _adapt_layout_render_language(original, project_style)
    identity = _asset_identity_lock(
        {"id": "C01", "type": "character", "name": "Lin", "notes": "young human actor"},
        project_style,
    )

    assert _visual_style_prefers_live_action(project_style)
    assert "16:9 固定人类角色资产板" in adapted
    assert "左侧约 38%" in adapted and "右侧约 62%" in adapted
    assert "电影级真人实拍" in adapted
    assert "3D 动画" not in adapted
    assert "真人实拍制作资产" in identity


def test_live_action_project_replaces_only_legacy_animation_fallback() -> None:
    assert resolve_asset_style_skill_id("真人实拍风格", "cinematic-stylized-3d") == "cinematic-live-action"
    assert resolve_asset_style_skill_id("live-action drama", "") == "cinematic-live-action"
    assert resolve_asset_style_skill_id("真人实拍风格", "custom-live-action-look") == "custom-live-action-look"


def test_generation_keeps_source_notes_separate_from_visual_observation() -> None:
    source = (ROOT / "backend/app/routers/assets.py").read_text("utf-8")
    assert 'asset_latest["source_notes"] = asset_latest.get("notes", "")' in source
    assert 'asset_latest["visual_notes"] = detailed_note' in source
    assert 'asset_latest["notes"] = detailed_note' not in source


def test_prop_generation_forbids_people_and_all_scale_references() -> None:
    source = (ROOT / "backend/app/routers/assets.py").read_text("utf-8")

    assert '\u9053\u5177\u65e0\u4eba\u786c\u7ea6\u675f' in source
    assert '\u7981\u6b62\u4f7f\u7528\u4efb\u4f55\u6bd4\u4f8b\u53c2\u7167\u7269' in source
    assert '\u624b\u3001\u624b\u81c2\u3001\u8138' in source
    assert '\u4e0d\u5f97\u51fa\u73b0\u7eaf\u7070\u7acb\u65b9\u4f53\u3001\u957f\u65b9\u4f53\u3001\u5706\u67f1\u4f53' in source
    assert '\u6bd4\u4f8b\u5c3a\u3001\u5c3a\u5bf8\u6807\u8bb0\u6216\u5176\u4ed6\u5360\u4f4d\u51e0\u4f55\u4f53' in source


def test_talking_motorcycle_uses_vehicle_character_rules() -> None:
    asset = {
        "id": "C02",
        "name": "\u51e4\u51f0\u8fc5\u9a91",
        "notes": "\u5177\u6709\u81ea\u6211\u610f\u8bc6\u4e0e\u60c5\u7eea\u7684\u667a\u80fd\u6218\u8f66\uff0c\u8f66\u8eab\u5e26\u8d64\u7ea2\u7130\u7eb9\uff0c\u5c3e\u6392\u6c14\u7ba1\u55b7\u706b\u661f",
    }

    assert _is_mechanical_or_nonhuman_character(asset)
    assert _is_vehicle_character(asset)

    source = (ROOT / "backend/app/routers/assets.py").read_text("utf-8")
    assert "\u8f7d\u5177\u89d2\u8272\u65e0\u4eba\u786c\u7ea6\u675f" in source
    assert "\u6240\u8c13\u524d\u8138\u4ec5\u6307\u8f66\u5934\u9020\u578b" in source
