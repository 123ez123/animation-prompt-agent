import asyncio
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Job, Project
from backend.app.routers import assets


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'generation-idempotency.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(Project(id="p_generation", owner_id="", name="生成幂等测试"))
    session.add(Document(
        project_id="p_generation",
        kind="episode",
        version=1,
        data=json.dumps({
            "assets": [{"id": "C01", "type": "character", "name": "角色", "path": "", "status": ""}],
        }, ensure_ascii=False),
    ))
    session.commit()
    try:
        yield session
    finally:
        session.close()


def test_repeated_asset_submission_returns_persisted_active_job(db, monkeypatch):
    """A lost HTTP response must not submit the same provider work twice."""
    created_tasks = []
    monkeypatch.setattr(assets.asyncio, "create_task", lambda coroutine: created_tasks.append(coroutine))

    first = asyncio.run(assets.generate_asset_image_job("p_generation", "C01", {}, db))
    second = asyncio.run(assets.generate_asset_image_job("p_generation", "C01", {}, db))

    # The test deliberately does not execute the queued coroutine: only the
    # durable submission record matters for this failure window.
    for coroutine in created_tasks:
        coroutine.close()

    assert second["job_id"] == first["job_id"]
    assert db.query(Job).filter_by(project_id="p_generation", kind="asset_image_generate").count() == 1


def test_different_asset_request_cannot_overlap_and_be_misidentified_as_duplicate(db, monkeypatch):
    created_tasks = []
    monkeypatch.setattr(assets.asyncio, "create_task", lambda coroutine: created_tasks.append(coroutine))
    asyncio.run(assets.generate_asset_image_job("p_generation", "C01", {"prompt": "version-a"}, db))
    with pytest.raises(Exception) as caught:
        asyncio.run(assets.generate_asset_image_job("p_generation", "C01", {"prompt": "version-b"}, db))
    for coroutine in created_tasks:
        coroutine.close()
    assert getattr(caught.value, "status_code", None) == 409
    assert db.query(Job).filter_by(project_id="p_generation", kind="asset_image_generate").count() == 1


@pytest.mark.parametrize(
    ("asset", "kind", "submit"),
    [
        (
            {"id": "C01", "type": "character", "name": "角色", "path": "", "status": "", "renderJobId": "unknown-image"},
            "asset_image_generate",
            lambda db: assets.generate_asset_image_job("p_generation", "C01", {}, db),
        ),
        (
            {"id": "V01", "type": "sound", "sound_kind": "voice", "name": "音色", "path": "", "status": "", "renderJobId": "unknown-voice"},
            "asset_voice_generate",
            lambda db: assets.generate_voice_design_sample_job("p_generation", "V01", {}, db),
        ),
    ],
)
def test_unknown_asset_receipt_requires_explicit_resubmit_authorization(db, asset, kind, submit, monkeypatch):
    """A provider-accepted unknown receipt must never be silently replaced."""
    document = db.query(Document).filter_by(project_id="p_generation", kind="episode").one()
    document.data = json.dumps({"assets": [asset]}, ensure_ascii=False)
    old_job_id = str(asset["renderJobId"])
    db.add(Job(
        id=old_job_id,
        project_id="p_generation",
        kind=kind,
        status="unknown",
        runninghub_task_id="provider-task-already-accepted",
    ))
    db.commit()
    scheduled = []
    monkeypatch.setattr(assets.asyncio, "create_task", lambda coroutine: scheduled.append(coroutine))

    with pytest.raises(Exception) as caught:
        asyncio.run(submit(db))

    for coroutine in scheduled:
        coroutine.close()

    assert getattr(caught.value, "status_code", None) == 409
    assert db.query(Job).filter_by(project_id="p_generation", kind=kind).count() == 1
    persisted = json.loads(db.query(Document).filter_by(project_id="p_generation", kind="episode").one().data)
    assert persisted["assets"][0]["renderJobId"] == old_job_id


def test_explicitly_released_asset_receipt_allows_a_new_submission(db, monkeypatch):
    document = db.query(Document).filter_by(project_id="p_generation", kind="episode").one()
    document.data = json.dumps({"assets": [{
        "id": "C01", "type": "character", "name": "角色", "path": "", "status": "",
        "renderJobId": "released-image",
    }]}, ensure_ascii=False)
    db.add(Job(
        id="released-image", project_id="p_generation", kind="asset_image_generate",
        status="resubmit_allowed", runninghub_task_id="unresolved-provider-task",
    ))
    db.commit()
    scheduled = []
    monkeypatch.setattr(assets.asyncio, "create_task", lambda coroutine: scheduled.append(coroutine))

    response = asyncio.run(assets.generate_asset_image_job("p_generation", "C01", {}, db))

    for coroutine in scheduled:
        coroutine.close()
    assert response["job_id"] != "released-image"
    assert db.query(Job).filter_by(project_id="p_generation", kind="asset_image_generate").count() == 2
