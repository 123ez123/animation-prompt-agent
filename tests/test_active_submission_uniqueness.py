import asyncio
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Job, Project, User
from backend.app.main import database_integrity_conflict
from backend.app.routers.ai import list_jobs
from backend.app.services.job_submission import request_fingerprint, stamp_submission


def test_database_rejects_two_active_paid_jobs_with_same_identity(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'active-submission.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    fingerprint = request_fingerprint({"target": "S01", "prompt": "same"})

    first = Session()
    first.add(Project(id="p_unique", owner_id="", name="并发任务约束"))
    job_a = Job(id="job_a", project_id="p_unique", kind="render_storyboard", status="running")
    stamp_submission(job_a, fingerprint=fingerprint, provider="runninghub")
    first.add(job_a)
    first.commit()
    first.close()

    second = Session()
    job_b = Job(id="job_b", project_id="p_unique", kind="render_storyboard", status="running")
    stamp_submission(job_b, fingerprint=fingerprint, provider="runninghub")
    second.add(job_b)
    with pytest.raises(IntegrityError):
        second.commit()
    second.rollback()

    # 终态记录不能永久占用同一语义请求；用户明确重新生成后可以建立新任务。
    first = Session()
    first.query(Job).filter_by(id="job_a").one().status = "success"
    first.commit()
    first.close()
    second.add(job_b)
    second.commit()
    second.close()


def test_concurrent_paid_job_conflict_returns_actionable_409():
    error = IntegrityError(
        "insert job",
        {},
        Exception("UNIQUE constraint failed: jobs.project_id, jobs.kind, jobs.request_fingerprint"),
    )

    response = asyncio.run(database_integrity_conflict(None, error))

    assert response.status_code == 409
    assert "阻止重复提交" in json.loads(response.body)["detail"]


def test_job_center_keeps_old_unknown_paid_work_ahead_of_recent_success(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'job-list.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    admin = User(id="admin", username="admin", name="管理员", password_hash="x", role="admin")
    db.add_all([admin, Project(id="p_list", owner_id="admin", name="任务列表")])
    db.add(Job(
        id="old_unknown", project_id="p_list", kind="render_storyboard", status="unknown",
        created_at="2025-01-01T00:00:00",
    ))
    for index in range(12):
        db.add(Job(
            id=f"recent_{index}", project_id="p_list", kind="render_storyboard", status="success",
            created_at=f"2026-08-28T20:{index:02d}:00",
        ))
    db.commit()

    rows = list_jobs(project_id=None, limit=5, db=db, user=admin)

    assert rows[0].id == "old_unknown"
    assert rows[0].status == "unknown"
    db.close()
