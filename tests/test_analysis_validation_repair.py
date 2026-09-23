import asyncio
import copy
import json

import pytest

from backend.app.services.analysis_validation import repair_analysis_validation, _apply_metadata_patch
from backend.app.routers.ai import _normalize_segment_state_asset_refs, _repair_analysis_voice_scopes
from backend.app.validators import preproduction_errors, partition_analysis_validation_errors


def candidate():
    return {
        "episode": {"director_overview": "电影导演策略" * 40},
        "assets": [{"id": "C01", "name": "阿澈", "type": "character", "status": "none"}],
        "segments": [{
            "segment_id": "S01", "order": 1, "duration": 6, "scene": "街头 外 日",
            "original_script_text": "△阿澈放下杯子。", "asset_ids": ["C01", "PROP_REMOTE"],
            "beat_goal": "角色决定留下", "starting_state": "迟疑", "ending_beat": "坚定",
            "timing_breakdown": {"dialogue_sec": 0, "pause_reaction_sec": 2, "action_sec": 2, "camera_transition_sec": 1, "safety_buffer_sec": 1},
            "timing_method": "动作完成两秒，反应两秒，镜头调整及余量两秒", "timing_confidence": "medium",
            "forced_split": False,
        }],
    }


class FakeLLM:
    def __init__(self, patch):
        self.patch = patch
        self.calls = 0

    async def chat(self, *_args, **_kwargs):
        self.calls += 1
        if isinstance(self.patch, Exception):
            raise self.patch
        return json.dumps(self.patch)


def run(data, llm, canceled=lambda: False):
    return asyncio.run(repair_analysis_validation(data, "△阿澈放下杯子。", llm,
        lambda d: _repair_analysis_voice_scopes(d["assets"]), lambda *_: None, canceled))


def test_unknown_reference_is_repaired_without_rewriting_episode():
    data = candidate()
    data["assets"].append({"id": "P01", "type": "prop", "name": "遥控器", "status": "none"})
    before = copy.deepcopy(data)
    assert partition_analysis_validation_errors(preproduction_errors(data))[0]
    llm = FakeLLM({"segment_updates": [{"id": "S01", "changes": {"asset_ids": ["C01", "P01"]}}]})
    result, history = run(data, llm)
    assert not partition_analysis_validation_errors(preproduction_errors(result, "△阿澈放下杯子。"))[0]
    assert data == before
    assert result["segments"][0]["original_script_text"] == before["segments"][0]["original_script_text"]
    assert result["segments"][0]["duration"] == 6
    assert history[0]["accepted"] and llm.calls == 1


def test_local_normalization_closes_new_state_conflict_after_model_patch():
    data = candidate()
    data["assets"] += [
        {
            "id": "C01_race", "type": "character", "name": "阿澈 赛车服状态",
            "state_variant": True, "base_asset_id": "C01", "state_name": "赛车服",
            "state_changes": "换成赛车服", "status": "none",
        },
        {"id": "P01", "type": "prop", "name": "遥控器", "status": "none"},
    ]
    data["segments"][0]["asset_ids"] = ["C01_race", "PROP_REMOTE"]
    llm = FakeLLM({
        "segment_updates": [{
            "id": "S01",
            "changes": {"asset_ids": ["C01", "C01_race", "P01"]},
        }]
    })

    def normalize(payload):
        _repair_analysis_voice_scopes(payload["assets"])
        _normalize_segment_state_asset_refs(payload["assets"], payload["segments"])

    result, history = asyncio.run(repair_analysis_validation(
        data, "△阿澈放下杯子。", llm, normalize, lambda *_: None, lambda: False
    ))

    assert result["segments"][0]["asset_ids"] == ["C01_race", "P01"]
    assert history[0]["accepted"] is True
    assert llm.calls == 1
    assert not partition_analysis_validation_errors(preproduction_errors(result, "△阿澈放下杯子。"))[0]


@pytest.mark.parametrize("patch", [
    {"segment_updates": [{"id": "S01", "changes": {"original_script_text": "删除原文"}}]},
    {"segment_updates": [{"id": "S01", "changes": {"asset_ids": []}}]},
    {"assets": []},
    {"segment_updates": [{"id": "S01", "changes": {"asset_ids": ["C01", "invented"]}}]},
    RuntimeError("provider unavailable"),
])
def test_bad_repairs_are_bounded_and_preserve_candidate(patch):
    data = candidate();before = copy.deepcopy(data);llm = FakeLLM(patch)
    result, history = run(data, llm)
    assert result == before and len(history) == 2 and llm.calls == 2
    assert all(not r["accepted"] for r in history)


def test_local_unique_voice_binding_and_explicit_global_need_no_model_request():
    data = candidate();data["segments"][0]["asset_ids"] = ["C01", "V01", "V02"]
    data["assets"] += [
        {"id": "V01", "name": "阿澈 音色", "type": "sound", "status": "none", "character_asset_id": ""},
        {"id": "V02", "name": "背景人群混声", "type": "sound", "status": "none", "notes": "全局背景人群混合音色，用于围观", "character_asset_id": ""},
    ]
    llm = FakeLLM(RuntimeError("must not call"));result, history = run(data, llm)
    assert result["assets"][1]["character_asset_id"] == "C01"
    assert result["assets"][2]["voice_scope"] == "global"
    assert not history and llm.calls == 0
    assert not partition_analysis_validation_errors(preproduction_errors(result))[0]


def test_cancel_before_repair_does_not_call_model():
    llm = FakeLLM({});_, history = run(candidate(), llm, lambda: True)
    assert not history and llm.calls == 0


def test_ordinary_voice_cannot_be_marked_global_to_hide_missing_owner():
    data = candidate();data["assets"].append({"id": "V01", "type": "sound", "name": "陌生人 音色"})
    with pytest.raises(ValueError, match="普通角色"):
        _apply_metadata_patch(data, {"asset_updates": [{"id": "V01", "changes": {"voice_scope": "global"}}]}, ["V01 角色音色资产缺少 character_asset_id"])


@pytest.mark.parametrize("valid_patch", [True, False])
def test_analysis_job_automatically_saves_repaired_metadata(tmp_path, monkeypatch, valid_patch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.app.models import Base, Project, Document, Job
    from backend.app.routers import ai
    engine = create_engine(f"sqlite:///{tmp_path / 'repair.db'}")
    Base.metadata.create_all(engine);Session = sessionmaker(bind=engine)
    source = "△阿澈放下杯子。"
    data = candidate()
    data["assets"].append({"id": "P01", "type": "prop", "name": "遥控器", "status": "none"})
    with Session() as db:
        db.add(Project(id="p", name="自动修复", script_text=source, target_model="Seedance 2.0"))
        db.add(Document(project_id="p", kind="episode", data='{"assets":[],"segments":[]}'))
        db.add(Job(id="j", project_id="p", kind="analyze", status="running"));db.commit()

    class WorkflowLLM:
        async def chat(self, messages, **kwargs):
            if "元数据校验修复器" in messages[0]["content"]:
                return json.dumps({"segment_updates": [{"id": "S01", "changes": {"asset_ids": ["C01", "P01"] if valid_patch else []}}]})
            return json.dumps({"overview": "剧本剧情摘要", "assets": data["assets"], "segments": data["segments"]})

    async def overview(*_args):
        return "电影导演策略" * 40

    monkeypatch.setattr("backend.app.database.SessionLocal", Session)
    monkeypatch.setattr(ai, "llm_client", WorkflowLLM())
    monkeypatch.setattr(ai, "_generate_director_overview_draft", overview)
    monkeypatch.setattr(ai, "save_assets_to_series_library", lambda *_: None)
    asyncio.run(ai._run_analysis("p", "j", source))
    with Session() as db:
        job = db.query(Job).filter_by(id="j").one()
        receipt = json.loads(job.result)
        if not valid_patch:
            assert job.status == "failed"
            assert len(receipt["repair_history"]) == 2
            assert receipt["candidate"]["segments"][0]["asset_ids"] == ["C01", "PROP_REMOTE"]
            doc = db.query(Document).filter_by(project_id="p", kind="episode").one()
            assert json.loads(doc.data) == {"assets": [], "segments": []}
            assert doc.version == 1
            return
        assert job.status == "success", job.error
        assert receipt["repair_history"][0]["accepted"]
        saved = json.loads(db.query(Document).filter_by(project_id="p", kind="episode").one().data)
        assert saved["segments"][0]["asset_ids"] == ["C01", "P01"]
        assert saved["segments"][0]["original_script_text"] == source
        assert not partition_analysis_validation_errors(preproduction_errors(saved, source))[0]
