"""画布和构图图生成路由。"""
from __future__ import annotations

import asyncio
import base64
import json
import math
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from io import BytesIO
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from PIL import Image, ImageDraw, ImageOps
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import Document, Job, Project
from ..services.ai_clients import ark_video_client, image_gen_client, runninghub_cn_video_client, runninghub_workflow_client
from ..services.operation_logs import add_operation_log
from ..services.provenance import stable_fingerprint
from ..services.job_submission import find_active_duplicate, find_active_target, request_fingerprint, stamp_submission
from ..services.character_scale import canonical_height_m, character_scale_entries, scale_contract_text
from ..services.storage import project_data_dir, storyboard_dir
from ..services.document_backups import backup_document_snapshot

router = APIRouter(prefix="/api/projects/{pid}/storyboard", tags=["storyboard"])

# ── 并发安全：每个 project 一把 storyboard 写入锁 ──
_storyboard_locks: dict[str, threading.Lock] = {}
_storyboard_locks_guard = threading.Lock()
MAX_NODE_VERSIONS = 20
VIDEO_REFERENCE_MAX_EDGE = 2048
VIDEO_REFERENCE_JPEG_QUALITY = 92
# Keep a margin below the provider's undocumented HTTP body ceiling. We reject
# visibly rather than silently dropping a character or scene reference.
VIDEO_REQUEST_SAFE_BYTES = 18 * 1024 * 1024
# Seedance documents a 15.2s combined reference-audio limit.  Keep enough
# room for MP3 encoder delay/padding on every clip; the provider measures the
# decoded container duration, which can be slightly longer than frame math.
VIDEO_REFERENCE_AUDIO_SAFE_SECONDS = 14.0
# 批量构图图不能把几十个任务同时推给上游。这个限制覆盖所有批次，避免多个
# 浏览器页面同时点击“批量生成”时又形成一次突发流量。
_batch_render_semaphore = asyncio.Semaphore(3)


def _get_storyboard_lock(pid: str) -> threading.Lock:
    """获取 project 级别的 storyboard 写入锁（防止并发覆盖）。"""
    with _storyboard_locks_guard:
        if pid not in _storyboard_locks:
            _storyboard_locks[pid] = threading.Lock()
    return _storyboard_locks[pid]


def _persist_storyboard_node_job(
    db: Session, pid: str, node_id: str, job_id: str | None, status: str,
    *, error: str = "", expected_job_id: str | None = None,
) -> None:
    """把任务归属原子写入画布节点，页面离开也不会丢失追踪关系。"""
    with _get_storyboard_lock(pid):
        doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
        if not doc:
            return
        try:
            storyboard = json.loads(doc.data)
        except (TypeError, json.JSONDecodeError):
            return
        changed = False
        for node in storyboard.get("nodes", []):
            data = node.get("data") if isinstance(node.get("data"), dict) else None
            if data is None:
                continue
            if str(node.get("id")) != node_id and str(data.get("segmentId") or "") != node_id:
                continue
            # 老任务完成/失败时不能清掉后来重新提交的新任务。
            if expected_job_id and data.get("renderJobId") != expected_job_id:
                continue
            if not expected_job_id and job_id is not None and data.get("renderJobId") not in (None, "", job_id):
                continue
            data["renderJobId"] = job_id
            data["status"] = status
            if error:
                data["generationError"] = error
            elif "generationError" in data:
                data.pop("generationError", None)
            changed = True
            break
        if changed:
            doc.data = json.dumps(storyboard, ensure_ascii=False)
            doc.version = int(doc.version or 0) + 1


def _job_result_dict(job: Job | None) -> dict:
    """安全读取任务进度，并保留批次追踪字段。"""
    if not job or not job.result:
        return {}
    try:
        value = json.loads(job.result)
        return value if isinstance(value, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def _batch_tracking_fields(job: Job | None) -> dict:
    data = _job_result_dict(job)
    return {
        key: data[key]
        for key in ("batch_id", "queue_index", "queue_total")
        if data.get(key) is not None
    }


def _extract_shot_count(visual_prompt: str) -> int:
    """从结构化提示词读取镜头数，并兼容历史自然语言提示词。

    新提示词以“镜头数：N”为唯一正式契约；历史内容没有该字段时，才退回到
    “N 个镜头”、编号镜头或清晰的转场符号。明确说明单一连续镜头时绝不因
    景别变化而拆格。
    """
    text = visual_prompt or ""
    for pattern in (
        r"镜头数\s*[：:]\s*(\d+)",
        r"(\d+)\s*个镜头",
        r"镜头数量\s*[：:]\s*(\d+)",
    ):
        match = re.search(pattern, text)
        if match:
            return max(1, min(int(match.group(1)), 16))

    if re.search(r"单一无内部剪辑|单一连续镜头|单镜头|只有\s*1\s*个镜头", text):
        return 1

    numbered = {int(value) for value in re.findall(r"(?:^|\n)\s*镜头\s*(\d+)\s*[：:]", text)}
    if len(numbered) > 1:
        return min(len(numbered), 16)

    # 旧提示词常把镜头切换写成“全景→中景”而没有镜头数。这里仅作为兼容，
    # 不把“可含内部切换”等模糊描述计入，避免误拆真正的一镜到底。
    transitions = re.findall(r"(?:硬切|切至|切换至|转至|→)", text)
    if transitions:
        return min(len(transitions) + 1, 16)
    return 1


def _storyboard_grid_size(shot_count: int) -> int:
    """Use a square grid so both each cell and the whole board remain 16:9."""
    return 1 if shot_count <= 1 else math.ceil(math.sqrt(shot_count))


def _extract_shot_descriptions(visual_prompt: str, shot_count: int) -> list[str]:
    matches = re.finditer(
        r"(?ms)^\s*镜头\s*(\d+)\s*[：:]\s*(.*?)(?=^\s*镜头\s*\d+\s*[：:]|\Z)",
        visual_prompt or "",
    )
    found = {int(match.group(1)): match.group(2).strip() for match in matches}
    return [found.get(index, f"按完整片段提示词执行第 {index} 个镜头。") for index in range(1, shot_count + 1)]


def _storyboard_layout_template_data_uri(shot_count: int) -> str:
    """A visual layout reference for one single generated storyboard board."""
    grid = _storyboard_grid_size(shot_count)
    width, height, gap = 2048, 1152, 12
    cell_h = (height - (grid + 1) * gap) // grid
    cell_w = cell_h * 16 // 9
    origin_x = (width - (grid * cell_w + (grid - 1) * gap)) // 2
    image = Image.new("RGB", (width, height), "#f8f8f8")
    draw = ImageDraw.Draw(image)
    for index in range(grid * grid):
        row, col = divmod(index, grid)
        x = origin_x + col * (cell_w + gap)
        y = gap + row * (cell_h + gap)
        draw.rectangle((x, y, x + cell_w, y + cell_h), outline="#111111", width=5)
    output = BytesIO()
    image.save(output, format="PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")


async def _run_queued_storyboard_render(
    pid: str,
    job_id: str,
    segment_id: str,
    prompt: str,
    asset_path_map: dict[str, str],
    model_name: str,
    reference_images: list[dict],
    mode: str,
) -> None:
    """批量任务的受控入口：排队时不占用上游并发，运行时最多三张。"""
    from ..database import SessionLocal

    async with _batch_render_semaphore:
        db = SessionLocal()
        try:
            job = db.query(Job).filter_by(id=job_id).first()
            if not job or job.status in {"success", "failed", "canceled"}:
                return
            job.status = "running"
            job.result = json.dumps({
                **_batch_tracking_fields(job),
                "stage": "submitting",
                "segment_id": segment_id,
                "prompt_source": "video_prompt" if prompt else "none",
            }, ensure_ascii=False)
            db.commit()
        finally:
            db.close()

        await _render_image(
            pid, job_id, segment_id, prompt, asset_path_map,
            model_name, reference_images, mode,
        )


def _video_provider_and_model(model: str | None) -> tuple[str, str | None]:
    """把画布模型值解析为独立供应商与供应商模型，并兼容旧 runninghub 值。"""
    value = str(model or "").strip()
    lowered = value.lower()
    if lowered in {"runninghub", "runninghub_cn", "runninghub-cn"}:
        return "runninghub_cn", runninghub_cn_video_client.default_model
    if lowered.startswith("runninghub-cn-"):
        return "runninghub_cn", runninghub_cn_video_client.canonical_model(lowered)
    return "ark", None if lowered in {"", "default", "ark"} else value


def _normalize_video_duration(model: str | None, duration: int, provider: str = "ark") -> int:
    """按火山 Seedance 模型支持范围校正时长。

    中文说明：Seedance 2.0 Mini 官方支持 4-15 秒；用户片段如果少于 4 秒，
    这里自动提到 4 秒，避免提交后被火山接口拒绝。
    """
    model_name = (model or (runninghub_cn_video_client.default_model if provider == "runninghub_cn" else ark_video_client.default_model) or "").lower()
    if provider == "runninghub_cn":
        minimum = 5 if model_name == "minimax-h3" else 4 if model_name in {"seedance-2.0", "seedance-2.0-mini"} else 2
        maximum = 15 if model_name in {"seedance-2.0", "seedance-2.0-mini", "minimax-h3"} else 30
        return max(minimum, min(int(duration or 5), maximum))
    max_duration = 30 if "2-5" in model_name or "2.5" in model_name else 15
    return max(4, min(int(duration or 5), max_duration))


def _normalize_video_resolution(provider: str, model: str | None, resolution: str) -> str:
    """应用每个视频模型的真实分辨率能力，默认优先最低成本档。"""
    value = str(resolution or "480p").lower()
    if provider == "ark":
        return "480p"
    model_name = str(model or "").lower()
    if model_name == "minimax-h3":
        return "2K"
    if model_name == "wan-3.0":
        return value if value in {"480p", "720p", "1080p"} else "480p"
    if model_name == "seedance-2.0":
        return value if value in {"480p", "720p", "1080p"} else "480p"
    return value if value in {"480p", "720p"} else "480p"


def _estimate_video_cost(usage: dict[str, int]) -> dict | None:
    """把 usage 换算成本地估算金额（元）。

    单价来自设置面板 ark_video_price_per_mtok（元/百万 tokens，输入不含视频），
    可随火山限时折扣调整；仅用于本地估算，精确值以账单为准。
    """
    tokens = usage.get("completion_tokens") or usage.get("total_tokens")
    if not tokens:
        return None
    price = float(getattr(settings, "ark_video_price_per_mtok", 9.2) or 9.2)
    return {
        "tokens": int(tokens),
        "price_per_mtok": price,
        "estimated_cost": round(int(tokens) / 1_000_000 * price, 4),
    }


def _append_node_version(data: dict, version: dict, current_field: str, current_url: str):
    """追加生成版本，同时保留 imageUrl/videoUrl 作为当前版本指针。

    这样旧前端仍然可以直接读 imageUrl/videoUrl，新前端可以从 versions 找历史结果。
    """
    versions = data.get("versions")
    if not isinstance(versions, list):
        versions = []
    version_id = str(version.get("id") or "")
    versions = [item for item in versions if not isinstance(item, dict) or item.get("id") != version_id]
    versions.append(version)
    data["versions"] = versions[-MAX_NODE_VERSIONS:]
    if data.get("renderJobId") in (None, "", version.get("jobId")):
        data["currentVersionId"] = version.get("id")
        data[current_field] = current_url


@router.get("")
def get_storyboard(pid: str, db: Session = Depends(get_db)):
    doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    if not doc:
        return {"nodes": [], "edges": [], "_version": 0}
    storyboard = json.loads(doc.data)
    ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    episode_data = json.loads(ep_doc.data) if ep_doc else {}
    annotated = _annotate_storyboard_input_changes(storyboard, episode_data)
    annotated["_version"] = int(doc.version or 0)
    return annotated


def _annotate_storyboard_input_changes(storyboard: dict, episode_data: dict) -> dict:
    """Mark generated video nodes stale without deleting or switching versions."""
    nodes = [node for node in storyboard.get("nodes", []) if isinstance(node, dict)]
    node_by_id = {str(node.get("id") or ""): node for node in nodes}
    incoming: dict[str, list[dict]] = {}
    for edge in storyboard.get("edges", []):
        if not isinstance(edge, dict):
            continue
        source = node_by_id.get(str(edge.get("source") or ""))
        target_id = str(edge.get("target") or "")
        if not source or source.get("type") == "storyboardNode":
            continue
        data = source.get("data") if isinstance(source.get("data"), dict) else {}
        if source.get("type") != "assetNode" or not data.get("imageUrl"):
            continue
        incoming.setdefault(target_id, []).append({
            "url": data.get("imageUrl"),
            "name": data.get("name") or data.get("assetId") or source.get("id"),
            "role": "角色音色参考" if data.get("kind") == "sound" else f"{data.get('kind', 'asset')}参考",
            "media_type": "audio" if data.get("kind") == "sound" else "image",
            "asset_id": data.get("assetId") or str(source.get("id") or "").removeprefix("asset-"),
        })

    for node in nodes:
        if node.get("type") != "videoNode":
            continue
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        versions = data.get("versions") if isinstance(data.get("versions"), list) else []
        current_id = str(data.get("currentVersionId") or "")
        current = next((item for item in versions if isinstance(item, dict) and str(item.get("id") or "") == current_id), None)
        if not current and versions:
            current = next((item for item in reversed(versions) if isinstance(item, dict) and item.get("kind") == "video"), None)
        provenance = (current or {}).get("provenance") if isinstance((current or {}).get("provenance"), dict) else {}
        if not provenance:
            data["inputOutdated"] = False
            data["inputChangeReasons"] = []
            continue
        segment_id = str(data.get("segmentId") or str(node.get("id") or "").removeprefix("video-"))
        _, manifest = _video_reference_manifest(episode_data, segment_id, incoming.get(str(node.get("id") or ""), []))
        reasons: list[str] = []
        if provenance.get("prompt_hash") != stable_fingerprint(str(data.get("prompt") or "")):
            reasons.append("视频提示词已修改")
        if provenance.get("reference_fingerprint") != manifest.get("fingerprint"):
            reasons.append("资产最终版本或参考连线已变化")
        data["inputOutdated"] = bool(reasons)
        data["inputChangeReasons"] = reasons
    return storyboard


def _preserve_completed_media(current: dict, incoming: dict) -> dict:
    """防止旧页面整页保存覆盖后台刚完成的图片或视频。

    画布保存会带上完整节点列表。用户仍在旧页面编辑时，媒体可能在后台完成；
    若旧页面尚未拿到完成地址，它的空值不能覆盖服务端已完成的结果。
    """
    current_nodes = {
        str(node.get("id")): node
        for node in current.get("nodes", [])
        if isinstance(node, dict)
    }
    for node in incoming.get("nodes", []):
        if not isinstance(node, dict):
            continue
        previous = current_nodes.get(str(node.get("id")))
        if not previous or previous.get("type") != node.get("type"):
            continue
        previous_data = previous.get("data") if isinstance(previous.get("data"), dict) else {}
        next_data = node.setdefault("data", {})
        if not isinstance(next_data, dict):
            continue

        # The render endpoint persists its job ID before the browser receives
        # the response. A queued debounce from that browser must never erase
        # the ID, otherwise a refresh cannot restore the running animation or
        # resume polling the background task.
        previous_job_id = str(previous_data.get("renderJobId") or "")
        next_job_id = str(next_data.get("renderJobId") or "")
        if (
            previous_job_id
            and not next_job_id
            and str(previous_data.get("status") or "") in {"queued", "generating", "running"}
            and str(next_data.get("status") or "") in {"", "none", "generating", "running"}
        ):
            next_data["renderJobId"] = previous_job_id
            next_data["status"] = previous_data.get("status") or "generating"

        media_field = "videoUrl" if node.get("type") == "videoNode" else "imageUrl"
        previous_url = str(previous_data.get(media_field) or "")
        next_url = str(next_data.get(media_field) or "")
        # A stale browser save can arrive just after the worker has persisted a
        # terminal failure. Keep it visible instead of reverting to "none".
        if previous_data.get("status") == "failed" and next_data.get("status") in (None, "", "none", "generating"):
            next_data["status"] = "failed"
            if previous_data.get("generationError"):
                next_data["generationError"] = previous_data["generationError"]
        if not previous_url or next_url:
            continue

        next_data[media_field] = previous_url
        # 版本和任务信息与媒体地址是一组，避免恢复媒体后版本入口仍丢失。
        for key in ("versions", "currentVersionId", "approvedVersionId", "arkTaskId"):
            if previous_data.get(key) is not None:
                next_data[key] = previous_data[key]
        if next_data.get("status") in (None, "", "none", "generating"):
            next_data["status"] = previous_data.get("status") or "ready"
        next_data["renderJobId"] = previous_data.get("renderJobId") or None
    return incoming


def _is_freeform_canvas_node(data: dict) -> bool:
    """Only infer legacy freeform mode when no explicit mode was saved."""
    mode = data.get("generationMode")
    return mode == "freeform" or (
        not mode
        and data.get("scene") == "手动添加"
        and not int(data.get("duration") or 0)
    )


def _remove_legacy_edges_to_freeform_nodes(storyboard: dict) -> dict:
    """Migrate legacy manual nodes without deleting user-created edges.

    A canvas edge is explicit user intent. Older code treated every freeform
    manual node as a text-only target and removed its incoming edges on save,
    which broke image-to-image workflows after refresh.  If an old freeform
    node has an incoming edge, upgrade it to storyboard/reference mode instead.
    """
    incoming_targets = {
        str(edge.get("target"))
        for edge in storyboard.get("edges", [])
        if isinstance(edge, dict) and str(edge.get("source") or "") and str(edge.get("target") or "")
    }
    for node in storyboard.get("nodes", []):
        if not isinstance(node, dict) or not isinstance(node.get("data"), dict):
            continue
        data = node["data"]
        node_id = str(node.get("id") or "")
        if node_id in incoming_targets and _is_freeform_canvas_node(data):
            data["generationMode"] = "storyboard"
    return storyboard


def _storyboard_text_quality(payload: dict) -> tuple[int, int, int]:
    """Return CJK, Latin-1 supplement, and replacement-character counts.

    A stale page can occasionally submit text that was decoded with the wrong
    Windows code page.  That payload is dramatically different from a healthy
    Chinese storyboard (almost all CJK disappears and thousands of Latin-1
    characters appear), so reject it before it can overwrite the last good
    document.
    """
    text = json.dumps(payload, ensure_ascii=False)
    cjk = sum("\u4e00" <= char <= "\u9fff" for char in text)
    latin1 = sum("\u00c0" <= char <= "\u00ff" for char in text)
    replacement = text.count("\ufffd")
    return cjk, latin1, replacement


@router.put("")
def save_storyboard(
    pid: str,
    body: dict,
    silent: bool = Query(False),
    expected_version: int | None = Query(None),
    db: Session = Depends(get_db),
):
    doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    if doc:
        try:
            current = json.loads(doc.data)
        except (TypeError, json.JSONDecodeError):
            current = {"nodes": [], "edges": []}
        current_cjk, current_latin1, _ = _storyboard_text_quality(current)
        incoming_cjk, incoming_latin1, incoming_replacement = _storyboard_text_quality(body)
        encoding_regression = (
            current_cjk > 500
            and incoming_cjk < current_cjk * 0.25
            and (
                incoming_latin1 > max(1000, current_latin1 * 20)
                or incoming_replacement > 100
            )
        )
        if encoding_regression:
            raise HTTPException(
                status_code=409,
                detail="检测到画布文本编码异常，已阻止覆盖正常数据。请刷新页面后重试。",
            )
        body = _preserve_completed_media(current, body)
    body = _remove_legacy_edges_to_freeform_nodes(body)
    data_str = json.dumps(body, ensure_ascii=False)
    if doc:
        current_version = int(doc.version or 0)
        if expected_version is not None and expected_version != current_version:
            raise HTTPException(
                status_code=409,
                detail=f"画布已被其他页面更新（当前版本 {current_version}）。为避免覆盖新内容，本次保存已停止，请刷新后继续。",
            )
        next_version = current_version + 1
        if expected_version is None:
            # 兼容尚未刷新的旧前端；新前端始终携带 expected_version。
            doc.data = data_str
            doc.version = next_version
        else:
            # 条件更新是跨 Worker 的最终保护。即使两个进程同时通过上面的读取，
            # 也只有一个能把相同版本推进到下一版。
            previous_data_str = doc.data
            updated = db.query(Document).filter(
                Document.id == doc.id,
                Document.version == expected_version,
            ).update(
                {Document.data: data_str, Document.version: next_version},
                synchronize_session=False,
            )
            if updated != 1:
                db.rollback()
                latest = db.query(Document).filter_by(id=doc.id).first()
                latest_version = int(latest.version or 0) if latest else current_version
                raise HTTPException(
                    status_code=409,
                    detail=f"画布已被其他页面更新（当前版本 {latest_version}）。为避免覆盖新内容，本次保存已停止，请刷新后继续。",
                )
            # SQLAlchemy bulk update 不触发 Document.before_update，因此这里
            # 必须显式保留旧内容；否则恰恰是新版前端的并发安全保存没有快照。
            try:
                backup_document_snapshot(pid, "storyboard", current_version, previous_data_str)
            except OSError:
                # 快照是最后一道恢复保护，磁盘异常不能反向破坏已通过并发校验的保存。
                pass
            doc.version = next_version
    else:
        if expected_version not in {None, 0}:
            raise HTTPException(
                status_code=409,
                detail="画布已被其他页面更新。为避免覆盖新内容，本次保存已停止，请刷新后继续。",
            )
        doc = Document(project_id=pid, kind="storyboard", data=data_str, version=1)
        db.add(doc)
    if not silent:
        add_operation_log(
            db,
            project_id=pid,
            action="storyboard.save",
            message="手动保存画布",
            detail={"nodes": len(body.get("nodes", [])), "edges": len(body.get("edges", []))},
        )
    db.commit()
    version = doc.version if doc else 1
    return {"ok": True, "version": version}


@router.post("/render")
async def render_storyboard(pid: str, body: dict, db: Session = Depends(get_db)):
    """为指定 segment 生成构图图 — 自动拉取视频提示词 + 资产参考图。

    可选的 frontend 传入字段：
    - reference_images: [{url, role?, name?}] — 画布连线收集的上游参考图
    - mode: "inline" (默认, 覆盖源节点) | "result" (只返回 URL, 不修改 storyboard)
    """
    segment_id = body.get("segment_id", "")
    prompt_text = body.get("prompt", "")
    model_name = body.get("model", "")  # 可选：用户指定的模型
    mode = body.get("mode", "inline")   # inline / result
    reference_images = body.get("reference_images") or []  # 前端连线收集的参考图
    freeform = bool(body.get("freeform"))
    aspect_ratio = str(body.get("ratio") or "16:9")
    if aspect_ratio not in {"16:9", "9:16", "1:1", "4:3"}:
        aspect_ratio = "16:9"

    if not segment_id:
        raise HTTPException(400, "需要 segment_id")

    # 兼容仍停留在旧前端页面的用户：手动添加的零时长节点本质上是独立生图，
    # 不应因为旧页面误保存的连线而继承剧本镜头或其他节点的参考素材。
    storyboard_doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    canvas_node = None
    if storyboard_doc:
        try:
            storyboard_data = json.loads(storyboard_doc.data)
        except (TypeError, json.JSONDecodeError):
            storyboard_data = {"nodes": []}
        canvas_node = next(
            (node for node in storyboard_data.get("nodes", []) if node.get("id") == segment_id),
            None,
        )
        canvas_data = canvas_node.get("data", {}) if isinstance(canvas_node, dict) else {}
        if _is_freeform_canvas_node(canvas_data):
            freeform = True

    # 如果没有传入 prompt，自动从 prompts 文档中查找
    if not prompt_text:
        prompts_doc = db.query(Document).filter_by(project_id=pid, kind="prompts").first()
        if prompts_doc:
            prompts_data = json.loads(prompts_doc.data)
            for p in prompts_data.get("prompts", []):
                if p.get("segment_id") == segment_id:
                    prompt_text = p.get("prompt", "")
                    break
        if not prompt_text:
            raise HTTPException(400, f"未找到 {segment_id} 的视频提示词，请先生成提示词")

    # 自动拉取该段的资产参考图
    episode_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    episode_data = json.loads(episode_doc.data) if episode_doc else {}
    segments = episode_data.get("segments", [])
    assets = episode_data.get("assets", [])

    # 找到当前 segment
    seg = next((s for s in segments if s.get("segment_id") == segment_id), None)
    seg_asset_ids = seg.get("asset_ids", []) if seg and not freeform else []
    if freeform:
        # 自由生图节点不应因误连线或同名 segment 自动继承剧本资产。
        reference_images = []

    # 构建 asset_id → path 映射
    asset_path_map: dict[str, str] = {}
    for a in assets:
        if a.get("type") == "sound":
            continue
        if a.get("id") in seg_asset_ids and a.get("path"):
            asset_path_map[a["id"]] = a["path"]

    submission_key = request_fingerprint({
        "target": segment_id, "prompt": prompt_text, "model": model_name,
        "mode": mode, "freeform": freeform, "ratio": aspect_ratio,
        "assets": asset_path_map, "references": reference_images,
    })
    existing = find_active_duplicate(db, pid, "render_storyboard", submission_key, str(body.get("client_request_id") or ""))
    if existing:
        return {"job_id": existing.id, "reused": True}
    conflict = find_active_target(db, pid, "render_storyboard", "segment_id", segment_id)
    if conflict:
        raise HTTPException(409, "该画布节点已有不同参数的构图任务进行中；请等待完成或取消后再重新生成")
    job_id = f"job_{secrets.token_hex(6)}"
    job = Job(id=job_id, project_id=pid, kind="render_storyboard", status="running")
    ref_count = len(asset_path_map) + len(reference_images)
    job.result = json.dumps({
        "stage": "submitting", "segment_id": segment_id,
        "prompt_source": "video_prompt" if prompt_text else "none",
        "reference_assets": list(asset_path_map.keys()),
        "canvas_sources": len(reference_images),
        "mode": mode,
    }, ensure_ascii=False)
    stamp_submission(job, fingerprint=submission_key, client_request_id=str(body.get("client_request_id") or ""), provider="runninghub", resume_data={
        "segment_id": segment_id, "prompt": prompt_text, "asset_path_map": asset_path_map,
        "model": model_name, "reference_images": reference_images, "mode": mode,
        "freeform": freeform, "aspect_ratio": aspect_ratio, "target_existed_at_submit": bool(canvas_node),
    })
    db.add(job)
    if mode != "result":
        _persist_storyboard_node_job(db, pid, segment_id, job_id, "generating")
    add_operation_log(
        db,
        project_id=pid,
        action="storyboard.render.submit",
        status="running",
        message=f"提交构图生成：{segment_id}",
        detail={"segment_id": segment_id, "job_id": job_id, "reference_count": ref_count, "mode": mode, "freeform": freeform},
    )
    db.commit()

    asyncio.create_task(_render_image(
        pid, job_id, segment_id, prompt_text, asset_path_map,
        model_name, reference_images, mode, freeform, aspect_ratio,
    ))
    return {"job_id": job_id}


@router.post("/batch-render")
async def batch_render_storyboard(pid: str, body: dict, db: Session = Depends(get_db)):
    """批量生成构图图 — 为多个 segment 同时提交渲染任务（并发执行）。"""
    segments = body.get("segments", [])
    if not isinstance(segments, list) or len(segments) == 0:
        raise HTTPException(400, "需要 segments 数组 [{segment_id, prompt}, ...]")

    # 预加载 episode 数据（所有 segment 共享）
    episode_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    episode_data = json.loads(episode_doc.data) if episode_doc else {}
    all_segments = episode_data.get("segments", [])
    all_assets = episode_data.get("assets", [])

    # 构建 asset_id → path 映射
    asset_path_map_global: dict[str, str] = {}
    for a in all_assets:
        if a.get("type") == "sound":
            continue
        if a.get("path"):
            asset_path_map_global[a["id"]] = a["path"]

    # 预加载 prompts 文档（避免循环内 N 次查询）
    prompts_doc = db.query(Document).filter_by(project_id=pid, kind="prompts").first()
    prompts_data = json.loads(prompts_doc.data) if prompts_doc else {}
    prompt_map: dict[str, str] = {}
    for p in prompts_data.get("prompts", []):
        if p.get("segment_id"):
            prompt_map[p["segment_id"]] = p.get("prompt", "")

    jobs = []
    queued_work: list[tuple[str, str, str, dict[str, str], str, list[dict], str]] = []
    batch_id = f"batch_{secrets.token_hex(6)}"
    batch_client_id = str(body.get("client_request_id") or "").strip()
    if batch_client_id:
        requested_client_ids = [
            f"{batch_client_id}:{str(item.get('segment_id') or '')}"
            for item in segments if item.get("segment_id")
        ]
        prior = (
            db.query(Job)
            .filter(
                Job.project_id == pid,
                Job.kind == "render_storyboard",
                Job.client_request_id.in_(requested_client_ids),
            )
            .order_by(Job.created_at.asc(), Job.id.asc())
            .first()
        )
        if prior:
            prior_batch_id = str(_job_result_dict(prior).get("batch_id") or "")
            if prior_batch_id:
                batch_id = prior_batch_id

    for seg in segments:
        segment_id = seg.get("segment_id", "")
        prompt_text = seg.get("prompt", "")
        model_name = seg.get("model", "")  # 每段可选模型
        mode = seg.get("mode", "inline")
        reference_images = seg.get("reference_images") or []

        if not segment_id:
            continue

        # 如果没有传入 prompt，从预加载的 map 中查找
        if not prompt_text:
            prompt_text = prompt_map.get(segment_id, "")
            if not prompt_text:
                continue  # skip if no prompt

        # 找到当前 segment 的资产
        seg_data = next((s for s in all_segments if s.get("segment_id") == segment_id), None)
        seg_asset_ids = seg_data.get("asset_ids", []) if seg_data else []

        # 构建该 segment 的 asset_id → path
        seg_asset_paths: dict[str, str] = {}
        for aid in seg_asset_ids:
            if aid in asset_path_map_global:
                seg_asset_paths[aid] = asset_path_map_global[aid]

        child_client_id = f"{batch_client_id}:{segment_id}" if batch_client_id else ""
        submission_key = request_fingerprint({
            "target": segment_id,
            "prompt": prompt_text,
            "model": model_name,
            "mode": mode,
            "freeform": False,
            "ratio": "16:9",
            "assets": seg_asset_paths,
            "references": reference_images,
        })
        existing = find_active_duplicate(db, pid, "render_storyboard", submission_key, child_client_id)
        if existing:
            jobs.append({"segment_id": segment_id, "job_id": existing.id, "reused": True})
            continue
        conflict = find_active_target(db, pid, "render_storyboard", "segment_id", segment_id)
        if conflict:
            raise HTTPException(409, f"{segment_id} 已有不同参数的构图任务进行中")

        job_id = f"job_{secrets.token_hex(6)}"
        # 先完整地把整个批次落库，再启动后台队列。这样接口不会出现只创建了一半
        # 任务却返回错误的情况，页面也始终可以用 jobId 恢复进度。
        job = Job(id=job_id, project_id=pid, kind="render_storyboard", status="pending")
        job.result = json.dumps({
            "batch_id": batch_id,
            "queue_index": len(jobs) + 1,
            "stage": "queued", "segment_id": segment_id,
            "prompt_source": "video_prompt" if prompt_text else "none",
            "reference_assets": list(seg_asset_paths.keys()),
            "canvas_sources": len(reference_images),
            "mode": mode,
        }, ensure_ascii=False)
        stamp_submission(
            job,
            fingerprint=submission_key,
            client_request_id=child_client_id,
            provider="runninghub",
            resume_data={
                "segment_id": segment_id,
                "prompt": prompt_text,
                "asset_path_map": seg_asset_paths,
                "model": model_name,
                "reference_images": reference_images,
                "mode": mode,
                "freeform": False,
                "aspect_ratio": "16:9",
                "batch_id": batch_id,
            },
        )
        db.add(job)
        add_operation_log(
            db,
            project_id=pid,
            action="storyboard.render.submit",
            status="running",
            message=f"构图任务已入队：{segment_id}",
            detail={"segment_id": segment_id, "job_id": job_id, "batch_id": batch_id, "reference_count": len(seg_asset_paths) + len(reference_images), "mode": mode},
        )
        jobs.append({"segment_id": segment_id, "job_id": job_id, "reused": False})
        queued_work.append((job_id, segment_id, prompt_text, seg_asset_paths, model_name, reference_images, mode))

    if not jobs:
        raise HTTPException(400, "没有可提交的分段，请检查每段是否有提示词")

    for job in db.query(Job).filter(Job.id.in_([item[0] for item in queued_work])).all():
        payload = _job_result_dict(job)
        payload["queue_total"] = len(jobs)
        job.result = json.dumps(payload, ensure_ascii=False)
    for item in queued_work:
        _persist_storyboard_node_job(db, pid, item[1], item[0], "queued")
    db.commit()

    # 所有 job 已提交成功后才创建任务；信号量将上游并发控制为最多三张。
    for job_id, segment_id, prompt_text, seg_asset_paths, model_name, reference_images, mode in queued_work:
        asyncio.create_task(_run_queued_storyboard_render(
            pid, job_id, segment_id, prompt_text, seg_asset_paths,
            model_name, reference_images, mode,
        ))

    return {"batch_id": batch_id, "jobs": jobs, "total": len(jobs), "concurrency": 3}


@router.get("/batches/{batch_id}")
def get_storyboard_render_batch(pid: str, batch_id: str, db: Session = Depends(get_db)):
    """批次摘要，供页面重连或恢复时重建进度。"""
    matched = [
        job for job in db.query(Job).filter_by(project_id=pid, kind="render_storyboard").all()
        if _job_result_dict(job).get("batch_id") == batch_id
    ]
    if not matched:
        raise HTTPException(404, "批次不存在")
    counts = {"pending": 0, "running": 0, "success": 0, "failed": 0}
    for job in matched:
        counts[job.status] = counts.get(job.status, 0) + 1
    return {
        "batch_id": batch_id,
        "total": len(matched),
        "counts": counts,
        "jobs": [{"segment_id": _job_result_dict(job).get("segment_id", ""), "job_id": job.id, "status": job.status} for job in matched],
    }


def _is_storyboard_confirmation_media(item: dict) -> bool:
    """Storyboard grids are workflow confirmations, never video model inputs."""
    # 手动文生图/图生图产生的是可继续生成的单张媒体。前端必须显式标注用途；
    # 其余 storyboardNode 和“构图参考”仍按宫格审核图排除。
    if (
        str(item.get("media_usage") or item.get("mediaUsage") or "") == "generation_output"
        and not bool(item.get("is_storyboard_confirmation"))
    ):
        return False
    return (
        "构图" in str(item.get("role") or "")
        or str(item.get("source_type") or item.get("node_type") or "") == "storyboardNode"
        or bool(item.get("is_storyboard_confirmation"))
    )


def _privacy_fallback_media(reference_media: list[dict]) -> list[dict] | None:
    """Remove image/video references once after a provider privacy false-positive.

    Audio references remain because they cannot be the source of an input-image
    privacy rejection. `None` means there was no visual input to remove, so a
    retry would merely duplicate the same request.
    """
    allowed = [
        item for item in reference_media
        if str(item.get("media_type") or item.get("mediaType") or "image") == "audio"
    ]
    removed_visual = any(
        str(item.get("media_type") or item.get("mediaType") or "image") != "audio"
        for item in reference_media
    )
    return allowed if removed_visual else None


def _should_retry_without_visuals(error: Exception, fallback_content: list[dict] | None) -> bool:
    return fallback_content is not None and _is_input_image_privacy_rejection(error)


def _voice_name_key(name: str) -> str:
    """角色名/音色资产名的稳定比对键，例如“下胖 音色” -> “下胖”。"""
    return re.sub(r"[\s\-_·]", "", _voice_reference_name(str(name or ""))).lower()


def _segment_dialogue_cues(segment: dict | None) -> list[dict]:
    """从分段原剧本提取可追溯的说话人和台词，不依赖模型猜测。"""
    text = str((segment or {}).get("original_script_text") or "")
    cues: list[dict] = []
    for raw_line in text.splitlines():
        match = re.match(r"^\s*([^：:\n]{1,32})[：:]\s*(.+?)\s*$", raw_line)
        if not match:
            continue
        speaker = re.sub(r"[（(].*?[）)]", "", match.group(1)).strip()
        dialogue = match.group(2).strip()
        metadata_labels = {
            "人", "人物", "角色", "出场人物", "道具", "场景", "地点", "时间", "时长",
            "镜头", "镜头规划", "动作", "画面", "景别", "机位", "摄影机", "运镜",
            "灯光", "光线", "环境", "音效", "音乐", "声音", "服装", "备注", "说明",
        }
        if not speaker or speaker in metadata_labels or not dialogue:
            continue
        cues.append({"speaker": speaker, "text": dialogue})
    return cues


def _video_reference_manifest(
    episode_data: dict,
    segment_id: str,
    connected_media: list[dict],
    active_asset_ids: list[str] | None = None,
) -> tuple[list[dict], dict]:
    """Build the one authoritative input list shared by prompt bindings and video.

    Segment assets are inherited automatically. A canvas connection with the
    same asset_id overrides its URL; extra connected media is appended. Missing
    required assets are reported instead of silently submitting an incomplete
    request.
    """
    assets = {str(item.get("id") or ""): item for item in episode_data.get("assets", [])}
    segment = next(
        (item for item in episode_data.get("segments", []) if str(item.get("segment_id") or "") == segment_id),
        None,
    )
    segment_asset_ids = [str(value) for value in (segment or {}).get("asset_ids", []) if str(value)]
    # A mention is the user's explicit execution intent.  Connections only make
    # a source available; they must not silently re-add it to the request.
    explicit_reference_mode = active_asset_ids is not None
    requested_ids = list(dict.fromkeys(str(value) for value in (active_asset_ids or []) if str(value)))
    required_ids = [asset_id for asset_id in requested_ids if asset_id in assets] if explicit_reference_mode else segment_asset_ids
    dialogue_cues = _segment_dialogue_cues(segment)
    active_speaker_keys = {_voice_name_key(item["speaker"]) for item in dialogue_cues}
    auto_inherited_voice_ids: list[str] = []
    if active_speaker_keys and not explicit_reference_mode:
        for asset_id, asset in assets.items():
            if asset_id in required_ids or asset.get("type") != "sound":
                continue
            if str(asset.get("status") or "") != "ready" or not str(asset.get("path") or "").strip():
                continue
            if _voice_name_key(str(asset.get("name") or "")) in active_speaker_keys:
                required_ids.append(asset_id)
                auto_inherited_voice_ids.append(asset_id)
    connected = [dict(item) for item in connected_media if not _is_storyboard_confirmation_media(item)]
    connected_by_asset = {
        str(item.get("asset_id") or item.get("assetId") or ""): item
        for item in connected
        if str(item.get("asset_id") or item.get("assetId") or "")
    }

    selected: list[dict] = []
    manifest_items: list[dict] = []
    missing: list[dict] = []
    intentionally_omitted: list[dict] = []
    filtered_audio: list[dict] = []
    for asset_id in required_ids:
        asset = assets.get(asset_id)
        override = connected_by_asset.get(asset_id)
        if asset and asset.get("type") == "sound" and active_speaker_keys:
            voice_key = _voice_name_key(str((override or {}).get("name") or asset.get("name") or ""))
            if voice_key not in active_speaker_keys:
                filtered_audio.append({
                    "asset_id": asset_id,
                    "name": str((override or {}).get("name") or asset.get("name") or asset_id),
                    "reason": "该角色本段没有台词，未向视频模型提交其音色",
                })
                continue
        if override:
            media = dict(override)
            source = "canvas_override"
        elif asset and str(asset.get("status") or "") == "none":
            # “无资产”是用户的明确决定，不是待生成错误。它仍保留在分段语义
            # 关联里，但视频提交时不应阻塞，也不应伪装成可上传的参考文件。
            intentionally_omitted.append({
                "asset_id": asset_id,
                "name": asset.get("name") or asset_id,
                "reason": "用户已明确标记为无资产",
            })
            continue
        elif asset and str(asset.get("path") or "").strip() and str(asset.get("status") or "") == "ready":
            media_type = "audio" if asset.get("type") == "sound" else "image"
            media = {
                "url": asset["path"],
                "role": "角色音色参考" if media_type == "audio" else f"{asset.get('type', 'asset')}参考",
                "name": asset.get("name") or asset_id,
                "media_type": media_type,
                "asset_id": asset_id,
            }
            source = "segment_asset"
        else:
            missing.append({
                "asset_id": asset_id,
                "name": (asset or {}).get("name") or asset_id,
                "reason": "未生成、未上传或未设为可用版本",
            })
            continue
        media["asset_id"] = asset_id
        if asset and asset.get("type") == "character":
            media["canonical_height_m"] = canonical_height_m(asset, assets)
            media["height_measurement_note"] = asset.get("height_measurement_note") or "标准站立高度"
            media["identity_asset_id"] = (
                asset_id if asset.get("base_asset_id") and str(asset.get("scale_mode") or "").lower() == "override"
                else asset.get("base_asset_id") or asset_id
            )
            media["state_kind"] = asset.get("state_kind", "")
            media["scale_mode"] = asset.get("scale_mode", "")
        selected.append(media)
        manifest_items.append({
            "asset_id": asset_id,
            "name": str(media.get("name") or (asset or {}).get("name") or asset_id),
            "media_type": str(media.get("media_type") or media.get("mediaType") or "image"),
            "url": str(media.get("url") or ""),
            "source": source,
            "canonical_height_m": media.get("canonical_height_m"),
            "height_measurement_note": media.get("height_measurement_note", ""),
            "identity_asset_id": media.get("identity_asset_id", ""),
            "state_kind": media.get("state_kind", ""),
            "scale_mode": media.get("scale_mode", ""),
        })

    seen_extra: set[tuple[str, str]] = set()
    for media in connected:
        asset_id = str(media.get("asset_id") or media.get("assetId") or "")
        if asset_id and asset_id in required_ids:
            continue
        key = (asset_id, str(media.get("url") or ""))
        if key in seen_extra or not key[1]:
            continue
        media_type = str(media.get("media_type") or media.get("mediaType") or "image")
        if media_type == "audio" and active_speaker_keys and _voice_name_key(str(media.get("name") or "")) not in active_speaker_keys:
            filtered_audio.append({
                "asset_id": asset_id,
                "name": str(media.get("name") or asset_id or "画布声音素材"),
                "reason": "该角色本段没有台词，未向视频模型提交其音色",
            })
            continue
        seen_extra.add(key)
        asset = assets.get(asset_id) or {}
        if asset.get("type") == "character":
            media["canonical_height_m"] = canonical_height_m(asset, assets)
            media["height_measurement_note"] = asset.get("height_measurement_note") or "标准站立高度"
            media["identity_asset_id"] = (
                asset_id if asset.get("base_asset_id") and str(asset.get("scale_mode") or "").lower() == "override"
                else asset.get("base_asset_id") or asset_id
            )
            media["state_kind"] = asset.get("state_kind", "")
            media["scale_mode"] = asset.get("scale_mode", "")
        selected.append(media)
        manifest_items.append({
            "asset_id": asset_id,
            "name": str(media.get("name") or asset_id or "画布素材"),
            "media_type": str(media.get("media_type") or media.get("mediaType") or "image"),
            "url": key[1],
            "source": "canvas_extra",
            "canonical_height_m": media.get("canonical_height_m"),
            "height_measurement_note": media.get("height_measurement_note", ""),
            "identity_asset_id": media.get("identity_asset_id", ""),
            "state_kind": media.get("state_kind", ""),
            "scale_mode": media.get("scale_mode", ""),
        })

    image_index = 0
    audio_index = 0
    for item in manifest_items:
        if item["media_type"] == "audio":
            audio_index += 1
            item["reference_tag"] = f"@Audio{audio_index}"
        else:
            image_index += 1
            item["reference_tag"] = f"@image{image_index}"

    manifest = {
        "segment_id": segment_id,
        "explicit_reference_mode": explicit_reference_mode,
        "required_asset_ids": required_ids,
        "items": manifest_items,
        "missing": missing,
        "intentionally_omitted": intentionally_omitted,
        "filtered_audio": filtered_audio,
        "dialogue_cues": dialogue_cues,
        "auto_inherited_voice_ids": auto_inherited_voice_ids,
        "excluded": ["storyboard_confirmation_image", "art_direction_image"],
    }
    manifest["fingerprint"] = stable_fingerprint({
        "segment_id": segment_id,
        "items": manifest_items,
        "excluded": manifest["excluded"],
    })
    return selected, manifest


@router.post("/video-manifest-preview")
def preview_video_manifest(pid: str, body: dict, db: Session = Depends(get_db)):
    node_id = str(body.get("node_id") or "").strip()
    segment_id = str(body.get("segment_id") or re.sub(r"^(?:video-)+", "", node_id)).strip()
    ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    episode_data = json.loads(ep_doc.data) if ep_doc else {}
    _, manifest = _video_reference_manifest(
        episode_data,
        segment_id,
        list(body.get("reference_media") or []),
        body.get("active_asset_ids") if isinstance(body.get("active_asset_ids"), list) else None,
    )
    return manifest


@router.post("/video-render")
async def render_video_node(pid: str, body: dict, db: Session = Depends(get_db)):
    """为无限画布视频节点生成视频；火山与 RunningHub 国内站隔离分流。"""
    node_id = str(body.get("node_id") or "").strip()
    prompt = str(body.get("prompt") or "").strip()
    # 构图图只供人在画布上审核镜头，绝不作为视频输入。即使旧前端仍上传，
    # 后端也要在入口处丢弃，避免宫格构图干扰生成或放大请求体。
    connected_media = [
        item for item in (body.get("reference_media") or [])
        if not _is_storyboard_confirmation_media(item)
    ]
    if not node_id:
        raise HTTPException(400, "需要 node_id")
    if not prompt:
        raise HTTPException(400, "需要视频提示词")
    requested_model = str(body.get("model") or "") or None
    try:
        provider, model = _video_provider_and_model(requested_model)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if provider == "ark" and not ark_video_client.is_configured:
        raise HTTPException(400, "火山方舟 ARK_API_KEY 未配置")
    if provider == "runninghub_cn" and not runninghub_cn_video_client.is_configured:
        raise HTTPException(400, "RunningHub 国内站视频 API Key 未配置，请先到设置 → 视频生成中配置")

    segment_id = str(body.get("segment_id") or re.sub(r"^(?:video-)+", "", node_id)).strip()
    ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    episode_data = json.loads(ep_doc.data) if ep_doc else {}
    reference_media, reference_manifest = _video_reference_manifest(
        episode_data, segment_id, connected_media,
        body.get("active_asset_ids") if isinstance(body.get("active_asset_ids"), list) else None,
    )
    if reference_manifest["missing"]:
        missing_names = "、".join(item["name"] for item in reference_manifest["missing"])
        raise HTTPException(400, f"当前分段缺少必需参考资产：{missing_names}。请先生成/上传并确认版本后再提交视频。")
    audio_references = [
        item for item in reference_media
        if str(item.get("media_type") or item.get("mediaType") or "image") == "audio"
    ]
    max_audio_references = 5 if provider == "runninghub_cn" and model == "wan-3.0" else 3
    if len(audio_references) > max_audio_references:
        names = "、".join(str(item.get("name") or "音色") for item in audio_references)
        raise HTTPException(400, f"本段有 {len(audio_references)} 位角色开口（{names}），超过当前模型一次最多 {max_audio_references} 条音色参考的上限；请拆分镜头后再生成。")
    if len(reference_media) > 12:
        raise HTTPException(400, f"当前分段共有 {len(reference_media)} 个参考素材，超过视频模型上限 12 个；请减少额外连线或拆分镜头。")

    resolution = _normalize_video_resolution(provider, model, str(body.get("resolution") or "480p"))
    ratio = str(body.get("ratio") or "16:9")
    duration = _normalize_video_duration(model, int(body.get("duration") or 5), provider)
    generate_audio = body.get("generate_audio") is not False

    content, ref_stats = _build_video_content(
        pid, prompt, reference_media, reference_manifest.get("dialogue_cues"),
        upload_video_separately=provider == "runninghub_cn",
    )
    if ref_stats["skipped"]:
        raise HTTPException(
            400,
            f"有 {ref_stats['skipped']} 个参考素材文件无法读取，视频任务未提交。请重新确认资产最终版本或重新上传。",
        )
    # content_bytes includes the base64 expansion and is therefore the value
    # that matters for the provider's HTTP limit, not the original file size.
    if provider == "ark" and ref_stats["content_bytes"] > VIDEO_REQUEST_SAFE_BYTES:
        raise HTTPException(
            413,
            detail=(
                f"视频参考在 2048px 高质量压缩后仍有 "
                f"{ref_stats['content_bytes'] / 1024 / 1024:.1f}MB，"
                f"超过安全提交上限 {VIDEO_REQUEST_SAFE_BYTES / 1024 / 1024:.0f}MB。"
                "系统未省略任何参考图，请检查是否有异常大的素材。"
            ),
        )
    # 发生真人误判时仅保留音频参考重试；构图图不属于视频输入。
    fallback_media = _privacy_fallback_media(reference_media) if provider == "ark" else None
    fallback_content: list[dict] | None = None
    fallback_stats: dict | None = None
    if fallback_media is not None:
        fallback_content, fallback_stats = _build_video_content(
            pid, prompt, fallback_media, reference_manifest.get("dialogue_cues"),
        )

    submission_key = request_fingerprint({
        "node_id": node_id, "prompt": prompt, "provider": provider, "model": model, "duration": duration,
        "resolution": resolution, "ratio": ratio, "generate_audio": generate_audio,
        "manifest": reference_manifest.get("fingerprint"),
    })
    existing = find_active_duplicate(db, pid, "render_video", submission_key, str(body.get("client_request_id") or ""))
    if existing:
        return {"job_id": existing.id, "reused": True}
    conflict = find_active_target(db, pid, "render_video", "node_id", node_id)
    if conflict:
        raise HTTPException(409, "该视频节点已有不同参数的任务进行中；请等待完成或取消后再重新生成")
    job_id = f"job_{secrets.token_hex(6)}"
    job = Job(id=job_id, project_id=pid, kind="render_video", status="running")
    job.result = json.dumps({
        "stage": "submitting",
        "node_id": node_id,
        "provider": provider,
        "model": model or ark_video_client.default_model,
        "resolution": resolution,
        "duration": duration,
        "generate_audio": generate_audio,
        "reference_media": ref_stats,
        "reference_manifest": reference_manifest,
        "compiled_prompt": content[0].get("text", ""),
        "request_content": _video_request_audit(content),
    }, ensure_ascii=False)
    storyboard_doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    storyboard_state = json.loads(storyboard_doc.data or "{}") if storyboard_doc else {}
    target_existed_at_submit = any(str(node.get("id") or "") == node_id for node in storyboard_state.get("nodes", []) if isinstance(node, dict))
    stamp_submission(job, fingerprint=submission_key, client_request_id=str(body.get("client_request_id") or ""), provider=provider, resume_data={
        "node_id": node_id, "prompt": prompt, "content": content, "model": model,
        "provider": provider,
        "duration": duration, "resolution": resolution, "ratio": ratio, "generate_audio": generate_audio,
        "reference_stats": ref_stats, "reference_manifest": reference_manifest,
        "fallback_content": fallback_content, "fallback_reference_stats": fallback_stats,
        "target_existed_at_submit": target_existed_at_submit,
    })
    db.add(job)
    _persist_storyboard_node_job(db, pid, node_id, job_id, "generating")
    add_operation_log(
        db,
        project_id=pid,
        action="video.render.submit",
        status="running",
        message=f"提交视频生成：{node_id}",
        detail={"node_id": node_id, "job_id": job_id, "provider": provider, "duration": duration, "resolution": resolution, "generate_audio": generate_audio, "model": model or ark_video_client.default_model, "reference_manifest": reference_manifest},
    )
    db.commit()

    asyncio.create_task(_render_video(
        pid=pid,
        job_id=job_id,
        node_id=node_id,
        prompt=prompt,
        content=content,
        model=model,
        duration=duration,
        resolution=resolution,
        ratio=ratio,
        reference_stats=ref_stats,
        fallback_content=fallback_content,
        fallback_reference_stats=fallback_stats,
        reference_manifest=reference_manifest,
        provider=provider,
        generate_audio=generate_audio,
    ))
    return {"job_id": job_id}


def _coerce_workflow_value(value, value_type: str):
    kind = str(value_type or "string").lower()
    if kind == "string":
        return str(value if value is not None else "")
    if kind == "integer":
        return int(value)
    if kind == "number":
        return float(value)
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on", "是"}
    if kind == "json":
        return json.loads(value) if isinstance(value, str) else value
    raise ValueError(f"不支持的工作流参数类型：{value_type}")


@router.post("/runninghub-workflow-run")
async def run_runninghub_workflow(pid: str, body: dict, db: Session = Depends(get_db)):
    """提交无限画布通用 RunningHub 工作流节点。"""
    node_id = str(body.get("node_id") or "").strip()
    mode = str(body.get("mode") or "workflow").strip()
    resource_id = str(body.get("resource_id") or "").strip()
    parameters = body.get("parameters") if isinstance(body.get("parameters"), list) else []
    reference_media = body.get("reference_media") if isinstance(body.get("reference_media"), list) else []
    prompt = str(body.get("prompt") or "")
    if not node_id:
        raise HTTPException(400, "需要 node_id")
    if mode not in {"workflow", "ai_app"}:
        raise HTTPException(400, "任务类型必须是 workflow 或 ai_app")
    if not resource_id:
        raise HTTPException(400, "请填写 workflowId 或 webappId")
    if len(parameters) > 50:
        raise HTTPException(400, "单个工作流节点最多配置 50 个参数")
    if not runninghub_workflow_client.is_configured:
        raise HTTPException(400, "RunningHub 国内站 API Key 未配置，请先到设置 → 视频生成中配置")

    normalized_parameters: list[dict] = []
    for index, item in enumerate(parameters):
        if not isinstance(item, dict):
            raise HTTPException(400, f"第 {index + 1} 个参数格式无效")
        node_id_value = str(item.get("nodeId") or "").strip()
        field_name = str(item.get("fieldName") or "").strip()
        source = str(item.get("valueSource") or "literal").strip()
        if not node_id_value or not field_name:
            raise HTTPException(400, f"第 {index + 1} 个参数缺少 nodeId 或 fieldName")
        if source not in {"literal", "prompt", "upstream_file", "upstream_url"}:
            raise HTTPException(400, f"第 {index + 1} 个参数来源无效")
        normalized_parameters.append({
            "nodeId": node_id_value,
            "fieldName": field_name,
            "value": item.get("value"),
            "valueType": str(item.get("valueType") or "string"),
            "valueSource": source,
            "inputNodeId": str(item.get("inputNodeId") or ""),
        })

    submission_key = request_fingerprint({
        "node_id": node_id,
        "mode": mode,
        "resource_id": resource_id,
        "prompt": prompt,
        "parameters": normalized_parameters,
        "reference_media": reference_media,
    })
    client_request_id = str(body.get("client_request_id") or "")
    existing = find_active_duplicate(db, pid, "runninghub_workflow", submission_key, client_request_id)
    if existing:
        return {"job_id": existing.id, "reused": True}
    conflict = find_active_target(db, pid, "runninghub_workflow", "node_id", node_id)
    if conflict:
        raise HTTPException(409, "该工作流节点已有不同参数的任务进行中；请等待完成后再提交")

    job_id = f"job_{secrets.token_hex(6)}"
    job = Job(id=job_id, project_id=pid, kind="runninghub_workflow", status="running")
    job.result = json.dumps({
        "stage": "preparing",
        "node_id": node_id,
        "mode": mode,
        "resource_id": resource_id,
        "parameter_count": len(normalized_parameters),
    }, ensure_ascii=False)
    stamp_submission(
        job,
        fingerprint=submission_key,
        client_request_id=client_request_id,
        provider="runninghub_cn",
        resume_data={
            "node_id": node_id,
            "mode": mode,
            "resource_id": resource_id,
            "prompt": prompt,
            "parameters": normalized_parameters,
            "reference_media": reference_media,
            "access_password": str(body.get("access_password") or ""),
        },
    )
    db.add(job)
    _persist_storyboard_node_job(db, pid, node_id, job_id, "generating")
    add_operation_log(
        db,
        project_id=pid,
        action="runninghub.workflow.submit",
        status="running",
        message=f"提交 RunningHub 工作流：{node_id}",
        detail={"node_id": node_id, "job_id": job_id, "mode": mode, "resource_id": resource_id},
    )
    db.commit()
    asyncio.create_task(_render_runninghub_workflow(
        pid=pid,
        job_id=job_id,
        node_id=node_id,
        mode=mode,
        resource_id=resource_id,
        prompt=prompt,
        parameters=normalized_parameters,
        reference_media=reference_media,
        access_password=str(body.get("access_password") or ""),
    ))
    return {"job_id": job_id}


_MIME_MAP: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
}


def _image_file_to_data_uri(full_path) -> str | None:
    """把一张本地图片文件无损转成 base64 data URI，供图生图 API 使用。

    保持原图分辨率、不重编码：直接读取原始字节 base64，避免 1024px 缩放和 JPEG 有损压缩。
    体积不再是瓶颈——参考图会先上传 RunningHub 换 download_url，不再塞进 JSON body。
    """
    ext = Path(full_path).suffix.lower()
    mime = _MIME_MAP.get(ext, "image/png")
    raw = Path(full_path).read_bytes()
    return f"data:{mime};base64,{base64.b64encode(raw).decode()}"


def _asset_to_data_uri(pid: str, asset_rel_path: str) -> str | None:
    """将本地资产图片转为 base64 data URI，供图生图 API 使用。

    安全：使用 resolve() + relative_to() 防止路径遍历攻击。
    无损：原图直传，保持原生分辨率、不重编码。
    """
    source_pid = pid
    relative_path = asset_rel_path
    if asset_rel_path.startswith("/files/"):
        rest = asset_rel_path[len("/files/"):]
        parts = rest.split("/", 1)
        if len(parts) != 2:
            return None
        source_pid, relative_path = parts
    root = project_data_dir(source_pid).resolve()
    try:
        full_path = (root / relative_path).resolve()
        full_path.relative_to(root)
    except (ValueError, OSError):
        return None
    if not full_path.is_file():
        return None
    return _image_file_to_data_uri(full_path)


def _local_file_to_data_uri(pid: str, url: str, allowed_prefix: str = "") -> str | None:
    """把 /files/{pid}/... 本地文件转成 data URI，供火山方舟多模态参考使用。"""
    if url.startswith("data:"):
        return url
    if url.startswith("http://") or url.startswith("https://"):
        return url
    if not url.startswith("/files/"):
        return None
    rest = url[len("/files/"):]
    parts = rest.split("/", 1)
    if len(parts) != 2:
        return None
    source_pid, relative = parts
    if allowed_prefix and not relative.startswith(allowed_prefix):
        return None
    try:
        root = project_data_dir(source_pid or pid).resolve()
        full = (root / relative).resolve()
        full.relative_to(root)
    except (ValueError, OSError):
        return None
    if not full.is_file():
        return None
    mime = _MIME_MAP.get(full.suffix.lower(), "application/octet-stream")
    raw = full.read_bytes()
    return f"data:{mime};base64,{base64.b64encode(raw).decode()}"


def _local_media_path(pid: str, url: str) -> Path | None:
    """Resolve a local /files URL without ever allowing path traversal."""
    if not url.startswith("/files/"):
        return None
    parts = url[len("/files/"):].split("/", 1)
    if len(parts) != 2:
        return None
    source_pid, relative = parts
    try:
        root = project_data_dir(source_pid or pid).resolve()
        full = (root / relative).resolve()
        full.relative_to(root)
    except (ValueError, OSError):
        return None
    return full if full.is_file() else None


async def _create_video_thumbnail(
    pid: str,
    video_url: str,
    node_id: str,
    job_id: str,
    storage,
) -> str:
    """Extract one small static poster without keeping a browser video decoder alive."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not video_url:
        return ""
    local_video = _local_media_path(pid, video_url)
    source = str(local_video) if local_video else video_url
    try:
        with tempfile.TemporaryDirectory(prefix="canvas-video-poster-") as temp_dir:
            output = Path(temp_dir) / "poster.jpg"
            for seek_seconds in ("0.5", "0"):
                process = await asyncio.create_subprocess_exec(
                    ffmpeg,
                    "-hide_banner", "-loglevel", "error",
                    "-ss", seek_seconds,
                    "-i", source,
                    "-frames:v", "1",
                    "-vf", "scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2",
                    "-q:v", "5",
                    "-y", str(output),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    await asyncio.wait_for(process.wait(), timeout=30)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
                    continue
                if process.returncode == 0 and output.is_file() and output.stat().st_size:
                    relative = f"videos/thumbnails/{node_id}-{job_id}.jpg"
                    return await storage.save(pid, relative, output.read_bytes())
    except (OSError, ValueError):
        pass
    # Poster failure must never turn an otherwise successful paid video task into a failure.
    return ""


async def _save_video_without_audio(storage, pid: str, relative_url: str, source_url: str) -> str:
    """强制移除音轨，防止供应商忽略 generateAudio=false。"""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("已关闭同步生成声音，但当前环境缺少 ffmpeg，无法安全移除供应商返回的音轨")
    async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=15.0)) as client:
        response = await client.get(source_url)
        response.raise_for_status()
        content = response.content
    with tempfile.TemporaryDirectory(prefix="canvas-video-muted-") as temp_dir:
        source = Path(temp_dir) / "source.mp4"
        muted = Path(temp_dir) / "muted.mp4"
        source.write_bytes(content)
        process = await asyncio.to_thread(
            subprocess.run,
            [ffmpeg, "-y", "-i", str(source), "-map", "0:v:0", "-c:v", "copy", "-an", "-movflags", "+faststart", str(muted)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if process.returncode != 0 or not muted.is_file():
            raise RuntimeError(f"关闭声音后的媒体处理失败：{process.stderr[-400:]}")
        return await storage.save(pid, relative_url, muted.read_bytes())


def _trim_mp3_bytes(raw: bytes, max_seconds: float) -> tuple[bytes, float, float]:
    """Keep complete MP3 frames up to max_seconds; never rewrite the source file."""
    start = 0
    if raw.startswith(b"ID3") and len(raw) >= 10:
        size = ((raw[6] & 0x7F) << 21) | ((raw[7] & 0x7F) << 14) | ((raw[8] & 0x7F) << 7) | (raw[9] & 0x7F)
        start = min(len(raw), 10 + size)
    # Do not copy the original ID3 block into a clipped stream.  Voice files
    # may carry a TLEN tag for the *untrimmed* preview; some providers trust
    # that metadata and reject an otherwise valid 5s frame sequence as the
    # original 7-8s clip.  Bare complete MP3 frames are valid and make the
    # submitted duration authoritative.
    prefix = b""
    frames: list[bytes] = []
    offset = start
    total_duration = 0.0
    sent_duration = 0.0
    bitrate_v1_l3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
    bitrate_v2_l3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
    sample_rates = [44100, 48000, 32000]
    while offset + 4 <= len(raw):
        header = int.from_bytes(raw[offset:offset + 4], "big")
        if (header & 0xFFE00000) != 0xFFE00000:
            offset += 1
            continue
        version_bits = (header >> 19) & 0x3
        layer_bits = (header >> 17) & 0x3
        bitrate_index = (header >> 12) & 0xF
        sample_index = (header >> 10) & 0x3
        padding = (header >> 9) & 0x1
        if version_bits == 1 or layer_bits != 1 or bitrate_index in (0, 15) or sample_index == 3:
            offset += 1
            continue
        mpeg1 = version_bits == 3
        bitrate = (bitrate_v1_l3 if mpeg1 else bitrate_v2_l3)[bitrate_index]
        sample_rate = sample_rates[sample_index]
        if version_bits == 2:
            sample_rate //= 2
        elif version_bits == 0:
            sample_rate //= 4
        frame_size = int((144000 if mpeg1 else 72000) * bitrate / sample_rate + padding)
        if frame_size <= 4 or offset + frame_size > len(raw):
            break
        frame_duration = (1152 if mpeg1 else 576) / sample_rate
        total_duration += frame_duration
        if sent_duration + frame_duration <= max_seconds + 0.001:
            frames.append(raw[offset:offset + frame_size])
            sent_duration += frame_duration
        offset += frame_size
    if not frames:
        return raw, 0.0, 0.0
    return prefix + b"".join(frames), total_duration, sent_duration


def _trim_wav_bytes(raw: bytes, max_seconds: float) -> tuple[bytes, float, float]:
    source = BytesIO(raw)
    output = BytesIO()
    with wave.open(source, "rb") as reader:
        rate = reader.getframerate()
        total_frames = reader.getnframes()
        keep_frames = min(total_frames, max(1, int(rate * max_seconds)))
        with wave.open(output, "wb") as writer:
            writer.setparams(reader.getparams())
            writer.writeframes(reader.readframes(keep_frames))
    return output.getvalue(), total_frames / rate, keep_frames / rate


def _transcode_reference_audio(full: Path, max_seconds: float) -> tuple[bytes | None, float]:
    """Return metadata-free mono WAV with an exact decoded-duration ceiling.

    Cutting MP3 frames is not sufficient because the first Xing/VBR frame can
    still advertise the original file duration.  Seedance reads that metadata
    and rejects a clipped stream even when its audio frames are below 15.2s.
    Re-encoding the short audition sample removes both ID3 and Xing metadata.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None, 0.0
    try:
        result = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(full),
                "-t", f"{max_seconds:.3f}", "-ac", "1", "-ar", "16000",
                "-c:a", "pcm_s16le", "-f", "wav", "pipe:1",
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
        encoded = result.stdout
        # WAV streamed to stdout uses an open-ended RIFF data-size sentinel;
        # Python's wave reader interprets that as billions of frames.  The
        # ffmpeg `-t` ceiling is authoritative here and the caller already
        # knows the decoded source duration.
        return encoded, max_seconds
    except (OSError, subprocess.SubprocessError, wave.Error):
        return None, 0.0


def _video_reference_audio_to_data_uri(pid: str, url: str, max_seconds: float) -> tuple[str | None, dict]:
    """Trim local MP3/WAV references in memory so the provider's 15.2s total limit is respected."""
    stats = {"source_seconds": 0.0, "sent_seconds": 0.0, "trimmed": False}
    full = _local_media_path(pid, url)
    if not full:
        # Remote/data URLs cannot be safely rewritten here; keep compatibility and let the provider fetch them.
        return _local_file_to_data_uri(pid, url), stats
    raw = full.read_bytes()
    suffix = full.suffix.lower()
    output_suffix = suffix
    try:
        if suffix == ".mp3":
            encoded, source_seconds, sent_seconds = _trim_mp3_bytes(raw, max_seconds)
        elif suffix == ".wav":
            encoded, source_seconds, sent_seconds = _trim_wav_bytes(raw, max_seconds)
        else:
            encoded, source_seconds, sent_seconds = raw, 0.0, 0.0
    except (OSError, ValueError, wave.Error):
        encoded, source_seconds, sent_seconds = raw, 0.0, 0.0
    # Prefer a decoded-duration-authoritative WAV whenever ffmpeg is available.
    # The frame parser above remains a compatibility fallback and provides the
    # original-duration statistic used by the UI.
    transcoded, transcoded_seconds = _transcode_reference_audio(full, max_seconds)
    if transcoded:
        encoded = transcoded
        sent_seconds = min(transcoded_seconds, source_seconds) if source_seconds else transcoded_seconds
        output_suffix = ".wav"
    stats.update({
        "source_seconds": round(source_seconds, 3),
        "sent_seconds": round(sent_seconds, 3),
        "trimmed": bool(source_seconds and sent_seconds and sent_seconds + 0.01 < source_seconds),
    })
    mime = _MIME_MAP.get(output_suffix, "application/octet-stream")
    return f"data:{mime};base64,{base64.b64encode(encoded).decode()}", stats


def _video_reference_image_to_data_uri(pid: str, url: str) -> tuple[str | None, int, int]:
    """Create an in-memory 2048px high-quality JPEG for a video reference.

    This never changes the original asset. Returning both source/output bytes
    lets the job explain its real payload size when a provider limit is hit.
    """
    if url.startswith("http://") or url.startswith("https://"):
        # Remote URLs are already compact request fields; the provider fetches
        # them itself, so there is no local binary payload to optimize here.
        return url, 0, 0
    try:
        if url.startswith("data:"):
            header, encoded = url.split(",", 1)
            if ";base64" not in header.lower():
                return None, 0, 0
            raw = base64.b64decode(encoded)
        elif url.startswith("/files/"):
            rest = url[len("/files/"):]
            parts = rest.split("/", 1)
            if len(parts) != 2:
                return None, 0, 0
            source_pid, relative = parts
            root = project_data_dir(source_pid or pid).resolve()
            full = (root / relative).resolve()
            full.relative_to(root)
            if not full.is_file():
                return None, 0, 0
            raw = full.read_bytes()
        else:
            return None, 0, 0

        with Image.open(BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source).convert("RGBA")
            image.thumbnail((VIDEO_REFERENCE_MAX_EDGE, VIDEO_REFERENCE_MAX_EDGE), Image.Resampling.LANCZOS)
            # JPEG has no alpha. White is a neutral backdrop for transparent
            # character turnarounds and retains their edge detail.
            flattened = Image.new("RGB", image.size, "white")
            flattened.paste(image, mask=image.getchannel("A"))
            output = BytesIO()
            flattened.save(
                output,
                format="JPEG",
                quality=VIDEO_REFERENCE_JPEG_QUALITY,
                optimize=True,
                progressive=True,
                subsampling=0,
            )
        encoded_output = output.getvalue()
        uri = f"data:image/jpeg;base64,{base64.b64encode(encoded_output).decode()}"
        return uri, len(raw), len(encoded_output)
    except Exception:
        return None, 0, 0


def _strip_auto_reference_text(prompt: str) -> str:
    """清理旧的自动素材引用，避免残留编号和当前画布连线重新编号冲突。"""
    cleaned = re.sub(r'^@(?:audio|voice|image|图)\d+[^\n]*(?:\n|$)', '', prompt or '', flags=re.MULTILINE | re.IGNORECASE)
    cleaned = re.sub(r'^@资产[：:].*(?:\n|$)', '', cleaned, flags=re.MULTILINE)
    cleaned = re.sub(
        r'当前参考素材\s*\n(?:^@(?:audio|voice|image|图)\d+[^\n]*(?:\n|$)|^@资产[：:].*(?:\n|$))+',
        '',
        cleaned,
        flags=re.MULTILINE | re.IGNORECASE,
    )
    cleaned = re.sub(r'^当前参考素材\s*$', '', cleaned, flags=re.MULTILINE)
    return re.sub(r'\n{3,}', '\n\n', cleaned).strip()


def _voice_reference_name(name: str) -> str:
    """将资产卡名称还原成视频提示词中可直接指认的角色名。"""
    cleaned = re.sub(r'\s*(?:角色)?音色(?:参考)?\s*$', '', str(name or '')).strip()
    return cleaned or str(name or '未命名角色')


def _dedupe_generation_spec(prompt: str) -> str:
    """兼容旧画布数据：提交前保证“生成规格”只有一份。"""
    lines = str(prompt or "").splitlines()
    first_spec = ""
    body: list[str] = []
    for line in lines:
        compact = re.sub(r"\s+", "", line)
        if compact == "生成规格":
            continue
        if all(token in compact for token in ("片段：", "镜头数：", "总时长：", "画幅：")):
            if not first_spec:
                first_spec = line.strip()
            continue
        body.append(line)
    if not first_spec:
        return "\n".join(body).strip()
    body_text = "\n".join(body).strip()
    return f"生成规格\n{first_spec}\n\n{body_text}".strip()


def _compress_video_prompt(prompt: str, max_chars: int) -> tuple[str, dict]:
    """Structure-aware compression that never blindly chops off the ending."""
    text = (prompt or "").strip()
    stats = {
        "original_chars": len(text),
        "submitted_chars": min(len(text), max_chars),
        "removed_chars": max(0, len(text) - max_chars),
        "strategy": "none",
    }
    if len(text) <= max_chars:
        return text, stats

    # Model output often puts every shot on consecutive lines without blank
    # separators. Promote structural headings to blocks before compression.
    structured_text = re.sub(
        r"\n(?=\s*(?:[-*+]\s*)?(?:#{1,6}\s*)?(?:\*\*)?(?:镜头\s*\d+|对白\s*/\s*音色绑定|声音(?:硬约束)?|首帧|尾帧|最终状态)[：:]?)",
        "\n\n",
        text,
    )
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", structured_text) if part.strip()]
    priority_pattern = re.compile(
        r"生成规格|片段[：:]|镜头规划|镜头\s*\d+|时间轴|首帧|尾帧|最终|结束状态|"
        r"对白|音色|声音|@Audio\d+|@voice\d+|硬约束|禁止|不得|输出设置|画幅|总时长",
        re.IGNORECASE,
    )
    priority = [part for part in paragraphs if priority_pattern.search(part)]
    normal = [part for part in paragraphs if not priority_pattern.search(part)]

    # Deduplicate repeated blocks without changing the first occurrence order.
    def unique(parts: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for part in parts:
            key = re.sub(r"\s+", "", part)
            if key and key not in seen:
                seen.add(key)
                result.append(part)
        return result

    priority = unique(priority)
    normal = unique(normal)
    kept: list[str] = []
    remaining = max_chars
    # Reserve space across every structural block so the last shot/sound rule
    # cannot disappear merely because earlier prose was verbose.
    per_priority = max(120, (max_chars - max(0, len(priority) - 1) * 2) // max(1, len(priority)))
    for part in priority:
        compact = part if len(part) <= per_priority else part[: max(1, per_priority - 1)].rstrip() + "…"
        cost = len(compact) + (2 if kept else 0)
        if cost > remaining:
            compact = compact[: max(0, remaining - (2 if kept else 0))]
            cost = len(compact) + (2 if kept else 0)
        if compact:
            kept.append(compact)
            remaining -= cost

    for part in normal:
        if remaining <= 20:
            break
        allowance = remaining - (2 if kept else 0)
        compact = part if len(part) <= allowance else part[: max(1, allowance - 1)].rstrip() + "…"
        if compact:
            kept.append(compact)
            remaining -= len(compact) + (2 if len(kept) > 1 else 0)

    compressed = "\n\n".join(kept)[:max_chars].rstrip()
    stats.update({
        "submitted_chars": len(compressed),
        "removed_chars": max(0, len(text) - len(compressed)),
        "strategy": "structure_aware",
        "priority_blocks": len(priority),
        "normal_blocks_kept": max(0, len(kept) - len(priority)),
    })
    return compressed, stats


def _build_video_content(
    pid: str,
    prompt: str,
    reference_media: list[dict],
    dialogue_cues: list[dict] | None = None,
    upload_video_separately: bool = False,
) -> tuple[list[dict], dict]:
    """构建火山方舟 content[]，并自动给提示词注入 @imageN / @voiceN。"""
    image_count = 0
    voice_count = 0
    content: list[dict] = []
    image_ref_lines: list[str] = []
    scale_entries: list[dict] = []
    image_tag_by_asset_id: dict[str, str] = {}
    seen_scale_identities: set[str] = set()
    voice_refs: list[tuple[int, str, str]] = []
    stats = {
        "images": 0, "video": 0, "audio": 0, "skipped": 0,
        "image_source_bytes": 0, "image_compressed_bytes": 0,
        "reference_max_edge": VIDEO_REFERENCE_MAX_EDGE,
        "reference_jpeg_quality": VIDEO_REFERENCE_JPEG_QUALITY,
        "audio_source_seconds": 0.0,
        "audio_sent_seconds": 0.0,
        "audio_trimmed": 0,
    }

    audio_ref_count = sum(
        1 for ref in reference_media[:12]
        if str(ref.get("media_type") or ref.get("mediaType") or "image") == "audio"
        or "音色" in str(ref.get("role") or "")
        or "声音" in str(ref.get("role") or "")
    )
    per_audio_limit = VIDEO_REFERENCE_AUDIO_SAFE_SECONDS / max(1, audio_ref_count)

    for ref in reference_media[:12]:
        url = str(ref.get("url") or "").strip()
        media_type = str(ref.get("media_type") or ref.get("mediaType") or "image")
        name = str(ref.get("name") or "参考素材")
        role = str(ref.get("role") or "")
        asset_id = str(ref.get("asset_id") or ref.get("assetId") or "")
        if not url:
            continue
        if media_type == "audio" or "音色" in role or "声音" in role:
            uri, audio_stats = _video_reference_audio_to_data_uri(pid, url, per_audio_limit)
            if not uri:
                stats["skipped"] += 1
                continue
            voice_count += 1
            voice_refs.append((voice_count, _voice_reference_name(name), asset_id))
            content.append({"type": "audio_url", "audio_url": {"url": uri}, "role": "reference_audio"})
            stats["audio"] += 1
            stats["audio_source_seconds"] += float(audio_stats["source_seconds"])
            stats["audio_sent_seconds"] += float(audio_stats["sent_seconds"])
            stats["audio_trimmed"] += int(bool(audio_stats["trimmed"]))
        elif media_type == "video":
            local_path = _local_media_path(pid, url) if upload_video_separately else None
            uri = "" if local_path else _local_file_to_data_uri(pid, url)
            if not local_path and not uri:
                stats["skipped"] += 1
                continue
            video_source = {"path": str(local_path)} if local_path else {"url": uri}
            content.append({"type": "video_url", "video_url": video_source, "role": "reference_video"})
            stats["video"] += 1
        else:
            uri, source_bytes, compressed_bytes = _video_reference_image_to_data_uri(pid, url)
            if not uri:
                stats["skipped"] += 1
                continue
            image_count += 1
            image_tag = f"@image{image_count}"
            height = ref.get("canonical_height_m")
            height_note = f"；{ref.get('height_measurement_note') or '标准站立高度'}={float(height):g}m" if height else ""
            image_ref_lines.append(f"{image_tag}：{role or '视觉参考'} — {name}{height_note}")
            if asset_id:
                image_tag_by_asset_id[asset_id] = image_tag
            identity_id = str(ref.get("identity_asset_id") or asset_id or name)
            if height and identity_id not in seen_scale_identities:
                seen_scale_identities.add(identity_id)
                scale_entries.append({
                    "asset_id": asset_id,
                    "name": name,
                    "height_m": float(height),
                    "measurement_note": ref.get("height_measurement_note") or "标准站立高度",
                })
            content.append({"type": "image_url", "image_url": {"url": uri}, "role": "reference_image"})
            stats["images"] += 1
            stats["image_source_bytes"] += source_bytes
            stats["image_compressed_bytes"] += compressed_bytes

    cleaned = _dedupe_generation_spec(_strip_auto_reference_text(prompt))
    # Rebind old @voiceN tokens by asset name before assigning the compact @AudioN list.
    # This prevents removing one silent voice from shifting every later speaker to the wrong sample.
    replacements: list[tuple[int, int]] = []
    for new_number, voice_name, _asset_id in voice_refs:
        escaped_name = re.escape(voice_name).replace(r"\ ", r"\s*")
        match = re.search(rf"@(?:voice|audio)(\d+)[^\n]*{escaped_name}", prompt, flags=re.IGNORECASE)
        if match:
            replacements.append((int(match.group(1)), new_number))
    for old_number, new_number in replacements:
        cleaned = re.sub(
            rf"@(?:voice|audio){old_number}\b",
            f"__VOICE_REF_{new_number}__",
            cleaned,
            flags=re.IGNORECASE,
        )
    cleaned = re.sub(r"__VOICE_REF_(\d+)__", lambda match: f"@Audio{match.group(1)}", cleaned)
    reference_parts: list[str] = []
    if voice_refs:
        # 音频参考是整条视频的全局输入，而不是逐帧附件。放在最前面并固定编号、角色、
        # 执行顺序，避免模型在冗长的镜头描述后把多个音色混成泛化的“人声参考”。
        voice_map = "；".join(f"@Audio{number}=「{name}」" for number, name, _asset_id in voice_refs)
        reference_parts.append(
            "【全局音色参考｜最高优先级】\n"
            f"本视频已直接上传角色音色样本，顺序不可互换：{voice_map}。\n"
            "音色执行硬约束：角色开口时必须只使用其对应 @AudioN 的音色；"
            "无台词角色不得发声；不得交换、混合、模仿或随机替换音色；"
            "不得添加旁白、路人说话或额外人声。"
        )
        voice_numbers = {_voice_name_key(name): number for number, name, _asset_id in voice_refs}
        cue_lines: list[str] = []
        for cue in dialogue_cues or []:
            speaker = str(cue.get("speaker") or "").strip()
            text = str(cue.get("text") or "").strip()
            number = voice_numbers.get(_voice_name_key(speaker))
            if not number or not text:
                continue
            compact_text = text if len(text) <= 220 else f"{text[:217]}…"
            cue_lines.append(
                f"- {speaker}说：“{compact_text}” → 音频{number}/@Audio{number}。"
                f"此句只能使用音频{number}中「{speaker}」的音色，不得换人、混音或改为旁白。"
            )
        if cue_lines:
            reference_parts.append("【逐句台词—音色绑定｜必须执行】\n" + "\n".join(cue_lines))
    if image_ref_lines:
        reference_parts.append("当前视觉参考素材\n" + "\n".join(image_ref_lines))
    scale_text = scale_contract_text(scale_entries, image_tag_by_asset_id)
    if scale_text:
        reference_parts.append(scale_text)

    # 绑定块完整保留；正文按结构压缩，不能再直接切掉尾部镜头与声音约束。
    reference_prefix = "\n\n".join(reference_parts)
    if reference_prefix and cleaned:
        prefix = reference_prefix
        available = max(0, 4000 - len(prefix) - 2)
        compressed, compression = _compress_video_prompt(cleaned, available)
        final_prompt = f"{prefix}\n\n{compressed}"
    else:
        final_prompt, compression = _compress_video_prompt(reference_prefix or cleaned, 4000)
    stats["prompt_compression"] = compression
    stats["prompt_truncated_chars"] = compression["removed_chars"]  # old-client compatibility

    content.insert(0, {"type": "text", "text": final_prompt})
    stats["content_bytes"] = len(json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    stats["audio_source_seconds"] = round(stats["audio_source_seconds"], 3)
    stats["audio_sent_seconds"] = round(stats["audio_sent_seconds"], 3)
    return content, stats


def _video_request_audit(content: list[dict]) -> list[dict]:
    """记录可排障的请求骨架，绝不把 base64 图片或音频落库。"""
    audit: list[dict] = []
    for item in content:
        kind = str(item.get("type") or "")
        if kind == "text":
            audit.append({"type": "text", "characters": len(str(item.get("text") or ""))})
            continue
        source = item.get("audio_url") or item.get("image_url") or item.get("video_url") or {}
        url = str(source.get("url") or "") if isinstance(source, dict) else ""
        audit.append({
            "type": kind,
            "role": item.get("role"),
            "url_scheme": url.split(",", 1)[0],
            "url_characters": len(url),
        })
    return audit


def _is_input_image_privacy_rejection(error: Exception) -> bool:
    """判断方舟是否把 AI 角色参考图误判为真人隐私图，供一次安全降级重试使用。"""
    text = str(error)
    return "InputImageSensitiveContentDetected.PrivacyInformation" in text or "may contain real person" in text


async def _render_image(
    pid: str, job_id: str, segment_id: str, prompt: str,
    asset_path_map: dict[str, str],
    model_name: str = "",
    reference_images: list[dict] | None = None,
    mode: str = "inline",
    freeform: bool = False,
    aspect_ratio: str = "16:9",
    existing_task_id: str = "",
):
    """后台生成构图图：视频提示词 + 资产参考图 → 16:9 2K 图片。
    有资产图时走图生图（上传参考图并标注 @imageN），无资产时走文生图。

    reference_images: 前端连线收集的上游参考图 [{url, role?, name?}]
    mode: "inline" 覆盖源节点 / "result" 只返回 URL 不修改 storyboard
    """
    from ..database import SessionLocal
    db = SessionLocal()
    try:
        ref_labels: list[str] = list(asset_path_map.keys())

        # ── 1. 加载 episode 数据（获取资产名称、类型）──
        episode_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        episode_data = json.loads(episode_doc.data) if episode_doc else {}
        project = db.query(Project).filter_by(id=pid).first()
        project_visual_style = str(
            (project.visual_style if project else "")
            or (episode_data.get("project") or {}).get("visual_style")
            or (episode_data.get("episode") or {}).get("visual_style")
            or "cinematic animated production design"
        ).strip()
        all_assets: list[dict] = episode_data.get("assets", [])
        asset_info_map: dict[str, dict] = {a.get("id", ""): a for a in all_assets}
        segment = next((s for s in episode_data.get("segments", []) if s.get("segment_id") == segment_id), {})

        # ── 2. 准备资产参考图（base64 data URI）──
        asset_data_uris: list[tuple[str, str]] = []  # [(asset_id, data_uri), ...]
        for aid, rel_path in asset_path_map.items():
            uri = _asset_to_data_uri(pid, rel_path)
            if uri:
                asset_data_uris.append((aid, uri))

        # ── 2b. 处理前端连线收集的参考图（canvas reference_images）──
        # 安全：仅允许 /files/ 本地路径和 data: URI，禁止远程 URL（防止 SSRF）
        canvas_data_uris: list[tuple[str, str]] = []
        # segment 自动关联资产和画布手动连线可能指向同一张图片；只保留一次，
        # 否则批量出图会重复上传并改变 @imageN 编号，造成不必要费用和引用混乱。
        known_reference_uris = {uri for _, uri in asset_data_uris}
        if reference_images and not freeform:
            for ref in reference_images:
                url = ref.get("url", "")
                if not url:
                    continue
                ref_id = f"canvas-{ref.get('name', url[-20:])}"
                try:
                    if url.startswith("/files/"):
                        # 本地文件 → 读取并 base64 编码
                        rest = url[len("/files/"):]
                        parts = rest.split("/", 1)
                        if len(parts) == 2:
                            # 安全：resolve + relative_to 防路径遍历
                            root = project_data_dir(parts[0]).resolve()
                            full = (root / parts[1]).resolve()
                            full.relative_to(root)
                            if full.is_file():
                                uri = _image_file_to_data_uri(full)
                                if uri and uri not in known_reference_uris:
                                    canvas_data_uris.append((ref_id, uri))
                                    known_reference_uris.add(uri)
                    elif url.startswith("data:"):
                        # data URI 直传（前端本地 base64 编码，安全）
                        if url not in known_reference_uris:
                            canvas_data_uris.append((ref_id, url))
                            known_reference_uris.add(url)
                    # 拒绝 http/https URL（SSRF 防护）
                except (ValueError, OSError):
                    pass  # 跳过路径遍历或无法加载的图片

        # ── 2c. 场景美术定调的“最终版本”是画布构图的风格锚点 ──
        # image_path is intentionally maintained by the art-direction version selector
        # as the final version's path. Do not read an arbitrary history item here.
        style_anchor_uri = ""
        style_anchor_scene = str(segment.get("scene") or "")
        if style_anchor_scene and not freeform:
            try:
                ad_doc = db.query(Document).filter_by(project_id=pid, kind="art_direction").first()
                anchors = json.loads(ad_doc.data).get("anchors", {}) if ad_doc else {}
                style_anchor = anchors.get(style_anchor_scene, {}) if isinstance(anchors, dict) else {}
                if style_anchor.get("status") == "ready" and style_anchor.get("image_path"):
                    candidate = _asset_to_data_uri(pid, str(style_anchor["image_path"]))
                    if candidate and candidate not in known_reference_uris:
                        style_anchor_uri = candidate
                        known_reference_uris.add(candidate)
            except Exception:
                # Art direction remains optional; it must never block rendering.
                style_anchor_uri = ""

        # ── 3. 构建 @imageN 参考标签（与 ref_image_uris 顺序一致）──
        TYPE_CN: dict[str, str] = {"character": "角色", "location": "场景", "prop": "道具", "vehicle": "载具"}

        asset_tag_lines: list[str] = []
        image_tag_by_asset_id: dict[str, str] = {}
        for i, (aid, _uri) in enumerate(asset_data_uris, start=1):
            info = asset_info_map.get(aid, {})
            type_cn = TYPE_CN.get(info.get("type", ""), "资产")
            name = info.get("name", aid)
            notes = info.get("notes", "")
            tag_line = f"@image{i}：{type_cn}参考 — {name}"
            image_tag_by_asset_id[aid] = f"@image{i}"
            height_m = canonical_height_m(info, asset_info_map)
            if height_m is not None:
                tag_line += f"；标准站立高度 {height_m:g}m"
            if notes:
                tag_line += f"（{notes}）"
            asset_tag_lines.append(tag_line)

        scale_entries = character_scale_entries(
            [aid for aid, _uri in asset_data_uris], asset_info_map,
        )
        scale_block = scale_contract_text(scale_entries, image_tag_by_asset_id)

        # ── 3b. 画布连线参考图标签（canvas sources 用 @图N 格式）──
        canvas_tag_lines: list[str] = []
        canvas_offset = len(asset_data_uris)  # @imageN 编号从 episode 资产之后开始
        for i, (ref_id, _uri) in enumerate(canvas_data_uris, start=1):
            ref_info = (reference_images or [])[i - 1] if i - 1 < len(reference_images or []) else {}
            role_cn = ref_info.get("role") or "素材参考"
            name = ref_info.get("name") or ref_id
            tag_line = f"@图{i + canvas_offset}：{role_cn} — {name}"
            canvas_tag_lines.append(tag_line)

        style_tag_lines: list[str] = []
        if style_anchor_uri:
            style_index = len(asset_data_uris) + len(canvas_data_uris) + 1
            style_tag_lines.append(
                f"@image{style_index}：场景《{style_anchor_scene}》美术定调最终版。"
                "仅锁定光照、色彩、材质、氛围与整体视觉风格；"
                "禁止复制该图的人物、道具、构图、机位或具体剧情画面。"
            )

        # ── 4. 清理 prompt + 注入资产 @imageN 标签 ──
        # 去掉旧的自动引用描述行（模型可能已经写过），统一替换为当前连线/资产的真实顺序。
        clean_prompt = _strip_auto_reference_text(prompt)
        # 去掉纯音频/非视觉段落，避免干扰图片模型
        clean_prompt = re.sub(
            r'声音[：:][^\n]*(?:\n(?!\n|镜头|机位|动作|表演|灯光|气氛|首帧|场面|关键帧|生成规格|构图|@image|正向|硬性)[^\n]*)*',
            '', clean_prompt,
        )
        clean_prompt = re.sub(r'本片段全程无BGM[^\n]*\n?', '', clean_prompt)
        clean_prompt = re.sub(r'\n{3,}', '\n\n', clean_prompt).strip()

        # 将 @imageN 参考标签拼到 prompt 头部（让模型先知道参考图身份）
        all_tag_lines = asset_tag_lines + canvas_tag_lines + style_tag_lines
        if all_tag_lines:
            asset_block = "当前参考素材\n" + "\n".join(all_tag_lines) + "\n"
            if scale_block:
                asset_block += "\n" + scale_block + "\n"
            # 插入到 prompt 开头（在「生成规格」之后，如果有的话）
            if clean_prompt.startswith("生成规格"):
                # 找到「生成规格」行结束位置
                spec_end = clean_prompt.find("\n")
                if spec_end > 0:
                    clean_prompt = clean_prompt[:spec_end + 1] + "\n" + asset_block + clean_prompt[spec_end + 1:]
                else:
                    clean_prompt = asset_block + clean_prompt
            else:
                clean_prompt = asset_block + "\n" + clean_prompt

        # 使用用户的完整 prompt（上限 4000 字）
        visual_prompt = clean_prompt.strip()[:4000]

        # 自由生图不套分镜宫格模板；它应该忠实执行用户的一句画面要求。
        shot_count = 1
        if freeform:
            image_prompt = f"""根据用户的独立画面要求生成一张单独的 16:9 图片。
不要继承任何其他镜头、角色、场景或参考图；不要生成分镜宫格、拼贴、文字、标签、水印或 UI。
不要从项目名称、全局视觉定调或默认 Skill 推断“机甲”、角色、载具等具体题材；
只有用户要求中明确写出的风格、题材和主体才可以出现。若用户未指定画风，采用中性、清晰的动画概念图渲染。

用户要求：
{visual_prompt}

16:9 widescreen, clear subject."""
        else:
            # 最终 image prompt：先声明“构图检查图”的产品目标，再接视频提示词。
        # 中文说明：这里不是生成一张普通氛围图，而是给后续视频生成做逐镜头关键帧检查。
            shot_count = _extract_shot_count(visual_prompt)
            if shot_count <= 1:
                layout_rule = (
                    "本片段明确只有 1 个镜头：必须只生成一张完整 16:9 电影关键帧，"
                    "禁止九宫格、禁止多格漫画、禁止把同一个动作过程拆成多个小画面。"
                )
            else:
                grid = _storyboard_grid_size(shot_count)
                blank_count = grid * grid - shot_count
                layout_rule = (
                    f"本片段明确有 {shot_count} 个镜头：整张图必须固定为 {grid}×{grid} 宫格，"
                    f"按从左到右、从上到下依次填入前 {shot_count} 格。每一格内部必须是完整横向 16:9 画幅。"
                    + (f"其余 {blank_count} 格必须保留纯白空白，只保留细黑边框，绝对不得填入画面、人物或装饰。" if blank_count else "所有格均填满对应镜头。")
                )
            storyboard_grid_instruction = f"""请根据下面的视频提示词，生成该片段的镜头关键帧构图检查图。
核心要求：一个镜头对应一个关键帧；每个关键帧内部都必须是完整 16:9 电影画幅，不要裁切主体。{layout_rule}
每个关键帧必须锁定对应镜头的景别、机位、人物站位/坐位、道具位置、动作起止状态、灯光方向和空间连续性。
构图检查图只用于视觉检查，画面中绝对不要出现文字、编号、字幕、标签、分隔说明、箭头、水印或 UI；多镜头时可以用干净细黑边或留白区分格子，但不要写任何字。"""

            if shot_count > 1:
                storyboard_grid_instruction += "\n最后一张参考图是强制版式模板：必须严格保留其格线、格数、横向 16:9 单格比例和纯白空白格；只在非空白格内绘制对应镜头。"

            image_prompt = f"""{storyboard_grid_instruction}

下面是需要转成关键帧宫格图的视频提示词：
{visual_prompt}

Style: {project_visual_style}; 16:9 cinematic keyframe, coherent lighting and production-ready detail."""

        # ── 5. 选择模式：有资产图 → 图生图，无资产 → 文生图 ──
        episode_image_uris = [uri for _, uri in asset_data_uris]
        canvas_image_uris = [uri for _, uri in canvas_data_uris]
        layout_template_uri = _storyboard_layout_template_data_uri(shot_count) if not freeform and shot_count > 1 else ""
        base_reference_uris = episode_image_uris + canvas_image_uris + ([style_anchor_uri] if style_anchor_uri else [])
        # RunningHub accepts at most ten images. Reserve one slot for the
        # template whenever a multi-shot board is requested.
        ref_image_uris = (base_reference_uris[:9] + [layout_template_uri]) if layout_template_uri else base_reference_uris
        gen_mode = "image-to-image" if ref_image_uris else "text-to-image"
        storyboard_provenance = {
            "prompt_hash": stable_fingerprint(image_prompt),
            "model": model_name or "default",
            "aspect_ratio": aspect_ratio,
            "resolution": "2k",
            "episode_assets": [
                {"asset_id": aid, "path_hash": stable_fingerprint((asset_info_map.get(aid) or {}).get("path", ""))}
                for aid, _uri in asset_data_uris
            ],
            "canvas_references": [
                {"source_id": ref_id, "url_hash": stable_fingerprint(uri)}
                for ref_id, uri in canvas_data_uris
            ],
            "art_direction": {
                "scene": style_anchor_scene,
                "included": bool(style_anchor_uri),
                "image_hash": stable_fingerprint(style_anchor_uri) if style_anchor_uri else "",
            },
        }
        storyboard_provenance["input_fingerprint"] = stable_fingerprint(storyboard_provenance)

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({
                "stage": "generating", "segment_id": segment_id,
                "mode": gen_mode,
                "ref_assets": ref_labels,
                "asset_count": len(ref_image_uris),
                "episode_asset_count": len(episode_image_uris),
                "canvas_count": len(canvas_image_uris),
                "reference_count": len(ref_image_uris),
                "art_direction_final": bool(style_anchor_uri),
                "prompt_len": len(image_prompt),
                "provenance": storyboard_provenance,
            }, ensure_ascii=False)
        db.commit()

        # 模型 → 端点映射（可通过环境变量覆盖）
        extra = {}
        if model_name:
            extra["model"] = model_name

        def _record_runninghub_task(task_id: str) -> None:
            job = db.query(Job).filter_by(id=job_id).first()
            if not job or not task_id:
                return
            job.runninghub_task_id = task_id
            try:
                state = json.loads(job.result or "{}")
            except (TypeError, json.JSONDecodeError):
                state = {}
            state.update({"stage": "polling", "provider_task_id": task_id, "segment_id": segment_id})
            job.result = json.dumps(state, ensure_ascii=False)
            db.commit()

        if ref_image_uris:
            result = await image_gen_client.generate_image_to_image(
                prompt=image_prompt, image_urls=ref_image_uris, aspect_ratio=aspect_ratio,
                resolution="2k", extra_params=extra if extra else None,
                on_task_submitted=_record_runninghub_task, existing_task_id=existing_task_id,
            )
        else:
            result = await image_gen_client.generate_image(
                prompt=image_prompt, aspect_ratio=aspect_ratio, resolution="2k",
                extra_params=extra if extra else None,
                on_task_submitted=_record_runninghub_task, existing_task_id=existing_task_id,
            )

        # ── 4. 下载结果 ──
        status = result.get("status", "")
        if status == "SUCCESS":
            urls = [item.get("url") for item in result.get("results", []) if item.get("url")]
            if urls:
                relative_url = f"storyboard/{segment_id}-{job_id}.jpg"

                # 通过存储后端下载并保存（本地/云）
                from ..services.storage_backend import get_storage
                storage = get_storage()
                image_url_full = await storage.save_from_url(pid, relative_url, urls[0])

                # ── 更新 or 创建 storyboard 节点 ──
                # mode="result": 前端自行创建结果节点，后端只返回 URL
                # mode="inline" (默认): 后端更新源节点的 imageUrl
                if mode != "result":
                    # 持锁保护 storyboard 文档的读-改-写（防止批量渲染并发覆盖）
                    lock = _get_storyboard_lock(pid)
                    with lock:
                        # 在锁内重新读取最新数据
                        doc_locked = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
                        if doc_locked:
                            storyboard = json.loads(doc_locked.data)
                        else:
                            storyboard = {"nodes": [], "edges": []}

                        found = False
                        for node in storyboard.get("nodes", []):
                            if node.get("id") == segment_id:
                                data = node.setdefault("data", {})
                                result_is_current = data.get("renderJobId") in (None, "", job_id)
                                _append_node_version(data, {
                                    "id": f"{job_id}-image",
                                    "kind": "image",
                                    "url": image_url_full,
                                    "prompt": image_prompt,
                                    "jobId": job_id,
                                    "provider": "runninghub",
                                    "createdAt": int(time.time()),
                                    "status": "ready",
                                    "provenance": storyboard_provenance,
                                }, "imageUrl", image_url_full)
                                if result_is_current:
                                    data["status"] = "ready"
                                    data["renderJobId"] = None
                                data["promptUsed"] = image_prompt[:200]
                                found = True
                                break

                        job_snapshot = db.query(Job).filter_by(id=job_id).first()
                        try:
                            submitted_target_existed = bool(json.loads(job_snapshot.resume_data or "{}").get("target_existed_at_submit")) if job_snapshot else False
                        except (TypeError, json.JSONDecodeError):
                            submitted_target_existed = False
                        if not found and not submitted_target_existed:
                            episode_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
                            episode_data = json.loads(episode_doc.data) if episode_doc else {}
                            segment = next(
                                (item for item in episode_data.get("segments", []) if item.get("segment_id") == segment_id),
                                {},
                            )
                            storyboard.setdefault("nodes", []).append({
                                "id": segment_id,
                                "type": "storyboardNode",
                                "position": {"x": len(storyboard["nodes"]) * 300, "y": 0},
                                "data": {
                                    "segmentId": segment_id,
                                    "scene": segment.get("scene", ""),
                                    "duration": segment.get("duration", 0),
                                    "prompt": prompt,
                                    "preview": prompt,
                                    "imageUrl": image_url_full,
                                    "status": "ready",
                                    "promptUsed": image_prompt[:200],
                                    "currentVersionId": f"{job_id}-image",
                                    "versions": [{
                                        "id": f"{job_id}-image",
                                        "kind": "image",
                                        "url": image_url_full,
                                        "prompt": image_prompt,
                                        "jobId": job_id,
                                        "provider": "runninghub",
                                        "createdAt": int(time.time()),
                                        "status": "ready",
                                        "provenance": storyboard_provenance,
                                    }],
                                },
                            })

                        if doc_locked:
                            doc_locked.data = json.dumps(storyboard, ensure_ascii=False)
                            doc_locked.version = doc_locked.version + 1
                        else:
                            db.add(Document(project_id=pid, kind="storyboard",
                                           data=json.dumps(storyboard, ensure_ascii=False), version=1))

                job = db.query(Job).filter_by(id=job_id).first()
                if job:
                    job.status = "success"
                    job.result = json.dumps({
                        **_batch_tracking_fields(job),
                        "stage": "done", "segment_id": segment_id,
                        "image_url": image_url_full,
                        "gen_mode": gen_mode,
                        "ref_assets": ref_labels,
                        # Keep the successful job auditable after the transient
                        # "generating" payload is replaced. Canvas-linked images
                        # are not episode assets, so ref_assets alone cannot prove
                        # that a real image-to-image request used the upstream node.
                        # asset_count is retained as the legacy total-count field.
                        "asset_count": len(ref_image_uris),
                        "episode_asset_count": len(episode_image_uris),
                        "canvas_count": len(canvas_image_uris),
                        "reference_count": len(ref_image_uris),
                        "art_direction_final": bool(style_anchor_uri),
                        "provenance": storyboard_provenance,
                    }, ensure_ascii=False)
                add_operation_log(
                    db,
                    project_id=pid,
                    action="storyboard.render.complete",
                    message=f"构图生成完成：{segment_id}",
                    detail={"segment_id": segment_id, "job_id": job_id, "image_url": image_url_full},
                )
            else:
                raise RuntimeError("Runninghub 任务成功但未返回图片 URL")
        else:
            error_msg = result.get("errorMessage") or result.get("failedReason") or f"状态={status}"
            task_id = result.get("task_id", "")
            if task_id:
                error_msg = f"{error_msg}（RunningHub taskId: {task_id}，图片可能已生成，请到 RunningHub 后台核对）"
            raise RuntimeError(f"图片生成失败: {error_msg}")

        db.commit()
    except Exception as e:
        err_text = (str(e) or repr(e) or type(e).__name__)[:500]
        print(f"[构图失败] {segment_id}: type={type(e).__name__} str={str(e)!r} repr={repr(e)[:300]}", flush=True)
        try:
            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                persisted_task_id = str(existing_task_id or job.runninghub_task_id or "")
                submitted_to_provider = bool(persisted_task_id)
                job.status = "reconciling" if submitted_to_provider else "failed"
                job.error = "" if submitted_to_provider else err_text
                job.result = json.dumps({
                    **_batch_tracking_fields(job),
                    "stage": "reconcile_retry" if submitted_to_provider else "error", "segment_id": segment_id,
                    "error": err_text,
                    "provider_task_id": persisted_task_id,
                }, ensure_ascii=False)
            if not (job and str(job.runninghub_task_id or "")) and not existing_task_id:
                _persist_storyboard_node_job(db, pid, segment_id, None, "failed", error=err_text, expected_job_id=job_id)
            add_operation_log(
                db,
                project_id=pid,
                action="storyboard.render.failed",
                status="failed",
                message=f"构图生成失败：{segment_id}",
                detail={"segment_id": segment_id, "job_id": job_id, "error": err_text},
            )
            db.commit()
        except Exception:
            pass
    finally:
        db.close()


async def _render_video(
    *,
    pid: str,
    job_id: str,
    node_id: str,
    prompt: str,
    content: list[dict],
    model: str | None,
    duration: int,
    resolution: str,
    ratio: str,
    reference_stats: dict,
    reference_manifest: dict | None = None,
    fallback_content: list[dict] | None = None,
    fallback_reference_stats: dict | None = None,
    existing_task_id: str = "",
    provider: str = "ark",
    generate_audio: bool = True,
):
    """后台生成视频：按已固化的供应商提交、轮询、下载并回写 videoNode。"""
    from ..database import SessionLocal
    db = SessionLocal()
    provider_task_id = ""
    is_runninghub_cn = provider == "runninghub_cn"
    video_client = runninghub_cn_video_client if is_runninghub_cn else ark_video_client
    provider_label = "RunningHub 国内站" if is_runninghub_cn else "火山方舟"
    version_provider = "runninghub_cn" if is_runninghub_cn else "volcengine"
    try:
        create_result: dict = {"task_id": existing_task_id, "payload": {"model": model or video_client.default_model}, "model": model or video_client.default_model}
        try:
            if not existing_task_id:
                if is_runninghub_cn:
                    create_result = await runninghub_cn_video_client.create_video_task(
                        content=content, model=model, resolution=resolution, ratio=ratio,
                        duration=duration, generate_audio=generate_audio,
                    )
                else:
                    create_result = await ark_video_client.create_video_task(
                        content=content, model=model, resolution=resolution, ratio=ratio,
                        duration=duration, watermark=True, generate_audio=generate_audio,
                    )
        except Exception as exc:
            # 部分 AI 角色图会被方舟误判为真人隐私图。移除全部视觉参考、保留音频后仅重试一次。
            if not _should_retry_without_visuals(exc, fallback_content):
                raise
            create_result = await ark_video_client.create_video_task(
                content=fallback_content,
                model=model,
                resolution=resolution,
                ratio=ratio,
                duration=duration,
                watermark=True,
                generate_audio=generate_audio,
            )
            reference_stats = {
                **(fallback_reference_stats or {}),
                "fallback": "移除可能被误判为真人的单角色参考图后重试",
            }
        provider_task_id = create_result["task_id"]

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            if is_runninghub_cn:
                job.runninghub_task_id = provider_task_id
            job.result = json.dumps({
                "stage": "polling" if not existing_task_id else "reconciling",
                "node_id": node_id,
                "provider": provider,
                "provider_task_id": provider_task_id,
                **({"runninghub_task_id": provider_task_id} if is_runninghub_cn else {"ark_task_id": provider_task_id}),
                "model": create_result.get("model") or create_result["payload"].get("model"),
                "resolution": resolution,
                "duration": duration,
                "reference_media": reference_stats,
                "reference_manifest": reference_manifest or {},
                "compiled_prompt": content[0].get("text", "") if content else "",
                "request_content": _video_request_audit(content),
            }, ensure_ascii=False)
            db.commit()

        deadline = time.time() + 900
        video_url = ""
        last_status = ""
        last_raw: dict = {}
        while time.time() < deadline:
            last_raw = await video_client.get_video_task(provider_task_id)
            last_status = video_client.task_status(last_raw)
            video_url = video_client.extract_video_url(last_raw)
            if last_status in {"succeeded", "success", "completed", "done"} and video_url:
                break
            if last_status in {"failed", "cancelled", "canceled", "error"}:
                detail = last_raw.get("errorMessage") or last_raw.get("error") or json.dumps(last_raw, ensure_ascii=False)[:500]
                raise RuntimeError(f"{provider_label}视频任务失败：{detail}")
            await asyncio.sleep(6)

        if not video_url:
            raise RuntimeError(f"{provider_label}视频任务超时或未返回视频 URL，最后状态={last_status}")

        usage = video_client.extract_usage(last_raw)

        relative_url = f"videos/{node_id}-{job_id}.mp4"
        from ..services.storage_backend import get_storage
        storage = get_storage()
        saved_url = (
            await storage.save_from_url(pid, relative_url, video_url)
            if generate_audio
            else await _save_video_without_audio(storage, pid, relative_url, video_url)
        )
        thumbnail_url = await _create_video_thumbnail(pid, saved_url, node_id, job_id, storage)
        video_provenance = {
            "prompt_hash": stable_fingerprint(prompt),
            "reference_fingerprint": str((reference_manifest or {}).get("fingerprint") or ""),
            "reference_manifest": reference_manifest or {},
            "compiled_prompt": content[0].get("text", "") if content else "",
            "provider": provider,
            "model": create_result.get("model") or create_result["payload"].get("model"),
            "duration": duration,
            "resolution": resolution,
            "ratio": ratio,
        }

        lock = _get_storyboard_lock(pid)
        with lock:
            doc_locked = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
            storyboard = json.loads(doc_locked.data) if doc_locked else {"nodes": [], "edges": []}
            found = False
            for node in storyboard.get("nodes", []):
                if node.get("id") == node_id:
                    data = node.setdefault("data", {})
                    result_is_current = data.get("renderJobId") in (None, "", job_id)
                    _append_node_version(data, {
                        "id": f"{job_id}-video",
                        "kind": "video",
                        "url": saved_url,
                        "thumbnailUrl": thumbnail_url,
                        "prompt": prompt,
                        "compiledPrompt": content[0].get("text", "") if content else "",
                        "jobId": job_id,
                        "provider": version_provider,
                        "providerTaskId": provider_task_id,
                        **({"runningHubTaskId": provider_task_id} if is_runninghub_cn else {"arkTaskId": provider_task_id}),
                        "duration": duration,
                        "resolution": resolution,
                        "createdAt": int(time.time()),
                        "status": "ready",
                        "provenance": video_provenance,
                    }, "videoUrl", saved_url)
                    if result_is_current:
                        data["videoPosterUrl"] = thumbnail_url
                        data["status"] = "ready"
                        data["renderJobId"] = None
                        data["providerTaskId"] = provider_task_id
                        if is_runninghub_cn:
                            data["runningHubTaskId"] = provider_task_id
                        else:
                            data["arkTaskId"] = provider_task_id
                    found = True
                    break
            job_snapshot = db.query(Job).filter_by(id=job_id).first()
            try:
                submitted_target_existed = bool(json.loads(job_snapshot.resume_data or "{}").get("target_existed_at_submit")) if job_snapshot else False
            except (TypeError, json.JSONDecodeError):
                submitted_target_existed = False
            if not found and not submitted_target_existed:
                segment_id = re.sub(r"^(?:video-)+", "", node_id)
                episode_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
                episode_data = json.loads(episode_doc.data) if episode_doc else {}
                segment = next(
                    (item for item in episode_data.get("segments", []) if item.get("segment_id") == segment_id),
                    {},
                )
                storyboard.setdefault("nodes", []).append({
                    "id": node_id,
                    "type": "videoNode",
                    "position": {"x": len(storyboard["nodes"]) * 320, "y": 120},
                    "data": {
                        "segmentId": segment_id,
                        "scene": segment.get("scene", ""),
                        "duration": duration,
                        "prompt": prompt,
                        "videoUrl": saved_url,
                        "videoPosterUrl": thumbnail_url,
                        "status": "ready",
                        "providerTaskId": provider_task_id,
                        **({"runningHubTaskId": provider_task_id} if is_runninghub_cn else {"arkTaskId": provider_task_id}),
                        "currentVersionId": f"{job_id}-video",
                        "versions": [{
                            "id": f"{job_id}-video",
                            "kind": "video",
                            "url": saved_url,
                            "thumbnailUrl": thumbnail_url,
                            "prompt": prompt,
                            "compiledPrompt": content[0].get("text", "") if content else "",
                            "jobId": job_id,
                            "provider": version_provider,
                            "providerTaskId": provider_task_id,
                            **({"runningHubTaskId": provider_task_id} if is_runninghub_cn else {"arkTaskId": provider_task_id}),
                            "duration": duration,
                            "resolution": resolution,
                            "createdAt": int(time.time()),
                            "status": "ready",
                            "provenance": video_provenance,
                        }],
                    },
                })
            if doc_locked:
                doc_locked.data = json.dumps(storyboard, ensure_ascii=False)
                doc_locked.version = doc_locked.version + 1
            else:
                db.add(Document(project_id=pid, kind="storyboard", data=json.dumps(storyboard, ensure_ascii=False), version=1))

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({
                "stage": "done",
                "node_id": node_id,
                "provider": provider,
                "provider_task_id": provider_task_id,
                **({"runninghub_task_id": provider_task_id} if is_runninghub_cn else {"ark_task_id": provider_task_id}),
                "video_url": saved_url,
                "thumbnail_url": thumbnail_url,
                "usage": usage,
                "duration": duration,
                "resolution": resolution,
                "ratio": ratio,
                "generate_audio": generate_audio,
                "estimated_cost": None if is_runninghub_cn else _estimate_video_cost(usage),
                "reference_media": reference_stats,
                "reference_manifest": reference_manifest or {},
                "compiled_prompt": content[0].get("text", "") if content else "",
                "request_content": _video_request_audit(content),
            }, ensure_ascii=False)
        add_operation_log(
            db,
            project_id=pid,
            action="video.render.complete",
            message=f"视频生成完成：{node_id}",
            detail={
                "node_id": node_id,
                "job_id": job_id,
                "provider": provider,
                "provider_task_id": provider_task_id,
                "duration": duration,
                "resolution": resolution,
                "reference_media": reference_stats,
                "reference_manifest": reference_manifest or {},
                "video_url": saved_url,
                "thumbnail_url": thumbnail_url,
            },
        )
        db.commit()
    except Exception as e:
        try:
            submitted_to_provider = bool(existing_task_id or provider_task_id)
            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                job.status = "reconciling" if submitted_to_provider else "failed"
                job.error = "" if submitted_to_provider else str(e)[:500]
                job.result = json.dumps({
                    "stage": "reconcile_retry" if submitted_to_provider else "error",
                    "node_id": node_id,
                    "provider": provider,
                    "provider_task_id": provider_task_id,
                    **({"runninghub_task_id": provider_task_id} if is_runninghub_cn else {"ark_task_id": provider_task_id}),
                    "reference_media": reference_stats,
                    "error": str(e)[:500],
                }, ensure_ascii=False)
            if not submitted_to_provider:
                _persist_storyboard_node_job(db, pid, node_id, None, "failed", error=str(e)[:500], expected_job_id=job_id)
            add_operation_log(
                db,
                project_id=pid,
                action="video.render.failed",
                status="warning" if submitted_to_provider else "failed",
                message=f"视频任务待对账：{node_id}" if submitted_to_provider else f"视频生成失败：{node_id}",
                detail={
                    "node_id": node_id,
                    "job_id": job_id,
                    "provider": provider,
                    "provider_task_id": provider_task_id,
                    "error": str(e)[:500],
                },
            )
            db.commit()
        except Exception:
            pass
    finally:
        db.close()


async def _workflow_file_value(pid: str, media: dict, parameter_index: int) -> str:
    url = str(media.get("url") or "")
    if not url:
        raise ValueError("上游素材没有可用文件")
    raw: bytes
    mime: str
    filename: str
    local = _local_media_path(pid, url)
    if local:
        raw = local.read_bytes()
        mime = _MIME_MAP.get(local.suffix.lower(), "application/octet-stream")
        filename = local.name
    elif url.startswith("data:"):
        try:
            header, encoded = url.split(",", 1)
            mime = header[5:].split(";", 1)[0] or "application/octet-stream"
            raw = base64.b64decode(encoded)
            suffix = next((ext for ext, value in _MIME_MAP.items() if value == mime), ".bin")
            filename = f"workflow_input_{parameter_index}{suffix}"
        except Exception as exc:
            raise ValueError("上游素材不是有效的 data URI") from exc
    else:
        raise ValueError("“上游文件”只接受已保存到本项目的素材；公网地址请改用“上游链接”")
    if len(raw) > 30 * 1024 * 1024:
        raise ValueError("RunningHub 工作流单个上传文件不能超过 30MB")
    uploaded = await runninghub_workflow_client.upload_bytes(raw, filename, mime)
    return uploaded["file_name"]


async def _render_runninghub_workflow(
    *,
    pid: str,
    job_id: str,
    node_id: str,
    mode: str,
    resource_id: str,
    prompt: str,
    parameters: list[dict],
    reference_media: list[dict],
    access_password: str = "",
    existing_task_id: str = "",
):
    """准备动态参数、运行工作流、下载所有产物并回写画布节点。"""
    from ..database import SessionLocal
    from ..services.storage_backend import get_storage

    db = SessionLocal()
    provider_task_id = ""
    try:
        node_info_list: list[dict] = []
        if existing_task_id:
            provider_task_id = existing_task_id
        else:
            media_by_node = {
                str(item.get("node_id") or item.get("nodeId") or ""): item
                for item in reference_media
                if isinstance(item, dict)
            }
            for index, parameter in enumerate(parameters):
                source = parameter.get("valueSource") or "literal"
                if source == "prompt":
                    raw_value = prompt
                elif source in {"upstream_file", "upstream_url"}:
                    input_node_id = str(parameter.get("inputNodeId") or "")
                    media = media_by_node.get(input_node_id)
                    if not media:
                        raise ValueError(f"参数 {parameter['nodeId']}.{parameter['fieldName']} 绑定的上游素材已断开")
                    raw_value = await _workflow_file_value(pid, media, index) if source == "upstream_file" else str(media.get("url") or "")
                else:
                    raw_value = parameter.get("value")
                node_info_list.append({
                    "nodeId": parameter["nodeId"],
                    "fieldName": parameter["fieldName"],
                    "fieldValue": _coerce_workflow_value(raw_value, parameter.get("valueType") or "string"),
                })

            create_result = await runninghub_workflow_client.create_task(
                mode=mode,
                resource_id=resource_id,
                node_info_list=node_info_list,
                access_password=access_password,
            )
            provider_task_id = create_result["task_id"]
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.runninghub_task_id = provider_task_id
            job.result = json.dumps({
                "stage": "polling",
                "node_id": node_id,
                "mode": mode,
                "resource_id": resource_id,
                "runninghub_task_id": provider_task_id,
                "parameter_count": len(node_info_list),
            }, ensure_ascii=False)
            db.commit()

        deadline = time.time() + 900
        results: list[dict] = []
        last_status = ""
        last_raw: dict = {}
        while time.time() < deadline:
            last_raw = await runninghub_workflow_client.get_task(provider_task_id)
            last_status = runninghub_workflow_client.task_status(last_raw)
            results = runninghub_workflow_client.extract_results(last_raw)
            if last_status in {"succeeded", "success", "completed", "done"}:
                break
            if last_status in {"failed", "cancelled", "canceled", "error"}:
                detail = last_raw.get("errorMessage") or last_raw.get("failedReason") or last_raw.get("error") or json.dumps(last_raw, ensure_ascii=False)[:500]
                raise RuntimeError(f"RunningHub 工作流任务失败：{detail}")
            await asyncio.sleep(5)
        if last_status not in {"succeeded", "success", "completed", "done"}:
            raise RuntimeError(f"RunningHub 工作流任务超时，最后状态={last_status}")
        if not results:
            raise RuntimeError("RunningHub 工作流已完成，但没有返回可下载产物")

        storage = get_storage()
        saved_outputs: list[dict] = []
        for index, item in enumerate(results):
            remote_url = str(item.get("url") or "")
            output_type = str(item.get("outputType") or item.get("fileType") or "file").lower().lstrip(".")
            path_suffix = Path(urlparse(remote_url).path).suffix.lower().lstrip(".")
            extension = re.sub(r"[^a-z0-9]", "", path_suffix or output_type)[:8] or "bin"
            saved_url = await storage.save_from_url(pid, f"workflows/{node_id}-{job_id}-{index + 1}.{extension}", remote_url)
            media_type = "video" if extension in {"mp4", "mov", "webm", "mkv", "avi"} else "audio" if extension in {"mp3", "wav", "flac", "m4a", "aac", "ogg"} else "image" if extension in {"png", "jpg", "jpeg", "webp", "gif"} else "file"
            saved_outputs.append({"url": saved_url, "mediaType": media_type, "outputType": output_type, "nodeId": str(item.get("nodeId") or "")})

        primary = saved_outputs[0]
        lock = _get_storyboard_lock(pid)
        with lock:
            doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
            storyboard = json.loads(doc.data) if doc else {"nodes": [], "edges": []}
            for node in storyboard.get("nodes", []):
                if str(node.get("id") or "") != node_id:
                    continue
                data = node.setdefault("data", {})
                if data.get("renderJobId") not in (None, "", job_id):
                    break
                data.update({
                    "status": "ready",
                    "renderJobId": None,
                    "runningHubTaskId": provider_task_id,
                    "outputs": saved_outputs,
                    "primaryUrl": primary["url"],
                    "primaryMediaType": primary["mediaType"],
                })
                break
            if doc:
                doc.data = json.dumps(storyboard, ensure_ascii=False)
                doc.version = int(doc.version or 0) + 1

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({
                "stage": "done",
                "node_id": node_id,
                "mode": mode,
                "resource_id": resource_id,
                "runninghub_task_id": provider_task_id,
                "outputs": saved_outputs,
                "usage": last_raw.get("usage") or {},
            }, ensure_ascii=False)
        add_operation_log(
            db,
            project_id=pid,
            action="runninghub.workflow.complete",
            message=f"RunningHub 工作流完成：{node_id}",
            detail={"node_id": node_id, "job_id": job_id, "runninghub_task_id": provider_task_id, "outputs": saved_outputs},
        )
        db.commit()
    except Exception as exc:
        try:
            job = db.query(Job).filter_by(id=job_id).first()
            submitted_to_provider = bool(existing_task_id or provider_task_id)
            if job:
                job.status = "reconciling" if submitted_to_provider else "failed"
                job.error = "" if submitted_to_provider else str(exc)[:500]
                job.result = json.dumps({
                    "stage": "reconcile_retry" if submitted_to_provider else "error",
                    "node_id": node_id,
                    "runninghub_task_id": provider_task_id,
                    "error": str(exc)[:500],
                }, ensure_ascii=False)
            if not submitted_to_provider:
                _persist_storyboard_node_job(db, pid, node_id, None, "failed", error=str(exc)[:500], expected_job_id=job_id)
            add_operation_log(
                db,
                project_id=pid,
                action="runninghub.workflow.failed",
                status="warning" if submitted_to_provider else "failed",
                message=f"RunningHub 工作流待对账：{node_id}" if submitted_to_provider else f"RunningHub 工作流失败：{node_id}",
                detail={"node_id": node_id, "job_id": job_id, "runninghub_task_id": provider_task_id, "error": str(exc)[:500]},
            )
            db.commit()
        except Exception:
            pass
    finally:
        db.close()
