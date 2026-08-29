import asyncio
import json
import pytest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Job, Project, User
from backend.app.services import job_submission, media_recovery
from backend.app.services.ai_clients import ImageGenClient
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
