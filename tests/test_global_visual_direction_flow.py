import asyncio
import json

import pytest
import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.models import Base, Document, Job, Project
from backend.app.routers import global_visual_direction as gvd
from backend.app.routers.art_direction import _draft_art_prompt
from backend.app.routers.assets import _generate_asset_image_now
from backend.app.services.project_context import get_project_visual_style
from backend.app.services.provenance import stable_fingerprint


PROJECT_STYLE_MARKER = "PROJECT_CANONICAL_STYLE_7F3A：二维矢量动画，青绿色轮廓光"


class FakeLLM:
    def __init__(self):
        self.calls = []

    async def chat(self, messages, **kwargs):
        self.calls.append(messages)
        if "visual_bible" in messages[0]["content"]:
            return json.dumps({
                "visual_bible": {key: f"{key} 的专业视觉规则，保持统一且可执行" for key in gvd.VISUAL_BIBLE_FIELDS},
                "cards": {item["id"]: f"{item['title']}初稿，统一光影、材质、色彩、空气感与禁止事项" for item in gvd.DEFAULT_CARDS},
            }, ensure_ascii=False)
        return "客户修改后的电影级统一风格，保持原有世界观、柔和材质、清晰轮廓、综合色彩科学、空气透视、主体背景分离与儿童友好的画面可读性。"


class FakeImageClient:
    def __init__(self):
        self.calls = []

    async def generate_image(self, **kwargs):
        self.calls.append(("text", kwargs))
        return {"status": "SUCCESS", "results": [{"url": "https://fake.test/generated.jpg"}]}

    async def generate_image_to_image(self, **kwargs):
        self.calls.append(("image", kwargs))
        callback = kwargs.get("on_task_submitted")
        if callback:
            callback("fake-provider-task")
        return {"status": "SUCCESS", "results": [{"url": "https://fake.test/generated.jpg"}]}


class FakeStorage:
    async def save(self, project_id, relative_path, content):
        return f"/files/{project_id}/{relative_path}"

    async def save_from_url(self, project_id, relative_path, source_url):
        return f"/files/{project_id}/{relative_path}"


class FlakyStorage(FakeStorage):
    def __init__(self):
        self.calls = 0

    async def save_from_url(self, project_id, relative_path, source_url):
        self.calls += 1
        if self.calls < 3:
            raise httpx.ConnectError("temporary download failure")
        return await super().save_from_url(project_id, relative_path, source_url)


def test_visual_context_for_long_script_covers_beginning_middle_and_end():
    segments = [
        {
            "order": index,
            "segment_id": f"S{index:03d}",
            "scene": f"场景{index:03d}",
            "beat_goal": f"视觉节点{index:03d}-" + ("细节" * 80),
            "starting_state": "开始",
            "ending_beat": "结束",
        }
        for index in range(120)
    ]
    context = gvd._visual_development_context({"episode": {}, "segments": segments, "assets": []})
    assert "S000" in context["visual_beats"]
    assert any(f"S{index:03d}" in context["visual_beats"] for index in range(45, 75))
    assert "S119" in context["visual_beats"]
    assert "覆盖首中尾" in context["visual_beats"]


@pytest.mark.anyio
async def test_full_global_visual_to_asset_flow(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'flow.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    pid = "p_flow"
    db.add(Project(id=pid, owner_id="", name="链路测试项目", visual_style=PROJECT_STYLE_MARKER))
    overview = "已确认的完整导演总阐述，明确少儿动画受众、情绪弧、摄影气质与高潮策略。"
    db.add(Document(project_id=pid, kind="episode", version=1, data=json.dumps({
        "episode": {
            "visual_style": "STALE_EPISODE_STYLE_MUST_NOT_BE_USED",
            "summary": "主角进入森林，经历危险后完成成长并安全回家。",
            "director_overview": overview,
            "director_overview_status": "confirmed",
            "director_overview_confirmed_hash": stable_fingerprint({"text": overview}),
        },
        "segments": [{
            "segment_id": "S1", "scene": "森林", "original_script_text": "角色走进清晨森林。", "asset_ids": ["C01"],
            "director_description": "CANONICAL_DIRECTOR_MARKER",
            "director_fields": {"camera_must_show": "低机位缓慢推进"},
            "director_statement": "STALE_DIRECTOR_MARKER",
        }],
        "assets": [{"id": "C01", "type": "character", "name": "主角", "notes": "少年探险家", "gen_prompt": "", "status": "pending", "path": "", "versions": []}],
    }, ensure_ascii=False)))
    db.commit()
    assert get_project_visual_style(db, pid) == PROJECT_STYLE_MARKER

    fake_images = FakeImageClient()
    fake_storage = FakeStorage()
    fake_llm = FakeLLM()
    monkeypatch.setattr(gvd, "llm_client", fake_llm)
    monkeypatch.setattr(gvd, "image_gen_client", fake_images)
    monkeypatch.setattr(gvd, "SessionLocal", Session)
    monkeypatch.setattr("backend.app.services.storage_backend.get_storage", lambda: fake_storage)

    # 1. AI 根据剧本起草五张全局视觉提示词。
    drafted = await gvd._draft_prompts_now(pid, db)
    assert len(drafted["data"]["cards"]) == 5
    assert all(card["prompt_versions"] for card in drafted["data"]["cards"])
    assert set(drafted["data"]["visual_bible"]) == set(gvd.VISUAL_BIBLE_FIELDS)
    assert drafted["data"]["source_provenance"]["director_overview_hash"]
    global_visual_input = fake_llm.calls[-1][1]["content"]
    assert PROJECT_STYLE_MARKER in global_visual_input
    assert "STALE_EPISODE_STYLE_MUST_NOT_BE_USED" not in global_visual_input
    assert overview in global_visual_input
    assert "CANONICAL_DIRECTOR_MARKER" not in global_visual_input
    assert "STALE_DIRECTOR_MARKER" not in global_visual_input
    selected_skill = gvd.select_visual_skill(pid, {"skill_id": "cinematic-stylized-3d"}, db)
    assert selected_skill["data"]["visual_skill_id"] == "cinematic-stylized-3d"

    # 2. 客户意见生成新版提示词并保留历史。
    rewritten = await gvd.rewrite_prompt(pid, {
        "card_id": "master", "prompt": "全片主视觉初稿", "feedback": "更明快，但不要幼稚",
    }, db)
    assert rewritten["job_id"]
    for _ in range(20):
        await asyncio.sleep(0.01)
        db.expire_all()
        rewrite_job = db.query(Job).filter_by(id=rewritten["job_id"]).first()
        if rewrite_job and rewrite_job.status == "success":
            break
    _, rewritten_state = gvd._read(db, pid)
    master = gvd._card(rewritten_state, "master")
    assert master["prompt"].startswith("客户修改后的电影级统一风格")
    assert len(master["prompt_versions"]) == 2

    # 3. 五张卡分别生成候选图；生成完成后不会自动成为最终版本。
    version_ids = {}
    for index, card in enumerate(gvd.DEFAULT_CARDS):
        job_id = f"job_flow_global_{index}"
        db.add(Job(id=job_id, project_id=pid, kind="global_visual_direction_image", status="running"))
        db.commit()
        await gvd._run_generate(pid, job_id, card["id"], gvd._card(gvd._read(db, pid)[1], card["id"])["prompt"])
        db.expire_all()
        card_state = gvd._card(gvd._read(db, pid)[1], card["id"])
        assert card_state["final_version_id"] == ""
        version_ids[card["id"]] = card_state["versions"][-1]["id"]
        gvd.select_version(pid, {"card_id": card["id"], "version_id": version_ids[card["id"]]}, db)
    assert gvd.published_visual_direction(db, pid) is None

    # 4. 所有启用卡选择最终版本后发布冻结快照。
    published = gvd.publish(pid, db)
    assert published["data"]["published_revision"] == 1
    snapshot = gvd.published_visual_direction(db, pid)
    assert snapshot["cards"][0]["version_id"] == version_ids["master"]
    assert snapshot["visual_skill_id"] == "cinematic-stylized-3d"
    assert snapshot["visual_skill"]
    assert snapshot["visual_bible"]["master_palette"]

    # 场景美术起草必须读发布版全局定调，但只负责场景光色执行。
    monkeypatch.setattr("backend.app.routers.art_direction.llm_client", fake_llm)
    await _draft_art_prompt(
        "森林",
        [{"scene": "森林", "segment_id": "S1", "original_script_text": "清晨森林"}],
        [],
        "default",
        snapshot,
        get_project_visual_style(db, pid),
    )
    art_user_prompt = fake_llm.calls[-1][1]["content"]
    assert "已发布的全局视觉定调" in art_user_prompt
    assert "客户修改后的电影级统一风格" in art_user_prompt
    assert "请只给出该场景的光位" in art_user_prompt
    assert PROJECT_STYLE_MARKER in art_user_prompt

    # 5. 新客户意见只形成草稿，下游继续读取第 1 版发布快照。
    second_rewrite = await gvd.rewrite_prompt(pid, {
        "card_id": "master", "prompt": master["prompt"], "feedback": "再做一个冷色备选",
    }, db)
    assert second_rewrite["job_id"]
    assert gvd.published_visual_direction(db, pid) == snapshot

    # 删除当前最终候选时清空草稿选择，但不会改动已经冻结的发布快照。
    deleted = gvd.delete_version(pid, {"card_id": "master", "version_id": version_ids["master"]}, db)
    deleted_master = gvd._card(deleted["data"], "master")
    assert deleted_master["versions"] == []
    assert deleted_master["final_version_id"] == ""
    assert gvd.published_visual_direction(db, pid) == snapshot

    # 6. 资产生成继承发布视觉规范文本，但不把定调图当身份参考图。
    monkeypatch.setattr("backend.app.services.ai_clients.image_gen_client", fake_images)
    monkeypatch.setattr("backend.app.routers.ai._asset_to_data_uri", lambda project_id, asset: "data:image/jpeg;base64,ZmFrZQ==" if asset.get("path") else None)
    await _generate_asset_image_now(pid, "C01", {"prompt": "角色三视图"}, db)
    asset_call = fake_images.calls[-1]
    assert asset_call[0] == "text"
    assert "已发布的全局视觉母版约束" in asset_call[1]["prompt"]
    assert "客户修改后的电影级统一风格" in asset_call[1]["prompt"]
    assert PROJECT_STYLE_MARKER in asset_call[1]["prompt"]
    assert "STALE_EPISODE_STYLE_MUST_NOT_BE_USED" not in asset_call[1]["prompt"]


@pytest.mark.anyio
async def test_global_visual_image_retries_download_and_persists_runninghub_task(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'retry.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    pid, job_id = "p_retry", "job_retry"
    db.add(Project(id=pid, owner_id="", name="重试项目", visual_style="3D动画"))
    db.add(Document(project_id=pid, kind="global_visual_direction", version=1, data=json.dumps({
        "cards": [{"id": "master", "title": "主视觉", "prompt": "初稿", "prompt_versions": [], "versions": []}],
    }, ensure_ascii=False)))
    db.add(Job(id=job_id, project_id=pid, kind="global_visual_direction_image", status="running"))
    db.commit()

    class TaskImageClient(FakeImageClient):
        async def generate_image(self, **kwargs):
            kwargs["on_task_submitted"]("rh_task_123")
            return {"task_id": "rh_task_123", "status": "SUCCESS", "results": [{"url": "https://fake.test/generated.jpg"}]}

    storage = FlakyStorage()
    monkeypatch.setattr(gvd, "image_gen_client", TaskImageClient())
    monkeypatch.setattr(gvd, "SessionLocal", Session)
    monkeypatch.setattr("backend.app.services.storage_backend.get_storage", lambda: storage)
    original_sleep = asyncio.sleep
    monkeypatch.setattr(gvd.asyncio, "sleep", lambda _seconds: original_sleep(0))

    await gvd._run_generate(pid, job_id, "master", "修改后提示词")
    db.expire_all()
    job = db.query(Job).filter_by(id=job_id).first()
    assert job.status == "success"
    assert job.runninghub_task_id == "rh_task_123"
    assert storage.calls == 3
