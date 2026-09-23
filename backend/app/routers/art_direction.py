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
from io import BytesIO
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from PIL import Image
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..models import Document, Job, Project
from ..routers.ai import _asset_to_data_uri
from ..routers.settings import DEFAULT_ART_DIRECTION_SKILL_ID, load_art_direction_skill
from ..services.ai_clients import image_gen_client, llm_client
from ..services.operation_logs import add_operation_log
from ..services.project_context import get_project_visual_style
from ..services.job_submission import find_active_duplicate, find_active_target, request_fingerprint, stamp_submission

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

_MAX_UPLOAD_BYTES = 30 * 1024 * 1024
_ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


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


def _anchor_versions(anchor: dict) -> list[dict]:
    """Normalize legacy anchors and keep only versions with an actual image."""
    versions = [v for v in (anchor.get("versions") or []) if isinstance(v, dict) and v.get("image_path")]
    if not versions and anchor.get("image_path"):
        versions = [{
            "id": anchor.get("final_version_id") or "legacy",
            "image_path": anchor["image_path"],
            "source": "ai",
            "created_at": anchor.get("updated_at", ""),
            "prompt": anchor.get("prompt", ""),
        }]
    return versions


def _apply_final_version(anchor: dict, versions: list[dict], final_version_id: str | None = None) -> dict:
    """Mirror the selected final version to image_path for all existing consumers."""
    selected = next((v for v in versions if v.get("id") == final_version_id), None)
    if not selected and versions:
        selected = versions[-1]
    result = {**anchor, "versions": versions}
    if selected:
        result["final_version_id"] = selected["id"]
        result["image_path"] = selected["image_path"]
        result["status"] = "ready"
    else:
        result["final_version_id"] = ""
        result["image_path"] = ""
        result["status"] = ""
    return result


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
        return DEFAULT_ART_DIRECTION_SKILL_ID
    try:
        skill_id = str(json.loads(doc.data).get("skill_id", DEFAULT_ART_DIRECTION_SKILL_ID))
    except (json.JSONDecodeError, AttributeError):
        return DEFAULT_ART_DIRECTION_SKILL_ID
    return skill_id if skill_id and skill_id != "default" else DEFAULT_ART_DIRECTION_SKILL_ID


@router.post("/upload")
async def upload_anchor_version(
    pid: str,
    scene: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """Upload a manual art-direction image as a new version and select it as final."""
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    scene = str(scene or "").strip()
    if not scene:
        raise HTTPException(400, "请提供场景名称 scene")

    content = await file.read()
    if not content:
        raise HTTPException(400, "上传文件为空")
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(413, "图片不能超过 30MB")
    suffix = Path(file.filename or "anchor.png").suffix.lower() or ".png"
    if suffix not in _ALLOWED_IMAGE_EXTENSIONS:
        raise HTTPException(400, "仅支持 JPG、PNG、WEBP 或 GIF 图片")
    try:
        Image.open(BytesIO(content)).verify()
    except Exception:
        raise HTTPException(400, "上传内容不是有效图片")

    version_id = f"upload-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    relative_url = f"art_direction/{_scene_slug(scene)}-{version_id}{suffix}"
    from ..services.storage_backend import get_storage
    image_path = await get_storage().save(pid, relative_url, content)

    lock = _get_art_direction_lock(pid)
    with lock:
        ad_doc = db.query(Document).filter_by(project_id=pid, kind="art_direction").first()
        data = json.loads(ad_doc.data) if ad_doc else {}
        anchors = data.get("anchors") if isinstance(data.get("anchors"), dict) else {}
        previous = anchors.get(scene, {}) if isinstance(anchors.get(scene), dict) else {}
        versions = _anchor_versions(previous)
        versions.append({
            "id": version_id,
            "image_path": image_path,
            "source": "upload",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "filename": file.filename or "定调图",
        })
        anchors[scene] = _apply_final_version({
            **previous,
            "scene": scene,
            "render_job_id": "",
            "error": "",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }, versions, version_id)
        data["anchors"] = anchors
        if ad_doc:
            ad_doc.data = json.dumps(data, ensure_ascii=False)
            ad_doc.version += 1
        else:
            ad_doc = Document(project_id=pid, kind="art_direction", data=json.dumps(data, ensure_ascii=False), version=1)
            db.add(ad_doc)
        db.commit()

    add_operation_log(db, project_id=pid, action="art_direction.upload", message=f"上传美术定调版本：{scene}", detail={"scene": scene, "version_id": version_id})
    db.commit()
    return {"ok": True, "anchor": anchors[scene], "version": ad_doc.version}


@router.post("/select-version")
def select_anchor_version(pid: str, body: dict, db: Session = Depends(get_db)):
    """Make one saved art-direction version the sole final image used downstream."""
    scene = str(body.get("scene") or "").strip()
    version_id = str(body.get("version_id") or "").strip()
    if not scene or not version_id:
        raise HTTPException(400, "需要 scene 和 version_id")
    lock = _get_art_direction_lock(pid)
    with lock:
        ad_doc = db.query(Document).filter_by(project_id=pid, kind="art_direction").first()
        if not ad_doc:
            raise HTTPException(404, "尚无美术定调数据")
        data = json.loads(ad_doc.data)
        anchors = data.get("anchors") if isinstance(data.get("anchors"), dict) else {}
        anchor = anchors.get(scene)
        if not isinstance(anchor, dict):
            raise HTTPException(404, "场景定调图不存在")
        versions = _anchor_versions(anchor)
        if not any(v.get("id") == version_id for v in versions):
            raise HTTPException(404, "指定版本不存在")
        anchors[scene] = _apply_final_version({
            **anchor,
            "scene": scene,
            "render_job_id": "",
            "error": "",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }, versions, version_id)
        data["anchors"] = anchors
        ad_doc.data = json.dumps(data, ensure_ascii=False)
        ad_doc.version += 1
        db.commit()
    return {"ok": True, "anchor": anchors[scene], "version": ad_doc.version}


@router.delete("/version")
def delete_anchor_version(pid: str, body: dict, db: Session = Depends(get_db)):
    scene = str(body.get("scene") or "").strip()
    version_id = str(body.get("version_id") or "").strip()
    if not scene or not version_id:
        raise HTTPException(400, "需要 scene 和 version_id")
    lock = _get_art_direction_lock(pid)
    with lock:
        ad_doc = db.query(Document).filter_by(project_id=pid, kind="art_direction").first()
        if not ad_doc:
            raise HTTPException(404, "尚无美术定调数据")
        data = json.loads(ad_doc.data)
        anchors = data.get("anchors") if isinstance(data.get("anchors"), dict) else {}
        anchor = anchors.get(scene)
        if not isinstance(anchor, dict):
            raise HTTPException(404, "场景定调卡片不存在")
        versions = _anchor_versions(anchor)
        if not any(str(item.get("id")) == version_id for item in versions):
            raise HTTPException(404, "指定版本不存在")
        remaining = [item for item in versions if str(item.get("id")) != version_id]
        anchors[scene] = _apply_final_version({**anchor, "updated_at": datetime.now().isoformat(timespec="seconds")}, remaining, anchor.get("final_version_id"))
        data["anchors"] = anchors
        ad_doc.data = json.dumps(data, ensure_ascii=False)
        ad_doc.version += 1
        add_operation_log(db, project_id=pid, action="art_direction.version.delete", message=f"删除美术定调版本：{scene}", detail={"scene": scene, "version_id": version_id, "fallback_version_id": anchors[scene].get("final_version_id", "")})
        db.commit()
    return {"ok": True, "anchor": anchors[scene], "version": ad_doc.version}


@router.delete("/card")
def delete_anchor_card(pid: str, body: dict, db: Session = Depends(get_db)):
    scene = str(body.get("scene") or "").strip()
    if not scene:
        raise HTTPException(400, "需要 scene")
    lock = _get_art_direction_lock(pid)
    with lock:
        ad_doc = db.query(Document).filter_by(project_id=pid, kind="art_direction").first()
        if not ad_doc:
            raise HTTPException(404, "尚无美术定调数据")
        data = json.loads(ad_doc.data)
        anchors = data.get("anchors") if isinstance(data.get("anchors"), dict) else {}
        existing = anchors.get(scene)
        if isinstance(existing, dict) and existing.get("status") == "generating":
            raise HTTPException(409, "该场景正在生成定调图，请生成完成后再删除")
        if scene not in anchors and scene in (data.get("deleted_scenes") or []):
            raise HTTPException(404, "美术定调卡片已删除")
        anchors.pop(scene, None)
        data["anchors"] = anchors
        data["deleted_scenes"] = list(dict.fromkeys([*(data.get("deleted_scenes") or []), scene]))
        ad_doc.data = json.dumps(data, ensure_ascii=False)
        ad_doc.version = (ad_doc.version or 0) + 1
        add_operation_log(db, project_id=pid, action="art_direction.card.delete", message=f"删除美术定调卡片：{scene}", detail={"scene": scene})
        db.commit()
    return {"ok": True, "scene": scene, "version": ad_doc.version, "deleted_scenes": data["deleted_scenes"]}


async def _draft_art_prompt(scene: str, segments: list[dict], assets: list[dict], skill_id: str = DEFAULT_ART_DIRECTION_SKILL_ID, global_visual: dict | None = None, project_visual_style: str = "") -> str:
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
    global_lines = "\n".join(
        f"- {item.get('title', item.get('card_id', ''))}: {item.get('prompt', '')}"
        for item in (global_visual or {}).get("cards", [])
        if item.get("prompt")
    )
    global_bible = (global_visual or {}).get("visual_bible") if isinstance((global_visual or {}).get("visual_bible"), dict) else {}
    user = (
        f"场景：{scene}\n\n"
        f"项目视觉风格（项目级创作要求）：\n{project_visual_style or '未填写'}\n\n"
        f"该场景剧本片段：\n{script_snippet or '（无）'}\n\n"
        f"该场景关联资产：\n" + ("\n".join(asset_lines) if asset_lines else "（无）") +
        f"\n\n已发布的全局视觉圣经（必须继承）：\n{json.dumps(global_bible, ensure_ascii=False) if global_bible else '暂无'}"
        f"\n\n已发布的全局视觉定调（必须继承媒介、材质和总体色彩科学，不得重新定义全片画风）：\n{global_lines or '暂无；使用旧流程兼容模式'}"
        "\n\n请只给出该场景的光位、主色调、色温、对比度、空气感和氛围执行提示词。"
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

    fingerprint = request_fingerprint({"target": scene, "kind": "art_direction_image", "prompt": prompt or ""})
    existing = find_active_duplicate(db, pid, "art_direction_image", fingerprint, str(body.get("client_request_id") or ""))
    if existing:
        return {"job_id": existing.id, "reused": True}
    if find_active_target(db, pid, "art_direction_image", "scene", scene):
        raise HTTPException(409, "该场景已有不同参数的美术定调任务进行中")

    job = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="art_direction_image", status="running")
    stamp_submission(job, fingerprint=fingerprint, client_request_id=str(body.get("client_request_id") or ""), provider="runninghub", resume_data={"scene": scene, "prompt": prompt or ""})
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
            **_apply_final_version(prev, _anchor_versions(prev), prev.get("final_version_id")),
            "scene": scene,
            "prompt": prompt or prev.get("prompt", ""),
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


async def _run_art_direction_generate(pid: str, job_id: str, scene: str, prompt: str | None, existing_task_id: str = ""):
    """后台生成定调图：读剧本资产 → (可选)LLM 起草定调提示词 → 图生图 → 落盘 → 写回文档。"""
    db = SessionLocal()
    try:
        ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if not ep_doc:
            raise RuntimeError("项目缺少剧本分析数据")
        episode_data = json.loads(ep_doc.data)
        segments = episode_data.get("segments", [])
        assets = episode_data.get("assets", [])

        from ..routers.global_visual_direction import published_visual_direction
        global_visual = published_visual_direction(db, pid)
        global_ref_uris = [
            uri for uri in (
                _asset_to_data_uri(pid, {"path": item.get("image_path", "")})
                for item in (global_visual or {}).get("cards", [])[:2]
            ) if uri
        ]
        ref_assets = _scene_assets(scene, segments, assets)
        asset_ref_uris = [u for u in (_asset_to_data_uri(pid, a) for a in ref_assets) if u]
        ref_uris = [*global_ref_uris, *asset_ref_uris]

        # 定调提示词：用户手写 > LLM 起草 > 默认模板；起草用项目选中的美术指导 Skill。
        skill_id = _project_art_direction_skill_id(db, pid)
        project_visual_style = get_project_visual_style(db, pid)
        draft = prompt or await _draft_art_prompt(
            scene, segments, assets, skill_id, global_visual, project_visual_style
        )
        image_prompt = f"{draft.strip()}\n\n{_ART_ANCHOR_SUFFIX}"

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({
                "stage": "generating", "scene": scene,
                "mode": "image-to-image" if ref_uris else "text-to-image",
                "ref_count": len(ref_uris), "prompt_len": len(image_prompt),
            }, ensure_ascii=False)
            # The final prompt is immutable for this provider submission and
            # is required to reconcile without creating a second image task.
            job.resume_data = json.dumps({"scene": scene, "prompt": draft.strip(), "image_prompt": image_prompt, "mode": "image-to-image" if ref_uris else "text-to-image"}, ensure_ascii=False)
        db.commit()

        def _record_runninghub_task(task_id: str) -> None:
            current = db.query(Job).filter_by(id=job_id).first()
            if not current or not task_id:
                return
            current.runninghub_task_id = task_id
            try:
                state = json.loads(current.result or "{}")
            except (TypeError, json.JSONDecodeError):
                state = {}
            state.update({"stage": "polling", "provider_task_id": task_id, "scene": scene})
            current.result = json.dumps(state, ensure_ascii=False)
            db.commit()

        if ref_uris:
            result = await image_gen_client.generate_image_to_image(
                prompt=image_prompt,
                image_urls=ref_uris,
                aspect_ratio="16:9",
                resolution="2k",
                on_task_submitted=_record_runninghub_task,
                existing_task_id=existing_task_id,
            )
        else:
            result = await image_gen_client.generate_image(
                prompt=image_prompt,
                aspect_ratio="16:9",
                resolution="2k",
                on_task_submitted=_record_runninghub_task,
                existing_task_id=existing_task_id,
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
            previous = anchors.get(scene, {}) if isinstance(anchors.get(scene), dict) else {}
            versions = _anchor_versions(previous)
            generated_version = {
                "id": f"ai-{job_id}",
                "image_path": image_path,
                "source": "ai",
                "provider_task_id": str(result.get("task_id") or existing_task_id or ""),
                "created_at": datetime.now().isoformat(timespec="seconds"),
                "prompt": draft.strip(),
            }
            versions = [v for v in versions if v.get("id") != generated_version["id"]] + [generated_version]
            anchors[scene] = _apply_final_version({
                "scene": scene,
                "prompt": draft.strip(),
                "render_job_id": "",
                "error": "",
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }, versions, generated_version["id"])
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
        if existing_task_id:
            db.rollback()
            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                job.status = "reconciling"
                job.error = ""
                job.result = json.dumps({"stage": "reconcile_retry", "scene": scene, "message": str(e)[:300]}, ensure_ascii=False)
                db.commit()
            return
        try:
            # 把失败状态写回 anchor，便于前端展示原因
            lock = _get_art_direction_lock(pid)
            with lock:
                ad_doc = db.query(Document).filter_by(project_id=pid, kind="art_direction").first()
                data = json.loads(ad_doc.data) if ad_doc else {}
                anchors = data.get("anchors") if isinstance(data.get("anchors"), dict) else {}
                previous = anchors.get(scene, {}) if isinstance(anchors.get(scene), dict) else {}
                anchors[scene] = {
                    **_apply_final_version(previous, _anchor_versions(previous), previous.get("final_version_id")),
                    "scene": scene,
                    "prompt": prompt or anchors.get(scene, {}).get("prompt", ""),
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
