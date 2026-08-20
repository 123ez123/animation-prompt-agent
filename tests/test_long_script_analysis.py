from __future__ import annotations

from backend.app.routers.ai import (
    ANALYSIS_BATCH_CHAR_LIMIT,
    ANALYSIS_LONG_SCRIPT_THRESHOLD,
    _merge_analysis_batches,
    _restore_batch_original_text,
    _split_script_for_analysis,
)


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
