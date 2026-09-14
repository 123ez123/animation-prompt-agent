from __future__ import annotations

import asyncio
import json

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Job, Project
from backend.app.routers import ai
from backend.app.routers.ai import (
    ANALYSIS_BATCH_CHAR_LIMIT,
    ANALYSIS_LONG_SCRIPT_THRESHOLD,
    DIRECTOR_OVERVIEW_REQUIRED_HEADINGS,
    _extract_progress,
    _merge_analysis_batches,
    _repair_analysis_timing_methods,
    _restore_batch_original_text,
    _split_script_for_analysis,
)
from backend.app.validators import partition_analysis_validation_errors, validate_assets


def test_script_over_3000_chars_is_split_without_changing_text() -> None:
    script = "".join(f"场{i}\n角色：这是第{i}场的对白。\n" for i in range(1, 260))

    batches = _split_script_for_analysis(script)

    assert len(script) > ANALYSIS_LONG_SCRIPT_THRESHOLD
    assert len(batches) > 1
    assert all(len(batch) <= ANALYSIS_BATCH_CHAR_LIMIT for batch in batches)
    assert "".join(batches) == script


def test_script_at_3000_chars_keeps_single_batch() -> None:
    script = "字" * ANALYSIS_LONG_SCRIPT_THRESHOLD

    assert _split_script_for_analysis(script) == [script]


def test_voice_can_bind_to_a_speaking_prop_or_vehicle() -> None:
    for owner_type in ("prop", "vehicle"):
        data = {
            "assets": [
                {"id": "P01", "type": owner_type, "name": "会说话的伙伴", "status": "none"},
                {
                    "id": "V01",
                    "type": "sound",
                    "name": "伙伴音色",
                    "status": "none",
                    "sound_kind": "voice",
                    "character_asset_id": "P01",
                },
            ],
            "segments": [],
        }
        errors: list[str] = []
        validate_assets(data, errors)
        assert not any("character_asset_id" in error for error in errors)


def test_analysis_repairs_global_announcer_and_system_voice_assets() -> None:
    assets = [
        {"id": "L01", "type": "location", "name": "雨林赛道", "status": "none"},
        {"id": "V05", "type": "sound", "name": "赛事解说 音色", "status": "none", "sound_kind": "voice", "character_asset_id": "L01"},
        {"id": "V06", "type": "sound", "name": "系统倒计时 音色", "status": "none", "sound_kind": "voice", "character_asset_id": "V05"},
    ]

    ai._repair_analysis_voice_scopes(assets)
    errors: list[str] = []
    validate_assets({"assets": assets, "segments": []}, errors)

    assert assets[1]["voice_scope"] == "global"
    assert assets[1]["character_asset_id"] == ""
    assert assets[2]["voice_scope"] == "global"
    assert assets[2]["character_asset_id"] == ""
    assert not any("character_asset_id" in error for error in errors)


def test_explicit_state_transition_allows_base_and_variant_in_same_segment() -> None:
    data = {
        "assets": [
            {"id": "C01_racer", "type": "character", "name": "泰伦 赛车服", "status": "none"},
            {
                "id": "C01_racer_no_helmet", "type": "character", "name": "泰伦 脱头盔状态", "status": "none",
                "state_variant": True, "base_asset_id": "C01_racer", "state_name": "脱头盔", "state_changes": "摘下头盔",
            },
        ],
        "segments": [{
            "segment_id": "S11",
            "asset_ids": ["C01_racer", "C01_racer_no_helmet"],
            "state_transitions": [{"from_asset_id": "C01_racer", "to_asset_id": "C01_racer_no_helmet", "trigger": "泰伦摘下头盔"}],
        }],
    }
    errors: list[str] = []
    validate_assets(data, errors)
    assert not any("状态污染" in error for error in errors)


def test_timing_method_is_repaired_from_valid_structured_breakdown() -> None:
    result = {"segments": [{
        "segment_id": "S20",
        "timing_breakdown": {
            "dialogue_sec": 2,
            "pause_reaction_sec": 1,
            "action_sec": 4,
            "camera_transition_sec": 2,
            "safety_buffer_sec": 1,
        },
        "timing_method": "按本段节奏安排十秒",
    }]}
    _repair_analysis_timing_methods(result)
    segment = result["segments"][0]
    assert segment["timing_method_repaired"] is True
    assert "2秒对白与口型" in segment["timing_method"]
    assert "4秒动作完成" in segment["timing_method"]
    assert "2秒镜头转场" in segment["timing_method"]


def test_job_list_exposes_numeric_background_progress() -> None:
    assert _extract_progress({"stage": "generating", "progress": 7, "total": 20}) == "已完成 7/20"
    assert _extract_progress({"progress": 7, "total": 20, "message": "已完成 7/20 项资产"}) == "已完成 7/20 项资产"


def test_batch_merge_deduplicates_assets_and_rewrites_ids() -> None:
    first_text = "场1\n林夏走进病房。\n"
    second_text = "场2\n林夏坐到窗边。\n"
    common_segment = {
        "duration": 5,
        "scene": "病房",
        "beat_goal": "关系发生变化",
        "starting_state": "站立",
        "ending_beat": "坐下",
        "timing_breakdown": {},
        "timing_method": "动作与镜头估时",
        "timing_confidence": "medium",
        "director_description": "",
        "director_fields": {},
        "forced_split": False,
        "split_reason": "",
    }
    results = [
        {
            "overview": "第一批概述",
            "assets": [
                {"id": "C01", "type": "character", "name": "林夏"},
                {"id": "L01", "type": "location", "name": "病房"},
            ],
            "segments": [{**common_segment, "original_script_text": first_text, "asset_ids": ["C01", "L01"]}],
        },
        {
            "overview": "第二批概述",
            "assets": [
                {"id": "C01", "type": "character", "name": "林夏"},
                {"id": "L01", "type": "location", "name": "病房"},
                {"id": "P01", "type": "prop", "name": "水杯"},
            ],
            "segments": [{**common_segment, "original_script_text": second_text, "asset_ids": ["C01", "L01", "P01"]}],
        },
    ]

    merged = _merge_analysis_batches(results, first_text + second_text)

    assert [segment["segment_id"] for segment in merged["segments"]] == ["S01", "S02"]
    assert [segment["order"] for segment in merged["segments"]] == [1, 2]
    assert len(merged["assets"]) == 3
    assert merged["segments"][1]["asset_ids"] == ["C01", "L01", "P01"]
    assert "".join(segment["original_script_text"] for segment in merged["segments"]) == first_text + second_text


def test_original_text_is_restored_when_model_omits_lines() -> None:
    source = "场1\n第一句。\n模型容易漏掉的动作。\n第二句。\n结尾。\n"
    parsed = {
        "segments": [
            {"original_script_text": "场1\n第一句。\n"},
            {"original_script_text": "第二句。\n"},
            {"original_script_text": "结尾。\n"},
        ]
    }

    _restore_batch_original_text(parsed, source)

    restored = [segment["original_script_text"] for segment in parsed["segments"]]
    assert "".join(restored) == source
    assert "模型容易漏掉的动作。" in restored[1]


def test_source_anchors_define_the_start_of_each_segment() -> None:
    source = "场1\n阿澄冲进维修舱，警报闪烁。\n阿澄：快！\n机器人展开机械臂。\n"
    parsed = {
        "segments": [
            {"source_anchor": "阿澄冲进维修舱"},
            {"source_anchor": "阿澄：快！"},
            {"source_anchor": "机器人展开机械臂"},
        ]
    }

    _restore_batch_original_text(parsed, source)

    restored = [segment["original_script_text"] for segment in parsed["segments"]]
    assert restored == [
        "场1\n阿澄冲进维修舱，警报闪烁。\n",
        "阿澄：快！\n",
        "机器人展开机械臂。\n",
    ]
    assert "".join(restored) == source


def test_source_anchor_keeps_numbered_scene_preamble_with_its_segment() -> None:
    source = (
        "01 城市天台 外 黄昏（约5秒）\n\n人物：阿澈、豆豆\n\n△夕阳照着花盆。\n\n"
        "02 城市天台 外 入夜（约6秒）\n\n人物：阿澈、豆豆\n道具：银色口琴\n\n△阿澈吹出三音符。\n\n"
        "03 城市天台 外 星空（约5秒）\n\n人物：阿澈、豆豆\n\n△两人望向星空。"
    )
    parsed = {
        "segments": [
            {"scene": "城市天台 外 黄昏", "source_anchor": "夕阳照着花盆"},
            {"scene": "城市天台 外 入夜", "source_anchor": "阿澈吹出三音符"},
            {"scene": "城市天台 外 星空", "source_anchor": "两人望向星空"},
        ]
    }

    _restore_batch_original_text(parsed, source)

    restored = [segment["original_script_text"] for segment in parsed["segments"]]
    assert restored[0].startswith("01 城市天台 外 黄昏")
    assert restored[0].rstrip().endswith("△夕阳照着花盆。")
    assert restored[1].startswith("02 城市天台 外 入夜")
    assert "道具：银色口琴" in restored[1]
    assert restored[1].rstrip().endswith("△阿澈吹出三音符。")
    assert restored[2].startswith("03 城市天台 外 星空")
    assert "".join(restored) == source


def test_explicit_group_voice_is_global_but_unknown_individual_still_blocks() -> None:
    assets = [
        {"id": "V11", "type": "sound", "name": "伙伴群声 音色", "notes": "全局多角色齐声加油欢呼音色", "voice_scope": "entity", "character_asset_id": ""},
        {"id": "V12", "type": "sound", "name": "陌生人 音色", "notes": "听到伙伴群声后回答", "character_asset_id": ""},
        {"id": "C01", "type": "character", "name": "伙伴"},
        {"id": "V13", "type": "sound", "name": "伙伴群声 音色", "character_asset_id": "C01"},
        {"id": "V06", "type": "sound", "name": "路人群杂 音色", "notes": "全局路人群体音色资产，用于街头围观呼喊", "voice_scope": "entity", "character_asset_id": ""},
    ]
    before = []
    validate_assets({"assets": assets}, before)
    assert any("V11 角色音色资产缺少" in e for e in before)
    ai._repair_analysis_voice_scopes(assets)
    after = []
    validate_assets({"assets": assets}, after)
    assert assets[0]["voice_scope"] == "global"
    assert not any("V11 角色音色资产缺少" in e for e in after)
    assert any("V12 角色音色资产缺少" in e for e in after)
    assert assets[3]["voice_scope"] == "entity"
    assert assets[3]["character_asset_id"] == "C01"
    assert assets[4]["voice_scope"] == "global"
    assert not any("V06 角色音色资产缺少" in e for e in after)


def test_analysis_validation_separates_workflow_warnings_from_blocking_errors() -> None:
    blocking, warnings = partition_analysis_validation_errors([
        "C01 主角 尚未提供参考图或明确标记为「无资产」",
        "P09 临时道具 未被任何分段引用；若仅为整集资料请设置 episode_level=true",
        "整集导演总阐述过短；必须覆盖完整策略",
        "S01 时长 20s 超出 Seedance 2.0 的 4–15s",
        "S02 引用了未知资产：C99",
    ])

    assert len(warnings) == 3
    assert len(blocking) == 2
    assert any("时长 20s" in item for item in blocking)
    assert any("未知资产" in item for item in blocking)


def test_blocking_analysis_validation_preserves_previous_episode(tmp_path, monkeypatch) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'analysis-gate.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    script = "连续动作没有自然标点" * 30
    previous = {
        "episode": {"director_overview": "上一版有效结果"},
        "analysis": {"estimated_total_duration_sec": 8},
        "assets": [],
        "segments": [{"segment_id": "OLD-S01", "duration": 8}],
    }
    with Session() as db:
        db.add(Project(id="p_gate", owner_id="", name="校验门禁", target_model="Seedance 2.0", script_text=script))
        db.add(Document(project_id="p_gate", kind="episode", version=7, data=json.dumps(previous, ensure_ascii=False)))
        db.add(Job(id="job_gate", project_id="p_gate", kind="analyze", status="running"))
        db.commit()

    class FakeLLM:
        async def chat(self, messages, **_kwargs):
            if "《整集导演总阐述》初稿" in messages[0]["content"]:
                overview = "\n".join(f"{heading}\n结合全剧人物关系与高潮落点制定可执行的电影导演策略。" for heading in DIRECTOR_OVERVIEW_REQUIRED_HEADINGS)
                return json.dumps({"director_overview": overview * 2}, ensure_ascii=False)
            return json.dumps({
                "overview": "专业电影级剧本分析概述" * 20,
                "assets": [],
                "segments": [{
                    "segment_id": "S01",
                    "order": 1,
                    "duration": 20,
                    "scene": "测试空间 内 日",
                    "source_anchor": script[:12],
                    "beat_goal": "角色从迟疑转为行动",
                    "starting_state": "角色仍在观察",
                    "ending_beat": "角色开始执行动作",
                    "timing_breakdown": {
                        "dialogue_sec": 0,
                        "pause_reaction_sec": 0,
                        "action_sec": 10,
                        "camera_transition_sec": 10,
                        "safety_buffer_sec": 0,
                    },
                    "timing_method": "动作完成需要十秒，镜头建立与转场需要十秒",
                    "timing_confidence": "medium",
                    "director_description": "",
                    "director_fields": {},
                    "asset_ids": [],
                    "forced_split": False,
                    "split_reason": "",
                }],
            }, ensure_ascii=False)

    monkeypatch.setattr(ai, "llm_client", FakeLLM())
    monkeypatch.setattr("backend.app.database.SessionLocal", Session)

    asyncio.run(ai._run_analysis("p_gate", "job_gate", script))

    with Session() as db:
        saved_doc = db.query(Document).filter_by(project_id="p_gate", kind="episode").one()
        saved_job = db.query(Job).filter_by(id="job_gate").one()
        result = json.loads(saved_job.result)

        assert json.loads(saved_doc.data) == previous
        assert saved_doc.version == 7
        assert saved_job.status == "failed"
        assert result["stage"] == "validation_failed"
        assert result["preserved_previous_result"] is True
        assert result["candidate"]["segments"]
        assert result["candidate"]["segments"][0]["segment_id"] != "OLD-S01"
        assert any("超出 Seedance 2.0" in item for item in result["blocking_errors"])
