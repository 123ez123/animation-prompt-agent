"""画布和构图图生成路由。"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import secrets
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import Document, Job, Project
from ..services.ai_clients import ark_video_client, image_gen_client
from ..services.operation_logs import add_operation_log
from ..services.storage import project_data_dir, storyboard_dir

router = APIRouter(prefix="/api/projects/{pid}/storyboard", tags=["storyboard"])

# ── 并发安全：每个 project 一把 storyboard 写入锁 ──
_storyboard_locks: dict[str, threading.Lock] = {}
_storyboard_locks_guard = threading.Lock()
MAX_NODE_VERSIONS = 20


def _get_storyboard_lock(pid: str) -> threading.Lock:
    """获取 project 级别的 storyboard 写入锁（防止并发覆盖）。"""
    with _storyboard_locks_guard:
        if pid not in _storyboard_locks:
            _storyboard_locks[pid] = threading.Lock()
    return _storyboard_locks[pid]


def _normalize_video_duration(model: str | None, duration: int) -> int:
    """按火山 Seedance 模型支持范围校正时长。

    中文说明：Seedance 2.0 Mini 官方支持 4-15 秒；用户片段如果少于 4 秒，
    这里自动提到 4 秒，避免提交后被火山接口拒绝。
    """
    model_name = (model or ark_video_client.default_model or "").lower()
    max_duration = 30 if "2-5" in model_name or "2.5" in model_name else 15
    return max(4, min(int(duration or 5), max_duration))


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
        return {"nodes": [], "edges": []}
    return json.loads(doc.data)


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

        media_field = "videoUrl" if node.get("type") == "videoNode" else "imageUrl"
        previous_url = str(previous_data.get(media_field) or "")
        next_url = str(next_data.get(media_field) or "")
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


def _remove_legacy_edges_to_freeform_nodes(storyboard: dict) -> dict:
    """独立生图节点不接收旧页面遗留的上游连线。

    新版前端只有在用户明确连到目标连接点时才会把节点切换为 storyboard 模式。
    因此此处只清理仍标记为 freeform 的目标节点，避免旧页面自动保存把误连线复活。
    """
    freeform_ids: set[str] = set()
    for node in storyboard.get("nodes", []):
        if not isinstance(node, dict) or not isinstance(node.get("data"), dict):
            continue
        data = node["data"]
        # 旧页面尚未保存 generationMode 时，仍可由手动节点的固有字段可靠识别。
        # 明确标成 storyboard 的节点除外，它代表用户主动选择使用上游素材。
        is_legacy_manual = (
            data.get("scene") == "手动添加"
            and not int(data.get("duration") or 0)
            and data.get("generationMode") != "storyboard"
        )
        if data.get("generationMode") == "freeform" or is_legacy_manual:
            data["generationMode"] = "freeform"
            freeform_ids.add(str(node.get("id")))
    if not freeform_ids:
        return storyboard
    storyboard["edges"] = [
        edge for edge in storyboard.get("edges", [])
        if not isinstance(edge, dict) or str(edge.get("target")) not in freeform_ids
    ]
    return storyboard


@router.put("")
def save_storyboard(pid: str, body: dict, silent: bool = Query(False), db: Session = Depends(get_db)):
    doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    if doc:
        try:
            current = json.loads(doc.data)
        except (TypeError, json.JSONDecodeError):
            current = {"nodes": [], "edges": []}
        body = _preserve_completed_media(current, body)
    body = _remove_legacy_edges_to_freeform_nodes(body)
    data_str = json.dumps(body, ensure_ascii=False)
    if doc:
        doc.data = data_str
        doc.version = doc.version + 1
    else:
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

    if not segment_id:
        raise HTTPException(400, "需要 segment_id")

    # 兼容仍停留在旧前端页面的用户：手动添加的零时长节点本质上是独立生图，
    # 不应因为旧页面误保存的连线而继承剧本镜头或其他节点的参考素材。
    storyboard_doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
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
        if (
            canvas_data.get("generationMode") == "freeform"
            or (
                canvas_data.get("scene") == "手动添加"
                and not int(canvas_data.get("duration") or 0)
            )
        ):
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
    db.add(job)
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
        model_name, reference_images, mode, freeform,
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

        job_id = f"job_{secrets.token_hex(6)}"
        job = Job(id=job_id, project_id=pid, kind="render_storyboard", status="running")
        job.result = json.dumps({
            "stage": "submitting", "segment_id": segment_id,
            "prompt_source": "video_prompt" if prompt_text else "none",
            "reference_assets": list(seg_asset_paths.keys()),
            "canvas_sources": len(reference_images),
            "mode": mode,
        }, ensure_ascii=False)
        db.add(job)
        add_operation_log(
            db,
            project_id=pid,
            action="storyboard.render.submit",
            status="running",
            message=f"提交构图生成：{segment_id}",
            detail={"segment_id": segment_id, "job_id": job_id, "reference_count": len(seg_asset_paths) + len(reference_images), "mode": mode},
        )
        db.commit()

        asyncio.create_task(_render_image(
            pid, job_id, segment_id, prompt_text, seg_asset_paths,
            model_name, reference_images, mode,
        ))
        jobs.append({"segment_id": segment_id, "job_id": job_id})

    return {"jobs": jobs, "total": len(jobs)}


@router.post("/video-render")
async def render_video_node(pid: str, body: dict, db: Session = Depends(get_db)):
    """为无限画布视频节点生成视频 — 火山方舟 Seedance，默认 480p mini。"""
    node_id = str(body.get("node_id") or "").strip()
    prompt = str(body.get("prompt") or "").strip()
    reference_media = body.get("reference_media") or []
    if not node_id:
        raise HTTPException(400, "需要 node_id")
    if not prompt:
        raise HTTPException(400, "需要视频提示词")
    if not ark_video_client.is_configured:
        raise HTTPException(400, "火山方舟 ARK_API_KEY 未配置")

    resolution = str(body.get("resolution") or "480p")
    ratio = str(body.get("ratio") or "16:9")
    model = str(body.get("model") or "") or None
    duration = _normalize_video_duration(model, int(body.get("duration") or 5))

    # ── 可选：把该视频节点所属场景的「美术定调锚点图」作为 reference_image 喂给 Seedance ──
    # 解析失败或没有定调图时静默跳过，保持原有流程不变。
    try:
        segment_id = re.sub(r"^(?:video-)+", "", node_id)
        ep = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        seg = next(
            (s for s in json.loads(ep.data).get("segments", []) if s.get("segment_id") == segment_id),
            {},
        ) if ep else {}
        ad = db.query(Document).filter_by(project_id=pid, kind="art_direction").first()
        anchor = json.loads(ad.data).get("anchors", {}).get(seg.get("scene", "")) if ad else None
        if anchor and anchor.get("status") == "ready" and anchor.get("image_path"):
            reference_media = [*reference_media, {
                "url": anchor["image_path"],
                "role": "美术母版参考（仅光照色彩，不作为任何画面帧）",
                "name": "美术定调锚点图",
                "media_type": "image",
            }]
    except Exception:
        pass

    content, ref_stats = _build_video_content(pid, prompt, reference_media)
    # 构图图通常已经包含人物站位与画面关系；发生真人误判时可作为视觉兜底，声音参考继续保留。
    fallback_media = [
        item for item in reference_media
        if str(item.get("media_type") or item.get("mediaType") or "image") == "audio"
        or "构图" in str(item.get("role") or "")
    ]
    fallback_content: list[dict] | None = None
    fallback_stats: dict | None = None
    has_fallback_image = any(
        str(item.get("media_type") or item.get("mediaType") or "image") != "audio"
        for item in fallback_media
    )
    if has_fallback_image and len(fallback_media) < len(reference_media):
        fallback_content, fallback_stats = _build_video_content(pid, prompt, fallback_media)

    job_id = f"job_{secrets.token_hex(6)}"
    job = Job(id=job_id, project_id=pid, kind="render_video", status="running")
    job.result = json.dumps({
        "stage": "submitting",
        "node_id": node_id,
        "model": model or ark_video_client.default_model,
        "resolution": resolution,
        "duration": duration,
        "reference_media": ref_stats,
    }, ensure_ascii=False)
    db.add(job)
    add_operation_log(
        db,
        project_id=pid,
        action="video.render.submit",
        status="running",
        message=f"提交视频生成：{node_id}",
        detail={"node_id": node_id, "job_id": job_id, "duration": duration, "resolution": resolution, "model": model or ark_video_client.default_model},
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


def _build_video_content(pid: str, prompt: str, reference_media: list[dict]) -> tuple[list[dict], dict]:
    """构建火山方舟 content[]，并自动给提示词注入 @imageN / @voiceN。"""
    image_count = 0
    voice_count = 0
    content: list[dict] = []
    ref_lines: list[str] = []
    stats = {"images": 0, "audio": 0, "skipped": 0}

    for ref in reference_media[:12]:
        url = str(ref.get("url") or "").strip()
        media_type = str(ref.get("media_type") or ref.get("mediaType") or "image")
        name = str(ref.get("name") or "参考素材")
        role = str(ref.get("role") or "")
        if not url:
            continue
        if media_type == "audio" or "音色" in role or "声音" in role:
            uri = _local_file_to_data_uri(pid, url)
            if not uri:
                stats["skipped"] += 1
                continue
            voice_count += 1
            # 明确告诉 Seedance：这是谁的角色音色，用这个音色给该角色配音（对白/旁白都用它）
            ref_lines.append(
                f"@Audio{voice_count} 是「{name}」的角色音色参考。"
                f"请用这个音色给该角色配音，对白和旁白都用这个音色，不要生成其他人的声音。"
            )
            content.append({"type": "audio_url", "audio_url": {"url": uri}, "role": "reference_audio"})
            stats["audio"] += 1
        else:
            uri = _local_file_to_data_uri(pid, url)
            if not uri:
                stats["skipped"] += 1
                continue
            image_count += 1
            ref_lines.append(f"@image{image_count}：{role or '视觉参考'} — {name}")
            content.append({"type": "image_url", "image_url": {"url": uri}, "role": "reference_image"})
            stats["images"] += 1

    cleaned = _strip_auto_reference_text(prompt)
    final_prompt = cleaned
    if ref_lines:
        final_prompt = f"{cleaned}\n\n当前参考素材\n" + "\n".join(ref_lines)
    content.insert(0, {"type": "text", "text": final_prompt[:4000]})
    return content, stats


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
        all_assets: list[dict] = episode_data.get("assets", [])
        asset_info_map: dict[str, dict] = {a.get("id", ""): a for a in all_assets}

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

        # ── 3. 构建 @imageN 参考标签（与 ref_image_uris 顺序一致）──
        TYPE_CN: dict[str, str] = {"character": "角色", "location": "场景", "prop": "道具", "vehicle": "载具"}

        asset_tag_lines: list[str] = []
        for i, (aid, _uri) in enumerate(asset_data_uris, start=1):
            info = asset_info_map.get(aid, {})
            type_cn = TYPE_CN.get(info.get("type", ""), "资产")
            name = info.get("name", aid)
            notes = info.get("notes", "")
            tag_line = f"@image{i}：{type_cn}参考 — {name}"
            if notes:
                tag_line += f"（{notes}）"
            asset_tag_lines.append(tag_line)

        # ── 3b. 画布连线参考图标签（canvas sources 用 @图N 格式）──
        canvas_tag_lines: list[str] = []
        canvas_offset = len(asset_data_uris)  # @imageN 编号从 episode 资产之后开始
        for i, (ref_id, _uri) in enumerate(canvas_data_uris, start=1):
            ref_info = (reference_images or [])[i - 1] if i - 1 < len(reference_images or []) else {}
            role_cn = ref_info.get("role") or "素材参考"
            name = ref_info.get("name") or ref_id
            tag_line = f"@图{i + canvas_offset}：{role_cn} — {name}"
            canvas_tag_lines.append(tag_line)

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
        all_tag_lines = asset_tag_lines + canvas_tag_lines
        if all_tag_lines:
            asset_block = "当前参考素材\n" + "\n".join(all_tag_lines) + "\n"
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
        if freeform:
            image_prompt = f"""根据用户的独立画面要求生成一张单独的 16:9 图片。
不要继承任何其他镜头、角色、场景或参考图；不要生成分镜宫格、拼贴、文字、标签、水印或 UI。

用户要求：
{visual_prompt}

Style: cinematic 3D render, 16:9 widescreen, detailed textures, clear subject."""
        else:
            # 最终 image prompt：先声明“构图检查图”的产品目标，再接视频提示词。
        # 中文说明：这里不是生成一张普通氛围图，而是给后续视频生成做逐镜头关键帧检查。
            shot_count_match = re.search(r"(\d+)\s*个镜头", visual_prompt)
            shot_count = int(shot_count_match.group(1)) if shot_count_match else 0
            if shot_count <= 1:
                layout_rule = (
                    "本片段明确只有 1 个镜头：必须只生成一张完整 16:9 电影关键帧，"
                    "禁止九宫格、禁止多格漫画、禁止把同一个动作过程拆成多个小画面。"
                )
            else:
                layout_rule = (
                    f"本片段明确有 {shot_count} 个镜头：必须只生成 {shot_count} 个关键帧格子，"
                    "一个镜头一个 16:9 格子，不要额外增加动作过程格。"
                )
            storyboard_grid_instruction = f"""请根据下面的视频提示词，生成该片段的镜头关键帧构图检查图。
核心要求：一个镜头对应一个关键帧；每个关键帧内部都必须是完整 16:9 电影画幅，不要裁切主体。{layout_rule}
每个关键帧必须锁定对应镜头的景别、机位、人物站位/坐位、道具位置、动作起止状态、灯光方向和空间连续性。
构图检查图只用于视觉检查，画面中绝对不要出现文字、编号、字幕、标签、分隔说明、箭头、水印或 UI；多镜头时可以用干净细黑边或留白区分格子，但不要写任何字。"""

            image_prompt = f"""{storyboard_grid_instruction}

下面是需要转成关键帧宫格图的视频提示词：
{visual_prompt}

Style: 3D anime cinematic keyframe, 16:9 widescreen, cinematic lighting, rich color, detailed textures."""

        # ── 5. 选择模式：有资产图 → 图生图，无资产 → 文生图 ──
        episode_image_uris = [uri for _, uri in asset_data_uris]
        canvas_image_uris = [uri for _, uri in canvas_data_uris]
        ref_image_uris = episode_image_uris + canvas_image_uris  # episode 在先，canvas 在后
        gen_mode = "image-to-image" if ref_image_uris else "text-to-image"

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({
                "stage": "generating", "segment_id": segment_id,
                "mode": gen_mode,
                "ref_assets": ref_labels,
                "asset_count": len(ref_image_uris),
                "canvas_count": len(canvas_image_uris),
                "prompt_len": len(image_prompt),
            }, ensure_ascii=False)
        db.commit()

        # 模型 → 端点映射（可通过环境变量覆盖）
        extra = {}
        if model_name:
            extra["model"] = model_name

        if ref_image_uris:
            result = await image_gen_client.generate_image_to_image(
                prompt=image_prompt,
                image_urls=ref_image_uris,
                aspect_ratio="16:9",
                resolution="2k",
                extra_params=extra if extra else None,
            )
        else:
            result = await image_gen_client.generate_image(
                prompt=image_prompt,
                aspect_ratio="16:9",
                resolution="2k",
                extra_params=extra if extra else None,
            )

        # ── 4. 下载结果 ──
        status = result.get("status", "")
        if status == "SUCCESS":
            urls = [r.get("url") for r in result.get("results", []) if r.get("url")]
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
                                _append_node_version(data, {
                                    "id": f"{job_id}-image",
                                    "kind": "image",
                                    "url": image_url_full,
                                    "prompt": image_prompt,
                                    "jobId": job_id,
                                    "provider": "runninghub",
                                    "createdAt": int(time.time()),
                                    "status": "ready",
                                }, "imageUrl", image_url_full)
                                data["status"] = "ready"
                                data["promptUsed"] = image_prompt[:200]
                                found = True
                                break

                        if not found:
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
                        "stage": "done", "segment_id": segment_id,
                        "image_url": image_url_full,
                        "gen_mode": gen_mode,
                        "ref_assets": ref_labels,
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
                job.status = "failed"
                job.error = err_text
                job.result = json.dumps({
                    "stage": "error", "segment_id": segment_id,
                    "error": err_text,
                }, ensure_ascii=False)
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
    fallback_content: list[dict] | None = None,
    fallback_reference_stats: dict | None = None,
):
    """后台生成视频：提交火山方舟任务 → 轮询 → 下载视频 → 回写 videoNode。"""
    from ..database import SessionLocal
    db = SessionLocal()
    ark_task_id = ""
    try:
        try:
            create_result = await ark_video_client.create_video_task(
                content=content,
                model=model,
                resolution=resolution,
                ratio=ratio,
                duration=duration,
                watermark=True,
                generate_audio=True,
            )
        except Exception as exc:
            # 部分 3D 角色图会被方舟误判为真人隐私图。保留构图图和声音参考后仅重试一次。
            if not fallback_content or not _is_input_image_privacy_rejection(exc):
                raise
            create_result = await ark_video_client.create_video_task(
                content=fallback_content,
                model=model,
                resolution=resolution,
                ratio=ratio,
                duration=duration,
                watermark=True,
                generate_audio=True,
            )
            reference_stats = {
                **(fallback_reference_stats or {}),
                "fallback": "移除可能被误判为真人的单角色参考图后重试",
            }
        ark_task_id = create_result["task_id"]

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({
                "stage": "polling",
                "node_id": node_id,
                "ark_task_id": ark_task_id,
                "model": create_result["payload"].get("model"),
                "resolution": resolution,
                "duration": duration,
                "reference_media": reference_stats,
            }, ensure_ascii=False)
            db.commit()

        deadline = time.time() + 900
        video_url = ""
        last_status = ""
        last_raw: dict = {}
        while time.time() < deadline:
            last_raw = await ark_video_client.get_video_task(ark_task_id)
            last_status = ark_video_client.task_status(last_raw)
            video_url = ark_video_client.extract_video_url(last_raw)
            if last_status in {"succeeded", "success", "completed", "done"} and video_url:
                break
            if last_status in {"failed", "cancelled", "canceled", "error"}:
                raise RuntimeError(f"火山方舟视频任务失败：{json.dumps(last_raw, ensure_ascii=False)[:500]}")
            await asyncio.sleep(6)

        if not video_url:
            raise RuntimeError(f"火山方舟视频任务超时或未返回视频 URL，最后状态={last_status}")

        usage = ark_video_client.extract_usage(last_raw)

        relative_url = f"videos/{node_id}-{job_id}.mp4"
        from ..services.storage_backend import get_storage
        storage = get_storage()
        saved_url = await storage.save_from_url(pid, relative_url, video_url)

        lock = _get_storyboard_lock(pid)
        with lock:
            doc_locked = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
            storyboard = json.loads(doc_locked.data) if doc_locked else {"nodes": [], "edges": []}
            found = False
            for node in storyboard.get("nodes", []):
                if node.get("id") == node_id:
                    data = node.setdefault("data", {})
                    _append_node_version(data, {
                        "id": f"{job_id}-video",
                        "kind": "video",
                        "url": saved_url,
                        "prompt": prompt,
                        "jobId": job_id,
                        "provider": "volcengine",
                        "arkTaskId": ark_task_id,
                        "duration": duration,
                        "resolution": resolution,
                        "createdAt": int(time.time()),
                        "status": "ready",
                    }, "videoUrl", saved_url)
                    data["status"] = "ready"
                    data["renderJobId"] = None
                    data["arkTaskId"] = ark_task_id
                    found = True
                    break
            if not found:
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
                        "status": "ready",
                        "arkTaskId": ark_task_id,
                        "currentVersionId": f"{job_id}-video",
                        "versions": [{
                            "id": f"{job_id}-video",
                            "kind": "video",
                            "url": saved_url,
                            "prompt": prompt,
                            "jobId": job_id,
                            "provider": "volcengine",
                            "arkTaskId": ark_task_id,
                            "duration": duration,
                            "resolution": resolution,
                            "createdAt": int(time.time()),
                            "status": "ready",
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
                "ark_task_id": ark_task_id,
                "video_url": saved_url,
                "usage": usage,
                "estimated_cost": _estimate_video_cost(usage),
                "reference_media": reference_stats,
            }, ensure_ascii=False)
        add_operation_log(
            db,
            project_id=pid,
            action="video.render.complete",
            message=f"视频生成完成：{node_id}",
            detail={
                "node_id": node_id,
                "job_id": job_id,
                "ark_task_id": ark_task_id,
                "duration": duration,
                "resolution": resolution,
                "reference_media": reference_stats,
                "video_url": saved_url,
            },
        )
        db.commit()
    except Exception as e:
        try:
            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                job.status = "failed"
                job.error = str(e)[:500]
                job.result = json.dumps({
                    "stage": "error",
                    "node_id": node_id,
                    "ark_task_id": ark_task_id,
                    "reference_media": reference_stats,
                    "error": str(e)[:500],
                }, ensure_ascii=False)
            add_operation_log(
                db,
                project_id=pid,
                action="video.render.failed",
                status="failed",
                message=f"视频生成失败：{node_id}",
                detail={
                    "node_id": node_id,
                    "job_id": job_id,
                    "ark_task_id": ark_task_id,
                    "error": str(e)[:500],
                },
            )
            db.commit()
        except Exception:
            pass
    finally:
        db.close()
