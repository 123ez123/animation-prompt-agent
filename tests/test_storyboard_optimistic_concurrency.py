import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document
from backend.app.routers.storyboard import get_storyboard, save_storyboard


def _session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'storyboard-conflict.db'}")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_storyboard_get_exposes_document_version(tmp_path):
    db = _session(tmp_path)
    db.add(Document(
        project_id="p_tabs",
        kind="storyboard",
        version=7,
        data=json.dumps({"nodes": [], "edges": []}),
    ))
    db.commit()

    payload = get_storyboard("p_tabs", db)

    assert payload["_version"] == 7


def test_project_cannot_create_two_competing_storyboard_documents(tmp_path):
    db = _session(tmp_path)
    db.add(Document(project_id="p_tabs", kind="storyboard", version=1, data="{}"))
    db.commit()
    db.add(Document(project_id="p_tabs", kind="storyboard", version=1, data="{}"))

    with pytest.raises(IntegrityError):
        db.commit()


def test_stale_storyboard_tab_cannot_overwrite_newer_canvas(tmp_path):
    db = _session(tmp_path)
    db.add(Document(
        project_id="p_tabs",
        kind="storyboard",
        version=3,
        data=json.dumps({"nodes": [{"id": "newer"}], "edges": []}),
    ))
    db.commit()

    with pytest.raises(HTTPException) as conflict:
        save_storyboard(
            "p_tabs",
            {"nodes": [{"id": "stale"}], "edges": []},
            silent=True,
            expected_version=2,
            db=db,
        )

    assert conflict.value.status_code == 409
    assert "其他页面" in str(conflict.value.detail)
    stored = db.query(Document).filter_by(project_id="p_tabs", kind="storyboard").one()
    assert stored.version == 3
    assert json.loads(stored.data)["nodes"][0]["id"] == "newer"


def test_current_storyboard_version_can_save_and_advances_version(tmp_path):
    db = _session(tmp_path)
    db.add(Document(
        project_id="p_tabs",
        kind="storyboard",
        version=3,
        data=json.dumps({"nodes": [], "edges": []}),
    ))
    db.commit()

    result = save_storyboard(
        "p_tabs",
        {"nodes": [{"id": "current"}], "edges": []},
        silent=True,
        expected_version=3,
        db=db,
    )

    assert result["version"] == 4


def test_canvas_client_serializes_saves_and_surfaces_cross_tab_conflicts():
    client = Path("frontend/src/api/client.ts").read_text(encoding="utf-8")
    page = Path("frontend/src/pages/StoryboardCanvasPage.tsx").read_text(encoding="utf-8")

    assert "expected_version: options?.expectedVersion" in client
    assert "canvasSaveStates" in page
    assert "state.tail.then(run, run)" in page
    assert "if (!isActiveDrag && hasDurableChange)" in page
    assert 'detail: "conflict"' in page
    assert "其他页面已更新，当前改动未覆盖服务器内容" in page
