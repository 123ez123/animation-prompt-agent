from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Job, Project
from backend.app.routers.ai import _prompt_generation_blockers, generate_prompts, get_prompt_generation_preflight
from backend.app.services.provenance import stable_fingerprint


def test_prompt_generation_requires_confirmed_director_and_all_segments(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'prompt-preflight.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    pid = "p_prompt_preflight"
    overview = "已经完成的整集导演方向。"
    data = {
        "episode": {"director_overview": overview, "director_overview_status": "draft"},
        "segments": [
            {"segment_id": "S01", "director_description": "低机位推进，主角克制地回头。"},
            {"segment_id": "S02", "director_description": ""},
        ],
        "assets": [],
    }
    with Session() as db:
        db.add(Project(id=pid, owner_id="", name="前置检查", script_text="剧本"))
        doc = Document(project_id=pid, kind="episode", version=1, data=json.dumps(data, ensure_ascii=False))
        db.add(doc)
        db.commit()

        result = get_prompt_generation_preflight(pid, db=db)
        assert result["ready"] is False
        assert {item["code"] for item in result["blockers"]} == {"director_overview_unconfirmed", "director_segments_missing"}
        assert result["blockers"][1]["segment_ids"] == ["S02"]
        with pytest.raises(HTTPException) as rejected:
            asyncio.run(generate_prompts(pid, db=db))
        assert rejected.value.status_code == 400
        assert db.query(Job).filter_by(project_id=pid, kind="generate_prompts").count() == 0

        data["episode"]["director_overview_status"] = "confirmed"
        data["episode"]["director_overview_confirmed_hash"] = stable_fingerprint({"text": overview})
        doc.data = json.dumps(data, ensure_ascii=False)
        db.commit()
        assert [item["code"] for item in get_prompt_generation_preflight(pid, db=db)["blockers"]] == ["director_segments_missing"]

        data["segments"][1]["director_description"] = "远景交代空间，第二角色夸张地冲入画面。"
        doc.data = json.dumps(data, ensure_ascii=False)
        db.commit()
        assert get_prompt_generation_preflight(pid, db=db) == {"ready": True, "blockers": []}


def test_single_segment_preflight_does_not_require_other_segments() -> None:
    overview = "整集导演方向"
    episode = {
        "episode": {
            "director_overview": overview,
            "director_overview_status": "confirmed",
            "director_overview_confirmed_hash": stable_fingerprint({"text": overview}),
        },
        "segments": [
            {"segment_id": "S01", "director_description": "已有导演阐述"},
            {"segment_id": "S02", "director_description": ""},
        ],
    }
    assert _prompt_generation_blockers(episode, target_segment_id="S01") == []
    assert [item["code"] for item in _prompt_generation_blockers(episode, target_segment_id="S02")] == ["director_segments_missing"]
