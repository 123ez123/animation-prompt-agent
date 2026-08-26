from backend.app.routers.continuous_storyboard import _compile_video_prompt, _density, _normalize_scale_relations, _sheet_prompt, build_plan


def _episode() -> dict:
    return {
        "episode": {"director_overview": "整集保持同一场景中的光影、空间和角色比例连续。"},
        "assets": [
            {"id": "C_AWU", "type": "character", "name": "阿呜", "notes": "少年角色", "path": "/files/p/C_AWU.png"},
            {"id": "C_MINI", "type": "character", "name": "微缩炎狮", "notes": "掌心迷你机甲", "path": "/files/p/C_MINI.png"},
        ],
        "segments": [
            {"segment_id": "S01", "scene": "街道", "duration": 8, "asset_ids": ["C_AWU", "C_MINI"], "original_script_text": "阿呜与微缩炎狮在街道对话。", "director_description": "全景建立人物站位，随后中景对话。"},
            {"segment_id": "S02", "scene": "街道", "duration": 12, "asset_ids": ["C_AWU", "C_MINI"], "original_script_text": "两人追逐、冲刺、跳跃、撞击、变身、爆发。", "director_description": "动作升级后用全景重新锁定人物位置。"},
        ],
    }


def test_density_distinguishes_dialogue_and_action() -> None:
    assert _density("两个人安静对话", "单一连续镜头")[0] == "dialogue"
    assert _density("追逐、冲刺、跳跃、撞击、爆炸、变身", "镜头数：9")[0] == "action"


def test_ai_planning_never_selects_six_panels() -> None:
    state = build_plan("p", _episode(), {"prompts": []}, {}, {"anchors": {}})
    capacities = {group["panel_capacity"] for group in state["groups"]}
    assert capacities <= {4, 9, 16}
    assert 6 not in capacities


def test_same_scene_groups_share_a_real_bridge_frame() -> None:
    state = build_plan("p", _episode(), {"prompts": []}, {}, {"anchors": {}})
    first, second = state["groups"]
    assert first["panels"][-1]["bridge_type"] == "out"
    assert second["panels"][0]["bridge_type"] == "in"
    assert second["panels"][0]["bridge_source_panel_id"] == first["panels"][-1]["panel_id"]
    assert second["panels"][0]["performance"] is False
    assert second["panels"][0]["duration_sec"] == 0


def test_character_ratio_and_blocking_are_structured_per_panel() -> None:
    state = build_plan("p", _episode(), {"prompts": []}, {}, {"anchors": {}})
    specs = {item["character_asset_id"]: item for item in state["character_scale_specs"]}
    assert specs["C_MINI"]["scale_unit"] == .18
    assert any(item["target_asset_id"] == "C_AWU" for item in specs["C_MINI"]["scale_relations"])
    blocking = state["groups"][0]["panels"][0]["character_blocking"]
    assert [item["asset_id"] for item in blocking] == ["C_AWU", "C_MINI"]
    assert blocking[0]["screen_position"] == "left"


def test_sound_assets_never_become_image_blocking_or_references() -> None:
    episode = _episode()
    episode["assets"].append({"id": "V_AWU", "type": "sound", "name": "阿呜音色", "path": "/files/p/V_AWU.mp3"})
    episode["segments"][0]["asset_ids"].append("V_AWU")
    state = build_plan("p", episode, {"prompts": []}, {}, {"anchors": {}})
    blocking_ids = [item["asset_id"] for item in state["groups"][0]["panels"][0]["character_blocking"]]
    assert "V_AWU" not in blocking_ids


def test_video_prompt_excludes_bridge_from_effective_duration() -> None:
    state = build_plan("p", _episode(), {"prompts": []}, {}, {"anchors": {}})
    group = state["groups"][1]
    version = _compile_video_prompt(state, _episode(), group, "bw")
    assert "参考定位格" in version["prompt"]
    assert "不单独占用表演时长" in version["prompt"]
    assert "Audio: Diegetic sound only" in version["prompt"]


def test_sheet_prompt_requests_one_complete_multiframe_board() -> None:
    state = build_plan("p", _episode(), {"prompts": []}, {}, {"anchors": {}})
    group = state["groups"][1]
    prompt = _sheet_prompt(state, _episode(), group, "bw", [])
    assert "一张且仅一张横向 16:9 动画故事分镜板" in prompt
    assert "3x3（共 9 格）" in prompt
    assert "不得输出单张镜头" in prompt


def test_character_height_cm_drives_pairwise_ratio() -> None:
    state = build_plan("p", _episode(), {"prompts": []}, {}, {"anchors": {}})
    state["character_scale_specs"][0]["canonical_height_cm"] = 180
    state["character_scale_specs"][1]["canonical_height_cm"] = 36
    _normalize_scale_relations(state)
    relations = state["character_scale_specs"][0]["scale_relations"]
    assert relations[0]["value"] == 5
    assert relations[0]["source"] == "height_cm"
