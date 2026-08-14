"""状态资产规则回归测试。

这些测试不调用外部 LLM 或图片服务，只验证本地规则是否真的写入并生效。
"""
from __future__ import annotations

import inspect
from pathlib import Path

from backend.app.routers.ai import _normalize_state_asset_bases
from backend.app.routers.assets import generate_asset_image
from backend.app.services.asset_library import normalize_asset_name
from backend.app.validators import preproduction_errors

ROOT = Path(__file__).resolve().parents[1]


def test_state_rules_include_costume_and_mother_image_terms() -> None:
    ai_source = (ROOT / "backend/app/routers/ai.py").read_text("utf-8")
    skill_text = (ROOT / "backend/prompts/prompt_skill.md").read_text("utf-8")
    asset_source = inspect.getsource(generate_asset_image)

    for term in ["病号服", "泳衣", "校服", "睡衣", "制服", "战斗服", "防护服"]:
        assert term in ai_source
        assert term in skill_text

    assert "主资产母图" in ai_source
    assert "禁止状态套状态" in ai_source
    assert "主资产母图" in asset_source
    assert "不得使用任何其他状态变体作为参考" in asset_source


def test_state_chain_is_normalized_to_root_base_asset() -> None:
    assets = [
        {"id": "C01", "type": "character", "name": "林夏"},
        {"id": "C01_wet", "type": "character", "name": "林夏 湿身状态", "base_asset_id": "C01"},
        {"id": "C01_wet_injured", "type": "character", "name": "林夏 湿身受伤状态", "base_asset_id": "C01_wet"},
    ]

    _normalize_state_asset_bases(assets)

    assert assets[2]["base_asset_id"] == "C01"
    assert "归一到主资产 C01" in assets[2]["notes"]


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
