from types import SimpleNamespace

import pytest

from backend.app.services.asset_library import (
    merge_assets_with_reuse,
    normalize_series_id,
    project_series_id,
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
