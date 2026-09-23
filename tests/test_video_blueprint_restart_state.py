from __future__ import annotations

import json
import pytest
from fastapi import HTTPException

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Job, Project
from backend.app.routers.video_blueprint import _owned_analysis_state, fail_interrupted_analysis, get_blueprint, select_reference


def test_restart_failure_releases_blueprint_analyzing_state(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'reverse-restart.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    pid, job_id = "p_reverse_restart", "job_reverse_restart"
    with Session() as db:
        db.add(Project(id=pid, owner_id="", name="反推恢复", script_text="剧本"))
        db.add(Document(project_id=pid, kind="video_blueprint", version=1, data=json.dumps({
            "status": "analyzing", "analysisJobId": job_id,
            "sourceVideo": {"path": "video-blueprint/source.mp4"},
        })))
        job = Job(id=job_id, project_id=pid, kind="video_blueprint_analyze", status="failed")
        db.add(job)
        db.commit()

        assert fail_interrupted_analysis(db, job, "服务器重启导致任务中断") is True
        db.commit()
        state = json.loads(db.query(Document).filter_by(project_id=pid, kind="video_blueprint").one().data)
        assert state["status"] == "failed"
        assert state["analysisJobId"] == ""
        assert "重新分析" in state["error"]


def test_get_blueprint_reconciles_stopped_job_without_suggesting_unknown_retry(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'reverse-unknown.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    pid, job_id = "p_reverse_unknown", "job_reverse_unknown"
    with Session() as db:
        db.add(Project(id=pid, owner_id="", name="反推对账", script_text="剧本"))
        db.add(Document(project_id=pid, kind="video_blueprint", version=1, data=json.dumps({
            "status": "analyzing", "analysisJobId": job_id,
            "sourceVideo": {"path": "video-blueprint/source.mp4"},
        })))
        db.add(Job(id=job_id, project_id=pid, kind="video_blueprint_analyze", status="unknown"))
        db.commit()

        state = get_blueprint(pid, db)["data"]
        assert state["status"] == "failed"
        assert state["analysisJobId"] == ""
        assert "暂勿重复分析" in state["error"]


def test_analyzing_reference_cannot_switch_and_old_worker_cannot_write_new_target(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'reverse-switch.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    pid, job_id = "p_reverse_switch", "job_reverse_switch"
    source = {"path": "video-blueprint/a.mp4"}
    with Session() as db:
        db.add(Project(id=pid, owner_id="", name="反推并发", script_text="剧本"))
        db.add(Document(project_id=pid, kind="video_blueprint", version=1, data=json.dumps({
            "status": "analyzing", "analysisJobId": job_id, "activeReferenceId": "ref_a", "sourceVideo": source,
            "references": [{"id": "ref_a", "status": "analyzing", "sourceVideo": source},
                           {"id": "ref_b", "status": "ready", "sourceVideo": {"path": "video-blueprint/b.mp4"}}],
        })))
        db.commit()

        with pytest.raises(HTTPException) as error:
            select_reference(pid, "ref_b", db)
        assert error.value.status_code == 409

        state = json.loads(db.query(Document).filter_by(project_id=pid, kind="video_blueprint").one().data)
        state["sourceVideo"] = {"path": "video-blueprint/b.mp4"}
        db.query(Document).filter_by(project_id=pid, kind="video_blueprint").one().data = json.dumps(state)
        db.commit()
        with pytest.raises(RuntimeError, match="已变化"):
            _owned_analysis_state(db, pid, job_id, "video-blueprint/a.mp4")
