"""状态资产规则回归测试。

这些测试不调用外部 LLM 或图片服务，只验证本地规则是否真的写入并生效。
"""
from __future__ import annotations

import inspect
from pathlib import Path

from backend.app.routers.ai import (
    _classify_analysis_state_scales,
    _ensure_context_state_assets,
    _enforce_segment_duration_limit,
    _normalize_state_asset_bases,
    _repair_segment_character_and_voice_refs,
)
from backend.app.routers.assets import (
    _normalize_voice_preview_text,
    generate_asset_image,
    generate_voice_design_sample,
    upload_asset_file,
)
from backend.app.routers.storyboard import _build_video_content
from backend.app.routers.storyboard import _trim_mp3_bytes
from backend.app.services.asset_library import normalize_asset_name
from backend.app.services.ai_clients import ArkVideoClient, MiniMaxVoiceDesignClient
from backend.app.services.storage import asset_disk_path
from backend.app.validators import preproduction_errors

ROOT = Path(__file__).resolve().parents[1]


def test_state_rules_include_costume_and_mother_image_terms() -> None:
    ai_source = (ROOT / "backend/app/routers/ai.py").read_text("utf-8")
    skill_text = (ROOT / "backend/prompts/prompt_skill.md").read_text("utf-8")
    asset_source = inspect.getsource(generate_asset_image)
    state_source = (ROOT / "backend/app/routers/assets.py").read_text("utf-8")
    upload_source = inspect.getsource(upload_asset_file)
    voice_design_source = inspect.getsource(generate_voice_design_sample)

    for term in ["病号服", "泳衣", "校服", "睡衣", "制服", "战斗服", "防护服"]:
        assert term in ai_source
        assert term in skill_text

    assert "状态资产默认从角色/场景/道具的主资产母图派生" in ai_source
    assert "必须引用直接父状态" in ai_source
    assert "C01_race_dirty" in ai_source
    assert "禁止循环引用，状态链最多 3 层" in ai_source
    assert "所有状态资产都必须从主资产母图分叉派生，禁止状态套状态" not in ai_source
    assert "主资产母图" in asset_source
    assert "明确的累积状态只读取直接父状态" in asset_source
    assert "平行状态从主资产母图独立派生" in asset_source
    assert "保守运动训练服" in asset_source
    assert "不要强调皮肤和身体曲线" in ai_source
    assert "声音资产不支持新增状态" in state_source
    assert "provider" in upload_source
    assert "source_app" in upload_source
    assert "import_method" in upload_source
    assert "minimax_api" in voice_design_source
    assert "api_voice_design" in voice_design_source
    assert "provider_voice_id" in voice_design_source


def test_cumulative_state_chain_preserves_direct_parent() -> None:
    assets = [
        {"id": "C01", "type": "character", "name": "林夏"},
        {"id": "C01_wet", "type": "character", "name": "林夏 湿身状态", "base_asset_id": "C01"},
        {"id": "C01_wet_injured", "type": "character", "name": "林夏 湿身受伤状态", "base_asset_id": "C01_wet"},
    ]

    _normalize_state_asset_bases(assets)

    assert assets[2]["base_asset_id"] == "C01_wet"


def test_segment_repairs_missing_speaker_character_and_voice_refs() -> None:
    assets = [
        {"id": "C01", "type": "character", "name": "阿呜"},
        {"id": "C02", "type": "character", "name": "阿呜妈妈"},
        {"id": "C04", "type": "character", "name": "大彪"},
        {"id": "V04", "type": "sound", "name": "大彪 音色", "character_asset_id": "C04"},
    ]
    segments = [{
        "segment_id": "S12",
        "original_script_text": "阿呜妈妈站在门口。大彪：阿呜，你别跑！",
        "asset_ids": ["C01", "C02"],
    }]

    _repair_segment_character_and_voice_refs(assets, segments)

    assert segments[0]["asset_ids"] == ["C01", "C02", "C04", "V04"]
    assert segments[0]["asset_refs_repaired"] is True


def test_segment_does_not_add_voice_for_silent_background_character() -> None:
    assets = [
        {"id": "C04", "type": "character", "name": "大彪"},
        {"id": "V04", "type": "sound", "name": "大彪 音色", "character_asset_id": "C04"},
    ]
    segments = [{"original_script_text": "远处的大彪默默看着。", "asset_ids": []}]

    _repair_segment_character_and_voice_refs(assets, segments)

    assert segments[0]["asset_ids"] == []


def test_script_analysis_prompt_is_style_neutral_and_uses_legal_example_duration() -> None:
    ai_source = (ROOT / "backend/app/routers/ai.py").read_text("utf-8")

    assert "你是专业动画剧本分析师与前期拆分规划师" in ai_source
    assert "你是专业3D动画导演" not in ai_source
    assert '\"duration\":10' in ai_source
    assert '\"duration\":30' not in ai_source


def test_context_state_asset_is_created_for_hospital_clothes() -> None:
    parsed = {
        "assets": [
            {"id": "C01", "type": "character", "name": "小野", "notes": "十一岁男孩"},
            {"id": "V01", "type": "sound", "name": "小野音色", "character_asset_id": "C01", "sound_kind": "voice"},
        ],
        "segments": [
            {
                "segment_id": "S01",
                "original_script_text": "小野穿着浅灰病号服，坐在左侧蓝色椅子上。小野：我不想听见机器响。",
                "asset_ids": ["C01", "V01"],
            }
        ],
    }

    _ensure_context_state_assets(parsed)

    state = next(a for a in parsed["assets"] if a.get("id") == "C01_hospital")
    assert state["base_asset_id"] == "C01"
    assert state["state_variant"] is True
    assert "病号服" in state["state_name"]
    assert parsed["segments"][0]["asset_ids"] == ["C01_hospital", "V01"]


def test_script_analysis_classifies_only_real_transformation_states() -> None:
    parsed = {
        "assets": [
            {"id": "C01", "type": "character", "name": "虎机", "canonical_height_m": 1.2},
            {"id": "C01_wet", "type": "character", "name": "虎机 湿身", "base_asset_id": "C01", "state_name": "湿身", "state_changes": "外壳带水珠"},
            {"id": "C01_mecha", "type": "character", "name": "虎机 完全变身形态", "base_asset_id": "C01", "state_name": "完全变身", "state_changes": "变身后高达15米"},
            {"id": "C02", "type": "character", "name": "阿呜", "canonical_height_m": 1.55},
        ],
        "segments": [
            {"segment_id": "S01", "original_script_text": "虎机冲进雨里。", "asset_ids": ["C01_wet", "C02"]},
            {"segment_id": "S02", "original_script_text": "虎机完成变身，变身后高达15米。", "asset_ids": ["C01", "C01_mecha"]},
        ],
    }

    _classify_analysis_state_scales(parsed)

    wet = parsed["assets"][1]
    transformed = parsed["assets"][2]
    assert wet["state_kind"] == "appearance"
    assert wet["scale_mode"] == "inherit"
    assert transformed["state_kind"] == "transformation"
    assert transformed["scale_mode"] == "override"
    assert transformed["canonical_height_m"] == 15
    assert "15米" in transformed["scale_evidence"]
    assert not any(asset.get("state_kind") == "transformation" for asset in parsed["assets"] if asset["id"] == "C02")


def test_unsized_transformation_stays_pending_instead_of_inheriting() -> None:
    parsed = {
        "assets": [
            {"id": "C01", "type": "character", "name": "虎机", "canonical_height_m": 1.2},
            {"id": "C01_mecha", "type": "character", "name": "虎机 机甲形态", "base_asset_id": "C01", "state_name": "机甲形态", "state_changes": "展开装甲完成变身"},
        ],
        "segments": [{"original_script_text": "虎机展开装甲完成变身。", "asset_ids": ["C01", "C01_mecha"]}],
    }

    _classify_analysis_state_scales(parsed)

    state = parsed["assets"][1]
    assert state["scale_mode"] == "unknown"
    assert state.get("canonical_height_m") is None
    assert state["scale_requires_confirmation"] is True


def test_fallback_transformation_keeps_before_and_after_assets_in_transition_segment() -> None:
    parsed = {
        "assets": [
            {"id": "C01", "type": "character", "name": "虎机"},
            {"id": "C02", "type": "character", "name": "阿呜"},
        ],
        "segments": [{
            "segment_id": "S01",
            "original_script_text": "虎机抬头完成变身，阿呜后退一步。",
            "asset_ids": ["C01", "C02"],
        }],
    }

    _ensure_context_state_assets(parsed)

    transformed = next(asset for asset in parsed["assets"] if asset.get("state_kind") == "transformation")
    assert transformed["base_asset_id"] == "C01"
    assert not any(asset.get("base_asset_id") == "C02" for asset in parsed["assets"])
    assert parsed["segments"][0]["asset_ids"] == ["C01", "C02", transformed["id"]]
    assert parsed["segments"][0]["state_transitions"][0]["from_asset_id"] == "C01"
    assert parsed["segments"][0]["state_transitions"][0]["to_asset_id"] == transformed["id"]


def test_segment_state_reference_replaces_its_base_and_keeps_other_assets() -> None:
    from backend.app.routers.ai import _normalize_segment_state_asset_refs

    assets = [
        {"id": "C01", "type": "character", "name": "乐乐"},
        {"id": "C01_race", "type": "character", "name": "乐乐 赛车服", "base_asset_id": "C01"},
        {"id": "C01_race_dirty", "type": "character", "name": "乐乐 赛后状态", "base_asset_id": "C01_race"},
        {"id": "C02", "type": "character", "name": "朵朵"},
        {"id": "V01", "type": "sound", "name": "乐乐音色", "character_asset_id": "C01"},
        {"id": "L01", "type": "location", "name": "赛车场"},
    ]
    segments = [{"segment_id": "S01", "asset_ids": ["C01", "C01_race", "C01_race_dirty", "C02", "V01", "L01"]}]

    _normalize_segment_state_asset_refs(assets, segments)

    assert segments[0]["asset_ids"] == ["C01_race_dirty", "C02", "V01", "L01"]


def test_segment_transition_preserves_before_and_after_state_assets() -> None:
    from backend.app.routers.ai import _normalize_segment_state_asset_refs

    assets = [
        {"id": "C01", "type": "character", "name": "虎机"},
        {"id": "C01_mecha", "type": "character", "name": "虎机 完全体", "base_asset_id": "C01", "state_kind": "transformation", "scale_mode": "override", "canonical_height_m": 12},
    ]
    segments = [{
        "segment_id": "S01",
        "asset_ids": ["C01", "C01_mecha"],
        "state_transitions": [{"from_asset_id": "C01", "to_asset_id": "C01_mecha", "trigger": "完成变身"}],
    }]

    _normalize_segment_state_asset_refs(assets, segments)

    assert segments[0]["asset_ids"] == ["C01", "C01_mecha"]


def test_segment_state_reference_does_not_collapse_sibling_states() -> None:
    from backend.app.routers.ai import _normalize_segment_state_asset_refs

    assets = [
        {"id": "C01", "type": "character", "name": "乐乐"},
        {"id": "C01_wet", "type": "character", "name": "乐乐 湿身", "base_asset_id": "C01"},
        {"id": "C01_dirty", "type": "character", "name": "乐乐 污损", "base_asset_id": "C01"},
    ]
    segments = [{"segment_id": "S01", "asset_ids": ["C01", "C01_wet", "C01_dirty"]}]

    _normalize_segment_state_asset_refs(assets, segments)

    assert segments[0]["asset_ids"] == ["C01_wet", "C01_dirty"]


def test_overlong_seedance_segment_is_split_on_natural_boundaries() -> None:
    segments = [
        {
            "segment_id": "S04",
            "duration": 20,
            "original_script_text": "画面回到观察室。小野抬眼看向窗外，慢慢点头。\n小野：一、二、三。",
            "beat_goal": "小野主动面对恐惧",
            "starting_state": "小野低头",
            "ending_beat": "小野数完",
            "timing_breakdown": {
                "dialogue_sec": 4,
                "pause_reaction_sec": 6,
                "action_sec": 5,
                "camera_transition_sec": 3,
                "safety_buffer_sec": 2,
            },
            "timing_method": "对白和反应估时",
            "timing_confidence": "high",
            "asset_ids": ["C01"],
        }
    ]

    split = _enforce_segment_duration_limit(segments, 15)

    assert len(split) == 2
    assert all(seg["duration"] <= 15 for seg in split)
    assert "".join(seg["original_script_text"] for seg in split) == segments[0]["original_script_text"]
    assert all(seg["forced_split"] is True for seg in split)


def test_short_segment_and_invalid_timing_are_normalized_locally() -> None:
    segments = [{
        "segment_id": "S01",
        "duration": 2.5,
        "original_script_text": "阿呜抬头。",
        "timing_breakdown": {
            "dialogue_sec": -1,
            "pause_reaction_sec": "bad",
            "action_sec": 1,
            "camera_transition_sec": 0,
            "safety_buffer_sec": 0,
        },
        "timing_confidence": "",
    }]

    normalized = _enforce_segment_duration_limit(segments, 15)

    assert normalized[0]["duration"] == 4
    assert sum(normalized[0]["timing_breakdown"].values()) == 4
    assert all(value >= 0 for value in normalized[0]["timing_breakdown"].values())
    assert normalized[0]["timing_confidence"] == "medium"
    assert normalized[0]["duration_repaired"] is True


def test_unpunctuated_overlong_segment_is_split_without_losing_source_text() -> None:
    text = "阿呜持续向前奔跑并举起守护剑抵挡迎面而来的连续冲击" * 8
    segments = [{
        "segment_id": "S01",
        "duration": 40,
        "original_script_text": text,
        "timing_breakdown": {
            "dialogue_sec": 0,
            "pause_reaction_sec": 5,
            "action_sec": 30,
            "camera_transition_sec": 4,
            "safety_buffer_sec": 1,
        },
        "timing_confidence": "medium",
        "beat_goal": "持续突围",
    }]

    normalized = _enforce_segment_duration_limit(segments, 15)

    assert len(normalized) == 3
    assert "".join(segment["original_script_text"] for segment in normalized) == text
    assert all(4 <= segment["duration"] <= 15 for segment in normalized)
    assert all(abs(sum(segment["timing_breakdown"].values()) - segment["duration"]) <= 0.25 for segment in normalized)


def test_costume_state_names_still_match_base_identity() -> None:
    assert normalize_asset_name("林夏 病号服状态") == "林夏"
    assert normalize_asset_name("林夏 泳衣状态") == "林夏"
    assert normalize_asset_name("林夏 校服状态") == "林夏"


def test_validator_requires_visible_costume_state_assets() -> None:
    script = "01 医院 病房 夜\n\n林夏躺在病床上，护士推门进来。"
    data_without_state = {
        "episode": {"director_overview": "x" * 200, "target_model": "Seedance 2.5"},
        "analysis": {"estimated_total_duration_sec": 8},
        "assets": [
            {"id": "C01", "type": "character", "name": "林夏", "status": "ready", "path": "/files/p/assets/characters/c01.png"},
            {"id": "L01", "type": "location", "name": "医院病房", "status": "ready", "path": "/files/p/assets/locations/l01.png"},
        ],
        "segments": [
            {
                "segment_id": "S01",
                "order": 1,
                "duration": 8,
                "scene": "01 医院 病房 夜",
                "original_script_text": script,
                "beat_goal": "林夏的住院状态被建立",
                "starting_state": "林夏在病床上",
                "ending_beat": "护士推门进入",
                "timing_breakdown": {
                    "dialogue_sec": 0,
                    "pause_reaction_sec": 1,
                    "action_sec": 4,
                    "camera_transition_sec": 2,
                    "safety_buffer_sec": 1,
                },
                "timing_method": "依据动作读取需要4秒，镜头建立病房空间需要2秒，停顿反应1秒，保留1秒缓冲",
                "timing_confidence": "medium",
                "asset_ids": ["C01", "L01"],
                "forced_split": False,
                "split_reason": "",
            }
        ],
    }
    errors = preproduction_errors(data_without_state, script)
    assert any("病号服/住院状态" in err for err in errors)

    data_with_state = {
        **data_without_state,
        "assets": [
            data_without_state["assets"][0],
            {
                "id": "C01_hospital",
                "type": "character",
                "name": "林夏 病号服状态",
                "status": "ready",
                "path": "/files/p/assets/characters/c01_hospital.png",
                "state_variant": True,
                "base_asset_id": "C01",
                "state_name": "病号服",
                "state_changes": "换成病号服，脸型、体型比例和核心辨识特征不变",
            },
            data_without_state["assets"][1],
        ],
        "segments": [{**data_without_state["segments"][0], "asset_ids": ["C01_hospital", "L01"]}],
    }
    fixed_errors = preproduction_errors(data_with_state, script)
    assert not any("病号服/住院状态" in err for err in fixed_errors)


def test_voice_asset_must_bind_to_character_and_uses_sound_folder() -> None:
    script = "林夏说：你把杯子推过来。"
    data = {
        "episode": {"director_overview": "x" * 200, "target_model": "Seedance 2.5"},
        "analysis": {"estimated_total_duration_sec": 6},
        "assets": [
            {"id": "C01", "type": "character", "name": "林夏", "status": "ready", "path": "/files/p/assets/characters/c01.png"},
            {
                "id": "V01",
                "type": "sound",
                "name": "林夏音色",
                "status": "ready",
                "path": "/files/p/assets/sounds/v01.mp3",
                "sound_kind": "voice",
                "character_asset_id": "C01",
                "voice_profile": "清亮但克制的少女声线，中速",
                "sample_text": "你把杯子推过来。",
                "provider": "minimax_web",
                "source_app": "minimax_audio_web",
                "import_method": "manual_download_upload",
                "provider_voice_id": "ttv-voice-test",
                "voice_design_prompt": "清亮但克制的少女声线，中速",
            },
        ],
        "segments": [
            {
                "segment_id": "S01",
                "order": 1,
                "duration": 6,
                "scene": "01 病房 内 夜",
                "original_script_text": script,
                "beat_goal": "林夏提出请求",
                "starting_state": "林夏看向杯子",
                "ending_beat": "她说完后等待回应",
                "timing_breakdown": {
                    "dialogue_sec": 2,
                    "pause_reaction_sec": 1,
                    "action_sec": 1,
                    "camera_transition_sec": 1,
                    "safety_buffer_sec": 1,
                },
                "timing_method": "对白约2秒，停顿反应1秒，手部动作1秒，镜头轻微调整1秒并保留1秒缓冲",
                "timing_confidence": "medium",
                "asset_ids": ["C01", "V01"],
                "forced_split": False,
                "split_reason": "",
            }
        ],
    }

    errors = preproduction_errors(data, script)
    assert not any("角色音色" in err or "sound_kind" in err or "character_asset_id" in err for err in errors)

    bad_data = {
        **data,
        "assets": [
            data["assets"][0],
            {**data["assets"][1], "id": "V02", "character_asset_id": ""},
        ],
        "segments": [{**data["segments"][0], "asset_ids": ["C01", "V02"]}],
    }
    bad_errors = preproduction_errors(bad_data, script)
    assert any("角色音色资产缺少 character_asset_id" in err for err in bad_errors)

    target, relative = asset_disk_path("p", data["assets"][1], "voice.mp3")
    assert relative.startswith("assets/sounds/")
    assert target.name.endswith(".mp3")

    versioned_target, versioned_relative = asset_disk_path(
        "p", data["assets"][1], "voice.mp3", version="20260816-job1234"
    )
    assert versioned_relative.startswith("assets/sounds/")
    assert "--20260816-job1234" in versioned_target.name


def test_minimax_trial_audio_hex_decoding_and_extension_detection() -> None:
    mp3_bytes = b"ID3\x04\x00\x00\x00\x00\x00\x00audio"
    encoded = mp3_bytes.hex()

    decoded = MiniMaxVoiceDesignClient.decode_trial_audio(encoded)

    assert decoded == mp3_bytes
    assert MiniMaxVoiceDesignClient.audio_extension(decoded) == ".mp3"


def test_voice_preview_text_is_normalized_to_audition_length() -> None:
    short = _normalize_voice_preview_text("妈妈")
    long = _normalize_voice_preview_text("这是一段非常非常长的试听文本，主要用于测试系统会不会把试听音频控制在五秒以内。")

    assert len(short) >= 16
    assert len(short) <= 29
    assert short.endswith(("。", "！", "？", ".", "!", "?"))
    assert len(long) <= 29


def test_video_content_injects_image_and_voice_references() -> None:
    content, stats = _build_video_content(
        "p",
        "女孩走进房间。\n@image1：旧角色\n@voice1：旧音色\n@图2：旧构图\n@资产：旧资产\n\n当前参考素材\n@image1：旧角色",
        [
            {"url": "https://example.com/character.png", "media_type": "image", "role": "角色参考", "name": "林夏"},
            {"url": "data:audio/mpeg;base64,AAA", "media_type": "audio", "role": "角色音色参考", "name": "林夏音色"},
        ],
    )

    assert content[0]["type"] == "text"
    assert "@image1" in content[0]["text"]
    # 火山方舟实际使用 @AudioN 标记音频，界面里的 @voiceN 只是用户可读的连接提示。
    assert "@Audio1" in content[0]["text"]
    assert "全局音色参考" in content[0]["text"]
    assert "@Audio1=「林夏」" in content[0]["text"]
    assert "不得交换、混合" in content[0]["text"]
    assert "旧角色" not in content[0]["text"]
    assert "旧音色" not in content[0]["text"]
    assert "旧构图" not in content[0]["text"]
    assert "旧资产" not in content[0]["text"]
    assert content[1]["type"] == "image_url"
    assert content[1]["role"] == "reference_image"
    assert content[2]["type"] == "audio_url"
    assert content[2]["role"] == "reference_audio"
    assert stats["images"] == 1
    assert stats["audio"] == 1


def test_video_content_keeps_voice_contract_when_prompt_is_long() -> None:
    content, stats = _build_video_content(
        "p",
        "镜头描述。" * 1000,
        [
            {"url": "data:audio/mpeg;base64,AAA", "media_type": "audio", "role": "角色音色参考", "name": "泰伦 音色"},
            {"url": "data:audio/mpeg;base64,AAA", "media_type": "audio", "role": "角色音色参考", "name": "卡博士 音色"},
        ],
    )

    prompt = content[0]["text"]
    assert prompt.startswith("【全局音色参考｜最高优先级】")
    assert "@Audio1=「泰伦」；@Audio2=「卡博士」" in prompt
    assert len(prompt) == 4000
    assert stats["prompt_truncated_chars"] > 0


def test_video_content_emits_per_line_voice_binding() -> None:
    content, _ = _build_video_content(
        "p",
        "镜头：下胖开门。",
        [{"url": "data:audio/mpeg;base64,AAA", "media_type": "audio", "role": "角色音色参考", "name": "下胖 音色"}],
        [{"speaker": "下胖", "text": "我来开门。"}],
    )
    assert "【逐句台词—音色绑定｜必须执行】" in content[0]["text"]
    assert "下胖说：“我来开门。” → 音频1/@Audio1" in content[0]["text"]


def test_trimmed_mp3_drops_stale_id3_duration_metadata() -> None:
    # Minimal ID3v2 header whose payload represents stale duration metadata,
    # followed by two valid MPEG-1 Layer III frames (128kbps / 44.1kHz).
    stale_tag = b"TLEN\x00\x00\x00\x06\x00\x0022464"
    size = len(stale_tag)
    id3 = b"ID3\x04\x00\x00" + bytes([
        (size >> 21) & 0x7F,
        (size >> 14) & 0x7F,
        (size >> 7) & 0x7F,
        size & 0x7F,
    ]) + stale_tag
    header = bytes.fromhex("fffb9000")
    frame = header + bytes(417 - len(header))

    clipped, source_seconds, sent_seconds = _trim_mp3_bytes(id3 + frame * 2, 1.0)

    assert clipped.startswith(header)
    assert not clipped.startswith(b"ID3")
    assert source_seconds > 0
    assert sent_seconds == source_seconds


def test_ark_video_client_extracts_nested_video_url_and_status() -> None:
    data = {"status": "succeeded", "content": {"video_url": "https://example.com/out.mp4"}}

    assert ArkVideoClient.task_status(data) == "succeeded"
    assert ArkVideoClient.extract_video_url(data) == "https://example.com/out.mp4"
