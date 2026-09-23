from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Project
from backend.app.routers.continuous_storyboard import KIND, compile_image_prompts, render_group


def test_draft_plan_cannot_start_paid_prompt_or_image_generation(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'continuous-confirm.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    pid = "p_continuous_confirm"
    with Session() as db:
        db.add(Project(id=pid, owner_id="", name="分镜确认测试", script_text="剧本"))
        db.add(Document(project_id=pid, kind=KIND, version=1, data=json.dumps({
            "planning_status": "draft",
            "groups": [{"group_id": "G01", "panels": []}],
        })))
        db.commit()
        with pytest.raises(HTTPException) as prompt_error:
            asyncio.run(compile_image_prompts(pid, db=db))
        assert prompt_error.value.status_code == 400
        assert "确认" in str(prompt_error.value.detail)

        with pytest.raises(HTTPException) as image_error:
            asyncio.run(render_group(pid, "G01", {"mode": "bw"}, db=db))
        assert image_error.value.status_code == 400
        assert "确认" in str(image_error.value.detail)
