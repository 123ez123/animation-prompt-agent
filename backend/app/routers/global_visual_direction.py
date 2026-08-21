"""全局视觉定调：在资产设计前建立并发布项目级视觉母版。"""
from __future__ import annotations

import asyncio
import json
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
from ..services.ai_clients import image_gen_client, llm_client
from ..services.operation_logs import add_operation_log
from ..services.project_context import get_project_visual_style
from ..services.directing_context import episode_director_context
from ..routers.settings import load_asset_style_skill

router = APIRouter(prefix="/api/projects/{pid}/global-visual-direction", tags=["global-visual-direction"])

DEFAULT_CARDS = [
    {"id": "master", "title": "全片主视觉", "purpose": "统一世界观、材质、色彩与镜头气质"},
    {"id": "world", "title": "世界观与核心环境", "purpose": "确定空间尺度、建筑语言与环境细节密度"},
    {"id": "day", "title": "日景光色", "purpose": "确定日景主色、光线方向和空气感"},
    {"id": "night", "title": "夜景光色", "purpose": "确定夜景明暗层级、冷暖关系与可读性"},
    {"id": "character_world", "title": "角色与环境融合", "purpose": "验证角色材质、比例与环境风格的一致性"},
]
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_MAX_UPLOAD_BYTES = 30 * 1024 * 1024
_ALLOWED = {".jpg", ".jpeg", ".png", ".webp"}


def _lock(pid: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(pid, threading.Lock())


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _empty_state() -> dict:
    return {
        "status": "draft",
        "revision": 0,
        "published_revision": 0,
        "visual_skill_id": "cinematic-stylized-3d",
        "cards": [{**item, "prompt": "", "feedback": "", "prompt_versions": [], "versions": [], "final_version_id": "", "status": ""} for item in DEFAULT_CARDS],
        "published_snapshot": None,
    }


def _read(db: Session, pid: str) -> tuple[Document | None, dict]:
    doc = db.query(Document).filter_by(project_id=pid, kind="global_visual_direction").first()
    if not doc:
        return None, _empty_state()
    try:
        data = json.loads(doc.data or "{}")
    except (TypeError, json.JSONDecodeError):
        data = {}
    base = _empty_state()
    base.update(data if isinstance(data, dict) else {})
    # 旧项目曾在资产页保存风格选择；全局定调首次接管时自动继承。
    if not doc or not data.get("visual_skill_id"):
        ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if ep_doc:
            try:
                legacy_id = str(json.loads(ep_doc.data or "{}").get("asset_style_skill_id") or "").strip()
                if legacy_id:
                    base["visual_skill_id"] = legacy_id
            except (TypeError, json.JSONDecodeError, AttributeError):
                pass
    if not isinstance(base.get("cards"), list):
        base["cards"] = _empty_state()["cards"]
    return doc, base


def _write(db: Session, pid: str, doc: Document | None, data: dict) -> Document:
    data["revision"] = int(data.get("revision") or 0) + 1
    data["updated_at"] = _now()
    if doc:
        doc.data = json.dumps(data, ensure_ascii=False)
        doc.version = int(doc.version or 0) + 1
    else:
        doc = Document(project_id=pid, kind="global_visual_direction", data=json.dumps(data, ensure_ascii=False), version=1)
        db.add(doc)
    db.commit()
    return doc


def _card(data: dict, card_id: str) -> dict:
    found = next((item for item in data.get("cards", []) if str(item.get("id")) == card_id), None)
    if not found:
        raise HTTPException(404, "定调卡片不存在")
    return found


def _active_card_job(db: Session, pid: str, kind: str, card_id: str) -> Job | None:
    """Return an existing active task so repeated clicks cannot submit duplicates."""
    rows = db.query(Job).filter(
        Job.project_id == pid,
        Job.kind == kind,
        Job.status.in_(["pending", "running"]),
    ).order_by(Job.created_at.desc(), Job.id.desc()).all()
    for job in rows:
        try:
            result = json.loads(job.result or "{}")
        except (TypeError, json.JSONDecodeError):
            result = {}
        if str(result.get("card_id") or "") == card_id:
            return job
    return None


def published_visual_direction(db: Session, pid: str) -> dict | None:
    """供资产等下游流程读取；永远只返回显式发布的冻结快照。"""
    _, data = _read(db, pid)
    snapshot = data.get("published_snapshot")
    # 发布后继续修改草稿时 status 会回到 draft，但旧发布快照仍应持续服务下游，
    # 直至用户明确发布下一版。
    return snapshot if isinstance(snapshot, dict) else None


@router.get("")
def get_state(pid: str, db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    doc, data = _read(db, pid)
    return {"data": data, "version": doc.version if doc else 0}


@router.post("/draft")
async def draft_prompts(pid: str, db: Session = Depends(get_db)):
    ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not ep_doc:
        raise HTTPException(400, "请先完成剧本分析")
    episode = json.loads(ep_doc.data or "{}")
    script = "\n".join(str(s.get("original_script_text") or "") for s in episode.get("segments", []))[:12000]
    director = episode_director_context(episode, max_chars=6000)
    _, current_data = _read(db, pid)
    visual_skill_id = str(current_data.get("visual_skill_id") or "cinematic-stylized-3d")
    visual_skill = load_asset_style_skill(visual_skill_id)
    project_visual_style = get_project_visual_style(db, pid)
    system = """你是动画电影视觉开发总监。根据项目视觉风格、基础视觉模板、剧本与导演阐述，为五类全局视觉母版分别写可直接生图的中文提示词。项目视觉风格是用户明确的项目级要求，优先于基础模板中的通用媒介或默认风格；基础模板用于补充造型、材质和执行规范，不得覆盖项目视觉风格。你需要结合故事建立统一的世界观、材质、色彩科学和摄影气质，同时让每张图完成自己的验证目的。只返回 JSON 对象，键必须是 master、world、day、night、character_world，值为提示词。不要 Markdown。"""
    user = (
        f"项目视觉风格（用户的项目级创作要求，必须落实）：\n"
        f"{project_visual_style or '未填写；按基础视觉模板与剧本推导'}\n\n"
        f"基础视觉模板：\n{visual_skill}\n\n"
        f"剧本：\n{script}\n\n导演阐述：\n{director or '暂无，请从剧本推导'}"
    )
    try:
        raw = (await llm_client.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=3000)).strip()
        raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        prompts = json.loads(raw)
    except Exception as exc:
        raise HTTPException(500, f"全局定调提示词起草失败：{exc}")
    with _lock(pid):
        doc, data = _read(db, pid)
        for item in data["cards"]:
            prompt = str(prompts.get(item["id"]) or "").strip()
            if not prompt:
                continue
            pv = {"id": f"pv_{secrets.token_hex(5)}", "prompt": prompt, "feedback": "AI 初稿", "source": "ai", "created_at": _now()}
            item["prompt"] = prompt
            item.setdefault("prompt_versions", []).append(pv)
        data["status"] = "draft"
        doc = _write(db, pid, doc, data)
    return {"data": data, "version": doc.version}


@router.post("/select-skill")
def select_visual_skill(pid: str, body: dict, db: Session = Depends(get_db)):
    skill_id = str(body.get("skill_id") or "").strip()
    if not skill_id:
        raise HTTPException(400, "请选择基础视觉模板")
    load_asset_style_skill(skill_id)
    with _lock(pid):
        doc, data = _read(db, pid)
        data["visual_skill_id"] = skill_id
        data["status"] = "draft"
        doc = _write(db, pid, doc, data)
    return {"data": data, "version": doc.version}


@router.post("/rewrite")
async def rewrite_prompt(pid: str, body: dict, db: Session = Depends(get_db)):
    card_id = str(body.get("card_id") or "").strip()
    feedback = str(body.get("feedback") or "").strip()
    current = str(body.get("prompt") or "").strip()
    if not card_id or not feedback:
        raise HTTPException(400, "请选择定调卡片并填写客户意见")
    with _lock(pid):
        doc, data = _read(db, pid)
        item = _card(data, card_id)
        active = _active_card_job(db, pid, "global_visual_direction_prompt_rewrite", card_id)
        if active:
            return {"job_id": active.id, "resumed": True}
        job = Job(
            id=f"job_{secrets.token_hex(6)}",
            project_id=pid,
            kind="global_visual_direction_prompt_rewrite",
            status="running",
            result=json.dumps({"stage": "rewriting", "card_id": card_id}, ensure_ascii=False),
        )
        db.add(job)
        item["feedback"] = feedback
        item["rewrite_job_id"] = job.id
        item["rewrite_status"] = "running"
        item["rewrite_submitted_at"] = _now()
        data["status"] = "draft"
        _write(db, pid, doc, data)
        add_operation_log(db, project_id=pid, action="global_visual_direction.rewrite.submit", status="running", message="提交全局视觉提示词修改", detail={"card_id": card_id, "job_id": job.id})
        db.commit()
    asyncio.create_task(_run_rewrite(pid, job.id, card_id, current, feedback))
    return {"job_id": job.id}


async def _run_rewrite(pid: str, job_id: str, card_id: str, current: str, feedback: str):
    db = SessionLocal()
    try:
        system = """你是动画电影视觉开发总监。根据客户意见修改生图提示词。保留未被客户否定的世界观与视觉约束，消除冲突，输出一段可直接生图的中文提示词；不要解释，不要标题。"""
        rewritten = (await llm_client.chat([
            {"role": "system", "content": system},
            {"role": "user", "content": f"当前提示词：\n{current}\n\n客户意见：\n{feedback}"},
        ], max_tokens=1200)).strip()
        with _lock(pid):
            doc, data = _read(db, pid)
            item = _card(data, card_id)
            pv = {"id": f"pv_{secrets.token_hex(5)}", "prompt": rewritten, "feedback": feedback, "source": "ai", "created_at": _now()}
            item["prompt"] = rewritten
            item["feedback"] = feedback
            item.setdefault("prompt_versions", []).append(pv)
            item["rewrite_status"] = "success"
            data["status"] = "draft"
            _write(db, pid, doc, data)
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({"stage": "done", "card_id": card_id, "prompt": rewritten}, ensure_ascii=False)
        add_operation_log(db, project_id=pid, action="global_visual_direction.rewrite.complete", message="全局视觉提示词修改完成", detail={"card_id": card_id, "job_id": job_id})
        db.commit()
    except Exception as exc:
        with _lock(pid):
            doc, data = _read(db, pid)
            try:
                item = _card(data, card_id)
                item["rewrite_status"] = "failed"
                item["rewrite_error"] = str(exc)
                _write(db, pid, doc, data)
            except Exception:
                db.rollback()
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "failed"
            job.error = str(exc)
            job.result = json.dumps({"stage": "failed", "card_id": card_id}, ensure_ascii=False)
        db.commit()
    finally:
        db.close()


@router.post("/generate")
async def generate(pid: str, body: dict, db: Session = Depends(get_db)):
    card_id = str(body.get("card_id") or "").strip()
    prompt = str(body.get("prompt") or "").strip()
    if not card_id or not prompt:
        raise HTTPException(400, "定调卡片和提示词不能为空")
    with _lock(pid):
        doc, data = _read(db, pid)
        item = _card(data, card_id)
        active = _active_card_job(db, pid, "global_visual_direction_image", card_id)
        if active:
            return {"job_id": active.id, "resumed": True}
        job = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="global_visual_direction_image", status="running", result=json.dumps({"stage": "generating", "card_id": card_id}, ensure_ascii=False))
        db.add(job)
        item["image_job_id"] = job.id
        item["image_status"] = "running"
        item["image_submitted_at"] = _now()
        _write(db, pid, doc, data)
        add_operation_log(db, project_id=pid, action="global_visual_direction.submit", status="running", message="提交全局视觉定调图生成", detail={"card_id": card_id, "job_id": job.id})
        db.commit()
    asyncio.create_task(_run_generate(pid, job.id, card_id, prompt))
    return {"job_id": job.id}


async def _run_generate(pid: str, job_id: str, card_id: str, prompt: str):
    db = SessionLocal()
    try:
        result = await image_gen_client.generate_image(prompt=f"{prompt}\n\n动画电影视觉开发定调图，16:9 单幅完整画面，无文字、无水印、无拼贴边框。", aspect_ratio="16:9", resolution="2k")
        urls = [r.get("url") for r in result.get("results", []) if r.get("url")]
        if result.get("status") != "SUCCESS" or not urls:
            raise RuntimeError(result.get("failedReason") or result.get("message") or "生图服务未返回图片")
        from ..services.storage_backend import get_storage
        image_path = await get_storage().save_from_url(pid, f"global_visual_direction/{card_id}-{job_id}.jpg", urls[0])
        with _lock(pid):
            doc, data = _read(db, pid)
            item = _card(data, card_id)
            prompt_version_id = f"pv_{secrets.token_hex(5)}"
            if not item.get("prompt_versions") or item["prompt_versions"][-1].get("prompt") != prompt:
                item.setdefault("prompt_versions", []).append({"id": prompt_version_id, "prompt": prompt, "feedback": "手动编辑", "source": "manual", "created_at": _now()})
            else:
                prompt_version_id = item["prompt_versions"][-1]["id"]
            version = {"id": f"iv_{secrets.token_hex(6)}", "image_path": image_path, "prompt": prompt, "prompt_version_id": prompt_version_id, "source": "ai", "created_at": _now()}
            item["prompt"] = prompt
            item.setdefault("versions", []).append(version)
            item["status"] = "ready"
            item["image_status"] = "success"
            data["status"] = "draft"
            _write(db, pid, doc, data)
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({"stage": "done", "card_id": card_id, "image_path": image_path}, ensure_ascii=False)
        add_operation_log(db, project_id=pid, action="global_visual_direction.complete", message="全局视觉定调图生成完成", detail={"card_id": card_id, "job_id": job_id})
        db.commit()
    except Exception as exc:
        with _lock(pid):
            doc, data = _read(db, pid)
            try:
                item = _card(data, card_id)
                item["image_status"] = "failed"
                item["image_error"] = str(exc)
                _write(db, pid, doc, data)
            except Exception:
                db.rollback()
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "failed"
            job.error = str(exc)
            job.result = json.dumps({"stage": "failed", "card_id": card_id}, ensure_ascii=False)
        db.commit()
    finally:
        db.close()


@router.post("/upload")
async def upload(pid: str, card_id: str = Form(...), prompt: str = Form(""), file: UploadFile = File(...), db: Session = Depends(get_db)):
    content = await file.read()
    suffix = Path(file.filename or "image.png").suffix.lower()
    if not content or len(content) > _MAX_UPLOAD_BYTES or suffix not in _ALLOWED:
        raise HTTPException(400, "请上传不超过 30MB 的 JPG、PNG 或 WEBP 图片")
    try:
        Image.open(BytesIO(content)).verify()
    except Exception:
        raise HTTPException(400, "上传内容不是有效图片")
    version_id = f"iv_{secrets.token_hex(6)}"
    from ..services.storage_backend import get_storage
    image_path = await get_storage().save(pid, f"global_visual_direction/{card_id}-{version_id}{suffix}", content)
    with _lock(pid):
        doc, data = _read(db, pid)
        item = _card(data, card_id)
        item.setdefault("versions", []).append({"id": version_id, "image_path": image_path, "prompt": prompt, "prompt_version_id": "", "source": "upload", "filename": file.filename, "created_at": _now()})
        item["status"] = "ready"
        data["status"] = "draft"
        doc = _write(db, pid, doc, data)
    return {"data": data, "version": doc.version}


@router.post("/select-version")
def select_version(pid: str, body: dict, db: Session = Depends(get_db)):
    card_id, version_id = str(body.get("card_id") or ""), str(body.get("version_id") or "")
    with _lock(pid):
        doc, data = _read(db, pid)
        item = _card(data, card_id)
        if not any(v.get("id") == version_id for v in item.get("versions", [])):
            raise HTTPException(404, "图片版本不存在")
        item["final_version_id"] = version_id
        data["status"] = "draft"
        doc = _write(db, pid, doc, data)
    return {"data": data, "version": doc.version}


@router.delete("/version")
def delete_version(pid: str, body: dict, db: Session = Depends(get_db)):
    card_id = str(body.get("card_id") or "").strip()
    version_id = str(body.get("version_id") or "").strip()
    if not card_id or not version_id:
        raise HTTPException(400, "需要 card_id 和 version_id")
    with _lock(pid):
        doc, data = _read(db, pid)
        if not doc:
            raise HTTPException(404, "尚无全局视觉定调数据")
        item = _card(data, card_id)
        versions = item.get("versions") if isinstance(item.get("versions"), list) else []
        if not any(str(version.get("id")) == version_id for version in versions):
            raise HTTPException(404, "图片版本不存在")
        remaining = [version for version in versions if str(version.get("id")) != version_id]
        item["versions"] = remaining
        if str(item.get("final_version_id") or "") == version_id:
            item["final_version_id"] = str(remaining[-1].get("id") or "") if remaining else ""
        item["status"] = "ready" if remaining else ""
        data["status"] = "draft"
        doc = _write(db, pid, doc, data)
        add_operation_log(
            db,
            project_id=pid,
            action="global_visual_direction.version.delete",
            message=f"删除全局视觉定调版本：{item.get('title') or card_id}",
            detail={"card_id": card_id, "version_id": version_id, "fallback_version_id": item.get("final_version_id", "")},
        )
        db.commit()
    return {"ok": True, "data": data, "version": doc.version}


@router.post("/publish")
def publish(pid: str, db: Session = Depends(get_db)):
    with _lock(pid):
        doc, data = _read(db, pid)
        selected = []
        for item in data.get("cards", []):
            final = next((v for v in item.get("versions", []) if v.get("id") == item.get("final_version_id")), None)
            if final:
                selected.append({"card_id": item["id"], "title": item["title"], "purpose": item.get("purpose", ""), "prompt": final.get("prompt") or item.get("prompt", ""), "image_path": final["image_path"], "version_id": final["id"]})
        if not selected or not any(item["card_id"] == "master" for item in selected):
            raise HTTPException(400, "请至少为“全片主视觉”选择一个最终图片版本")
        next_revision = int(data.get("published_revision") or 0) + 1
        visual_skill_id = str(data.get("visual_skill_id") or "cinematic-stylized-3d")
        data["published_snapshot"] = {
            "revision": next_revision,
            "published_at": _now(),
            "visual_skill_id": visual_skill_id,
            "visual_skill": load_asset_style_skill(visual_skill_id),
            "cards": selected,
        }
        data["published_revision"] = next_revision
        data["status"] = "published"
        doc = _write(db, pid, doc, data)
        add_operation_log(db, project_id=pid, action="global_visual_direction.publish", message=f"发布全局视觉定调第 {next_revision} 版", detail={"revision": next_revision, "card_count": len(selected)})
        db.commit()
    return {"data": data, "version": doc.version}
