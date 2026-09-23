from __future__ import annotations

import json

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Project
from backend.app.routers import ai


def test_prompt_marks_changed_director_and_published_visual_inputs_outdated(tmp_path, monkeypatch) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'prompt-staleness.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    monkeypatch.setattr(ai, "_require_video_prompt_skill", lambda _db, _pid: ("test", "固定的视频提示词规则"))
    pid = "p_prompt_staleness"
    segment = {"segment_id": "S01", "scene": "街道", "original_script_text": "角色抬头。", "director_description": "中景推进。", "asset_ids": []}
    episode = {"episode": {"director_overview": "克制的镜头语言"}, "segments": [segment], "assets": []}
    with Session() as db:
        db.add(Project(id=pid, owner_id="", name="来源验证", script_text="角色抬头。", visual_style="二维动画"))
        episode_doc = Document(project_id=pid, kind="episode", version=1, data=json.dumps(episode, ensure_ascii=False))
        provenance = ai._video_prompt_provenance(
            skill_id="test", skill_text="固定的视频提示词规则", visual_style="二维动画",
            segment=segment, asset_map={}, art_anchors={},
            director_overview="克制的镜头语言", global_visual_text="", full_script="角色抬头。",
        )
        prompt_doc = Document(project_id=pid, kind="prompts", version=1, data=json.dumps({"prompts": [
            {"segment_id": "S01", "prompt": "中景推进角色抬头。", "provenance": provenance},
        ]}, ensure_ascii=False))
        db.add_all([episode_doc, prompt_doc])
        db.commit()

        assert ai.get_prompt_input_status(pid, db=db)["outdated_count"] == 0

        episode["episode"]["director_overview"] = "改为紧张的镜头语言"
        episode_doc.data = json.dumps(episode, ensure_ascii=False)
        db.commit()
        changed = ai.get_prompt_input_status(pid, db=db)
        assert changed["outdated_count"] == 1
        assert "总导演阐述已变化" in changed["items"][0]["reasons"]

        episode["episode"]["director_overview"] = "克制的镜头语言"
        episode_doc.data = json.dumps(episode, ensure_ascii=False)
        db.add(Document(project_id=pid, kind="global_visual_direction", version=1, data=json.dumps({
            "published_snapshot": {"visual_bible": {"master_palette": "冷蓝色"}, "cards": []},
        }, ensure_ascii=False)))
        db.commit()
        changed = ai.get_prompt_input_status(pid, db=db)
        assert changed["outdated_count"] == 1
        assert "全局视觉定调已变化" in changed["items"][0]["reasons"]
