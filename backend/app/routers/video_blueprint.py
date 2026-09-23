"""Project-scoped reference-video → Director Blueprint API."""
from __future__ import annotations

import asyncio
import base64
import json
import secrets
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..models import Document, Job, Project
from ..services.ai_clients import vision_client
from ..services.operation_logs import add_operation_log
from ..services.job_submission import request_fingerprint, stamp_submission
from ..services.storage import project_data_dir
from ..services.video_reverse import VIDEO_EXTENSIONS, extract_frames, motion_activity_candidates, probe_video, sampling_plan, scene_candidates

router = APIRouter(prefix="/api/projects/{pid}/video-blueprint", tags=["video-blueprint"])
KIND = "video_blueprint"
MAX_BYTES = 250 * 1024 * 1024


class BlueprintCompileRequest(BaseModel):
    story_text: str = Field(default="", max_length=20000)
    selected_transfer_types: list[str] = Field(default_factory=lambda: ["camera", "performance", "action", "blocking", "composition", "cuts", "vfx", "rhythm"])
    asset_bindings: dict[str, str] = Field(default_factory=dict)
    target_model: str = "Seedance 2.0"


def _document(db: Session, pid: str) -> Document | None:
    return db.query(Document).filter_by(project_id=pid, kind=KIND).first()


def _state(doc: Document | None) -> dict[str, Any]:
    if not doc:
        return {"status": "empty", "blueprint": None, "sourceVideo": {}, "generatedPrompt": ""}
    try:
        state = json.loads(doc.data)
        if state.get("sourceVideo", {}).get("path") and not state.get("references"):
            ref_id = "ref_legacy"
            state.update({"activeReferenceId": ref_id, "references": [{"id": ref_id, **_snapshot(state)}]})
        return state
    except (TypeError, json.JSONDecodeError):
        return {"status": "failed", "error": "保存的 Blueprint 数据损坏"}


def _save(db: Session, pid: str, data: dict[str, Any], doc: Document | None = None) -> Document:
    doc = doc or _document(db, pid)
    payload = json.dumps(data, ensure_ascii=False)
    if doc:
        doc.data, doc.version, doc.updated_at = payload, int(doc.version or 0) + 1, datetime.now().isoformat(timespec="seconds")
    else:
        doc = Document(project_id=pid, kind=KIND, data=payload, version=1)
        db.add(doc)
    return doc


def fail_interrupted_analysis(db: Session, job: Job, error: str, *, retry_hint: str = "参考视频已保留，请重新分析。") -> bool:
    """Release a reverse-video document still pointing at an interrupted job."""
    doc = _document(db, job.project_id)
    state = _state(doc)
    if state.get("status") != "analyzing" or state.get("analysisJobId") != job.id:
        return False
    state.update({
        "status": "failed",
        "analysisJobId": "",
        "error": f"{error}。{retry_hint}",
        "updatedAt": datetime.now().isoformat(timespec="seconds"),
    })
    _archive_active(state)
    _save(db, job.project_id, state, doc)
    return True


_REFERENCE_FIELDS = ("status", "sourceVideo", "blueprint", "generatedPrompt", "error", "analysisJobId", "analysisFrames", "storyText", "selectedTransferTypes", "assetBindings", "targetModel", "updatedAt")

def _snapshot(state: dict[str, Any]) -> dict[str, Any]:
    return {key: state.get(key) for key in _REFERENCE_FIELDS if key in state}

def _archive_active(state: dict[str, Any]) -> None:
    active = str(state.get("activeReferenceId") or "")
    if not active:
        return
    refs = list(state.get("references") or [])
    for index, item in enumerate(refs):
        if str(item.get("id")) == active:
            refs[index] = {**item, **_snapshot(state)}
            break
    state["references"] = refs

def _activate(state: dict[str, Any], reference: dict[str, Any]) -> None:
    state.update(_snapshot(reference))
    state["activeReferenceId"] = reference["id"]


def _ensure_analysis_idle(state: dict[str, Any]) -> None:
    if state.get("status") == "analyzing":
        raise HTTPException(409, "参考视频正在分析，请等待任务结束后再修改参考视频")


def _owned_analysis_state(db: Session, pid: str, job_id: str, source_path: str) -> tuple[Document, dict[str, Any]]:
    doc = _document(db, pid)
    state = _state(doc)
    if not doc or state.get("status") != "analyzing" or state.get("analysisJobId") != job_id or (state.get("sourceVideo") or {}).get("path") != source_path:
        raise RuntimeError("参考视频或分析任务已变化，旧任务结果不会覆盖当前蓝图")
    return doc, state


@router.post("/select/{reference_id}")
def select_reference(pid: str, reference_id: str, db: Session = Depends(get_db)):
    doc = _document(db, pid); state = _state(doc); _ensure_analysis_idle(state); _archive_active(state)
    reference = next((item for item in state.get("references") or [] if str(item.get("id")) == reference_id), None)
    if not reference: raise HTTPException(404, "参考视频不存在")
    _activate(state, reference); saved = _save(db, pid, state, doc); db.commit()
    return {"ok": True, "data": state, "version": saved.version}


@router.delete("/references/{reference_id}")
def delete_reference(pid: str, reference_id: str, db: Session = Depends(get_db)):
    """Delete only one reference video's data; never touches project assets."""
    doc = _document(db, pid); state = _state(doc); _ensure_analysis_idle(state); _archive_active(state)
    refs = list(state.get("references") or [])
    reference = next((item for item in refs if str(item.get("id")) == reference_id), None)
    if not reference:
        raise HTTPException(404, "参考视频不存在")
    if reference.get("status") == "analyzing":
        raise HTTPException(409, "该参考视频正在分析，请等待完成或先取消任务")
    relative = str((reference.get("sourceVideo") or {}).get("path") or "")
    file_path = project_data_dir(pid) / relative
    root = project_data_dir(pid).resolve()
    if relative and file_path.resolve().is_relative_to(root):
        file_path.unlink(missing_ok=True)
    shutil.rmtree(project_data_dir(pid) / "video-blueprint" / "frames" / reference_id, ignore_errors=True)
    refs = [item for item in refs if str(item.get("id")) != reference_id]
    state["references"] = refs
    if state.get("activeReferenceId") == reference_id:
        if refs:
            _activate(state, refs[0])
        else:
            state.update({"status": "empty", "sourceVideo": {}, "blueprint": None, "generatedPrompt": "", "error": "", "analysisJobId": "", "analysisFrames": {}, "activeReferenceId": ""})
    saved = _save(db, pid, state, doc)
    add_operation_log(db, project_id=pid, action="video_blueprint.reference.delete", message="删除参考视频", detail={"reference_id": reference_id, "path": relative})
    db.commit()
    return {"ok": True, "active_reference_id": state.get("activeReferenceId", ""), "version": saved.version}


@router.get("")
def get_blueprint(pid: str, db: Session = Depends(get_db)):
    doc = _document(db, pid)
    state = _state(doc)
    if state.get("status") == "analyzing" and state.get("analysisJobId"):
        job = db.query(Job).filter_by(id=state["analysisJobId"], project_id=pid, kind="video_blueprint_analyze").first()
        if job and job.status in {"success", "failed", "canceled", "unknown", "resubmit_allowed"}:
            uncertain = job.status == "unknown"
            message = "分析任务状态待确认" if uncertain else (job.error or "分析任务已结束，但结果未保存")
            hint = "参考视频已保留；请先在任务中心确认供应商状态，暂勿重复分析。" if uncertain else "参考视频已保留，请重新分析。"
            if fail_interrupted_analysis(db, job, message, retry_hint=hint):
                db.commit()
                doc = _document(db, pid)
                state = _state(doc)
    return {"data": state, "version": int(doc.version or 0) if doc else 0}


@router.post("/upload")
async def upload_reference_video(pid: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    _ensure_analysis_idle(_state(_document(db, pid)))
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in VIDEO_EXTENSIONS:
        raise HTTPException(400, "参考视频仅支持 MP4、MOV、WebM 或 MKV")
    content = await file.read()
    if not content or len(content) > MAX_BYTES:
        raise HTTPException(413, "参考视频必须小于 250MB")
    folder = project_data_dir(pid) / "video-blueprint"
    folder.mkdir(parents=True, exist_ok=True)
    relative = f"video-blueprint/reference-{secrets.token_hex(5)}{suffix}"
    path = project_data_dir(pid) / relative
    path.write_bytes(content)
    try:
        metadata = probe_video(path)
    except Exception as exc:
        path.unlink(missing_ok=True)
        raise HTTPException(400, str(exc)) from exc
    doc = _document(db, pid)
    state = _state(doc)
    try:
        _ensure_analysis_idle(state)
    except HTTPException:
        path.unlink(missing_ok=True)
        raise
    _archive_active(state)
    ref_id = f"ref_{secrets.token_hex(5)}"
    state.update({"status": "uploaded", "sourceVideo": {"path": relative, "name": file.filename or path.name, **metadata}, "blueprint": None, "generatedPrompt": "", "error": "", "analysisJobId": "", "activeReferenceId": ref_id})
    state["references"] = [*(state.get("references") or []), {"id": ref_id, **_snapshot(state)}]
    saved = _save(db, pid, state, doc)
    add_operation_log(db, project_id=pid, action="video_blueprint.upload", message="上传参考视频", detail={"duration": metadata["duration"], "path": relative})
    db.commit()
    return {"ok": True, "sourceVideo": state["sourceVideo"], "version": saved.version}


@router.post("/analyze")
async def analyze(pid: str, db: Session = Depends(get_db)):
    doc = _document(db, pid)
    state = _state(doc)
    source = state.get("sourceVideo") or {}
    if not source.get("path"):
        raise HTTPException(400, "请先上传参考视频")
    if not vision_client.is_configured:
        raise HTTPException(400, "未配置视觉模型。请在设置中配置 Qwen 或 Kimi Vision 后再分析参考视频。")
    if state.get("status") == "analyzing":
        raise HTTPException(409, "该参考视频正在分析")
    job = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="video_blueprint_analyze", status="running", result=json.dumps({"stage": "queued", "message": "准备读取视频元数据"}, ensure_ascii=False))
    stamp_submission(
        job,
        fingerprint=request_fingerprint({"kind": "video_blueprint_analyze", "source_path": source["path"], "reference_id": state.get("activeReferenceId")}),
        provider="vision_llm",
        resume_data={"source_path": source["path"], "reference_id": state.get("activeReferenceId")},
    )
    db.add(job)
    state["status"], state["error"], state["analysisJobId"] = "analyzing", "", job.id
    _save(db, pid, state, doc)
    db.commit()
    asyncio.create_task(_run_analysis(pid, job.id))
    return {"job_id": job.id}


def _frame_data_uri(path: Path) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _select_vision_frames(
    global_frames: list[dict[str, Any]],
    motion_frames: list[dict[str, Any]],
    temporal_frames: list[dict[str, Any]],
    verification_frames: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    *,
    limit: int = 24,
) -> list[dict[str, Any]]:
    """Select a bounded, time-balanced set without dropping cut verification.

    A chronological ``[:24]`` favours the opening seconds and can silently
    exclude a later FFmpeg candidate.  Every candidate instead receives one
    before, nearest and after verification frame; global and temporal frames
    preserve the within-shot sequence around those mandatory probes.
    """
    selected: dict[tuple[float, str], dict[str, Any]] = {}

    def add(frame: dict[str, Any]) -> None:
        if len(selected) < limit:
            selected.setdefault((float(frame["timestamp"]), str(frame["filename"])), frame)

    # Candidate validation is mandatory and has highest priority.
    for candidate in sorted(candidates, key=lambda item: float(item["timestamp"])):
        point = float(candidate["timestamp"])
        before = [frame for frame in verification_frames if float(frame["timestamp"]) < point]
        after = [frame for frame in verification_frames if float(frame["timestamp"]) > point]
        nearest = min(verification_frames, key=lambda frame: abs(float(frame["timestamp"]) - point), default=None)
        if before:
            add(max(before, key=lambda frame: float(frame["timestamp"])))
        if nearest:
            add(nearest)
        if after:
            add(min(after, key=lambda frame: float(frame["timestamp"])))
    for frames in (global_frames, temporal_frames, motion_frames, verification_frames):
        for frame in sorted(frames, key=lambda item: float(item["timestamp"])):
            add(frame)
    return sorted(selected.values(), key=lambda item: float(item["timestamp"]))


def _empty_shot(index: int, start: float, end: float, transition: str = "continuous") -> dict[str, Any]:
    return {"id": f"shot_{index:02d}", "startTime": start, "endTime": end, "targetDuration": round(end - start, 3), "minimumDuration": round(max(0.2, end - start - 0.15), 3), "transition": transition,
        "camera": {}, "performance": {}, "action": {}, "blocking": {}, "composition": {}, "frameGeometry": {}, "vfx": [], "events": [], "temporalLocks": {},
        "hardLocks": {}, "failureConditions": [], "keyframeAnchors": [], "continuityLocks": [], "confidence": "low"}


def _normalise_event(event: Any, shot: dict[str, Any], fps: float, index: int) -> dict[str, Any]:
    source = event if isinstance(event, dict) else {}
    label = str(event if isinstance(event, str) else source.get("sourceContent") or source.get("description") or source.get("name") or f"event_{index:02d}")
    event_id, _, readable = label.partition("_")
    timestamp = float(source.get("timestamp") if source.get("timestamp") is not None else shot["startTime"])
    timestamp = round(min(max(timestamp, float(shot["startTime"])), float(shot["endTime"])), 3)
    source_content = str(source.get("sourceContent") or readable or label)
    event_function = str(source.get("eventFunction") or source.get("semanticFunction") or source_content)
    director_function = str(source.get("directorFunction") or f"保留该视觉事件的发生时间、空间方向与叙事功能：{event_function}")
    return {
        "id": str(source.get("id") or event_id or f"E{index:02d}"),
        "sourceContent": source_content,
        "eventFunction": event_function,
        "directorFunction": director_function,
        "targetContent": str(source.get("targetContent") or "由 Story Adapter 根据用户剧情适配，不得删除导演功能"),
        "nonSubstitutable": bool(source.get("nonSubstitutable", True)),
        "timestamp": timestamp,
        "frameIndex": int(source.get("frameIndex") if source.get("frameIndex") is not None else round(timestamp * fps)),
        "confidence": str(source.get("confidence") or shot.get("confidence") or "low").lower(),
    }


def _complete_shot_contract(shot: dict[str, Any], fps: float) -> None:
    target = round(float(shot["endTime"]) - float(shot["startTime"]), 3)
    minimum = round(max(0.2, min(target, float(shot.get("minimumDuration") or target - 0.15))), 3)
    shot["targetDuration"], shot["minimumDuration"] = target, minimum
    supplied_locks = shot.get("temporalLocks") if isinstance(shot.get("temporalLocks"), dict) else {}
    shot["temporalLocks"] = {
        **supplied_locks,
        "mustStartAt": round(float(shot["startTime"]), 3),
        "mustNotStartBefore": round(max(0.0, float(shot["startTime"]) - 1 / max(fps, 1)), 3),
        "mustEndBy": round(float(shot["endTime"]), 3),
        "targetDuration": target,
        "minimumDuration": minimum,
        "doNotCompress": bool(supplied_locks.get("doNotCompress", True)),
        "doNotSkip": bool(supplied_locks.get("doNotSkip", True)),
        "doNotMerge": bool(supplied_locks.get("doNotMerge", True)),
    }
    shot["events"] = [_normalise_event(event, shot, fps, index + 1) for index, event in enumerate(shot.get("events") or [])]
    if not shot.get("performance"):
        blocking_text = json.dumps(shot.get("blocking") or {}, ensure_ascii=False).upper()
        shot["performance"] = ({"status": "not_observed", "confidence": "low", "note": "该镜头未可靠识别到角色表演，不得虚构"}
            if any(token in blocking_text for token in ("CHARACTER", "ENEMY")) else
            {"status": "not_applicable", "confidence": "high", "note": "该镜头没有可见角色表演"})
    shot["hardLocks"] = shot.get("hardLocks") if isinstance(shot.get("hardLocks"), dict) else {}
    shot["hardLocks"].update({"cutBoundary": shot.get("transition"), "protectedEventIds": [event["id"] for event in shot["events"] if event["nonSubstitutable"]]})
    if not isinstance(shot.get("failureConditions"), list) or not shot["failureConditions"]:
        shot["failureConditions"] = ["不得改变本镜头时间边界", "不得跳过、压缩或与相邻镜头合并"]
        if shot["events"]:
            shot["failureConditions"].append("不得删除或改写不可替代事件的导演功能")
    for key in ("keyframeAnchors", "continuityLocks"):
        if not isinstance(shot.get(key), list):
            shot[key] = []


TRANSITION_TYPES = {"hard_cut", "foreground_wipe", "body_occlusion", "whip_pan", "white_flash", "crash_zoom", "crash_pull_back", "continuous"}


def _normalise_blueprint(
    raw: dict[str, Any], metadata: dict[str, Any], candidates: list[dict[str, Any]],
    verified_transitions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    # Dedicated candidate verification is authoritative.  The broad Blueprint
    # pass may enrich its reason, but may not silently erase a verified cut.
    verified = verified_transitions if verified_transitions is not None else raw.get("verifiedTransitions")
    verified = verified if isinstance(verified, list) else []
    duration = float(metadata["duration"])
    transitions = [item for item in verified if isinstance(item, dict) and item.get("timestamp") is not None and 0 < float(item["timestamp"]) < duration]
    transitions = sorted(transitions, key=lambda item: float(item["timestamp"]))
    # Continuous motion, wipes and body occlusion remain events inside a shot;
    # they must never manufacture a cut boundary.
    cut_boundaries = [item for item in transitions if str(item.get("type")) == "hard_cut"]
    boundaries = [0.0, *[round(float(item["timestamp"]), 3) for item in cut_boundaries], duration]
    shots = [_empty_shot(i + 1, boundaries[i], boundaries[i + 1], str(transitions[i - 1].get("type") if i else "start")) for i in range(len(boundaries) - 1) if boundaries[i + 1] > boundaries[i]]
    supplied = raw.get("shots") if isinstance(raw.get("shots"), list) else []
    for index, shot in enumerate(shots):
        if index < len(supplied) and isinstance(supplied[index], dict):
            for key in ("camera", "performance", "action", "blocking", "composition", "frameGeometry", "vfx", "events", "temporalLocks", "hardLocks", "failureConditions", "keyframeAnchors", "continuityLocks", "confidence"):
                if key in supplied[index]: shot[key] = supplied[index][key]
            if not shot["frameGeometry"] and isinstance(supplied[index].get("composition"), dict):
                shot["frameGeometry"] = supplied[index]["composition"].get("frameGeometry") or {}
        _complete_shot_contract(shot, float(metadata.get("fps") or 25))
    global_rhythm = raw.get("globalRhythm") if isinstance(raw.get("globalRhythm"), dict) else {}
    return {"version": "3.1-mvp", "video": metadata, "cutCandidates": candidates, "verifiedTransitions": transitions, "shots": shots,
        "slots": raw.get("slots") if isinstance(raw.get("slots"), list) else [], "sceneAnchors": raw.get("sceneAnchors") if isinstance(raw.get("sceneAnchors"), list) else [],
        "globalRhythm": global_rhythm,
        "antiNormalization": raw.get("antiNormalization") if isinstance(raw.get("antiNormalization"), list) else global_rhythm.get("antiNormalization", []),
        "analysisVersion": "3.1-mvp"}


def _verification_triplet(frames: list[dict[str, Any]], timestamp: float) -> list[dict[str, Any]]:
    """Return the immediate before / closest / after frames for one candidate."""
    before = [frame for frame in frames if float(frame["timestamp"]) < timestamp]
    after = [frame for frame in frames if float(frame["timestamp"]) > timestamp]
    nearest = min(frames, key=lambda frame: abs(float(frame["timestamp"]) - timestamp))
    selected = [max(before, key=lambda frame: float(frame["timestamp"]))] if before else []
    selected.append(nearest)
    if after:
        selected.append(min(after, key=lambda frame: float(frame["timestamp"])))
    return selected


async def _verify_cut_candidates(
    frame_dir: Path, candidates: list[dict[str, Any]], verification_frames: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Run focused candidate verification before the broad director analysis."""
    verified: list[dict[str, Any]] = []
    for candidate in candidates:
        timestamp = float(candidate["timestamp"])
        triplet = _verification_triplet(verification_frames, timestamp)
        images = [_frame_data_uri(frame_dir / frame["filename"]) for frame in triplet]
        labels = "\n".join(f"图 {index + 1}: {frame['timestamp']:.3f}s" for index, frame in enumerate(triplet))
        prompt = f"""你只做一个 FFmpeg 候选切镜的三帧验证，不能分析整个视频。
候选时间：{timestamp:.3f}s。三张图严格按时间顺序：
{labels}
判断前后画面是否存在无法由连续摄影机/主体/背景运动解释的镜头切换。若主体、机位、景别或空间突然完全改变，必须判定 hard_cut；不要因为同一地点或相同天气而误判连续。
只返回 JSON：{{\"type\": \"hard_cut|foreground_wipe|body_occlusion|whip_pan|white_flash|crash_zoom|crash_pull_back|continuous\", \"confidence\": \"HIGH|MEDIUM|LOW\", \"reason\": \"简短中文依据\"}}。"""
        text = await asyncio.wait_for(
            vision_client.analyze_images(images, prompt, response_format={"type": "json_object"}, max_tokens=1024),
            timeout=150,
        )
        data = json.loads(text)
        transition_type = str(data.get("type") or data.get("cutType") or data.get("verdict") or "continuous").lower()
        if transition_type in {"no_cut", "no cut"}:
            transition_type = "continuous"
        if transition_type not in TRANSITION_TYPES:
            transition_type = "continuous"
        verified.append({
            "timestamp": timestamp,
            "frameIndex": int(candidate.get("frameIndex") or round(timestamp * 25)),
            "type": transition_type,
            "confidence": str(data.get("confidence") or "LOW").lower(),
            "reason": str(data.get("reason") or ""),
            "source": "candidate_verification",
        })
    return verified


async def _run_analysis(pid: str, job_id: str) -> None:
    db = SessionLocal()
    source_path = ""
    try:
        doc = _document(db, pid); state = _state(doc); source = state["sourceVideo"]
        source_path = str(source.get("path") or "")
        job = db.query(Job).filter_by(id=job_id).first()
        def stage(name: str, message: str, **detail: Any) -> None:
            if job:
                job.result = json.dumps({"stage": name, "message": message, **detail}, ensure_ascii=False)
                db.commit()
        path = project_data_dir(pid) / source["path"]
        stage("metadata", "正在读取视频参数")
        metadata = probe_video(path)
        stage("candidates", "正在检测候选切镜与高运动区域", total_frames=metadata["totalFrames"])
        candidates = scene_candidates(path, float(metadata["fps"])); motion = motion_activity_candidates(path, float(metadata["fps"])); plan = sampling_plan(metadata, candidates, motion)
        stage("frames", "正在抽取全局、运动区和候选点高密度帧", candidate_count=len(candidates), motion_count=len(motion))
        frame_dir = project_data_dir(pid) / "video-blueprint" / "frames" / str(state.get("activeReferenceId") or "legacy")
        global_frames = extract_frames(path, frame_dir, plan["global"], label="global")
        motion_frames = extract_frames(path, frame_dir, plan["motion"], label="motion")
        temporal_frames = extract_frames(path, frame_dir, plan["temporal"], label="temporal")
        verify_frames = extract_frames(path, frame_dir, plan["verification"], label="verify")
        stage("verification", "正在逐点验证候选切镜", candidate_count=len(candidates))
        verified_transitions = await _verify_cut_candidates(frame_dir, candidates, verify_frames)
        stage("vision", "正在分析镜内时间序列与导演蓝图", candidate_count=len(candidates))
        selected_frames = _select_vision_frames(global_frames, motion_frames, temporal_frames, verify_frames, candidates)
        images = [_frame_data_uri(frame_dir / item["filename"]) for item in selected_frames]
        from .settings import load_video_reverse_blueprint_skill
        prompt = load_video_reverse_blueprint_skill() + f"""

视频硬边界：总时长严格为 {metadata['duration']:.3f} 秒（最后有效帧约 {metadata['totalFrames'] - 1}）。所有 timestamp 必须在 0 到 {metadata['duration']:.3f} 之间，任何超出该范围的事件一律禁止输出。连续 / foreground_wipe / body_occlusion / whip_pan / crash_zoom / crash_pull_back 不是镜头边界，只有 hard_cut 才可新建 Shot。

送入图像的严格时间顺序（第 N 张图 = 以下第 N 项）：
{chr(10).join(f"{i + 1}. {item['timestamp']:.3f}s" for i, item in enumerate(selected_frames))}

请对按时间排序的图像执行上述规则。候选切镜已经通过独立高密度帧验证，以下为不可推翻的验证结果；只允许据此分镜：
{json.dumps(verified_transitions, ensure_ascii=False)}

每个 shots 项必须严格输出：camera、performance、action、blocking、composition、frameGeometry、vfx、events、keyframeAnchors、continuityLocks、confidence。events 中每项必须是 object，并包含 sourceContent、eventFunction、directorFunction、targetContent、nonSubstitutable、timestamp、frameIndex；禁止只返回事件名称字符串。时间锁、时间预算、Hard Locks 和 Failure Conditions 将由系统根据真实切镜确定性生成，模型不得虚构或延长镜头边界。保持描述精确简洁。

只返回一个 JSON object，顶层为 verifiedTransitions、shots、slots、sceneAnchors、globalRhythm、antiNormalization。FFmpeg 候选只可作为验证线索，不能直接复制为真实切镜。"""
        raw: dict[str, Any] | None = None
        last_error = ""
        # Structured mode plus bounded retries: never recover JSON with regex.
        for attempt in range(2):
            try:
                text = await asyncio.wait_for(
                    vision_client.analyze_images(images, prompt + f"\n这是第 {attempt + 1} 次尝试：输出必须是合法 JSON。", response_format={"type": "json_object"}, max_tokens=4096),
                    timeout=420,
                )
                candidate = json.loads(text)
                if not isinstance(candidate, dict):
                    raise ValueError("顶层不是 JSON object")
                raw = candidate
                break
            except asyncio.TimeoutError:
                last_error = "视觉模型超过 420 秒未返回；已停止本轮，避免无限等待"
                break
            except Exception as exc:
                last_error = str(exc)
        if raw is None:
            raise RuntimeError(f"视觉模型没有返回有效的结构化 Blueprint JSON：{last_error[:300]}")
        blueprint = _normalise_blueprint(raw, metadata, candidates, verified_transitions)
        # A prompt compiled from an older Blueprint must never survive a new
        # analysis and appear current in the UI.
        current_doc, current_state = _owned_analysis_state(db, pid, job_id, source_path)
        current_state.update({"status": "ready", "blueprint": blueprint, "generatedPrompt": "", "analysisFrames": {"global": global_frames, "motion": motion_frames, "temporal": temporal_frames, "verification": verify_frames}, "error": "", "analysisJobId": "", "updatedAt": datetime.now().isoformat(timespec="seconds")})
        _archive_active(current_state); _save(db, pid, current_state, current_doc)
        job.status, job.result = "success", json.dumps({"stage": "done", "message": "参考视频分析完成", "shot_count": len(blueprint["shots"])}, ensure_ascii=False)
        add_operation_log(db, project_id=pid, action="video_blueprint.analyze", message="参考视频分析完成", detail={"job_id": job_id, "shots": len(blueprint["shots"])})
        db.commit()
    except Exception as exc:
        doc = _document(db, pid); state = _state(doc)
        if state.get("analysisJobId") == job_id and (state.get("sourceVideo") or {}).get("path") == source_path:
            state.update({"status": "failed", "error": str(exc)[:600], "analysisJobId": ""})
            _archive_active(state); _save(db, pid, state, doc)
        job = db.query(Job).filter_by(id=job_id).first()
        if job: job.status, job.error, job.result = "failed", str(exc)[:600], json.dumps({"stage": "error"}, ensure_ascii=False)
        db.commit()
    finally:
        db.close()


def _compile_blueprint_prompt(
    blueprint: dict[str, Any], story_text: str, selected_transfer_types: list[str],
    asset_bindings: dict[str, str], assets: dict[str, dict[str, Any]], target_model: str,
) -> str:
    video = blueprint.get("video") or {}
    selected = set(selected_transfer_types)
    lines = [
        f"目标模型：{target_model}",
        f"总时长硬锁：{float(video.get('duration') or 0):.2f}s；FPS：{float(video.get('fps') or 0):g}。",
        "这是目标故事的可执行导演提示词。角色和内容可以适配，但时间锁、真实切镜、不可替代事件及用户选择保留的导演语言不得改变。",
        f"目标剧情：{story_text or '按项目剧本适配'}",
        "执行优先级：时间锁/时间预算 > 真实切镜 > 不可替代事件 > Event Semantic Lock > 构图锚点 > Camera Path/Roll > 动作/站位/表演 > VFX > 资产 > 场景 > 连续性 > Anti-Normalization。",
    ]
    if asset_bindings:
        lines.append("\n【资产绑定】")
        for slot, asset_id in asset_bindings.items():
            asset = assets.get(asset_id, {})
            lines.append(f"@{asset.get('name') or asset_id} = {slot}；只替换资产身份，不改变其导演功能。")
    hard_cuts = [item for item in blueprint.get("verifiedTransitions") or [] if item.get("type") == "hard_cut"]
    lines.append("\n【真实切镜锁】")
    lines.append("；".join(f"{float(item['timestamp']):.3f}s hard_cut（置信度 {item.get('confidence', 'low')}）" for item in hard_cuts) or "全片连续镜头，无真实硬切")
    if blueprint.get("sceneAnchors"):
        lines.append("\n【场景固定锚点】\n" + json.dumps(blueprint["sceneAnchors"], ensure_ascii=False))
    anti_normalization = blueprint.get("antiNormalization") or (blueprint.get("globalRhythm") or {}).get("antiNormalization") or []
    if anti_normalization:
        lines.append("\n【ANTI-NORMALIZATION】\n" + "；".join(map(str, anti_normalization)))
    lines.append("\n【逐镜头导演蓝图】")
    for shot in blueprint.get("shots") or []:
        locks = shot.get("temporalLocks") or {}
        lines.extend([
            f"\nSHOT {shot['id']}｜{float(shot['startTime']):.3f}–{float(shot['endTime']):.3f}s｜入镜方式 {shot.get('transition', 'continuous')}",
            f"TIME LOCK：MUST START AT {float(locks.get('mustStartAt', shot['startTime'])):.3f}s；MUST NOT START BEFORE {float(locks.get('mustNotStartBefore', shot['startTime'])):.3f}s；MUST END BY {float(locks.get('mustEndBy', shot['endTime'])):.3f}s；TARGET DURATION {float(locks.get('targetDuration', shot.get('targetDuration', 0))):.3f}s；MINIMUM DURATION {float(locks.get('minimumDuration', shot.get('minimumDuration', 0))):.3f}s。",
            "DO NOT COMPRESS / DO NOT SKIP / DO NOT MERGE。",
        ])
        for key in ("camera", "performance", "action", "blocking", "composition", "frameGeometry", "vfx"):
            if key in selected or (key == "frameGeometry" and "composition" in selected):
                value = shot.get(key)
                if value:
                    lines.append(f"{key}：{json.dumps(value, ensure_ascii=False)}")
        for event in shot.get("events") or []:
            if not isinstance(event, dict):
                continue
            lines.append(
                f"EVENT {event.get('id', '')} @ {float(event.get('timestamp', shot['startTime'])):.3f}s / frame {int(event.get('frameIndex', 0))}："
                f"Source Content={event.get('sourceContent', '')}；Event Function={event.get('eventFunction', '')}；"
                f"Director Function={event.get('directorFunction', '')}；Target Content={event.get('targetContent', '')}；"
                f"NON-SUBSTITUTABLE={'YES' if event.get('nonSubstitutable') else 'NO'}。"
            )
        if shot.get("keyframeAnchors"):
            lines.append("KEYFRAME COMPOSITION ANCHORS：" + json.dumps(shot["keyframeAnchors"], ensure_ascii=False))
        if shot.get("hardLocks"):
            lines.append("HARD LOCKS：" + json.dumps(shot["hardLocks"], ensure_ascii=False))
        if shot.get("continuityLocks"):
            lines.append("CONTINUITY LOCKS：" + json.dumps(shot["continuityLocks"], ensure_ascii=False))
        if shot.get("failureConditions"):
            lines.append("COMPOSITION FAILURE CONDITIONS：" + "；".join(map(str, shot["failureConditions"])))
    lines.append("\n若无法完成所有微动作，只能删减非关键微动作；不得提前后续事件，不得删除核心镜头时间、真实切镜和不可替代事件。")
    return "\n".join(lines)


@router.post("/compile")
def compile_prompt(pid: str, body: BlueprintCompileRequest, db: Session = Depends(get_db)):
    doc = _document(db, pid); state = _state(doc); blueprint = state.get("blueprint")
    if state.get("status") != "ready" or not isinstance(blueprint, dict): raise HTTPException(400, "请先完成参考视频分析")
    asset_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    assets = {str(item.get("id")): item for item in (json.loads(asset_doc.data).get("assets") if asset_doc else []) or [] if isinstance(item, dict)}
    missing = [asset_id for asset_id in body.asset_bindings.values() if asset_id and asset_id not in assets]
    if missing:
        raise HTTPException(400, f"绑定的项目资产不存在或已删除：{', '.join(sorted(set(missing)))}")
    prompt = _compile_blueprint_prompt(blueprint, body.story_text, body.selected_transfer_types, body.asset_bindings, assets, body.target_model)
    state.update({"storyText": body.story_text, "selectedTransferTypes": body.selected_transfer_types, "assetBindings": body.asset_bindings, "targetModel": body.target_model, "generatedPrompt": prompt, "updatedAt": datetime.now().isoformat(timespec="seconds")})
    _archive_active(state); saved = _save(db, pid, state, doc); db.commit()
    return {"prompt": prompt, "version": saved.version}
