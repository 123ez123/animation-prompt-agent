import asyncio
import json

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Job, Project
from backend.app.routers import music


def _database(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'music.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    db.add(Project(id="p_music", owner_id="", name="音乐恢复"))
    db.add(Document(project_id="p_music", kind="music", version=1, data=json.dumps({"groups": []})))
    db.commit()
    db.close()
    return Session


def test_music_groups_are_persisted_per_provider_task(tmp_path, monkeypatch):
    Session = _database(tmp_path)
    monkeypatch.setattr(music, "SessionLocal", Session)
    submitted = []

    async def submit(_endpoint, _payload):
        task_id = f"rh-{len(submitted) + 1}"
        submitted.append(task_id)
        return task_id

    async def poll(task_id, **_kwargs):
        return {"status": "SUCCESS", "results": [{"audio_url": f"https://mock/{task_id}.mp3"}]}

    async def save(_pid, group_id, index, _url):
        return f"/files/p_music/music/{group_id}-{index}.mp3"

    monkeypatch.setattr(music.image_gen_client, "submit_task", submit)
    monkeypatch.setattr(music.image_gen_client, "poll_task", poll)
    monkeypatch.setattr(music, "_save_audio", save)
    db = Session()
    db.add(Job(id="j_music", project_id="p_music", kind="music_generate", status="running"))
    db.commit(); db.close()

    asyncio.run(music._run_generate("p_music", "j_music", {"groups": 2, "title": "主题", "styles": "piano", "vocal_mode": "instrumental"}))
    db = Session()
    groups = json.loads(db.query(Document).filter_by(project_id="p_music", kind="music").first().data)["groups"]
    assert {group["task_id"] for group in groups} == {"rh-1", "rh-2"}
    assert db.query(Job).filter_by(id="j_music").first().status == "success"
    assert submitted == ["rh-1", "rh-2"]


def test_music_resume_queries_current_task_then_submits_only_remaining_variant(tmp_path, monkeypatch):
    Session = _database(tmp_path)
    monkeypatch.setattr(music, "SessionLocal", Session)
    submitted = []
    queried = []

    async def submit(_endpoint, _payload):
        submitted.append("rh-next")
        return "rh-next"

    async def poll(task_id, **_kwargs):
        queried.append(task_id)
        return {"status": "SUCCESS", "results": [{"audio_url": f"https://mock/{task_id}.mp3"}]}

    async def save(_pid, group_id, index, _url):
        return f"/files/p_music/music/{group_id}-{index}.mp3"

    monkeypatch.setattr(music.image_gen_client, "submit_task", submit)
    monkeypatch.setattr(music.image_gen_client, "poll_task", poll)
    monkeypatch.setattr(music, "_save_audio", save)
    variants = [{"title": "A", "styles": "piano", "lyrics": ""}, {"title": "B", "styles": "strings", "lyrics": ""}]
    db = Session()
    db.add(Job(id="j_resume", project_id="p_music", kind="music_generate", status="reconciling", runninghub_task_id="rh-existing"))
    db.commit(); db.close()

    asyncio.run(music._run_generate("p_music", "j_resume", {
        "groups": 2, "title": "A", "styles": "piano", "vocal_mode": "instrumental",
        "existing_task_id": "rh-existing", "_resume_group_index": 0,
        "_resume_group_id": "group-existing", "_resume_variants": variants,
    }))
    assert queried == ["rh-existing", "rh-next"]
    assert submitted == ["rh-next"]
    db = Session()
    groups = json.loads(db.query(Document).filter_by(project_id="p_music", kind="music").first().data)["groups"]
    assert {group["task_id"] for group in groups} == {"rh-existing", "rh-next"}


def test_music_reconciliation_query_failure_remains_reconciling(tmp_path, monkeypatch):
    Session = _database(tmp_path)
    monkeypatch.setattr(music, "SessionLocal", Session)

    async def temporary_failure(_task_id, **_kwargs):
        raise RuntimeError("503 temporary query failure")

    monkeypatch.setattr(music.image_gen_client, "poll_task", temporary_failure)
    db = Session(); db.add(Job(id="j_retry", project_id="p_music", kind="music_generate", status="reconciling", runninghub_task_id="rh-existing")); db.commit(); db.close()
    asyncio.run(music._run_generate("p_music", "j_retry", {"groups": 1, "title": "A", "styles": "piano", "vocal_mode": "instrumental", "existing_task_id": "rh-existing"}))
    db = Session(); job = db.query(Job).filter_by(id="j_retry").first()
    assert job.status == "reconciling"
    assert json.loads(job.result)["stage"] == "reconcile_retry"
