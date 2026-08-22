from __future__ import annotations

import asyncio
import json

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Project, User
from backend.app.routers import ai
from backend.app.routers.ai import (
    DIRECTOR_OVERVIEW_REQUIRED_HEADINGS,
    _director_overview_confirmation_error,
    _generate_director_overview_draft,
    confirm_director_overview,
)
from backend.app.routers.documents import save_document
from backend.app.schemas import DocumentSave


def _professional_overview() -> str:
    return "\n".join(
        f"{heading}\n围绕人物选择、关系变化和最终高潮制定明确、可执行且连续的电影导演策略。"
        for heading in DIRECTOR_OVERVIEW_REQUIRED_HEADINGS
    ) * 2


def test_full_story_synthesis_uses_every_batch_and_required_headings(monkeypatch) -> None:
    calls: list[list[dict]] = []

    class FakeLLM:
        async def chat(self, messages, **_kwargs):
            calls.append(messages)
            return json.dumps({"director_overview": _professional_overview()}, ensure_ascii=False)

    monkeypatch.setattr(ai, "llm_client", FakeLLM())
    project = Project(id="p_overview", owner_id="", name="电影项目", visual_style="二维电影动画", target_model="Seedance 2.0")
    parsed = {
        "batch_overviews": ["开端摘要", "中段摘要", "结局摘要标记"],
        "assets": [{"id": "C01", "type": "character", "name": "主角", "notes": "克制的年轻车手"}],
        "segments": [
            {"segment_id": "S01", "scene": "车库", "duration": 10, "beat_goal": "接受挑战", "starting_state": "迟疑", "ending_beat": "决定参赛", "original_script_text": "主角抬头接受挑战。"},
            {"segment_id": "S02", "scene": "终点", "duration": 12, "beat_goal": "完成成长", "starting_state": "落后", "ending_beat": "坚持冲线", "original_script_text": "主角在最后一刻冲过终点。"},
        ],
    }

    overview = asyncio.run(_generate_director_overview_draft(project, parsed, "完整剧本正文"))

    assert all(heading in overview for heading in DIRECTOR_OVERVIEW_REQUIRED_HEADINGS)
    sent = calls[0][1]["content"]
    assert "开端摘要" in sent
    assert "结局摘要标记" in sent
    assert "S01" in sent and "S02" in sent
    assert "二维电影动画" in sent


def test_confirm_then_edit_requires_reconfirmation_and_preserves_snapshot(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'overview-confirm.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    overview = _professional_overview()
    with Session() as db:
        user = User(id="u_director", username="director", name="导演", password_hash="test", role="director")
        project = Project(id="p_confirm", owner_id=user.id, name="确认测试", script_text="测试剧本")
        data = {
            "episode": {
                "director_overview": overview,
                "director_overview_status": "draft",
                "director_overview_source": "ai",
                "director_overview_version": 1,
            },
            "assets": [],
            "segments": [],
        }
        db.add_all([
            user,
            project,
            Document(project_id=project.id, kind="episode", version=1, data=json.dumps(data, ensure_ascii=False)),
        ])
        db.commit()

        result = confirm_director_overview(project.id, db=db, user=user)
        assert result["status"] == "confirmed"
        confirmed_doc = db.query(Document).filter_by(project_id=project.id, kind="episode").one()
        confirmed_data = json.loads(confirmed_doc.data)
        assert _director_overview_confirmation_error(confirmed_data) == ""
        old_hash = confirmed_data["episode"]["director_overview_confirmed_hash"]

        edited_data = json.loads(confirmed_doc.data)
        edited_data["episode"]["director_overview"] += "\n导演补充：高潮保持主观听觉。"
        save_document(
            project.id,
            DocumentSave(kind="episode", data=edited_data, version=confirmed_doc.version),
            db=db,
        )

        edited_doc = db.query(Document).filter_by(project_id=project.id, kind="episode").one()
        final_data = json.loads(edited_doc.data)
        assert final_data["episode"]["director_overview_status"] == "needs_reconfirm"
        assert final_data["episode"]["director_overview_confirmed_hash"] == old_hash
        assert final_data["episode"]["director_overview_confirmed_text"] == overview
        assert _director_overview_confirmation_error(final_data)
