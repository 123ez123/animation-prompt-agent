import json
import inspect

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Job
from backend.app.routers.global_visual_direction import _error_text, _read, _reconcile_completed_rewrites, draft_prompts, published_visual_direction


def _session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_downstream_ignores_draft_when_nothing_was_published():
    db = _session()
    db.add(Document(project_id="p_test", kind="global_visual_direction", version=1, data=json.dumps({
        "status": "draft",
        "published_snapshot": None,
    })))
    db.commit()
    assert published_visual_direction(db, "p_test") is None


def test_draft_endpoint_runs_in_event_loop_for_background_task_dispatch():
    assert inspect.iscoroutinefunction(draft_prompts)


def test_empty_provider_exception_still_has_actionable_error_text():
    message = _error_text(TimeoutError(), "全局视觉定调图生成失败")
    assert "全局视觉定调图生成失败" in message
    assert "TimeoutError" in message


def test_new_draft_keeps_previous_published_snapshot_active():
    db = _session()
    snapshot = {"revision": 1, "cards": [{"card_id": "master", "image_path": "/files/old.jpg"}]}
    db.add(Document(project_id="p_test", kind="global_visual_direction", version=2, data=json.dumps({
        "status": "draft",
        "published_snapshot": snapshot,
    })))
    db.commit()
    assert published_visual_direction(db, "p_test") == snapshot


def test_downstream_reads_only_published_snapshot():
    db = _session()
    snapshot = {"revision": 2, "cards": [{"card_id": "master", "image_path": "/files/final.jpg", "prompt": "最终风格"}]}
    db.add(Document(project_id="p_test", kind="global_visual_direction", version=2, data=json.dumps({
        "status": "published",
        "cards": [{"id": "master", "prompt": "未发布草稿"}],
        "published_snapshot": snapshot,
    })))
    db.commit()
    assert published_visual_direction(db, "p_test") == snapshot


def test_completed_rewrite_recovers_card_left_running_by_a_stale_writer():
    db = _session()
    prompt = "修改后的提示词，明确改为竞速摩托车与骑手同框，保留统一三维动画材质和光影。"
    db.add(Document(project_id="p_test", kind="global_visual_direction", version=1, data=json.dumps({
        "cards": [{"id": "day", "prompt": "旧提示词", "feedback": "改成摩托车", "prompt_versions": [], "rewrite_job_id": "job_rewrite", "rewrite_status": "running"}],
    })))
    db.add(Job(id="job_rewrite", project_id="p_test", kind="global_visual_direction_prompt_rewrite", status="success", result=json.dumps({"card_id": "day", "prompt": prompt})))
    db.commit()

    doc, data = _read(db, "p_test")
    _, recovered = _reconcile_completed_rewrites(db, "p_test", doc, data)
    card = recovered["cards"][0]
    assert card["prompt"] == prompt
    assert card["rewrite_status"] == "success"
    assert card["prompt_versions"][-1]["prompt"] == prompt
