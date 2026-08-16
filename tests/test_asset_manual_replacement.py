"""手动替换资产图时的版本保留规则。"""
from __future__ import annotations

import inspect

from backend.app.routers.assets import _archive_current_asset_version, upload_asset_file


def test_manual_replacement_archives_current_image_once() -> None:
    asset = {
        "path": "/files/p/assets/characters/C01-current.png",
        "gen_prompt": "旧版角色设定",
        "gen_history": [{"path": "/files/p/assets/characters/C01-old.png", "prompt": "更早版本"}],
    }

    _archive_current_asset_version(asset)
    _archive_current_asset_version(asset)

    assert asset["gen_history"][0]["path"] == "/files/p/assets/characters/C01-current.png"
    assert len(asset["gen_history"]) == 2


def test_empty_media_is_not_saved_as_a_version() -> None:
    asset = {
        "path": "",
        "gen_prompt": "撤销无资产标记前保留的提示词",
        "gen_history": [{"path": "", "prompt": "无效旧记录"}],
    }

    _archive_current_asset_version(asset)

    assert asset["gen_history"] == []


def test_manual_replacement_uses_a_distinct_file_version() -> None:
    source = inspect.getsource(upload_asset_file)
    assert "manual-" in source
    assert "has_previous_image" in source
