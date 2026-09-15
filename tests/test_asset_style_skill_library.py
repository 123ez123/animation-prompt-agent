import json

import pytest
from fastapi import HTTPException

from backend.app.routers import settings as settings_router


def test_existing_asset_style_library_backfills_all_builtin_skills(monkeypatch, tmp_path):
    library_file = tmp_path / "asset_style_skills.json"
    library_file.write_text(json.dumps([
        {
            "id": "cinematic-stylized-3d",
            "name": "少儿三维资产风格",
            "description": "旧文件中的默认风格",
            "content": "旧文件内容",
            "built_in": True,
        },
        {
            "id": "custom-style",
            "name": "自定义风格",
            "description": "用户创建的风格",
            "content": "自定义内容",
            "built_in": False,
        },
    ], ensure_ascii=False), "utf-8")
    monkeypatch.setattr(settings_router, "ASSET_STYLE_SKILLS_FILE", library_file)

    skills = settings_router._load_asset_style_skills()

    assert {skill["id"] for skill in skills} >= {
        "cinematic-stylized-3d",
        "mecha-kids-stylized-3d",
        "cinematic-live-action",
        "custom-style",
    }
    assert next(skill for skill in skills if skill["id"] == "mecha-kids-stylized-3d")["built_in"] is True
    live_action = next(skill for skill in skills if skill["id"] == "cinematic-live-action")
    assert live_action["built_in"] is True
    assert "只换风格，绝不改构图结构" in live_action["content"]
    assert "画幅比例、构图结构、镜位与视角" in live_action["content"]
    assert "不得增删、合并、拆分、移动或重排任何视图" in live_action["content"]
    assert next(skill for skill in skills if skill["id"] == "custom-style")["content"] == "自定义内容"


def test_mecha_kids_asset_style_is_protected_as_builtin(monkeypatch, tmp_path):
    library_file = tmp_path / "asset_style_skills.json"
    monkeypatch.setattr(settings_router, "ASSET_STYLE_SKILLS_FILE", library_file)
    settings_router._load_asset_style_skills()

    with pytest.raises(HTTPException) as caught:
        settings_router.delete_asset_style_skill("mecha-kids-stylized-3d")

    assert caught.value.status_code == 400
