from types import SimpleNamespace

import pytest

from backend.app.services.asset_library import (
    merge_assets_with_reuse,
    normalize_series_id,
    project_series_id,
    reconcile_asset_relations,
)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("MJ_E13", "mj"),
        ("MJ-E13", "mj"),
        ("MJ EP13", "mj"),
        ("MJ 第13集", "mj"),
    ],
)
def test_episode_suffixes_share_one_series_id(name: str, expected: str) -> None:
    assert normalize_series_id(name) == expected


def test_legacy_explicit_episode_series_id_is_canonicalized() -> None:
    project = SimpleNamespace(name="MJ_E13")
    episode = {"project": {"series_id": "mj-e13"}}

    assert project_series_id(project, episode) == "mj"


def test_reusable_named_entity_repairs_ownerless_voice_without_model_retry() -> None:
    parsed_assets = [
        {
            "id": "C03",
            "type": "character",
            "name": "本恩",
            "notes": "当前剧集已经占用了历史资产编号 C03",
            "status": "none",
            "path": "",
        },
        {
            "id": "V07",
            "type": "sound",
            "name": "卡博士 音色",
            "notes": "角色音色资产，用于通讯广播表演",
            "sound_kind": "voice",
            "voice_scope": "entity",
            "character_asset_id": "",
            "status": "none",
            "path": "",
        },
        {
            "id": "V03",
            "type": "sound",
            "name": "本恩 音色",
            "sound_kind": "voice",
            "voice_scope": "entity",
            "character_asset_id": "C03",
            "status": "none",
            "path": "",
        },
    ]
    segments = [{"segment_id": "S02", "asset_ids": ["V07"]}]
    reusable_assets = [
        {
            "id": "C03",
            "type": "character",
            "name": "卡博士",
            "notes": "车队研究中心负责人",
            "status": "ready",
            "path": "/files/p-old/assets/characters/C03-card.png",
            "source_project_id": "p-old",
        },
        {
            "id": "V03",
            "type": "sound",
            "name": "卡博士 音色",
            "sound_kind": "voice",
            "voice_scope": "entity",
            "character_asset_id": "C03",
            "status": "ready",
            "path": "/files/p-old/assets/sounds/V03-card.mp3",
            "source_project_id": "p-old",
        },
    ]

    merged, metadata = merge_assets_with_reuse(parsed_assets, segments, reusable_assets, "mj")

    voice = next(asset for asset in merged if asset["id"] == "V07")
    owner = next(asset for asset in merged if asset["name"] == "卡博士")
    assert owner["id"] != "C03"
    assert voice["character_asset_id"] == owner["id"]
    assert voice["voice_scope"] == "entity"
    assert owner["reuse_status"] == "reused"
    assert segments[0]["asset_ids"] == [owner["id"], "V07"]
    assert metadata["reused_asset_count"] == 2
    assert len({asset["id"] for asset in merged}) == len(merged)


def test_reusable_base_is_restored_when_only_a_state_variant_references_it() -> None:
    parsed_assets = [
        {
            "id": "C01_race",
            "type": "character",
            "name": "泰伦 赛车服状态",
            "state_variant": True,
            "base_asset_id": "C01",
            "state_name": "赛车服状态",
            "status": "none",
            "path": "",
        }
    ]
    segments = [{"segment_id": "S01", "asset_ids": ["C01_race"]}]
    reusable_assets = [
        {
            "id": "C01",
            "type": "character",
            "name": "泰伦",
            "status": "ready",
            "path": "/files/p-old/assets/characters/C01-tairen.png",
            "source_project_id": "p-old",
        }
    ]

    merged, metadata = merge_assets_with_reuse(parsed_assets, segments, reusable_assets, "mj")

    base = next(asset for asset in merged if asset["id"] == "C01")
    state = next(asset for asset in merged if asset["id"] == "C01_race")
    assert base["name"] == "泰伦"
    assert base["reuse_status"] == "reused"
    assert state["base_asset_id"] == "C01"
    assert metadata["reused_asset_count"] == 1


def test_missing_state_base_is_not_guessed_when_episode_local_id_is_ambiguous() -> None:
    parsed_assets = [
        {
            "id": "C01_race",
            "type": "character",
            "name": "赛车服状态",
            "state_variant": True,
            "base_asset_id": "C01",
            "state_name": "赛车服状态",
            "status": "none",
            "path": "",
        }
    ]
    reusable_assets = [
        {"id": "C01", "type": "character", "name": "泰伦", "status": "ready", "path": "/t.png"},
        {"id": "C01", "type": "character", "name": "里奥", "status": "ready", "path": "/l.png"},
    ]

    merged, metadata = merge_assets_with_reuse(
        parsed_assets, [{"segment_id": "S01", "asset_ids": ["C01_race"]}], reusable_assets, "mj"
    )

    assert all(asset["id"] != "C01" for asset in merged)
    assert metadata["reused_asset_count"] == 0


def test_missing_state_base_rebinds_to_unique_current_entity_name() -> None:
    parsed_assets = [
        {"id": "C04", "type": "character", "name": "炎狮", "status": "ready", "path": "/yanshi.png"},
        {"id": "C10", "type": "character", "name": "炎狮 机甲形态", "status": "none", "path": ""},
        {
            "id": "C09_damaged",
            "type": "character",
            "name": "炎狮 迷你战损状态",
            "state_variant": True,
            "base_asset_id": "C09",
            "state_name": "迷你战损",
            "status": "none",
            "path": "",
        },
    ]

    merged, _ = merge_assets_with_reuse(
        parsed_assets, [{"segment_id": "S01", "asset_ids": ["C04", "C09_damaged"]}], [], "ks4"
    )

    state = next(asset for asset in merged if asset["id"] == "C09_damaged")
    assert state["base_asset_id"] == "C04"
    assert state["schema_repair"] == "unique_current_entity_name_binding"


def test_reused_voice_with_stale_owner_binds_unique_current_form_root() -> None:
    parsed_assets = [
        {"id": "C12", "type": "character", "name": "金刚 兽形态", "status": "none", "path": ""},
        {
            "id": "V05",
            "type": "sound",
            "name": "金刚 音色",
            "sound_kind": "voice",
            "voice_scope": "entity",
            "character_asset_id": "C07_B4",
            "status": "none",
            "path": "",
        },
    ]
    reusable_assets = [
        {
            "id": "V05",
            "type": "sound",
            "name": "金刚 音色",
            "sound_kind": "voice",
            "voice_scope": "entity",
            "character_asset_id": "C07_B4",
            "status": "ready",
            "path": "",
            "source_project_id": "p-old",
        }
    ]
    segments = [{"segment_id": "S01", "asset_ids": ["V05"]}]

    merged, _ = merge_assets_with_reuse(parsed_assets, segments, reusable_assets, "ks4")

    voice = next(asset for asset in merged if asset["id"] == "V05")
    assert voice["character_asset_id"] == "C12"
    assert voice["schema_repair"] == "unique_current_entity_name_binding"
    assert segments[0]["asset_ids"] == ["C12", "V05"]


def test_relation_reconciliation_is_idempotent_after_stale_links_are_fixed() -> None:
    assets = [
        {"id": "C03", "type": "character", "name": "炎狮", "status": "ready", "path": "/yanshi.png"},
        {"id": "C12", "type": "character", "name": "金刚 兽形态", "status": "none", "path": ""},
        {
            "id": "C09_damaged", "type": "character", "name": "炎狮 迷你战损状态",
            "state_variant": True, "base_asset_id": "C09", "state_name": "迷你战损",
            "state_changes": "胸甲裂痕", "status": "none", "path": "",
        },
        {
            "id": "V05", "type": "sound", "name": "金刚 音色", "sound_kind": "voice",
            "voice_scope": "entity", "character_asset_id": "C07_B4", "status": "ready", "path": "",
        },
    ]
    segments = [{"segment_id": "S01", "asset_ids": ["C09_damaged", "V05"]}]

    first = reconcile_asset_relations(assets, segments, [], "ks4")
    second = reconcile_asset_relations(assets, segments, [], "ks4")

    state = next(asset for asset in assets if asset["id"] == "C09_damaged")
    voice = next(asset for asset in assets if asset["id"] == "V05")
    assert state["base_asset_id"] == "C03"
    assert voice["character_asset_id"] == "C12"
    assert segments[0]["asset_ids"] == ["C09_damaged", "C12", "V05"]
    assert first["repaired_relation_count"] == 3
    assert second == {"repaired_relation_count": 0, "reused_asset_count": 0}


def test_voice_owner_root_is_not_inserted_when_segment_has_owner_state() -> None:
    assets = [
        {"id": "C12", "type": "character", "name": "金刚 兽形态", "status": "none"},
        {
            "id": "C12_mini", "type": "character", "name": "金刚 迷你形态",
            "state_variant": True, "base_asset_id": "C12", "state_name": "迷你形态",
            "state_changes": "缩小为迷你形态", "status": "none",
        },
        {
            "id": "V05", "type": "sound", "name": "金刚 音色", "sound_kind": "voice",
            "voice_scope": "entity", "character_asset_id": "C07_B4", "status": "ready",
        },
    ]
    segments = [{"segment_id": "S01", "asset_ids": ["C12_mini", "V05"]}]

    first = reconcile_asset_relations(assets, segments, [], "ks4")
    second = reconcile_asset_relations(assets, segments, [], "ks4")

    assert next(item for item in assets if item["id"] == "V05")["character_asset_id"] == "C12"
    assert segments[0]["asset_ids"] == ["C12_mini", "V05"]
    assert first["repaired_relation_count"] == 1
    assert second == {"repaired_relation_count": 0, "reused_asset_count": 0}


def test_stale_voice_owner_requires_matching_id_and_subject_name() -> None:
    assets = [{
        "id": "V05", "type": "sound", "name": "金刚 音色", "sound_kind": "voice",
        "voice_scope": "entity", "character_asset_id": "C07_B4", "status": "ready",
    }]
    reusable_assets = [
        {"id": "C07_B4", "type": "character", "name": "木奇灵（迷你）", "status": "ready", "path": "/mu.png"},
        {"id": "C07_B4", "type": "character", "name": "金刚 迷你形态", "status": "ready", "path": "/jingang.png"},
        {"id": "C07_B4", "type": "character", "name": "裂空（迷你）", "status": "ready", "path": "/liekong.png"},
    ]
    segments = [{"segment_id": "S01", "asset_ids": ["V05"]}]

    result = reconcile_asset_relations(assets, segments, reusable_assets, "ks4")

    voice = next(item for item in assets if item["id"] == "V05")
    owner = next(item for item in assets if item["id"] == voice["character_asset_id"])
    assert owner["name"] == "金刚 迷你形态"
    assert voice["schema_repair"] == "stale_owner_id_and_name_binding"
    assert segments[0]["asset_ids"] == ["C07_B4", "V05"]
    assert result == {"repaired_relation_count": 2, "reused_asset_count": 1}
