from backend.app.services.directing_context import episode_director_context, segment_director_statement


def test_canonical_director_fields_override_stale_legacy_fields() -> None:
    segment = {
        "segment_id": "S01",
        "director_description": "CANONICAL_DIRECTOR_MARKER",
        "director_fields": {"camera_must_show": "低机位推进"},
        "director_statement": "STALE_LEGACY_STATEMENT",
        "director_notes": "STALE_LEGACY_NOTES",
    }
    result = segment_director_statement(segment)
    assert "CANONICAL_DIRECTOR_MARKER" in result
    assert "低机位推进" in result
    assert "STALE_LEGACY" not in result


def test_director_context_includes_overview_and_all_segment_fields() -> None:
    result = episode_director_context({
        "episode": {"director_overview": "OVERVIEW_MARKER"},
        "segments": [{
            "segment_id": "S02",
            "director_description": "SEGMENT_MARKER",
            "director_fields": {
                "emotion_intent": "克制后爆发",
                "spatial_relationship": "人物始终位于车左侧",
            },
        }],
    })
    assert all(marker in result for marker in (
        "OVERVIEW_MARKER", "S02", "SEGMENT_MARKER", "克制后爆发", "人物始终位于车左侧",
    ))


def test_legacy_director_statement_remains_readable_for_old_projects() -> None:
    assert segment_director_statement({"director_statement": "旧项目导演阐述"}) == "旧项目导演阐述"
