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
from backend.app.routers.ai import _build_batch_multimodal_prompt, _messages_without_images, _prompt_declares_wrong_duration
from backend.app.routers.storyboard import _is_input_image_privacy_rejection, _render_video


def test_prompt_duration_check_detects_model_retiming() -> None:
    assert _prompt_declares_wrong_duration("生成规格\n总时长：8 秒", 13)
    assert not _prompt_declares_wrong_duration("生成规格\n总时长：13 秒", 13)
    assert not _prompt_declares_wrong_duration("没有总时长声明", 13)


def test_video_privacy_rejection_can_trigger_reference_fallback() -> None:
    error = RuntimeError("InputImageSensitiveContentDetected.PrivacyInformation: may contain real person")
    assert _is_input_image_privacy_rejection(error)
    assert not _is_input_image_privacy_rejection(RuntimeError("请求超时"))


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
            visual_style="高端 3D 动画电影",
            segments=[
                {
                    "segment_id": "S01",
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
                }
            },
            pid=pid,
        )

        user_content = messages[1]["content"]
        text = "\n".join(block.get("text", "") for block in user_content if block.get("type") == "text")
        image_blocks = [block for block in user_content if block.get("type") == "image_url"]

        assert image_blocks
        assert "@image1" in text
        assert "@资产林夏" in text or "@资产 林夏" in text
        assert "GEO 空间图" in text
        assert "不要写 24fps、25fps、30fps" in text
        assert "职责优先级（必须严格遵守）" in text
        assert "剧本原文锁定剧情事实" in text
        assert "导演阐述拥有表演与摄影的最高决定权" in text
        assert "剧本写“特写”、导演阐述写“广角”时，执行广角" in text

        stripped = _messages_without_images(messages)
        assert all("image_url" not in str(msg.get("content", "")) for msg in stripped)
        assert "@image1" in stripped[1]["content"]
        assert "多模态服务不可用" in stripped[1]["content"]
    finally:
        shutil.rmtree(Path(settings.data_dir) / "projects" / pid, ignore_errors=True)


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
        assert "@voice1" in text
        assert "角色音色" in text
        assert "voice_profile=清亮但克制的少女声线" in text
        assert "sample_text=你把杯子推过来。" in text
        assert "音色资料=已上传音频样本" in text

        stripped = _messages_without_images(messages)
        assert "@voice1" in stripped[1]["content"]
        assert "角色音色" in stripped[1]["content"]
        assert "image_url" not in stripped[1]["content"]
    finally:
        shutil.rmtree(Path(settings.data_dir) / "projects" / pid, ignore_errors=True)
