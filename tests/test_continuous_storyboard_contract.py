from backend.app.routers.continuous_storyboard import _compile_video_prompt, _density, _normalize_scale_relations, _sheet_prompt, build_plan


def _episode() -> dict:
    return {
        "episode": {"director_overview": "整集保持同一场景中的光影、空间和角色比例连续。"},
        "assets": [
            {"id": "C_AWU", "type": "character", "name": "阿呜", "notes": "少年角色", "path": "/files/p/C_AWU.png", "canonical_height_m": 1.6},
            {"id": "C_MINI", "type": "character", "name": "微缩炎狮", "notes": "掌心迷你机甲", "path": "/files/p/C_MINI.png", "canonical_height_m": 0.32},
        ],
        "segments": [
            {"segment_id": "S01", "scene": "街道", "duration": 8, "asset_ids": ["C_AWU", "C_MINI"], "original_script_text": "阿呜与微缩炎狮在街道对话。", "director_description": "全景建立人物站位，随后中景对话。"},
            {"segment_id": "S02", "scene": "街道", "duration": 12, "asset_ids": ["C_AWU", "C_MINI"], "original_script_text": "两人追逐、冲刺、跳跃、撞击、变身、爆发。", "director_description": "动作升级后用全景重新锁定人物位置。"},
        ],
    }


def test_density_distinguishes_dialogue_and_action() -> None:
    assert _density("两个人安静对话", "单一连续镜头")[0] == "dialogue"
    assert _density("追逐、冲刺、跳跃、撞击、爆炸、变身", "镜头数：9")[0] == "action"


def test_declared_two_shots_use_four_cell_board_with_blanks() -> None:
    mode, suggested, _score = _density("两个人安静对话，互相看见对方的反应", "镜头数：2", duration_sec=8)
    assert mode == "normal"
    assert suggested == 2
    episode = _episode()
    episode["segments"] = [{**episode["segments"][0], "scene": "独立场景"}]
    state = build_plan("p", episode, {"prompts": [{"segment_id": "S01", "prompt": "镜头数：2"}]}, {}, {"anchors": {}})
    group = state["groups"][0]
    assert group["panel_capacity"] == 4
    assert group["performance_panel_count"] == 2
    assert [item["bridge_type"] for item in group["panels"]] == ["none", "none", "blank", "blank"]
    prompt = _sheet_prompt(state, episode, group, "bw", [])
    assert "纯白留白格" in prompt
    assert "每个单元格的内部画幅均严格为 16:9" in prompt
    assert "同一角色在同一格内只能出现一次" in prompt
    assert "音符图标" in prompt


def test_four_panels_are_reserved_for_a_short_single_beat() -> None:
    mode, suggested, _score = _density("阿呜沉默看向窗外", "镜头数：1", duration_sec=4)
    assert mode == "dialogue"
    assert suggested == 1


def test_ai_planning_never_selects_six_panels() -> None:
    state = build_plan("p", _episode(), {"prompts": []}, {}, {"anchors": {}})
    capacities = {group["panel_capacity"] for group in state["groups"]}
    assert capacities <= {4, 9, 16}
    assert 6 not in capacities


def test_same_scene_groups_share_a_real_bridge_frame() -> None:
    state = build_plan("p", _episode(), {"prompts": [
        {"segment_id": "S01", "prompt": "镜头数：2"},
        {"segment_id": "S02", "prompt": "镜头数：2"},
    ]}, {}, {"anchors": {}})
    first, second = state["groups"]
    outgoing = next(item for item in first["panels"] if item["bridge_type"] == "out")
    assert second["panels"][0]["bridge_type"] == "in"
    assert second["panels"][0]["bridge_source_panel_id"] == outgoing["panel_id"]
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
    state = build_plan("p", _episode(), {"prompts": [
        {"segment_id": "S01", "prompt": "镜头数：2"},
        {"segment_id": "S02", "prompt": "镜头数：2"},
    ]}, {}, {"anchors": {}})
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
    assert "每个单元格的内部画幅均严格为 16:9" in prompt


def test_sheet_and_video_prompt_use_shared_physical_scale_contract() -> None:
    state = build_plan("p", _episode(), {"prompts": []}, {}, {"anchors": {}})
    group = state["groups"][0]
    sheet_prompt = _sheet_prompt(state, _episode(), group, "bw", [])
    video_prompt = _compile_video_prompt(state, _episode(), group, "bw")["prompt"]
    for text in (sheet_prompt, video_prompt):
        assert "【全局角色体量设定｜硬约束】" in text
        assert "身体落点参照" in text
        assert "场景参照物" in text
        assert "不得凭空添加参考图里不存在的参照物" in text
        assert "禁止发明踏板、梯子、垫脚物" in text


def test_unconfirmed_transformation_is_exposed_as_pending_not_guessed() -> None:
    episode = _episode()
    episode["assets"].append({
        "id": "C_AWU_MECHA", "type": "character", "name": "阿呜 机甲形态",
        "base_asset_id": "C_AWU", "state_kind": "transformation", "scale_mode": "unknown",
        "state_name": "机甲形态", "state_changes": "完成变身但剧本未说明尺寸",
    })
    episode["segments"][0]["asset_ids"] = ["C_AWU", "C_AWU_MECHA", "C_MINI"]
    state = build_plan("p", episode, {"prompts": []}, {}, {"anchors": {}})
    prompt = _sheet_prompt(state, episode, state["groups"][0], "bw", [])

    assert "【变身体量待确认】" in prompt
    assert "禁止继承母体高度" in prompt


def test_bw_sheet_prompt_requires_hand_drawn_line_storyboard_and_per_panel_blocking() -> None:
    state = build_plan("p", _episode(), {"prompts": []}, {}, {"anchors": {}})
    group = state["groups"][0]
    prompt = _sheet_prompt(state, _episode(), group, "bw", [])
    assert "手绘影视分镜线稿" in prompt
    assert "禁止三维渲染" in prompt
    assert "逐格构图与站位约束" in prompt
    assert "格 1：" in prompt
    assert "格 2：" in prompt


def test_character_height_m_drives_pairwise_ratio() -> None:
    state = build_plan("p", _episode(), {"prompts": []}, {}, {"anchors": {}})
    state["character_scale_specs"][0]["canonical_height_m"] = 1.8
    state["character_scale_specs"][1]["canonical_height_m"] = 0.36
    _normalize_scale_relations(state)
    relations = state["character_scale_specs"][0]["scale_relations"]
    assert relations[0]["value"] == 5
    assert relations[0]["source"] == "height_m"
