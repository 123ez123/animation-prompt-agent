from backend.app.routers import assets
from backend.app.routers.ai import _prior_analysis_asset_registry, _repair_analysis_asset_schema, _repair_analysis_variant_lineage
from backend.app.services.provenance import stable_fingerprint
from backend.app.validators import preproduction_errors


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


def test_asset_director_constraints_remove_shooting_and_storyboard_sections():
    overview = """1. 创作核心与主题
守护伙伴，面向少儿。
2. 类型、受众与观看体验
6-10岁男生，明快热血。
3. 人物与表演原则
主角机灵，母亲温暖。
4. 摄影、构图与运镜语法
快速推拉，停车场追逐，怪兽砸车。
5. 光线与色彩叙事
暖色日常、金色能量。
6. 剪辑与节奏
连续快切并定格。"""
    brief = assets._asset_director_constraints(overview)
    assert "6-10岁男生" in brief
    assert "母亲温暖" in brief
    assert "金色能量" in brief
    assert "停车场追逐" not in brief
    assert "连续快切" not in brief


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


def test_customer_feedback_rewrite_is_asset_scoped_and_preserves_design_constraints():
    source = open(assets.__file__, encoding="utf-8").read()
    assert 'rewrite-prompt-by-feedback' in source
    assert 'action="asset.prompt.rewrite_feedback"' in source
    assert "必须保留资产身份、名称、用途、既有状态关系、构图版式、视图数量、左右布局" in source
    assert "不得新增人物、剧情、地点或未确认资产" in source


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
    assert assets._global_visual_reference_cards(visual, "character") == []
    assert assets._global_visual_reference_cards(visual, "location") == []
    assert assets._global_visual_reference_cards(visual, "prop") == []
    assert assets._global_visual_reference_cards(visual, "vehicle") == []


def test_analysis_repairs_asset_type_field_drift_from_long_batches():
    result = {"assets": [
        {"id": "C02", "type": "妈妈", "name": "阿呜妈妈"},
        {"id": "C03", "type": "炎狮", "name": "炎狮"},
        {"id": "V02", "type": "妈妈音色", "name": "妈妈 音色", "character_asset_id": "C02"},
    ]}
    _repair_analysis_asset_schema(result)
    assert [item["type"] for item in result["assets"]] == ["character", "character", "sound"]
    assert result["assets"][2]["sound_kind"] == "voice"


def test_explicit_variant_source_is_reparented_to_direct_state():
    items = [
        {"id": "C03", "type": "character", "name": "炎狮"},
        {"id": "C03_beast", "type": "character", "name": "炎狮 机械雄狮形态", "state_name": "机械雄狮形态", "base_asset_id": "C03"},
        {"id": "C03_mecha", "type": "character", "name": "炎狮 神将形态", "state_name": "神将形态", "base_asset_id": "C03", "notes": "由雄狮形态直立变形成重装人形机甲"},
    ]
    _repair_analysis_variant_lineage(items)
    assert items[2]["base_asset_id"] == "C03_beast"
    assert items[2]["lineage_repair"] == "explicit_source_state"


def test_school_or_battle_context_alone_does_not_force_costume_asset():
    script = "少年背着书包上学，进入教室。放学后怪兽出现，他变身参加战斗。"
    data = {
        "episode": {"director_overview": "完整导演总阐述" * 30, "target_model": "Seedance 2.0"},
        "analysis": {"estimated_total_duration_sec": 10},
        "assets": [{"id": "C01", "type": "character", "name": "少年", "status": "none"}],
        "segments": [{
            "segment_id": "S01", "order": 1, "duration": 10, "scene": "教室 内 日",
            "original_script_text": script, "beat_goal": "平静上学转为遭遇危机",
            "starting_state": "少年正常上学", "ending_beat": "少年准备迎战",
            "timing_breakdown": {"dialogue_sec": 0, "pause_reaction_sec": 2, "action_sec": 5, "camera_transition_sec": 2, "safety_buffer_sec": 1},
            "timing_method": "2秒反应、5秒动作和2秒镜头调整", "timing_confidence": "high",
            "director_description": "", "director_fields": {}, "asset_ids": ["C01"],
            "forced_split": False, "split_reason": "",
        }],
    }
    errors = preproduction_errors(data, script)
    assert not any("校服状态" in error or "任务/战斗/训练服状态" in error for error in errors)


def test_later_analysis_batches_receive_canonical_asset_registry():
    registry = _prior_analysis_asset_registry([{"assets": [
        {"id": "C03", "type": "character", "name": "炎狮", "base_asset_id": "", "state_name": ""},
        {"id": "V03", "type": "sound", "name": "炎狮 音色", "character_asset_id": "C03"},
        {"id": "C03_dup", "type": "character", "name": "炎狮 默认状态"},
    ]}])
    assert "C03｜character｜炎狮" in registry
    assert "V03｜sound｜炎狮 音色" in registry
    assert "C03_dup" not in registry
