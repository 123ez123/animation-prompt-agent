"""美术定调路由：为每个场景生成一张「剧照 + 底部色卡」的光照/色彩母版参考图。

可选步骤：不存在定调图时，视频提示词与 Seedance 均按原流程走，本路由不参与。
图生图复用 Runninghub 的 generate_image_to_image（与无限画布 _render_image 同一路径）。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import threading
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..models import Document, Job, Project
from ..routers.ai import _asset_to_data_uri
from ..routers.settings import load_art_direction_skill
from ..services.ai_clients import image_gen_client, llm_client
from ..services.operation_logs import add_operation_log

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/projects/{pid}/art-direction", tags=["art-direction"])

# ── 并发安全：每个 project 一把美术定调写入锁 ──
_art_direction_locks: dict[str, threading.Lock] = {}
_art_direction_locks_guard = threading.Lock()

# 参与定调图参考的资产类型（场景 + 角色 + 道具/载具；声音不参与）
_REF_ASSET_TYPES = {"location", "character", "prop", "vehicle"}

# 生成图时固定追加的要求：剧照 + 底部色卡一次生成，不做后期合成。
_ART_ANCHOR_SUFFIX = """\
生成一张 16:9 剧照式美术定调图：画面为该场景的环境与主要角色同框（如同电影剧照），人物自然融入环境。\
画面底部压一条横向配色色卡（5 个纯色块，无文字、无渐变），用于固定本场景的主色调与光影基调。\
整体是光照/色彩/氛围母版参考，不是具体分镜构图，不画机位/景别标注。"""

_DEFAULT_ART_PROMPT = "电影级剧照定场：统一的光影氛围、明确的冷暖对比与主色调，人物自然融入环境，画面层次分明、空气感与质感清晰。"


def _get_art_direction_lock(pid: str) -> threading.Lock:
    with _art_direction_locks_guard:
        if pid not in _art_direction_locks:
            _art_direction_locks[pid] = threading.Lock()
        return _art_direction_locks[pid]


def _scene_slug(scene: str) -> str:
    """把场景名转成安全文件名片段（保留中文，去掉其它特殊字符）。"""
    s = re.sub(r"[^0-9A-Za-z一-鿿]+", "", scene or "")
    if not s:
        s = hashlib.md5((scene or "").encode("utf-8")).hexdigest()[:8]
    return s[:40]


def _scene_assets(scene: str, segments: list[dict], assets: list[dict]) -> list[dict]:
    """收集某场景各段关联的可视资产（有本地参考图的）。"""
    asset_ids: list[str] = []
    seen: set[str] = set()
    for seg in segments:
        if seg.get("scene") != scene:
            continue
        for aid in seg.get("asset_ids", []) or []:
            if aid not in seen:
                seen.add(aid)
                asset_ids.append(aid)
    asset_map = {a.get("id", ""): a for a in assets}
    return [
        asset_map[aid]
        for aid in asset_ids
        if aid in asset_map
        and asset_map[aid].get("type") in _REF_ASSET_TYPES
        and str(asset_map[aid].get("path", "")).startswith("/files/")
    ]


def _project_art_direction_skill_id(db: Session, pid: str) -> str:
    """读取项目选中的美术指导 Skill；旧项目没有记录时用默认写法。"""
    doc = db.query(Document).filter_by(project_id=pid, kind="art_direction_skill").first()
    if not doc:
        return "default"
    try:
        skill_id = str(json.loads(doc.data).get("skill_id", "default"))
    except (json.JSONDecodeError, AttributeError):
        return "default"
    return skill_id or "default"


async def _draft_art_prompt(scene: str, segments: list[dict], assets: list[dict], skill_id: str = "default") -> str:
    """LLM 美术指导读剧本 + 资产，起草该场景的光/色/氛围定调提示词。失败回退默认模板。"""
    scene_segs = [s for s in segments if s.get("scene") == scene]
    asset_lines = []
    for a in assets:
        name = a.get("name", a.get("id", "?"))
        notes = a.get("notes", "")
        line = f"- {a.get('type', 'asset')}「{name}」"
        if notes:
            line += f"：{notes}"
        asset_lines.append(line)

    script_snippet = "\n".join(
        f"- {s.get('segment_id', '')}: {s.get('original_script_text', '')[:200]}"
        for s in scene_segs
    )

    system = load_art_direction_skill(skill_id)
    user = (
        f"场景：{scene}\n\n"
        f"该场景剧本片段：\n{script_snippet or '（无）'}\n\n"
        f"该场景关联资产：\n" + ("\n".join(asset_lines) if asset_lines else "（无）") +
        "\n\n请给出该场景的美术定调提示词。"
    )
    try:
        reply = await llm_client.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            max_tokens=800,
            reasoning_effort="low",
        )
        reply = (reply or "").strip()
        if reply:
            return reply
    except Exception as e:
        logger.warning("美术定调 LLM 起草失败，回退默认模板: %s", e)
    return _DEFAULT_ART_PROMPT


@router.post("/generate")
async def generate_anchor(pid: str, body: dict, db: Session = Depends(get_db)):
    """提交某场景的定调图生成任务（Job 化）。"""
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")

    scene = str(body.get("scene") or "").strip()
    if not scene:
        raise HTTPException(400, "请提供场景名 scene")

    ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not ep_doc:
        raise HTTPException(400, "请先完成剧本分析")

    prompt = str(body.get("prompt") or "").strip() or None

    job = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="art_direction_image", status="running")
    db.add(job)
    add_operation_log(
        db,
        project_id=pid,
        action="art_direction.submit",
        status="running",
        message=f"提交美术定调图生成：{scene}",
        detail={"job_id": job.id, "scene": scene},
    )

    # 立即把该场景 anchor 标记为「生成中」并记录 job_id，前端切页/刷新回来可据此恢复轮询（状态不丢）
    lock = _get_art_direction_lock(pid)
    with lock:
        ad_doc = db.query(Document).filter_by(project_id=pid, kind="art_direction").first()
        data = json.loads(ad_doc.data) if ad_doc else {}
        anchors = data.get("anchors") if isinstance(data.get("anchors"), dict) else {}
        prev = anchors.get(scene, {}) if isinstance(anchors.get(scene), dict) else {}
        anchors[scene] = {
            "scene": scene,
            "prompt": prompt or prev.get("prompt", ""),
            "image_path": prev.get("image_path", ""),
            "status": "generating",
            "render_job_id": job.id,
            "error": "",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        data["anchors"] = anchors
        if ad_doc:
            ad_doc.data = json.dumps(data, ensure_ascii=False)
            ad_doc.version = ad_doc.version + 1
        else:
            db.add(Document(project_id=pid, kind="art_direction",
                            data=json.dumps(data, ensure_ascii=False), version=1))
    db.commit()

    asyncio.create_task(_run_art_direction_generate(pid, job.id, scene, prompt))
    return {"job_id": job.id}


async def _run_art_direction_generate(pid: str, job_id: str, scene: str, prompt: str | None):
    """后台生成定调图：读剧本资产 → (可选)LLM 起草定调提示词 → 图生图 → 落盘 → 写回文档。"""
    db = SessionLocal()
    try:
        ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if not ep_doc:
            raise RuntimeError("项目缺少剧本分析数据")
        episode_data = json.loads(ep_doc.data)
        segments = episode_data.get("segments", [])
        assets = episode_data.get("assets", [])

        ref_assets = _scene_assets(scene, segments, assets)
        ref_uris = [u for u in (_asset_to_data_uri(pid, a) for a in ref_assets) if u]

        # 定调提示词：用户手写 > LLM 起草 > 默认模板；起草用项目选中的美术指导 Skill。
        skill_id = _project_art_direction_skill_id(db, pid)
        draft = prompt or await _draft_art_prompt(scene, segments, assets, skill_id)
        image_prompt = f"{draft.strip()}\n\n{_ART_ANCHOR_SUFFIX}"

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({
                "stage": "generating", "scene": scene,
                "mode": "image-to-image" if ref_uris else "text-to-image",
                "ref_count": len(ref_uris), "prompt_len": len(image_prompt),
            }, ensure_ascii=False)
        db.commit()

        if ref_uris:
            result = await image_gen_client.generate_image_to_image(
                prompt=image_prompt,
                image_urls=ref_uris,
                aspect_ratio="16:9",
                resolution="2k",
            )
        else:
            result = await image_gen_client.generate_image(
                prompt=image_prompt,
                aspect_ratio="16:9",
                resolution="2k",
            )

        status = result.get("status", "")
        if status != "SUCCESS":
            raise RuntimeError(f"图生图任务未成功：{json.dumps(result, ensure_ascii=False)[:300]}")
        urls = [r.get("url") for r in result.get("results", []) if r.get("url")]
        if not urls:
            raise RuntimeError("图生图未返回图片 URL")

        from ..services.storage_backend import get_storage
        storage = get_storage()
        relative_url = f"art_direction/{_scene_slug(scene)}-{job_id}.jpg"
        image_path = await storage.save_from_url(pid, relative_url, urls[0])

        # 写回 art_direction 文档（project 级锁内读-改-写）
        lock = _get_art_direction_lock(pid)
        with lock:
            ad_doc = db.query(Document).filter_by(project_id=pid, kind="art_direction").first()
            data = json.loads(ad_doc.data) if ad_doc else {}
            anchors = data.get("anchors") if isinstance(data.get("anchors"), dict) else {}
            anchors[scene] = {
                "scene": scene,
                "prompt": draft.strip(),
                "image_path": image_path,
                "status": "ready",
                "render_job_id": "",
                "error": "",
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
            data["anchors"] = anchors
            if ad_doc:
                ad_doc.data = json.dumps(data, ensure_ascii=False)
                ad_doc.version = ad_doc.version + 1
            else:
                db.add(Document(project_id=pid, kind="art_direction",
                                data=json.dumps(data, ensure_ascii=False), version=1))

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({
                "stage": "done", "scene": scene, "image_path": image_path,
            }, ensure_ascii=False)
        add_operation_log(
            db,
            project_id=pid,
            action="art_direction.complete",
            message=f"美术定调图生成完成：{scene}",
            detail={"job_id": job_id, "scene": scene, "image_path": image_path},
        )
        db.commit()
    except Exception as e:
        try:
            # 把失败状态写回 anchor，便于前端展示原因
            lock = _get_art_direction_lock(pid)
            with lock:
                ad_doc = db.query(Document).filter_by(project_id=pid, kind="art_direction").first()
                data = json.loads(ad_doc.data) if ad_doc else {}
                anchors = data.get("anchors") if isinstance(data.get("anchors"), dict) else {}
                anchors[scene] = {
                    "scene": scene,
                    "prompt": prompt or anchors.get(scene, {}).get("prompt", ""),
                    "image_path": anchors.get(scene, {}).get("image_path", ""),
                    "status": "failed",
                    "render_job_id": "",
                    "error": str(e)[:300],
                    "updated_at": datetime.now().isoformat(timespec="seconds"),
                }
                data["anchors"] = anchors
                if ad_doc:
                    ad_doc.data = json.dumps(data, ensure_ascii=False)
                    ad_doc.version = ad_doc.version + 1
                else:
                    db.add(Document(project_id=pid, kind="art_direction",
                                    data=json.dumps(data, ensure_ascii=False), version=1))
            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                job.status = "failed"
                job.error = str(e)
                job.result = json.dumps({"stage": "error", "error": str(e)[:300]}, ensure_ascii=False)
            add_operation_log(
                db,
                project_id=pid,
                action="art_direction.failed",
                status="failed",
                message=f"美术定调图生成失败：{scene}",
                detail={"job_id": job_id, "error": str(e)[:300]},
            )
            db.commit()
        except Exception:
            pass
    finally:
        db.close()
