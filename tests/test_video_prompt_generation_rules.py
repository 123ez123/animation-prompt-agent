"""视频提示词生成链路的本地规则测试。

不调用外部 LLM，只检查多模态消息是否正确携带资产图、@imageN 标签、
@voiceN 音色标签、GEO 空间图要求，以及多模态失败时的纯文本降级。
"""
from __future__ import annotations

import inspect
import shutil
from pathlib import Path

from PIL import Image

from backend.app.config import settings
from backend.app.routers.ai import _build_batch_multimodal_prompt, _build_video_prompt_feedback_messages, _is_usable_voice_asset, _messages_without_images, _prompt_declares_wrong_duration, _provider_task_id, _strip_unavailable_audio_refs, _sync_storyboard_prompt_nodes, _video_prompt_feedback_violations, _voice_tag_map_for_segments
from backend.app.routers.storyboard import _annotate_storyboard_input_changes, _build_video_content, _compress_video_prompt, _is_input_image_privacy_rejection, _is_storyboard_confirmation_media, _privacy_fallback_media, _render_image, _segment_dialogue_cues, _should_retry_without_visuals, _video_reference_manifest, _render_video
from backend.app.services.provenance import stable_fingerprint
from backend.app.services.character_scale import canonical_height_m, character_scale_entries, scale_contract_text


def test_prompt_duration_check_detects_model_retiming() -> None:
    assert _prompt_declares_wrong_duration("生成规格\n总时长：8 秒", 13)
    assert not _prompt_declares_wrong_duration("生成规格\n总时长：13 秒", 13)
    assert not _prompt_declares_wrong_duration("没有总时长声明", 13)


def test_dialogue_parser_ignores_screenplay_metadata_labels() -> None:
    segment = {"original_script_text": "人物：阿澈、豆豆\n道具：银色口琴\n场景：城市天台\n阿澈：别怕，我们再试一次。"}
    assert _segment_dialogue_cues(segment) == [{"speaker": "阿澈", "text": "别怕，我们再试一次。"}]


def test_storyboard_poll_failure_keeps_submitted_provider_task_reconcilable() -> None:
    source = inspect.getsource(_render_image)
    assert 'persisted_task_id = str(existing_task_id or job.runninghub_task_id or "")' in source
    assert 'job.status = "reconciling" if submitted_to_provider else "failed"' in source


def test_provider_receipt_falls_back_to_runninghub_video_result() -> None:
    job = type("JobStub", (), {"runninghub_task_id": ""})()
    assert _provider_task_id(job, {"provider_task_id": "rh-video-123"}) == "rh-video-123"


def test_prompt_audio_refs_are_limited_to_current_segment_assets() -> None:
    segments = [
        {"segment_id": "S01", "asset_ids": ["V01"]},
        {"segment_id": "S02", "asset_ids": []},
        {"segment_id": "S03", "asset_ids": ["V02"]},
    ]
    assets = {
        "V01": {"type": "sound", "sound_kind": "voice", "status": "ready", "path": "/files/V01.mp3"},
        "V02": {"type": "sound", "sound_kind": "voice", "status": "ready", "path": "/files/V02.mp3"},
    }
    tags = _voice_tag_map_for_segments(segments, assets)
    assert tags == {"V01": "@Audio1", "V02": "@Audio2"}

    prompt = "阿澈（@Audio1）：\"出发！\"\n豆豆（@Audio2）：无台词，不发声。"
    cleaned = _strip_unavailable_audio_refs(prompt, {tags["V01"]})
    assert "@Audio1" in cleaned
    assert "@Audio2" not in cleaned
    assert "豆豆：无台词，不发声" in cleaned


def test_prompt_audio_refs_are_removed_when_segment_has_no_voice_asset() -> None:
    prompt = "对白 / 音色绑定\n阿澈（@Audio1）：无台词，不发声。\n@Audio2 @资产豆豆音色"
    cleaned = _strip_unavailable_audio_refs(prompt, set())
    assert "@Audio" not in cleaned
    assert "阿澈：无台词，不发声" in cleaned
    assert "@资产豆豆音色" in cleaned


def test_video_prompt_feedback_request_is_scoped_to_current_segment() -> None:
    messages = _build_video_prompt_feedback_messages(
        [
            {"role": "system", "content": "动画视频提示词 Skill"},
            {"role": "user", "content": [{"type": "text", "text": "分段和资产上下文"}]},
        ],
        segment_id="S01",
        current_prompt="片段：S01；镜头数：1；总时长：8s；画幅：16:9。\n镜头规划\n镜头 1：中景。",
        feedback="第一个镜头改成大特写",
    )

    assert "不是从零生成" in messages[0]["content"]
    edit_text = messages[1]["content"][-1]["text"]
    assert "唯一待修改对象：S01" in edit_text
    assert "第一个镜头改成大特写" in edit_text
    assert "不得删除、替换或重新编号任何 @imageN、@AudioN、@资产引用" in edit_text
    assert "只修改 S01" in edit_text


def test_video_prompt_feedback_contract_protects_duration_references_and_dialogue() -> None:
    original = """片段：S01；镜头数：1；总时长：8s；画幅：16:9。
当前参考素材
@image1 @资产虎机；@Audio1 @资产虎机音色
对白 / 音色绑定
虎机（@Audio1）：“准备出发！”
镜头规划
镜头 1：中景，虎机看向镜头。"""
    valid = original.replace("中景", "大特写")
    assert _video_prompt_feedback_violations(original, valid, 8) == []

    invalid = """片段：S01；镜头数：1；总时长：6s；画幅：16:9。
镜头规划
镜头 1：大特写，虎机看向镜头。"""
    violations = _video_prompt_feedback_violations(original, invalid, 8)
    assert any("8 秒" in item for item in violations)
    assert any("@image1" in item and "@audio1" in item for item in violations)
    assert any("准备出发" in item for item in violations)


def test_video_privacy_rejection_can_trigger_reference_fallback() -> None:
    error = RuntimeError("InputImageSensitiveContentDetected.PrivacyInformation: may contain real person")
    assert _is_input_image_privacy_rejection(error)
    assert not _is_input_image_privacy_rejection(RuntimeError("请求超时"))

    image = {"url": "/files/C01.png", "media_type": "image"}
    audio = {"url": "/files/V01.mp3", "media_type": "audio"}
    assert _privacy_fallback_media([image, audio]) == [audio]
    assert _privacy_fallback_media([image]) == []
    assert _privacy_fallback_media([audio]) is None
    privacy_error = RuntimeError("InputImageSensitiveContentDetected.PrivacyInformation")
    assert _should_retry_without_visuals(privacy_error, [{"type": "text", "text": "prompt"}])
    assert not _should_retry_without_visuals(RuntimeError("余额不足"), [{"type": "text", "text": "prompt"}])
    assert not _should_retry_without_visuals(privacy_error, None)


def test_only_ready_voice_files_receive_audio_reference_tags() -> None:
    assert _is_usable_voice_asset({"type": "sound", "sound_kind": "voice", "status": "ready", "path": "/v.wav"})
    assert not _is_usable_voice_asset({"type": "sound", "sound_kind": "voice", "status": "none", "path": ""})
    assert not _is_usable_voice_asset({"type": "sound", "sound_kind": "voice", "status": "ready", "path": ""})


def test_state_character_inherits_project_level_height_and_ratios_use_metres() -> None:
    assets = {
        "C01": {"id": "C01", "type": "character", "name": "阿呜", "canonical_height_m": 1.6},
        "C01_wet": {"id": "C01_wet", "type": "character", "name": "阿呜湿身", "base_asset_id": "C01"},
        "C02": {"id": "C02", "type": "character", "name": "炎狮", "canonical_height_m": 4.8},
    }
    assert canonical_height_m(assets["C01_wet"], assets) == 1.6
    entries = character_scale_entries(["C01_wet", "C02"], assets)
    text = scale_contract_text(entries, {"C01_wet": "@image1", "C02": "@image2"})
    assert "@image1 @资产阿呜湿身" in text
    assert "1.6m" in text and "4.8m" in text
    assert "阿呜湿身:炎狮=1:3" in text
    assert "炎狮的完整站立像素高度必须约为阿呜湿身的3倍" in text
    assert "阿呜湿身从脚底到头顶，大约只相当于炎狮从脚底到大腿中段的高度" in text
    assert "场景参照物" in text
    assert "工作台约0.9m" in text
    assert "禁止发明踏板、梯子、垫脚物" in text
    assert "同一地面基准线" in text


def test_transformation_override_is_a_distinct_scale_identity() -> None:
    assets = {
        "C01": {"id": "C01", "type": "character", "name": "虎机", "canonical_height_m": 1.2},
        "C01_mecha": {
            "id": "C01_mecha", "type": "character", "name": "虎机 完全变身", "base_asset_id": "C01",
            "state_kind": "transformation", "scale_mode": "override", "canonical_height_m": 12,
        },
    }

    entries = character_scale_entries(["C01", "C01_mecha"], assets)
    text = scale_contract_text(entries)

    assert [entry["height_m"] for entry in entries] == [1.2, 12]
    assert "虎机:虎机 完全变身=1:10" in text


def test_unconfirmed_transformation_does_not_silently_inherit_base_height() -> None:
    assets = {
        "C01": {"id": "C01", "type": "character", "name": "虎机", "canonical_height_m": 1.2},
        "C01_mecha": {
            "id": "C01_mecha", "type": "character", "name": "虎机 机甲形态", "base_asset_id": "C01",
            "state_kind": "transformation", "scale_mode": "unknown", "canonical_height_m": None,
        },
    }

    assert canonical_height_m(assets["C01_mecha"], assets) is None
    assert character_scale_entries(["C01_mecha"], assets) == []


def test_ai_prompt_regeneration_syncs_untouched_canvas_nodes_but_preserves_manual_edits() -> None:
    storyboard = {"nodes": [
        {"id": "S01", "type": "storyboardNode", "data": {
            "segmentId": "S01", "preview": "旧自动提示词", "prompt": "旧自动提示词",
            "promptDocument": {"text": "旧自动提示词", "segments": [], "references": [{"assetId": "C01", "label": "林夏"}]},
        }},
        {"id": "S02", "type": "storyboardNode", "data": {
            "segmentId": "S02", "preview": "用户手动修改", "prompt": "用户手动修改", "promptUserEdited": True,
        }},
    ]}
    changed = _sync_storyboard_prompt_nodes(
        storyboard,
        [{"segment_id": "S01", "prompt": "新自动提示词"}, {"segment_id": "S02", "prompt": "新 S02"}],
        {"S01": "旧自动提示词", "S02": "旧 S02"},
    )
    assert changed == 1
    assert storyboard["nodes"][0]["data"]["preview"] == "新自动提示词"
    assert storyboard["nodes"][0]["data"]["promptDocument"]["text"] == "新自动提示词"
    assert storyboard["nodes"][0]["data"]["promptDocument"]["references"][0]["assetId"] == "C01"
    assert storyboard["nodes"][1]["data"]["preview"] == "用户手动修改"


def test_storyboard_confirmation_images_are_never_video_inputs() -> None:
    assert _is_storyboard_confirmation_media({"role": "构图参考"})
    assert _is_storyboard_confirmation_media({"source_type": "storyboardNode"})
    assert _is_storyboard_confirmation_media({"is_storyboard_confirmation": True})
    assert not _is_storyboard_confirmation_media({"role": "角色参考", "source_type": "assetNode"})


def test_single_generated_canvas_image_is_a_video_input() -> None:
    generated = {
        "url": "/files/p/storyboard/shot-generated.jpg",
        "role": "构图参考",
        "source_type": "storyboardNode",
        "media_usage": "generation_output",
        "media_type": "image",
        "name": "编辑后的单张图片",
    }

    assert not _is_storyboard_confirmation_media(generated)
    media, manifest = _video_reference_manifest({}, "shot-generated", [generated])
    assert media == [generated]
    assert manifest["items"][0]["reference_tag"] == "@image1"
    assert manifest["items"][0]["source"] == "canvas_extra"


def test_storyboard_render_uses_project_style_instead_of_hardcoded_3d() -> None:
    source = (Path(__file__).resolve().parents[1] / "backend/app/routers/storyboard.py").read_text("utf-8")
    assert "Style: {project_visual_style}" in source
    assert "Style: 3D anime cinematic keyframe" not in source
    assert "Style: cinematic 3D render" not in source


def test_video_manifest_inherits_segment_assets_and_canvas_overrides() -> None:
    episode = {
        "segments": [{"segment_id": "S01", "asset_ids": ["C01", "L01", "V01"]}],
        "assets": [
            {"id": "C01", "type": "character", "name": "林夏", "status": "ready", "path": "/files/p/assets/C01.png", "canonical_height_m": 1.68},
            {"id": "L01", "type": "location", "name": "泵站", "status": "ready", "path": "/files/p/assets/L01.png"},
            {"id": "V01", "type": "sound", "name": "林夏音色", "status": "ready", "path": "/files/p/assets/V01.wav"},
        ],
    }
    media, manifest = _video_reference_manifest(episode, "S01", [
        {"asset_id": "C01", "url": "/files/p/assets/C01-v2.png", "name": "林夏最终版", "media_type": "image"},
        {"url": "/files/p/assets/extra.png", "name": "额外纹理", "media_type": "image"},
        {"url": "/files/p/storyboard/S01.jpg", "role": "构图参考", "media_type": "image"},
    ])
    assert [item["asset_id"] for item in media[:3]] == ["C01", "L01", "V01"]
    assert media[0]["url"].endswith("C01-v2.png")
    assert any(item["source"] == "canvas_override" for item in manifest["items"])
    assert any(item["source"] == "segment_asset" for item in manifest["items"])
    assert manifest["items"][0]["canonical_height_m"] == 1.68
    assert all("storyboard" not in item["url"] for item in manifest["items"])
    assert manifest["missing"] == []


def test_video_manifest_only_submits_speaking_character_voice_and_inherits_it() -> None:
    episode = {
        "segments": [{
            "segment_id": "S01",
            "asset_ids": ["C01", "V02"],
            "original_script_text": "人：下胖、阿呜\n下胖：我来开门。\n阿呜点头示意。",
        }],
        "assets": [
            {"id": "C01", "type": "character", "name": "下胖", "status": "ready", "path": "/files/p/C01.png"},
            {"id": "V01", "type": "sound", "name": "下胖 音色", "status": "ready", "path": "/files/p/V01.mp3"},
            {"id": "V02", "type": "sound", "name": "阿呜 音色", "status": "ready", "path": "/files/p/V02.mp3"},
        ],
    }
    media, manifest = _video_reference_manifest(episode, "S01", [])
    assert [item["asset_id"] for item in media] == ["C01", "V01"]
    assert manifest["auto_inherited_voice_ids"] == ["V01"]
    assert manifest["filtered_audio"][0]["asset_id"] == "V02"
    assert manifest["dialogue_cues"] == [{"speaker": "下胖", "text": "我来开门。"}]


def test_video_manifest_keeps_each_speaking_voice() -> None:
    episode = {
        "segments": [{"segment_id": "S01", "asset_ids": ["V01", "V02"], "original_script_text": "阿呜：先走。\n下胖：我随后。"}],
        "assets": [
            {"id": "V01", "type": "sound", "name": "下胖 音色", "status": "ready", "path": "/files/p/V01.mp3"},
            {"id": "V02", "type": "sound", "name": "阿呜 音色", "status": "ready", "path": "/files/p/V02.mp3"},
        ],
    }
    _, manifest = _video_reference_manifest(episode, "S01", [])
    assert [(item["name"], item["reference_tag"]) for item in manifest["items"]] == [
        ("下胖 音色", "@Audio1"),
        ("阿呜 音色", "@Audio2"),
    ]


def test_explicit_canvas_mentions_do_not_submit_unmentioned_segment_assets() -> None:
    episode = {
        "segments": [{"segment_id": "S01", "asset_ids": ["C01", "C02", "L01"]}],
        "assets": [
            {"id": "C01", "name": "角色A", "type": "character", "status": "ready", "path": "/files/C01.png"},
            {"id": "C02", "name": "角色B", "type": "character", "status": "ready", "path": "/files/C02.png"},
            {"id": "L01", "name": "场景", "type": "location", "status": "ready", "path": "/files/L01.png"},
        ],
    }
    selected, manifest = _video_reference_manifest(episode, "S01", [], ["C01", "L01"])
    assert manifest["explicit_reference_mode"] is True
    assert [item["asset_id"] for item in selected] == ["C01", "L01"]
    assert "C02" not in manifest["required_asset_ids"]


def test_video_manifest_reports_missing_required_assets() -> None:
    _, manifest = _video_reference_manifest({
        "segments": [{"segment_id": "S01", "asset_ids": ["C01"]}],
        "assets": [{"id": "C01", "name": "未完成角色", "type": "character", "status": "pending", "path": ""}],
    }, "S01", [])
    assert manifest["missing"] == [{
        "asset_id": "C01", "name": "未完成角色", "reason": "未生成、未上传或未设为可用版本",
    }]


def test_video_manifest_does_not_block_assets_explicitly_marked_none() -> None:
    media, manifest = _video_reference_manifest({
        "segments": [{"segment_id": "S01", "asset_ids": ["V01"]}],
        "assets": [{"id": "V01", "name": "optional voice", "type": "sound", "status": "none", "path": ""}],
    }, "S01", [])
    assert media == []
    assert manifest["missing"] == []
    assert manifest["intentionally_omitted"] == [{
        "asset_id": "V01", "name": "optional voice", "reason": "用户已明确标记为无资产",
    }]


def test_long_video_prompt_preserves_all_shots_and_ending_constraints() -> None:
    verbose = "华丽但重复的环境修饰" * 300
    prompt = "\n\n".join([
        "生成规格\n片段：S01；镜头数：4；总时长：15s；画幅：16:9。",
        verbose,
        "镜头规划\n镜头 1：大全景建立空间。\n镜头 2：中景人物冲向门口。\n镜头 3：特写手抓住门把。\n镜头 4：反打定格在对手震惊的最终状态。",
        "对白 / 音色绑定\n林夏（@Audio1）：原文台词。",
        "声音硬约束：不得添加旁白，环境声不得覆盖对白。",
    ])
    compressed, stats = _compress_video_prompt(prompt, 1200)
    assert len(compressed) <= 1200
    assert stats["strategy"] == "structure_aware"
    for marker in ("镜头 1", "镜头 2", "镜头 3", "镜头 4", "最终状态", "@Audio1", "不得添加旁白"):
        assert marker in compressed


def test_generated_video_is_marked_outdated_when_asset_or_prompt_changes() -> None:
    episode = {
        "segments": [{"segment_id": "S01", "asset_ids": ["C01"]}],
        "assets": [{"id": "C01", "type": "character", "name": "林夏", "status": "ready", "path": "/files/p/C01-v1.png"}],
    }
    _, manifest = _video_reference_manifest(episode, "S01", [])
    storyboard = {"edges": [], "nodes": [{
        "id": "video-S01", "type": "videoNode", "data": {
            "segmentId": "S01", "prompt": "原始提示词", "currentVersionId": "v1",
            "versions": [{"id": "v1", "kind": "video", "url": "/files/p/v1.mp4", "provenance": {
                "prompt_hash": stable_fingerprint("原始提示词"),
                "reference_fingerprint": manifest["fingerprint"],
            }}],
        },
    }]}
    current = _annotate_storyboard_input_changes(storyboard, episode)
    assert current["nodes"][0]["data"]["inputOutdated"] is False

    episode["assets"][0]["path"] = "/files/p/C01-v2.png"
    changed = _annotate_storyboard_input_changes(storyboard, episode)
    assert changed["nodes"][0]["data"]["inputOutdated"] is True
    assert "资产最终版本或参考连线已变化" in changed["nodes"][0]["data"]["inputChangeReasons"]

    storyboard["nodes"][0]["data"]["prompt"] = "用户修改后的提示词"
    changed_again = _annotate_storyboard_input_changes(storyboard, episode)
    assert "视频提示词已修改" in changed_again["nodes"][0]["data"]["inputChangeReasons"]


def test_video_task_writes_completion_and_failure_logs() -> None:
    source = inspect.getsource(_render_video)
    assert 'action="video.render.complete"' in source
    assert 'action="video.render.failed"' in source


def test_batch_prompt_carries_asset_images_and_geo_rules() -> None:
    pid = "unit_video_prompt_rules"
    root = Path(settings.data_dir) / "projects" / pid / "assets"
    image_path = root / "characters" / "C01-test.png"
    try:
        image_path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (64, 64), "red").save(image_path)

        messages = _build_batch_multimodal_prompt(
            skill_text="测试 Skill",
            full_script="林夏坐在画面左侧靠窗，阿澈坐在画面右侧靠门。",
            overview="左右位置必须稳定。",
            visual_style="PROJECT_CANONICAL_STYLE_7F3A",
            segments=[
                {
                    "segment_id": "S01",
                    "scene": "泵站内 夜",
                    "original_script_text": "林夏坐在画面左侧靠窗。",
                    "director_description": "林夏在左侧靠窗。",
                    "beat_goal": "建立左侧位置",
                    "duration": 15,
                    "asset_ids": ["C01"],
                }
            ],
            asset_map={
                "C01": {
                    "id": "C01",
                    "type": "character",
                    "name": "林夏",
                    "notes": "红发，金黄色上衣",
                    "path": f"/files/{pid}/assets/characters/C01-test.png",
                    "canonical_height_m": 1.6,
                }
            },
            pid=pid,
            art_anchors={
                "泵站内 夜": {
                    "status": "ready",
                    "prompt": "ART_DIRECTION_TEXT_MARKER：冷青色逆光，低饱和薄雾",
                    "image_path": "/files/SHOULD_NEVER_BE_UPLOADED.jpg",
                }
            },
        )

        user_content = messages[1]["content"]
        text = "\n".join(block.get("text", "") for block in user_content if block.get("type") == "text")
        image_blocks = [block for block in user_content if block.get("type") == "image_url"]

        assert image_blocks
        assert len(image_blocks) == 1  # only C01; art-direction image is never uploaded
        assert "@image1" in text
        assert "@资产林夏" in text or "@资产 林夏" in text
        assert "标准站立高度=1.6m" in text
        assert "全局角色体量设定" in text
        assert "GEO 空间图" in text
        assert "不要写 24fps、25fps、30fps" in text
        assert "职责优先级（必须严格遵守）" in text
        assert "剧本原文锁定剧情事实" in text
        assert "导演阐述拥有表演与摄影的最高决定权" in text
        assert "剧本写“特写”、导演阐述写“广角”时，执行广角" in text
        assert "PROJECT_CANONICAL_STYLE_7F3A" in text
        assert "ART_DIRECTION_TEXT_MARKER" in text
        assert "美术定调文字约束" in text
        assert "SHOULD_NEVER_BE_UPLOADED" not in str(user_content)

        episode = {
            "segments": [{"segment_id": "S01", "asset_ids": ["C01"]}],
            "assets": [{"id": "C01", "type": "character", "name": "林夏", "status": "ready", "path": f"/files/{pid}/assets/characters/C01-test.png", "canonical_height_m": 1.6}],
        }
        media, _manifest = _video_reference_manifest(episode, "S01", [])
        video_content, _stats = _build_video_content(pid, "林夏走向门口。", media)
        submitted_text = video_content[0]["text"]
        assert "@image1" in submitted_text
        assert "标准站立高度=1.6m" in submitted_text
        assert "全局角色体量设定" in submitted_text

        stripped = _messages_without_images(messages)
        assert all("image_url" not in str(msg.get("content", "")) for msg in stripped)
        assert "@image1" in stripped[1]["content"]
        assert "多模态服务不可用" in stripped[1]["content"]
    finally:
        shutil.rmtree(Path(settings.data_dir) / "projects" / pid, ignore_errors=True)


def test_batch_prompt_carries_transformation_timeline_and_both_heights() -> None:
    messages = _build_batch_multimodal_prompt(
        skill_text="测试 Skill",
        full_script="虎机由普通形态变成完全机甲形态。",
        overview="变身过程保持身份连续。",
        visual_style="3D动画",
        segments=[{
            "segment_id": "S01", "original_script_text": "虎机完成变身。", "director_description": "",
            "beat_goal": "形态切换", "duration": 8, "asset_ids": ["C01", "C01_mecha"],
            "state_transitions": [{"from_asset_id": "C01", "to_asset_id": "C01_mecha", "trigger": "完成变身", "timing": "4秒"}],
        }],
        asset_map={
            "C01": {"id": "C01", "type": "character", "name": "虎机", "canonical_height_m": 1.2},
            "C01_mecha": {"id": "C01_mecha", "type": "character", "name": "虎机 完全机甲", "base_asset_id": "C01", "state_kind": "transformation", "scale_mode": "override", "canonical_height_m": 12, "scale_evidence": "变身后12米高"},
        },
        pid="unit_transform_prompt",
        art_anchors={},
    )
    user_text = "\n".join(
        str(block.get("text") or "")
        for block in messages[1]["content"]
        if isinstance(block, dict) and block.get("type") == "text"
    )

    assert "虎机:虎机 完全机甲=1:10" in user_text
    assert '"from_asset_id": "C01"' in user_text
    assert '"to_asset_id": "C01_mecha"' in user_text
    assert "切换前后分别使用各自已确认高度" in user_text


def test_batch_prompt_carries_voice_assets_without_image_blocks() -> None:
    pid = "unit_video_prompt_voice_rules"
    root = Path(settings.data_dir) / "projects" / pid / "assets"
    image_path = root / "characters" / "C01-test.png"
    try:
        image_path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (64, 64), "blue").save(image_path)

        messages = _build_batch_multimodal_prompt(
            skill_text="测试 Skill",
            full_script="林夏坐在病床边说：你把杯子推过来。",
            overview="对白需要锁定角色声线。",
            visual_style="高端 3D 动画电影",
            segments=[
                {
                    "segment_id": "S01",
                    "original_script_text": "林夏坐在病床边说：你把杯子推过来。",
                    "director_description": "林夏低声说话。",
                    "beat_goal": "林夏提出请求",
                    "duration": 8,
                    "asset_ids": ["C01", "V01"],
                }
            ],
            asset_map={
                "C01": {
                    "id": "C01",
                    "type": "character",
                    "name": "林夏",
                    "notes": "短发，病号服",
                    "path": f"/files/{pid}/assets/characters/C01-test.png",
                },
                "V01": {
                    "id": "V01",
                    "type": "sound",
                    "sound_kind": "voice",
                    "status": "ready",
                    "character_asset_id": "C01",
                    "name": "林夏音色",
                    "notes": "角色音色资产，用于林夏所有对白和可听表演",
                    "path": f"/files/{pid}/assets/sounds/V01-voice.mp3",
                    "voice_profile": "清亮但克制的少女声线，中速，情绪爆发时略带气声",
                    "sample_text": "你把杯子推过来。",
                },
            },
            pid=pid,
        )

        user_content = messages[1]["content"]
        text = "\n".join(block.get("text", "") for block in user_content if block.get("type") == "text")
        image_blocks = [block for block in user_content if block.get("type") == "image_url"]

        assert len(image_blocks) == 1
        assert "@image1" in text
        assert "@Audio1" in text
        assert "角色音色" in text
        assert "voice_profile=清亮但克制的少女声线" in text
        assert "sample_text=你把杯子推过来。" in text
        assert "音色资料=已上传音频样本" in text

        stripped = _messages_without_images(messages)
        assert "@Audio1" in stripped[1]["content"]
        assert "角色音色" in stripped[1]["content"]
        assert "image_url" not in stripped[1]["content"]
    finally:
        shutil.rmtree(Path(settings.data_dir) / "projects" / pid, ignore_errors=True)
