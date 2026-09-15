import asyncio
import json
import pytest
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Job, Project, User
from backend.app.services import job_submission, media_recovery
from backend.app.services.ai_clients import ImageGenClient
from backend.app.services import ai_clients
from backend.app.services.mock_provider import AcceptedButDisconnected, MockTaskProvider


def _session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(Project(id="p_job", owner_id="", name="任务测试"))
    db.commit()
    return db, Session


def test_submission_identity_reuses_only_active_identical_request(tmp_path):
    db, _ = _session(tmp_path)
    fingerprint = job_submission.request_fingerprint({"node": "n1", "prompt": "same"})
    job = Job(id="j1", project_id="p_job", kind="render_video", status="running")
    job_submission.stamp_submission(job, fingerprint=fingerprint, provider="ark")
    db.add(job)
    db.commit()

    assert job_submission.find_active_duplicate(db, "p_job", "render_video", fingerprint).id == "j1"
    assert job_submission.find_active_duplicate(db, "p_job", "render_video", job_submission.request_fingerprint({"node": "n1", "prompt": "new"})) is None
    job.status = "success"
    db.commit()
    assert job_submission.find_active_duplicate(db, "p_job", "render_video", fingerprint) is None


def test_same_client_request_id_replays_terminal_receipt_instead_of_buying_again(tmp_path):
    db, _ = _session(tmp_path)
    original = Job(id="j-success", project_id="p_job", kind="render_video", status="success")
    job_submission.stamp_submission(
        original,
        fingerprint=job_submission.request_fingerprint({"prompt": "original"}),
        client_request_id="stable-client-request",
        provider="ark",
    )
    db.add(original)
    db.commit()

    replay = job_submission.find_active_duplicate(
        db,
        "p_job",
        "render_video",
        job_submission.request_fingerprint({"prompt": "changed-after-timeout"}),
        "stable-client-request",
    )

    assert replay is not None
    assert replay.id == original.id


def test_database_rejects_concurrent_reuse_of_client_request_id(tmp_path):
    db, _ = _session(tmp_path)
    first = Job(id="j-first", project_id="p_job", kind="render_video", status="success")
    second = Job(id="j-second", project_id="p_job", kind="render_video", status="running")
    job_submission.stamp_submission(first, fingerprint="fingerprint-a", client_request_id="same-client-id")
    job_submission.stamp_submission(second, fingerprint="fingerprint-b", client_request_id="same-client-id")
    db.add(first)
    db.commit()
    db.add(second)

    with pytest.raises(IntegrityError):
        db.commit()


def test_legacy_duplicate_client_ids_are_reconciled_before_unique_migration(tmp_path, monkeypatch):
    from backend.app import database

    engine = create_engine(f"sqlite:///{tmp_path / 'legacy-client-ids.db'}")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP INDEX ux_jobs_client_request")
        connection.exec_driver_sql("INSERT INTO projects (id, owner_id, name) VALUES ('p_legacy', '', 'Legacy')")
        connection.exec_driver_sql(
            "INSERT INTO jobs (id, project_id, kind, status, client_request_id, request_fingerprint) VALUES "
            "('j1', 'p_legacy', 'render_video', 'success', 'duplicate-client', 'a'), "
            "('j2', 'p_legacy', 'render_video', 'running', 'duplicate-client', 'b')"
        )
    monkeypatch.setattr(database, "engine", engine)

    database.ensure_schema_migrations()

    with engine.begin() as connection:
        retained = connection.exec_driver_sql(
            "SELECT COUNT(*) FROM jobs WHERE client_request_id = 'duplicate-client'"
        ).scalar_one()
        indexes = connection.exec_driver_sql("PRAGMA index_list(jobs)").fetchall()
    assert retained == 1
    assert any(row[1] == "ux_jobs_client_request" and row[2] == 1 for row in indexes)
    engine.dispose()


def test_request_fingerprint_ignores_transport_ids_but_not_generation_parameters():
    first = job_submission.request_fingerprint({"prompt": " same ", "client_request_id": "tab-a", "resolution": "2k"})
    retry = job_submission.request_fingerprint({"prompt": "same", "client_request_id": "tab-b", "resolution": "2k"})
    changed = job_submission.request_fingerprint({"prompt": "same", "client_request_id": "tab-c", "resolution": "4k"})
    assert first == retry
    assert changed != first


def test_durable_sync_receipt_replays_response_without_second_paid_call(tmp_path):
    db, _ = _session(tmp_path)
    calls = []

    @job_submission.durable_sync_receipt("sync_paid_test")
    async def paid_route(pid: str, body: dict, db):
        calls.append(body["prompt"])
        return {"answer": "persisted"}

    first = asyncio.run(paid_route("p_job", {"prompt": "same", "client_request_id": "tab-a"}, db))
    second = asyncio.run(paid_route("p_job", {"prompt": "same", "client_request_id": "tab-b"}, db))

    assert first == second == {"answer": "persisted"}
    assert calls == ["same"]
    assert db.query(Job).filter_by(kind="sync_paid_test", status="success").count() == 1


def test_long_sync_call_replay_window_starts_at_completion_not_submission(tmp_path):
    db, _ = _session(tmp_path)
    calls = []

    @job_submission.durable_sync_receipt("slow_sync_paid_test", seconds=60)
    async def paid_route(pid: str, body: dict, db):
        calls.append(body["prompt"])
        receipt = db.query(Job).filter_by(kind="slow_sync_paid_test", status="running").one()
        receipt.created_at = (datetime.now() - timedelta(minutes=10)).isoformat(timespec="seconds")
        db.commit()
        return {"answer": "persisted-after-long-call"}

    first = asyncio.run(paid_route("p_job", {"prompt": "same", "client_request_id": "tab-a"}, db))
    second = asyncio.run(paid_route("p_job", {"prompt": "same", "client_request_id": "tab-b"}, db))

    assert first == second
    assert calls == ["same"]


def test_same_client_id_replays_sync_success_after_time_window(tmp_path):
    db, _ = _session(tmp_path)
    calls = []

    @job_submission.durable_sync_receipt("sync_client_replay", seconds=1)
    async def paid_route(pid: str, body: dict, db):
        calls.append(body["prompt"])
        return {"answer": "persisted"}

    body = {"prompt": "same", "client_request_id": "stable-sync-id"}
    first = asyncio.run(paid_route("p_job", body, db))
    receipt = db.query(Job).filter_by(kind="sync_client_replay").one()
    receipt.created_at = "2000-01-01T00:00:00"
    payload = json.loads(receipt.result)
    payload["completed_at"] = "2000-01-01T00:00:00"
    receipt.result = json.dumps(payload)
    db.commit()

    second = asyncio.run(paid_route("p_job", body, db))

    assert first == second == {"answer": "persisted"}
    assert calls == ["same"]


def test_storyboard_batch_replay_reuses_durable_child_receipts(tmp_path, monkeypatch):
    db, _ = _session(tmp_path)
    db.add(Document(
        project_id="p_job",
        kind="episode",
        version=1,
        data=json.dumps({"segments": [{"segment_id": "S01", "asset_ids": []}], "assets": []}),
    ))
    db.commit()
    from backend.app.routers import storyboard

    def capture(coroutine):
        coroutine.close()

    monkeypatch.setattr(storyboard.asyncio, "create_task", capture)
    body = {
        "client_request_id": "batch-click-1",
        "segments": [{"segment_id": "S01", "prompt": "locked prompt", "mode": "inline"}],
    }

    first = asyncio.run(storyboard.batch_render_storyboard("p_job", body, db))
    second = asyncio.run(storyboard.batch_render_storyboard("p_job", body, db))

    assert first["jobs"][0]["job_id"] == second["jobs"][0]["job_id"]
    assert second["jobs"][0]["reused"] is True
    assert db.query(Job).filter_by(project_id="p_job", kind="render_storyboard").count() == 1
    receipt = db.query(Job).filter_by(project_id="p_job", kind="render_storyboard").one()
    assert json.loads(receipt.resume_data)["segment_id"] == "S01"


def test_restart_reconciliation_resumes_existing_video_task_without_resubmission(tmp_path, monkeypatch):
    db, Session = _session(tmp_path)
    job = Job(
        id="j_video", project_id="p_job", kind="render_video", status="running",
        result=json.dumps({"ark_task_id": "provider-1"}),
        resume_data=json.dumps({
            "node_id": "n1", "prompt": "test", "content": [{"text": "test"}], "model": None,
            "duration": 5, "resolution": "480p", "ratio": "16:9", "reference_stats": {},
            "reference_manifest": {}, "fallback_content": None, "fallback_reference_stats": None,
        }),
    )
    db.add(job)
    db.commit()
    monkeypatch.setattr(media_recovery, "SessionLocal", Session)
    from backend.app.routers import storyboard
    calls = []

    async def fake_render_video(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(storyboard, "_render_video", fake_render_video)
    assert asyncio.run(media_recovery.reconcile_media_job("j_video")) is True
    assert calls[0]["existing_task_id"] == "provider-1"
    assert calls[0]["job_id"] == "j_video"


def test_restart_reconciliation_preserves_disabled_video_audio(tmp_path, monkeypatch):
    db, Session = _session(tmp_path)
    job = Job(
        id="j_video_silent", project_id="p_job", kind="render_video", status="running",
        result=json.dumps({"ark_task_id": "provider-silent"}),
        resume_data=json.dumps({
            "node_id": "n1", "prompt": "test", "content": [{"text": "test"}], "model": None,
            "duration": 5, "resolution": "480p", "ratio": "16:9", "generate_audio": False,
            "reference_stats": {}, "reference_manifest": {}, "fallback_content": None,
            "fallback_reference_stats": None,
        }),
    )
    db.add(job)
    db.commit()
    monkeypatch.setattr(media_recovery, "SessionLocal", Session)
    from backend.app.routers import storyboard
    calls = []

    async def fake_render_video(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(storyboard, "_render_video", fake_render_video)
    assert asyncio.run(media_recovery.reconcile_media_job("j_video_silent")) is True
    assert calls[0]["generate_audio"] is False


def test_restart_without_provider_identifier_stays_unknown(tmp_path, monkeypatch):
    db, Session = _session(tmp_path)
    job = Job(id="j_image", project_id="p_job", kind="render_storyboard", status="running")
    db.add(job)
    db.commit()
    monkeypatch.setattr(media_recovery, "SessionLocal", Session)

    assert asyncio.run(media_recovery.reconcile_media_job("j_image")) is False
    assert db.query(Job).filter_by(id="j_image").first().status == "unknown"


def test_unrecoverable_asset_batch_releases_unfinished_asset_cards(tmp_path, monkeypatch):
    db, Session = _session(tmp_path)
    db.add(Document(
        project_id="p_job",
        kind="episode",
        version=1,
        data=json.dumps({"assets": [
            {"id": "C01", "generation_status": "generating", "renderJobId": "j_batch"},
            {"id": "C02", "generation_status": "ready", "renderJobId": ""},
        ]}),
    ))
    db.add(Job(id="j_batch", project_id="p_job", kind="asset_batch_generate", status="running", resume_data=""))
    db.commit()
    monkeypatch.setattr(media_recovery, "SessionLocal", Session)

    assert asyncio.run(media_recovery.reconcile_media_job("j_batch")) is False
    db.expire_all()
    job = db.query(Job).filter_by(id="j_batch").first()
    assets = json.loads(db.query(Document).filter_by(project_id="p_job", kind="episode").first().data)["assets"]
    assert job.status == "unknown"
    assert assets[0]["generation_status"] == "failed"
    assert assets[0]["renderJobId"] == ""
    assert "没有生成" in assets[0]["generation_error"]
    assert assets[1]["generation_status"] == "ready"


def test_application_startup_schedules_media_reconciliation_when_no_ai_job_exists(tmp_path, monkeypatch):
    """Regression: a function-local asyncio import made this startup path crash."""
    db, Session = _session(tmp_path)
    db.add(Job(
        id="j_startup_media", project_id="p_job", kind="render_storyboard", status="running",
        runninghub_task_id="rh-startup", resume_data=json.dumps({"segment_id": "S01", "prompt": "x", "asset_path_map": {}}),
    ))
    db.commit()
    from backend.app import main
    scheduled = []

    def capture(coroutine):
        scheduled.append(coroutine)
        coroutine.close()

    monkeypatch.setattr(main, "SessionLocal", Session)
    monkeypatch.setattr(main.asyncio, "create_task", capture)
    asyncio.run(main._cleanup_orphaned_jobs())

    assert len(scheduled) == 1


@pytest.mark.parametrize("status", [
    "created", "submitting", "accepted", "polling", "provider_succeeded",
    "downloading", "persisting", "cancel_requested", "recovering",
])
def test_application_startup_recovers_every_durable_media_phase(tmp_path, monkeypatch, status):
    db, Session = _session(tmp_path)
    db.add(Job(
        id=f"j_startup_{status}", project_id="p_job", kind="render_storyboard", status=status,
        runninghub_task_id="rh-startup", resume_data=json.dumps({"segment_id": "S01", "prompt": "x", "asset_path_map": {}}),
    ))
    db.commit()
    from backend.app import main
    scheduled = []

    def capture(coroutine):
        scheduled.append(coroutine)
        coroutine.close()

    monkeypatch.setattr(main, "SessionLocal", Session)
    monkeypatch.setattr(main.asyncio, "create_task", capture)
    asyncio.run(main._cleanup_orphaned_jobs())

    assert len(scheduled) == 1


def test_recovery_coordinator_processes_more_than_fifty_jobs_with_bounded_concurrency(monkeypatch):
    active = 0
    peak = 0
    completed = []

    async def fake_reconcile(job_id):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        completed.append(job_id)
        active -= 1
        return True

    monkeypatch.setattr(media_recovery, "reconcile_media_job", fake_reconcile)
    job_ids = [f"job_{index}" for index in range(57)]

    results = asyncio.run(media_recovery.reconcile_media_jobs(job_ids, max_concurrency=3))

    assert len(results) == 57
    assert set(completed) == set(job_ids)
    assert peak <= 3


def test_explicit_resubmit_authorization_closes_unknown_receipt_without_provider_call(tmp_path):
    db, _ = _session(tmp_path)
    from backend.app.routers.ai import allow_job_resubmit
    user = User(id="admin", username="admin", name="管理员", password_hash="x", role="admin", active=1)
    fingerprint = job_submission.request_fingerprint({"node": "n1"})
    unknown = Job(id="j_unknown", project_id="p_job", kind="render_storyboard", status="unknown")
    job_submission.stamp_submission(unknown, fingerprint=fingerprint, provider="runninghub")
    db.add(user)
    db.add(unknown)
    db.commit()
    assert job_submission.find_active_duplicate(db, "p_job", "render_storyboard", fingerprint) is not None

    response = allow_job_resubmit("j_unknown", db, user)

    assert response["submitted_provider_task"] is False
    assert db.query(Job).filter_by(id="j_unknown").first().status == "resubmit_allowed"
    assert job_submission.find_active_duplicate(db, "p_job", "render_storyboard", fingerprint) is None


def test_cancel_cannot_bypass_unknown_paid_task_review(tmp_path):
    """An ambiguous provider receipt must remain blocked until explicit risk authorization."""
    db, _ = _session(tmp_path)
    from backend.app.routers.ai import cancel_job
    user = User(id="admin", username="admin", name="管理员", password_hash="x", role="admin", active=1)
    fingerprint = job_submission.request_fingerprint({"node": "n1", "prompt": "paid"})
    unknown = Job(id="j_unknown_cancel", project_id="p_job", kind="render_storyboard", status="unknown")
    job_submission.stamp_submission(unknown, fingerprint=fingerprint, provider="runninghub")
    db.add_all([user, unknown])
    db.commit()

    response = cancel_job("j_unknown_cancel", db, user)

    assert response["status"] == "unknown"
    assert db.query(Job).filter_by(id="j_unknown_cancel").one().status == "unknown"
    assert job_submission.find_active_duplicate(db, "p_job", "render_storyboard", fingerprint) is not None


def test_cancel_after_provider_acceptance_stays_active_for_reconciliation(tmp_path):
    db, _ = _session(tmp_path)
    from backend.app.routers.ai import cancel_job
    user = User(id="admin", username="admin", name="管理员", password_hash="x", role="admin", active=1)
    fingerprint = job_submission.request_fingerprint({"node": "n1", "prompt": "paid"})
    accepted = Job(
        id="j-accepted",
        project_id="p_job",
        kind="render_storyboard",
        status="running",
        runninghub_task_id="provider-task-1",
    )
    job_submission.stamp_submission(accepted, fingerprint=fingerprint, provider="runninghub")
    db.add_all([user, accepted])
    db.commit()

    response = cancel_job("j-accepted", db, user)

    assert response["status"] == "cancel_requested"
    db.refresh(accepted)
    assert accepted.status == "cancel_requested"
    assert accepted.runninghub_task_id == "provider-task-1"
    assert job_submission.find_active_duplicate(db, "p_job", "render_storyboard", fingerprint) is not None


def test_restart_reconciliation_reuses_runninghub_asset_task(tmp_path, monkeypatch):
    db, Session = _session(tmp_path)
    job = Job(id="j_asset", project_id="p_job", kind="asset_image_generate", status="running", runninghub_task_id="rh-1", resume_data=json.dumps({"asset_id": "C01", "body": {"prompt": "locked"}}))
    db.add(job)
    db.commit()
    monkeypatch.setattr(media_recovery, "SessionLocal", Session)
    from backend.app.routers import assets
    calls = []

    async def fake_worker(pid, aid, body, job_id):
        calls.append((pid, aid, body, job_id))

    monkeypatch.setattr(assets, "_run_asset_image_generation_job", fake_worker)
    assert asyncio.run(media_recovery.reconcile_media_job("j_asset")) is True
    assert calls == [("p_job", "C01", {"prompt": "locked", "existing_task_id": "rh-1"}, "j_asset")]


def test_restart_reconciliation_reuses_global_visual_task(tmp_path, monkeypatch):
    db, Session = _session(tmp_path)
    db.add(Job(id="j_global", project_id="p_job", kind="global_visual_direction_image", status="running", runninghub_task_id="rh-global", resume_data=json.dumps({"card_id": "day", "prompt": "blue hour"})))
    db.commit()
    monkeypatch.setattr(media_recovery, "SessionLocal", Session)
    from backend.app.routers import global_visual_direction
    calls = []

    async def fake_worker(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(global_visual_direction, "_run_generate", fake_worker)
    assert asyncio.run(media_recovery.reconcile_media_job("j_global")) is True
    assert calls[0][0] == ("p_job", "j_global", "day", "blue hour")
    assert calls[0][1]["existing_task_id"] == "rh-global"


def test_restart_reconciliation_reuses_art_direction_task(tmp_path, monkeypatch):
    db, Session = _session(tmp_path)
    db.add(Job(id="j_art", project_id="p_job", kind="art_direction_image", status="running", runninghub_task_id="rh-art", resume_data=json.dumps({"scene": "车站", "prompt": "rainy"})))
    db.commit()
    monkeypatch.setattr(media_recovery, "SessionLocal", Session)
    from backend.app.routers import art_direction
    calls = []

    async def fake_worker(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(art_direction, "_run_art_direction_generate", fake_worker)
    assert asyncio.run(media_recovery.reconcile_media_job("j_art")) is True
    assert calls[0][0] == ("p_job", "j_art", "车站", "rainy")
    assert calls[0][1]["existing_task_id"] == "rh-art"


def test_restart_reconciliation_reuses_continuous_storyboard_group_task(tmp_path, monkeypatch):
    db, Session = _session(tmp_path)
    db.add(Job(id="j_group", project_id="p_job", kind="continuous_storyboard_render_group", status="running", runninghub_task_id="rh-group", resume_data=json.dumps({"group_id": "G001", "mode": "color", "provider": "default"})))
    db.commit()
    monkeypatch.setattr(media_recovery, "SessionLocal", Session)
    from backend.app.routers import continuous_storyboard
    calls = []

    async def fake_worker(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(continuous_storyboard, "_render_group_worker", fake_worker)
    assert asyncio.run(media_recovery.reconcile_media_job("j_group")) is True
    assert calls[0][0] == ("p_job", "j_group", "G001", "color", "default")
    assert calls[0][1]["existing_task_id"] == "rh-group"


def test_continuous_storyboard_timeout_keeps_actionable_error_and_persisted_task_id(tmp_path):
    db, Session = _session(tmp_path)
    db.add(Job(id="j_timeout", project_id="p_job", kind="continuous_storyboard_render_group", status="running", runninghub_task_id="rh-accepted"))
    db.commit()
    from backend.app.routers import continuous_storyboard
    worker_db = Session()
    assert continuous_storyboard._persisted_provider_task_id(worker_db, "j_timeout") == "rh-accepted"
    assert continuous_storyboard._actionable_worker_error(TimeoutError()).startswith("TimeoutError：")
    worker_db.close()


def test_restart_reconciliation_reuses_music_task_without_submit(tmp_path, monkeypatch):
    db, Session = _session(tmp_path)
    db.add(Job(id="j_music", project_id="p_job", kind="music_generate", status="running", runninghub_task_id="rh-music", resume_data=json.dumps({"body": {"cue_id": "cue-1"}, "inflight": {"task_id": "rh-music", "title": "theme", "styles": "piano", "lyrics": "", "vocal_mode": "instrumental"}})))
    db.commit()
    monkeypatch.setattr(media_recovery, "SessionLocal", Session)
    from backend.app.routers import music
    calls = []

    async def fake_worker(*args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(music, "_run_generate", fake_worker)
    assert asyncio.run(media_recovery.reconcile_media_job("j_music")) is True
    assert calls[0][0][:2] == ("p_job", "j_music")
    assert calls[0][0][2]["existing_task_id"] == "rh-music"
    assert calls[0][0][2]["_resume_group_index"] == 0


def test_continuous_batch_resume_skips_success_and_reuses_inflight_child(tmp_path, monkeypatch):
    db, Session = _session(tmp_path)
    parent = Job(id="batch-1", project_id="p_job", kind="continuous_storyboard_batch", status="reconciling", resume_data=json.dumps({"group_ids": ["G001", "G002"], "mode": "bw", "provider": "default"}))
    done = Job(id="child-done", project_id="p_job", kind="continuous_storyboard_render_group", status="success", result=json.dumps({"batch_id": "batch-1", "group_id": "G001"}))
    active = Job(id="child-active", project_id="p_job", kind="continuous_storyboard_render_group", status="running", runninghub_task_id="rh-g2", result=json.dumps({"batch_id": "batch-1", "group_id": "G002"}), resume_data=json.dumps({"batch_id": "batch-1", "group_id": "G002"}))
    db.add_all([parent, done, active]); db.commit()
    from backend.app.routers import continuous_storyboard
    monkeypatch.setattr(continuous_storyboard, "SessionLocal", Session)
    calls = []

    async def fake_worker(pid, child_id, group_id, mode, provider, existing_task_id=""):
        calls.append((child_id, group_id, existing_task_id))
        session = Session(); child = session.query(Job).filter_by(id=child_id).first(); child.status = "success"; session.commit(); session.close()

    monkeypatch.setattr(continuous_storyboard, "_render_group_worker", fake_worker)
    asyncio.run(continuous_storyboard._batch_worker("p_job", "batch-1", ["G001", "G002"], "bw", "default"))
    assert calls == [("child-active", "G002", "rh-g2")]
    db.expire_all()
    assert db.query(Job).filter_by(id="batch-1").first().status == "success"


def test_runninghub_reconciliation_uses_existing_task_without_submit(monkeypatch):
    client = ImageGenClient()
    submitted = []

    async def fail_submit(*_args, **_kwargs):
        submitted.append(True)
        raise AssertionError("reconciliation must not submit a paid task")

    async def completed(task_id, **_kwargs):
        assert task_id == "existing-provider-task"
        return {"status": "SUCCESS", "results": [{"url": "https://mock/result.png"}]}

    monkeypatch.setattr(client, "submit_task", fail_submit)
    monkeypatch.setattr(client, "poll_task", completed)
    result = asyncio.run(client.generate_image("ignored", existing_task_id="existing-provider-task"))

    assert result["task_id"] == "existing-provider-task"
    assert not submitted


def test_mock_provider_models_transient_query_then_same_successful_task():
    provider = MockTaskProvider({"mock-1": "query_once_fails"})
    task_id = asyncio.run(provider.submit_task("image", {"prompt": "test"}))
    try:
        asyncio.run(provider.poll_task(task_id))
    except RuntimeError as exc:
        assert "temporary" in str(exc)
    result = asyncio.run(provider.poll_task(task_id))
    assert result["status"] == "SUCCESS"
    assert provider.queries[task_id] == 2


@pytest.mark.parametrize("scenario,first_error", [
    ("query_once_fails", "temporary"),
    ("rate_limit_once", "429"),
    ("server_error_once", "503"),
])
def test_mock_provider_transient_faults_recover_on_same_task_id(scenario, first_error):
    provider = MockTaskProvider({"mock-1": scenario})
    task_id = asyncio.run(provider.submit_task("image", {}))
    with pytest.raises(RuntimeError, match=first_error):
        asyncio.run(provider.poll_task(task_id))
    assert asyncio.run(provider.poll_task(task_id))["status"] == "SUCCESS"
    assert len(provider.submits) == 1


@pytest.mark.parametrize("scenario,expected", [
    ("forever_processing", "RUNNING"), ("provider_failed", "FAILED"),
    ("success_empty", "SUCCESS"), ("expired_url", "SUCCESS"),
    ("empty_file", "SUCCESS"), ("corrupt_image", "SUCCESS"),
    ("duplicate_result", "SUCCESS"), ("batch_partial", "SUCCESS"),
])
def test_mock_provider_deterministic_terminal_and_media_faults(scenario, expected):
    provider = MockTaskProvider({"mock-1": scenario})
    task_id = asyncio.run(provider.submit_task("image", {}))
    assert asyncio.run(provider.poll_task(task_id))["status"] == expected


def test_mock_provider_exposes_accepted_task_id_when_response_disconnects():
    provider = MockTaskProvider({"mock-1": "accepted_disconnect"})
    with pytest.raises(AcceptedButDisconnected) as caught:
        asyncio.run(provider.submit_task("image", {}))
    assert caught.value.task_id == "mock-1"
    assert len(provider.submits) == 1


def test_paid_image_submission_does_not_retry_ambiguous_gateway_error(monkeypatch):
    calls = []

    class Response:
        status_code = 503
        text = "gateway unavailable after upstream timeout"

        @staticmethod
        def json():
            return {}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            calls.append(True)
            return Response()

    async def no_sleep(*_args, **_kwargs):
        return None

    monkeypatch.setattr(ai_clients.httpx, "AsyncClient", lambda **_kwargs: Client())
    monkeypatch.setattr(ai_clients.asyncio, "sleep", no_sleep)

    with pytest.raises(RuntimeError, match="503"):
        asyncio.run(ImageGenClient().submit_task("paid/image", {"prompt": "one click"}))

    assert len(calls) == 1


def test_llm_sdk_hidden_post_retries_are_disabled(monkeypatch):
    monkeypatch.setattr(ai_clients.settings, "llm_api_key", "test-key")
    client = ai_clients.LLMClient()._get_primary_client()
    assert client is not None
    assert client.max_retries == 0


def test_video_provider_submissions_have_global_concurrency_limit(monkeypatch):
    active = 0
    peak = 0
    counter = 0

    class Response:
        status_code = 200
        text = "ok"

        def __init__(self, task_id):
            self.task_id = task_id

        def json(self):
            return {"id": self.task_id}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            nonlocal active, peak, counter
            active += 1
            peak = max(peak, active)
            counter += 1
            task_id = f"video-{counter}"
            await asyncio.sleep(0)
            active -= 1
            return Response(task_id)

    monkeypatch.setattr(ai_clients.settings, "ark_api_key", "test-key")
    monkeypatch.setattr(ai_clients.httpx, "AsyncClient", lambda **_kwargs: Client())

    async def submit_many():
        client = ai_clients.ArkVideoClient()
        return await asyncio.gather(*[
            client.create_video_task(content=[{"type": "text", "text": str(index)}])
            for index in range(10)
        ])

    results = asyncio.run(submit_many())
    assert len(results) == 10
    assert peak <= 3
