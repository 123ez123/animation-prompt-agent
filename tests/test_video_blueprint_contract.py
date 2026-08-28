from backend.app.routers.settings import VIDEO_REVERSE_BLUEPRINT_SKILL
from backend.app.routers.video_blueprint import _compile_blueprint_prompt, _normalise_blueprint, _select_vision_frames, _verification_triplet
from backend.app.services.video_reverse import MAX_DURATION_SEC, MIN_DURATION_SEC, _timestamp_seconds
from backend.app.services.video_reverse import sampling_plan


def test_blueprint_preserves_high_fidelity_contract_fields():
    blueprint = _normalise_blueprint(
        {"verifiedTransitions": [{"timestamp": 1.6, "frameIndex": 40, "type": "foreground_wipe", "confidence": "high"}], "shots": [{"events": [{"nonSubstitutable": True, "directorFunction": "高速前景遮挡摄影机形成 wipe"}]}]},
        {"duration": 4.0, "fps": 25}, [],
    )
    assert [shot["id"] for shot in blueprint["shots"]] == ["shot_01"]
    for key in ("camera", "performance", "action", "blocking", "composition", "frameGeometry", "vfx", "events", "temporalLocks", "confidence"):
        assert key in blueprint["shots"][0]
    assert blueprint["verifiedTransitions"][0]["type"] == "foreground_wipe"


def test_reverse_skill_requires_candidate_verification_and_event_functions():
    assert "candidate cut" in VIDEO_REVERSE_BLUEPRINT_SKILL
    assert "Director Function" in VIDEO_REVERSE_BLUEPRINT_SKILL
    assert MIN_DURATION_SEC == 5.0 and MAX_DURATION_SEC == 30.0


def test_sampling_never_extracts_at_eof_timestamp():
    plan = sampling_plan({"duration": 6.0, "fps": 25.0}, [])
    assert max(plan["global"]) == 5.96
    assert all(timestamp < 6.0 for values in plan.values() for timestamp in values)


def test_ffmpeg_timestamp_parser_accepts_timecode():
    assert _timestamp_seconds("00:00:03.600") == 3.6
    assert _timestamp_seconds("3.600") == 3.6


def test_blueprint_rejects_out_of_range_and_continuous_shot_boundaries():
    blueprint = _normalise_blueprint(
        {"verifiedTransitions": [
            {"timestamp": 2.0, "type": "continuous"},
            {"timestamp": 3.0, "type": "hard_cut"},
            {"timestamp": 17.5, "type": "hard_cut"},
        ]},
        {"duration": 8.08, "fps": 25}, [],
    )
    assert [item["timestamp"] for item in blueprint["verifiedTransitions"]] == [2.0, 3.0]
    assert [(shot["startTime"], shot["endTime"]) for shot in blueprint["shots"]] == [(0.0, 3.0), (3.0, 8.08)]


def test_vision_frame_selection_keeps_late_candidate_verification_frames():
    def frame(timestamp: float, label: str = "verify"):
        return {"timestamp": timestamp, "filename": f"{label}_{timestamp:.2f}.jpg"}

    selected = _select_vision_frames(
        [frame(value, "global") for value in (0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0)],
        [],
        [frame(value, "temporal") for value in (0.75, 1.5, 2.25, 3.75, 4.5, 5.25, 6.75)],
        [frame(value) for value in (1.56, 1.6, 1.64, 2.68, 2.72, 2.76, 6.44, 6.48, 6.52)],
        [{"timestamp": 1.6}, {"timestamp": 2.72}, {"timestamp": 6.48}],
    )
    timestamps = {item["timestamp"] for item in selected}
    assert {1.56, 1.6, 1.64, 2.68, 2.72, 2.76, 6.44, 6.48, 6.52}.issubset(timestamps)


def test_authoritative_candidate_verification_creates_hard_cut_shot_boundary():
    blueprint = _normalise_blueprint(
        {"verifiedTransitions": []}, {"duration": 8.08, "fps": 25}, [{"timestamp": 2.72}],
        [{"timestamp": 2.72, "type": "hard_cut", "confidence": "high"}],
    )
    assert [(shot["startTime"], shot["endTime"]) for shot in blueprint["shots"]] == [(0.0, 2.72), (2.72, 8.08)]


def test_candidate_triplet_is_before_at_after():
    frames = [{"timestamp": value, "filename": f"{value}.jpg"} for value in (2.68, 2.72, 2.76)]
    assert [frame["timestamp"] for frame in _verification_triplet(frames, 2.72)] == [2.68, 2.72, 2.76]


def test_normalizer_builds_temporal_locks_from_verified_shot_boundaries():
    blueprint = _normalise_blueprint(
        {"shots": [{"events": ["E01_foreground vehicle wipe"]}, {"events": []}]},
        {"duration": 8.08, "fps": 25, "totalFrames": 202}, [],
        [{"timestamp": 2.72, "frameIndex": 68, "type": "hard_cut", "confidence": "high"}],
    )
    first = blueprint["shots"][0]
    assert first["temporalLocks"]["mustStartAt"] == 0.0
    assert first["temporalLocks"]["mustEndBy"] == 2.72
    assert first["temporalLocks"]["targetDuration"] == 2.72
    assert first["temporalLocks"]["doNotMerge"] is True
    assert isinstance(first["events"][0], dict)
    assert first["events"][0]["directorFunction"]


def test_compiler_emits_v31_priority_locks_and_event_semantics():
    blueprint = _normalise_blueprint(
        {"shots": [{"events": [{
            "id": "E01", "sourceContent": "前景汽车", "eventFunction": "高速遮挡",
            "directorFunction": "形成 foreground wipe", "targetContent": "目标剧情中的大型前景物",
            "nonSubstitutable": True, "timestamp": 1.2, "frameIndex": 30,
        }]}], "antiNormalization": ["禁止自动居中"]},
        {"duration": 2.0, "fps": 25, "totalFrames": 50}, [], [],
    )
    prompt = _compile_blueprint_prompt(blueprint, "新剧情", ["camera", "composition"], {}, {}, "Seedance 2.0")
    assert "MUST START AT" in prompt and "MINIMUM DURATION" in prompt
    assert "DO NOT COMPRESS / DO NOT SKIP / DO NOT MERGE" in prompt
    assert "Event Function=高速遮挡" in prompt
    assert "Director Function=形成 foreground wipe" in prompt
    assert "NON-SUBSTITUTABLE=YES" in prompt
    assert "ANTI-NORMALIZATION" in prompt and "禁止自动居中" in prompt
