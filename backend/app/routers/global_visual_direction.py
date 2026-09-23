"""全局视觉定调：在资产设计前建立并发布项目级视觉母版。"""
from __future__ import annotations

import asyncio
import json
import secrets
import threading
from datetime import datetime
from io import BytesIO
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from PIL import Image
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..models import Document, Job, Project
from ..services.ai_clients import image_gen_client, llm_client
from ..services.operation_logs import add_operation_log
from ..services.job_submission import ACTIVE_STATUSES, find_active_duplicate, find_active_target, request_fingerprint, stamp_submission
from ..services.project_context import get_project_visual_style, resolve_asset_style_skill_id
from ..services.provenance import stable_fingerprint
from ..routers.settings import load_asset_style_skill

router = APIRouter(prefix="/api/projects/{pid}/global-visual-direction", tags=["global-visual-direction"])

DEFAULT_CARDS = [
    {"id": "master", "title": "全片主视觉", "purpose": "统一世界观、材质、色彩与镜头气质"},
    {"id": "world", "title": "世界观与核心环境", "purpose": "确定空间尺度、建筑语言与环境细节密度"},
    {"id": "day", "title": "日景光色", "purpose": "确定日景主色、光线方向和空气感"},
    {"id": "night", "title": "夜景光色", "purpose": "确定夜景明暗层级、冷暖关系与可读性"},
    {"id": "character_world", "title": "角色与环境融合", "purpose": "验证角色材质、比例与环境风格的一致性"},
]
VISUAL_BIBLE_FIELDS = (
    "visual_thesis", "audience_experience", "shape_language", "scale_and_silhouette",
    "world_language", "character_materials", "environment_materials", "master_palette",
    "day_lighting", "night_or_crisis_lighting", "climax_and_resolution", "atmosphere_density",
    "subject_background_separation", "cinematic_texture", "continuity_rules", "prohibitions",
)
VISUAL_DEVELOPMENT_SKILL_ID = "cinematic-global-visual-development-v1"
VISUAL_DEVELOPMENT_SYSTEM = """你是动画电影全局视觉开发总监。你的任务不是复述剧情、设计分镜或重画资产，而是建立后续资产、场景和视频共同继承的光影、材质、色彩、空气感与渲染母版。

专业规则：
- 用户填写的项目视觉风格优先级最高；已确认导演总阐述锁定类型、受众、情绪弧和摄影气质；基础视觉模板只补充执行规则，不得覆盖前两者。
- 从全剧梗概、场景台账、核心资产摘要和关键视觉节点提炼视觉母题，不得新增人物、地点、事件、装备或剧情结果。
- 建立统一的造型语言、比例与轮廓、世界与建筑、角色/环境材质、色彩母盘、日夜光线、危机/高潮变化、空气透视、主体背景分离和连续性规则。
- 五张定调卡必须属于同一部影片，但各自完成独立验证目的；不得把卡片写成逐镜头分镜或具体表演指令。
- 面向儿童时保持信息清晰、轮廓可读、危险可理解，不用恐怖写实、血腥材质或长期压抑的低照度。
- 每张生图提示词必须明确主体、环境、构图层次、光源方向、光比、色温、主辅色、材质、空气感、主体背景关系和禁止事项。

只返回合法 JSON，不要 Markdown。结构必须为：
{"visual_bible":{"visual_thesis":"...","audience_experience":"...","shape_language":"...","scale_and_silhouette":"...","world_language":"...","character_materials":"...","environment_materials":"...","master_palette":"...","day_lighting":"...","night_or_crisis_lighting":"...","climax_and_resolution":"...","atmosphere_density":"...","subject_background_separation":"...","cinematic_texture":"...","continuity_rules":"...","prohibitions":"..."},"cards":{"master":"...","world":"...","day":"...","night":"...","character_world":"..."}}"""
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_MAX_UPLOAD_BYTES = 30 * 1024 * 1024
_ALLOWED = {".jpg", ".jpeg", ".png", ".webp"}


def _lock(pid: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(pid, threading.Lock())


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _error_text(exc: Exception, fallback: str) -> str:
    """保证前端与任务中心永远收到可读错误，兼容空消息的 TimeoutError。"""
    detail = getattr(exc, "detail", None)
    text = str(detail or exc or "").strip()
    return text or f"{fallback}（{type(exc).__name__}）"


def _empty_state() -> dict:
    return {
        "status": "draft",
        "revision": 0,
        "published_revision": 0,
        "visual_skill_id": "cinematic-stylized-3d",
        "visual_bible": {},
        "source_provenance": {},
        "cards": [{**item, "prompt": "", "feedback": "", "prompt_versions": [], "versions": [], "final_version_id": "", "status": ""} for item in DEFAULT_CARDS],
        "published_snapshot": None,
    }


def _confirmed_overview(episode_data: dict) -> tuple[str, str]:
    episode = episode_data.get("episode") or {}
    overview = str(episode.get("director_overview") or "").strip()
    expected = str(episode.get("director_overview_confirmed_hash") or "")
    actual = stable_fingerprint({"text": overview}) if overview else ""
    if not overview:
        raise HTTPException(400, "总导演阐述为空，请先完成剧本分析")
    if episode.get("director_overview_status") != "confirmed" or not expected or expected != actual:
        raise HTTPException(400, "请先确认并锁定当前总导演阐述，再进行全局视觉定调")
    return overview, actual


def _bounded_ledger(rows: list[str], max_chars: int) -> str:
    """在上下文受限时均匀保留全剧首、中、尾信息，避免只截取前半段。"""
    rows = [row for row in rows if row.strip()]
    joined = "\n".join(rows)
    if len(joined) <= max_chars:
        return joined
    if not rows:
        return ""
    average = max(1, len(joined) // len(rows))
    keep_count = max(2, min(len(rows), (max_chars - 80) // (average + 1)))
    if keep_count >= len(rows):
        return joined[:max_chars]
    indexes = sorted({round(index * (len(rows) - 1) / (keep_count - 1)) for index in range(keep_count)})
    sampled = [rows[index] for index in indexes]
    note = f"- （全剧共 {len(rows)} 条，受上下文限制均匀保留 {len(sampled)} 条，覆盖首中尾）"
    result = note + "\n" + "\n".join(sampled)
    return result[:max_chars]


def _visual_development_context(episode_data: dict) -> dict[str, str]:
    """从完整分析台账提炼稳定输入，避免把超长剧本原文再次截断交给视觉模型。"""
    segments = sorted(episode_data.get("segments", []), key=lambda item: item.get("order", 0))
    assets = episode_data.get("assets", [])
    episode = episode_data.get("episode") or {}
    synopsis = str(episode.get("summary") or episode.get("overview") or "").strip()
    if not synopsis:
        synopsis = _bounded_ledger([
            f"- {segment.get('segment_id', '')}｜{segment.get('beat_goal') or segment.get('ending_beat') or ''}"
            for segment in segments if segment.get("beat_goal") or segment.get("ending_beat")
        ], 5000)
    scene_rows: dict[str, list[dict]] = {}
    for segment in segments:
        scene_rows.setdefault(str(segment.get("scene") or "未命名场景"), []).append(segment)
    scenes = _bounded_ledger([
        f"- {scene}｜{len(rows)}段｜{rows[0].get('starting_state', '')}→{rows[-1].get('ending_beat', '')}"
        for scene, rows in scene_rows.items()
    ], 5000)
    core_assets = _bounded_ledger([
        f"- {asset.get('id', '')}｜{asset.get('type', '')}｜{asset.get('name', '')}｜{str(asset.get('notes') or asset.get('state_changes') or '')[:180]}"
        for asset in assets
        if asset.get("type") in {"character", "location", "vehicle", "prop"}
    ], 5000)
    visual_beats = _bounded_ledger([
        f"- {segment.get('segment_id', '')}｜{segment.get('scene', '')}｜{segment.get('beat_goal', '')}｜{segment.get('starting_state', '')}→{segment.get('ending_beat', '')}"
        for segment in segments
    ], 7000)
    return {
        "synopsis": synopsis[:5000],
        "scenes": scenes,
        "assets": core_assets,
        "visual_beats": visual_beats,
    }


def _validate_visual_bible(value: object) -> dict:
    if not isinstance(value, dict):
        raise ValueError("视觉圣经格式无效")
    bible = {key: str(value.get(key) or "").strip() for key in VISUAL_BIBLE_FIELDS}
    missing = [key for key, text in bible.items() if len(text) < 8]
    if missing:
        raise ValueError("视觉圣经缺少有效栏目：" + "、".join(missing))
    return bible


def _visual_source_provenance(project_style: str, overview_hash: str, visual_skill_id: str, visual_skill: str, context: dict) -> dict:
    return {
        "project_visual_style_hash": stable_fingerprint(project_style),
        "director_overview_hash": overview_hash,
        "visual_skill_id": visual_skill_id,
        "visual_skill_hash": stable_fingerprint(visual_skill),
        "visual_development_skill_id": VISUAL_DEVELOPMENT_SKILL_ID,
        "visual_development_skill_hash": stable_fingerprint(VISUAL_DEVELOPMENT_SYSTEM),
        "context_hash": stable_fingerprint(context),
        "created_at": _now(),
    }


def _read(db: Session, pid: str) -> tuple[Document | None, dict]:
    # 后台任务会在等待模型响应期间让出执行权。重新读时必须绕过 SQLAlchemy
    # identity map 中的旧 Document，否则较晚完成的任务会把较早任务的新结果覆盖掉。
    doc = db.query(Document).populate_existing().filter_by(project_id=pid, kind="global_visual_direction").first()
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
        Job.status.in_(sorted(ACTIVE_STATUSES)),
    ).order_by(Job.created_at.desc(), Job.id.desc()).all()
    for job in rows:
        try:
            result = json.loads(job.result or "{}")
        except (TypeError, json.JSONDecodeError):
            result = {}
        if str(result.get("card_id") or "") == card_id:
            return job
    return None


def _reconcile_completed_rewrites(db: Session, pid: str, doc: Document | None, data: dict) -> tuple[Document | None, dict]:
    """Recover a completed rewrite that an older stale writer failed to persist.

    This only applies the result when the card still points to that exact job and
    is marked running, so a newer user edit can never be overwritten.
    """
    changed = False
    for item in data.get("cards", []):
        job_id = str(item.get("rewrite_job_id") or "")
        if not job_id or item.get("rewrite_status") != "running":
            continue
        job = db.query(Job).filter_by(id=job_id, project_id=pid, kind="global_visual_direction_prompt_rewrite").first()
        if not job or job.status != "success":
            continue
        try:
            result = json.loads(job.result or "{}")
        except (TypeError, json.JSONDecodeError):
            result = {}
        rewritten = str(result.get("prompt") or "").strip()
        if not rewritten or str(result.get("card_id") or "") != str(item.get("id") or ""):
            continue
        if not any(version.get("prompt") == rewritten for version in item.get("prompt_versions", [])):
            item.setdefault("prompt_versions", []).append({
                "id": f"pv_{secrets.token_hex(5)}", "prompt": rewritten,
                "feedback": item.get("feedback") or "", "source": "ai", "created_at": _now(),
            })
        item["prompt"] = rewritten
        item["rewrite_status"] = "success"
        changed = True
    if changed:
        data["status"] = "draft"
        doc = _write(db, pid, doc, data)
    return doc, data


def published_visual_direction(db: Session, pid: str) -> dict | None:
    """供资产等下游流程读取；永远只返回显式发布的冻结快照。"""
    _, data = _read(db, pid)
    snapshot = data.get("published_snapshot")
    # 发布后继续修改草稿时 status 会回到 draft，但旧发布快照仍应持续服务下游，
    # 直至用户明确发布下一版。
    return snapshot if isinstance(snapshot, dict) else None


def effective_asset_style_skill_id(db: Session, pid: str, legacy_skill_id: str = "") -> str:
    """Resolve the asset medium without exposing unapproved visual cards downstream.

    A published snapshot remains authoritative. Before the first publication, the
    selected draft *Skill id only* may drive asset rendering; draft images, prompts,
    and the visual bible remain isolated until publication.
    """
    project_style = get_project_visual_style(db, pid)
    snapshot = published_visual_direction(db, pid)
    if snapshot:
        return resolve_asset_style_skill_id(project_style, str(snapshot.get("visual_skill_id") or ""))
    doc, state = _read(db, pid)
    draft_skill_id = str(state.get("visual_skill_id") or "") if doc else ""
    return resolve_asset_style_skill_id(project_style, draft_skill_id or legacy_skill_id)


def _source_stale_reasons(db: Session, pid: str, data: dict) -> list[str]:
    source = data.get("source_provenance") if isinstance(data.get("source_provenance"), dict) else {}
    if not source:
        return ["当前草稿尚未使用结构化视觉圣经起草"]
    reasons: list[str] = []
    ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not ep_doc:
        return ["项目缺少剧本分析数据"]
    episode_data = json.loads(ep_doc.data or "{}")
    episode = episode_data.get("episode") or {}
    overview = str(episode.get("director_overview") or "").strip()
    overview_hash = stable_fingerprint({"text": overview}) if overview else ""
    if episode.get("director_overview_status") != "confirmed" or source.get("director_overview_hash") != overview_hash:
        reasons.append("总导演阐述已变化或尚未确认")
    project_style = get_project_visual_style(db, pid)
    if source.get("project_visual_style_hash") != stable_fingerprint(project_style):
        reasons.append("项目视觉风格已变化")
    skill_id = str(data.get("visual_skill_id") or "cinematic-stylized-3d")
    skill = load_asset_style_skill(skill_id)
    if source.get("visual_skill_id") != skill_id or source.get("visual_skill_hash") != stable_fingerprint(skill):
        reasons.append("基础视觉模板已变化")
    if source.get("visual_development_skill_id") != VISUAL_DEVELOPMENT_SKILL_ID or source.get("visual_development_skill_hash") != stable_fingerprint(VISUAL_DEVELOPMENT_SYSTEM):
        reasons.append("全局视觉开发 Skill 已更新")
    context = _visual_development_context(episode_data)
    if source.get("context_hash") != stable_fingerprint(context):
        reasons.append("剧本梗概、场景、资产或视觉节点已变化")
    return reasons


@router.get("")
def get_state(pid: str, db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    doc, data = _read(db, pid)
    doc, data = _reconcile_completed_rewrites(db, pid, doc, data)
    data["source_stale_reasons"] = _source_stale_reasons(db, pid, data)
    return {"data": data, "version": doc.version if doc else 0}


async def _draft_prompts_now(pid: str, db: Session):
    ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not ep_doc:
        raise HTTPException(400, "请先完成剧本分析")
    episode = json.loads(ep_doc.data or "{}")
    overview, overview_hash = _confirmed_overview(episode)
    context = _visual_development_context(episode)
    _, current_data = _read(db, pid)
    visual_skill_id = str(current_data.get("visual_skill_id") or "cinematic-stylized-3d")
    visual_skill = load_asset_style_skill(visual_skill_id)
    project_visual_style = get_project_visual_style(db, pid)
    user = (
        f"项目视觉风格（最高优先级）：\n"
        f"{project_visual_style or '未填写；按基础视觉模板与剧本推导'}\n\n"
        f"已确认导演总阐述：\n{overview}\n\n"
        f"全剧梗概：\n{context['synopsis']}\n\n"
        f"场景环境台账：\n{context['scenes']}\n\n"
        f"核心资产摘要：\n{context['assets'] or '暂无已提取视觉资产'}\n\n"
        f"全剧关键视觉节点：\n{context['visual_beats']}\n\n"
        f"基础视觉执行模板（只补充媒介、材质与渲染规范）：\n{visual_skill}"
    )
    try:
        raw = (await llm_client.chat([{"role": "system", "content": VISUAL_DEVELOPMENT_SYSTEM}, {"role": "user", "content": user}], max_tokens=6000)).strip()
        raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        result = json.loads(raw)
        bible = _validate_visual_bible(result.get("visual_bible"))
        prompts = result.get("cards")
        if not isinstance(prompts, dict):
            raise ValueError("全局视觉定调缺少 cards")
        missing_cards = [item["id"] for item in DEFAULT_CARDS if not str(prompts.get(item["id"]) or "").strip()]
        if missing_cards:
            raise ValueError("全局视觉定调缺少卡片：" + "、".join(missing_cards))
    except Exception as exc:
        raise HTTPException(500, f"全局定调提示词起草失败：{exc}")
    with _lock(pid):
        doc, data = _read(db, pid)
        has_night = any(
            token in f"{context['synopsis']}\n{context['scenes']}\n{context['visual_beats']}"
            for token in ("夜", "黄昏", "傍晚", "午夜", "月光")
        )
        night_card = next((item for item in data.get("cards", []) if item.get("id") == "night"), None)
        if night_card:
            night_card["title"] = "夜景光色" if has_night else "危机与高潮光色"
            night_card["purpose"] = "确定夜景明暗层级、冷暖关系与可读性" if has_night else "确定危险升级、高潮释放与结局恢复的光色变化"
        for item in data["cards"]:
            prompt = str(prompts.get(item["id"]) or "").strip()
            if not prompt:
                continue
            pv = {"id": f"pv_{secrets.token_hex(5)}", "prompt": prompt, "feedback": "AI 初稿", "source": "ai", "created_at": _now()}
            item["prompt"] = prompt
            item.setdefault("prompt_versions", []).append(pv)
        data["visual_bible"] = bible
        data["source_provenance"] = _visual_source_provenance(
            project_visual_style, overview_hash, visual_skill_id, visual_skill, context
        )
        data["status"] = "draft"
        doc = _write(db, pid, doc, data)
    return {"data": data, "version": doc.version}


@router.post("/draft")
async def draft_prompts(pid: str, db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    doc, data = _read(db, pid)
    fingerprint = request_fingerprint({"kind": "global_visual_direction_draft", "version": int(doc.version or 0) if doc else 0, "source_provenance": data.get("source_provenance")})
    active = find_active_duplicate(db, pid, "global_visual_direction_draft", fingerprint)
    if active:
        return {"job_id": active.id, "resumed": True}
    job = Job(
        id=f"job_{secrets.token_hex(6)}",
        project_id=pid,
        kind="global_visual_direction_draft",
        status="running",
        result=json.dumps({"stage": "analyzing", "message": "正在整理全剧视觉开发上下文…"}, ensure_ascii=False),
    )
    stamp_submission(job, fingerprint=fingerprint, provider="llm", resume_data={"document_version": int(doc.version or 0) if doc else 0})
    db.add(job)
    add_operation_log(db, project_id=pid, action="global_visual_direction.draft.submit", status="running", message="提交全局视觉圣经起草", detail={"job_id": job.id})
    db.commit()
    asyncio.create_task(_run_draft(pid, job.id))
    return {"job_id": job.id}


async def _run_draft(pid: str, job_id: str) -> None:
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({"stage": "drafting", "message": "正在建立光影、材质、色彩与氛围视觉圣经…"}, ensure_ascii=False)
            db.commit()
        result = await _draft_prompts_now(pid, db)
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({"stage": "done", "message": "全局视觉圣经与定调提示词已生成", "version": result["version"]}, ensure_ascii=False)
        add_operation_log(db, project_id=pid, action="global_visual_direction.draft.complete", message="全局视觉圣经起草完成", detail={"job_id": job_id})
        db.commit()
    except Exception as exc:
        error = _error_text(exc, "全局视觉圣经起草失败")
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "failed"
            job.error = error
            job.result = json.dumps({"stage": "failed", "message": "全局视觉圣经起草失败"}, ensure_ascii=False)
        add_operation_log(db, project_id=pid, action="global_visual_direction.draft.failed", status="failed", message="全局视觉圣经起草失败", detail={"job_id": job_id, "error": error[:300]})
        db.commit()
    finally:
        db.close()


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
        fingerprint = request_fingerprint({"kind": "global_visual_direction_prompt_rewrite", "card_id": card_id, "current": current, "feedback": feedback})
        active = find_active_duplicate(db, pid, "global_visual_direction_prompt_rewrite", fingerprint, str(body.get("client_request_id") or ""))
        if active:
            return {"job_id": active.id, "resumed": True}
        if _active_card_job(db, pid, "global_visual_direction_prompt_rewrite", card_id):
            raise HTTPException(409, "该视觉提示词已有不同意见任务进行中")
        if find_active_target(db, pid, "global_visual_direction_image", "card_id", card_id):
            raise HTTPException(409, "该视觉定调卡已有不同参数任务进行中")
        job = Job(
            id=f"job_{secrets.token_hex(6)}",
            project_id=pid,
            kind="global_visual_direction_prompt_rewrite",
            status="running",
            result=json.dumps({"stage": "rewriting", "card_id": card_id}, ensure_ascii=False),
        )
        stamp_submission(job, fingerprint=fingerprint, client_request_id=str(body.get("client_request_id") or ""), provider="llm", resume_data={"card_id": card_id, "current": current, "feedback": feedback})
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
        project_style = get_project_visual_style(db, pid)
        _, state = _read(db, pid)
        bible = _validate_visual_bible(state.get("visual_bible"))
        sibling_cards = "\n".join(
            f"- {item.get('title', item.get('id', ''))}: {str(item.get('prompt') or '')[:500]}"
            for item in state.get("cards", []) if item.get("id") != card_id and item.get("prompt")
        )
        system = """你是动画电影全局视觉开发总监。根据客户意见修改一张视觉定调卡，但必须保持已确认视觉圣经、项目视觉风格和其他卡片的媒介、造型、材质、色彩科学与摄影气质一致。只改变客户明确要求的部分，不得新增剧情、人物、地点或资产，不得把提示词改成分镜。输出一段可直接生图的中文提示词，不要解释和标题。"""
        rewritten = (await llm_client.chat([
            {"role": "system", "content": system},
            {"role": "user", "content": (
                f"项目视觉风格：\n{project_style or '未填写'}\n\n"
                f"已确认视觉圣经：\n{json.dumps(bible, ensure_ascii=False)}\n\n"
                f"其他定调卡（只用于保持一致）：\n{sibling_cards or '无'}\n\n"
                f"当前提示词：\n{current}\n\n客户意见：\n{feedback}"
            )},
        ], max_tokens=1200)).strip()
        if len(rewritten) < 60:
            raise ValueError("修改后的视觉提示词过短")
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
        error = _error_text(exc, "全局视觉提示词修改失败")
        with _lock(pid):
            doc, data = _read(db, pid)
            try:
                item = _card(data, card_id)
                item["rewrite_status"] = "failed"
                item["rewrite_error"] = error
                _write(db, pid, doc, data)
            except Exception:
                db.rollback()
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "failed"
            job.error = error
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
        fingerprint = request_fingerprint({"target": card_id, "prompt": prompt, "kind": "global_visual_direction_image"})
        active = find_active_duplicate(db, pid, "global_visual_direction_image", fingerprint, str(body.get("client_request_id") or ""))
        if active:
            return {"job_id": active.id, "resumed": True}
        job = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="global_visual_direction_image", status="running", result=json.dumps({"stage": "generating", "card_id": card_id}, ensure_ascii=False))
        stamp_submission(job, fingerprint=fingerprint, client_request_id=str(body.get("client_request_id") or ""), provider="runninghub", resume_data={"card_id": card_id, "prompt": prompt})
        db.add(job)
        item["image_job_id"] = job.id
        item["image_status"] = "running"
        item["image_submitted_at"] = _now()
        _write(db, pid, doc, data)
        add_operation_log(db, project_id=pid, action="global_visual_direction.submit", status="running", message="提交全局视觉定调图生成", detail={"card_id": card_id, "job_id": job.id})
        db.commit()
    asyncio.create_task(_run_generate(pid, job.id, card_id, prompt))
    return {"job_id": job.id}


async def _run_generate(pid: str, job_id: str, card_id: str, prompt: str, existing_task_id: str = ""):
    db = SessionLocal()
    provider_task_id = ""
    try:
        def _record_runninghub_task(task_id: str) -> None:
            nonlocal provider_task_id
            provider_task_id = task_id
            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                job.runninghub_task_id = task_id
                job.result = json.dumps({"stage": "generating", "card_id": card_id, "runninghub_task_id": task_id}, ensure_ascii=False)
                db.commit()

        result = await image_gen_client.generate_image(
            prompt=f"{prompt}\n\n动画电影视觉开发定调图，16:9 单幅完整画面，无文字、无水印、无拼贴边框。",
            aspect_ratio="16:9",
            resolution="2k",
            on_task_submitted=_record_runninghub_task,
            existing_task_id=existing_task_id,
        )
        provider_task_id = str(result.get("task_id") or provider_task_id)
        urls = [r.get("url") for r in result.get("results", []) if r.get("url")]
        if result.get("status") != "SUCCESS" or not urls:
            raise RuntimeError(result.get("failedReason") or result.get("message") or "生图服务未返回图片")
        from ..services.storage_backend import get_storage
        storage = get_storage()
        last_download_error: Exception | None = None
        for attempt in range(3):
            try:
                image_path = await storage.save_from_url(pid, f"global_visual_direction/{card_id}-{job_id}.jpg", urls[0])
                break
            except httpx.HTTPError as exc:
                last_download_error = exc
                if attempt == 2:
                    raise
                await asyncio.sleep(2 * (attempt + 1))
        else:  # pragma: no cover - loop always breaks or raises; keeps type checker precise.
            raise last_download_error or RuntimeError("下载生成图片失败")
        with _lock(pid):
            doc, data = _read(db, pid)
            item = _card(data, card_id)
            prompt_version_id = f"pv_{secrets.token_hex(5)}"
            if not item.get("prompt_versions") or item["prompt_versions"][-1].get("prompt") != prompt:
                item.setdefault("prompt_versions", []).append({"id": prompt_version_id, "prompt": prompt, "feedback": "手动编辑", "source": "manual", "created_at": _now()})
            else:
                prompt_version_id = item["prompt_versions"][-1]["id"]
            existing_version = next((version for version in item.get("versions", []) if provider_task_id and str(version.get("provider_task_id") or "") == provider_task_id), None)
            version = existing_version or {"id": f"iv_{secrets.token_hex(6)}", "image_path": image_path, "prompt": prompt, "prompt_version_id": prompt_version_id, "provider_task_id": provider_task_id, "source": "ai", "created_at": _now()}
            item["prompt"] = prompt
            if not existing_version:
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
        if existing_task_id:
            db.rollback()
            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                job.status = "reconciling"
                job.error = ""
                job.result = json.dumps({"stage": "reconcile_retry", "card_id": card_id, "message": str(exc)[:300]}, ensure_ascii=False)
                db.commit()
            return
        error = _error_text(exc, "全局视觉定调图生成失败")
        if provider_task_id:
            error = f"{error}（RunningHub taskId: {provider_task_id}，图片可能已生成，请到 RunningHub 后台核对）"
        with _lock(pid):
            doc, data = _read(db, pid)
            try:
                item = _card(data, card_id)
                item["image_status"] = "failed"
                item["image_error"] = error
                _write(db, pid, doc, data)
            except Exception:
                db.rollback()
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "failed"
            job.error = error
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
        try:
            bible = _validate_visual_bible(data.get("visual_bible"))
        except ValueError as exc:
            raise HTTPException(400, f"请先重新执行 AI 起草，生成完整视觉圣经：{exc}") from exc
        stale_reasons = _source_stale_reasons(db, pid, data)
        if stale_reasons:
            raise HTTPException(400, "当前视觉定调输入已经过期，请重新起草：" + "；".join(stale_reasons))
        active_jobs = db.query(Job).filter(
            Job.project_id == pid,
            Job.kind.in_(["global_visual_direction_draft", "global_visual_direction_prompt_rewrite", "global_visual_direction_image"]),
            Job.status.in_(sorted(ACTIVE_STATUSES)),
        ).count()
        if active_jobs:
            raise HTTPException(409, f"当前还有 {active_jobs} 个视觉定调任务运行中，请等待完成后再发布")
        selected = []
        for item in data.get("cards", []):
            final = next((v for v in item.get("versions", []) if v.get("id") == item.get("final_version_id")), None)
            if final:
                selected.append({"card_id": item["id"], "title": item["title"], "purpose": item.get("purpose", ""), "prompt": final.get("prompt") or item.get("prompt", ""), "image_path": final["image_path"], "version_id": final["id"]})
        missing_final = [
            item.get("title") or item.get("id")
            for item in data.get("cards", [])
            if not item.get("final_version_id")
        ]
        if missing_final:
            raise HTTPException(400, "以下视觉定调卡尚未选择最终图片版本：" + "、".join(missing_final))
        if len(selected) != len(data.get("cards", [])):
            raise HTTPException(400, "存在失效的最终图片版本，请重新选择后再发布")
        next_revision = int(data.get("published_revision") or 0) + 1
        visual_skill_id = str(data.get("visual_skill_id") or "cinematic-stylized-3d")
        data["published_snapshot"] = {
            "revision": next_revision,
            "published_at": _now(),
            "visual_skill_id": visual_skill_id,
            "visual_skill": load_asset_style_skill(visual_skill_id),
            "visual_bible": bible,
            "source_provenance": dict(data.get("source_provenance") or {}),
            "cards": selected,
        }
        data["published_revision"] = next_revision
        data["status"] = "published"
        doc = _write(db, pid, doc, data)
        add_operation_log(db, project_id=pid, action="global_visual_direction.publish", message=f"发布全局视觉定调第 {next_revision} 版", detail={"revision": next_revision, "card_count": len(selected)})
        db.commit()
    return {"data": data, "version": doc.version}
