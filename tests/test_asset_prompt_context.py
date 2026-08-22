from backend.app.routers import assets
from backend.app.services.provenance import stable_fingerprint


def _confirmed_episode(overview: str = "确认版导演阐述：面向少儿，角色轮廓清晰，材质可信。") -> dict:
    return {
        "director_overview": overview,
        "director_overview_status": "confirmed",
        "director_overview_confirmed_hash": stable_fingerprint({"text": overview}),
    }


def test_long_asset_story_context_covers_beginning_middle_and_end():
    data = {
        "segments": [
            {
                "segment_id": f"S{index:03d}",
                "scene": f"场景{index:03d}",
                "beat_goal": f"节点{index:03d}",
                "original_script_text": "剧情细节" * 80,
                "asset_ids": ["C01"],
            }
            for index in range(100)
        ]
    }
    context = assets._asset_story_context(data, "C01")
    assert "S000" in context
    assert any(f"S{index:03d}" in context for index in range(40, 60))
    assert "S099" in context
    assert "覆盖首中尾" in context


def test_only_current_confirmed_director_overview_enters_asset_context():
    overview = "确认版导演阐述"
    data = {"episode": _confirmed_episode(overview)}
    assert assets._confirmed_director_overview(data)[0] == overview

    data["episode"]["director_overview"] = "确认后又修改的草稿"
    assert assets._confirmed_director_overview(data) == ("", "")


def test_asset_prompt_provenance_detects_upstream_changes():
    asset = {"id": "C01", "type": "character", "name": "主角", "notes": "少年工程师"}
    data = {
        "episode": _confirmed_episode(),
        "assets": [asset],
        "segments": [{"segment_id": "S01", "scene": "工坊", "beat_goal": "发现故障", "original_script_text": "主角检查机器。", "asset_ids": ["C01"]}],
    }
    story = assets._asset_story_context(data, "C01")
    saved = assets._asset_prompt_provenance(data, asset, story, "少儿3D动画", "style-a", "统一软质材质", None)
    asset["prompt_provenance"] = saved
    assert assets._asset_prompt_stale_reasons(data, asset, "少儿3D动画", "style-a", "统一软质材质", None) == []

    asset["notes"] = "少年赛车工程师"
    reasons = assets._asset_prompt_stale_reasons(data, asset, "少儿3D动画", "style-a", "统一软质材质", None)
    assert "资产设定已修改" in reasons


def test_external_methodology_does_not_replace_existing_layout_rules():
    assert "不改变上方既定构图版式" in assets.ASSET_DESIGN_METHOD
    source = open(assets.__file__, encoding="utf-8").read()
    assert "左侧约 38%" in source
    assert "故事场景资产图，必须是一张单一完整定场图" in source
    assert "固定道具资产板" in source
    assert "固定载具资产板" in source


def test_2d_projects_keep_layout_but_drop_3d_medium_conflicts():
    layout = (
        "16:9 固定人类角色资产板，左侧约 38% 为特写，右侧为三视图。"
        "必须是高端 3D 动画电影角色，PBR 布料材质、真实皮肤次表面散射、清晰三维体积、电影动画角色质感。"
        "绝对不要二维、赛璐璐、漫画、手绘插画或扁平卡通。"
    )
    adapted = assets._adapt_layout_render_language(layout, "二维手绘动画，稳定线条和赛璐璐色块")
    assert "左侧约 38%" in adapted
    assert "右侧为三视图" in adapted
    assert "高端 3D" not in adapted
    assert "绝对不要二维" not in adapted
    assert "专业二维动画" in adapted


def test_global_visual_images_are_routed_by_asset_type():
    visual = {"cards": [
        {"card_id": "master", "image_path": "master.png"},
        {"card_id": "world", "image_path": "world.png"},
        {"card_id": "day", "image_path": "day.png"},
        {"card_id": "character_world", "image_path": "character.png"},
    ]}
    assert [card["card_id"] for card in assets._global_visual_reference_cards(visual, "character")] == ["character_world"]
    assert [card["card_id"] for card in assets._global_visual_reference_cards(visual, "location")] == ["world", "day"]
    assert assets._global_visual_reference_cards(visual, "prop") == []
    assert assets._global_visual_reference_cards(visual, "vehicle") == []
