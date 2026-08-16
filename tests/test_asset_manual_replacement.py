"""手动替换资产图时的版本保留规则。"""
from __future__ import annotations

from backend.app.routers.assets import _archive_current_asset_version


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
