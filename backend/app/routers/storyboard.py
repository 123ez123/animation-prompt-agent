"""画布和构图图生成路由。"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import secrets
import threading
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import Document, Job, Project
from ..services.ai_clients import image_gen_client
from ..services.storage import project_data_dir, storyboard_dir

router = APIRouter(prefix="/api/projects/{pid}/storyboard", tags=["storyboard"])

# ── 并发安全：每个 project 一把 storyboard 写入锁 ──
_storyboard_locks: dict[str, threading.Lock] = {}
_storyboard_locks_guard = threading.Lock()


def _get_storyboard_lock(pid: str) -> threading.Lock:
    """获取 project 级别的 storyboard 写入锁（防止并发覆盖）。"""
    with _storyboard_locks_guard:
        if pid not in _storyboard_locks:
            _storyboard_locks[pid] = threading.Lock()
        return _storyboard_locks[pid]


@router.get("")
def get_storyboard(pid: str, db: Session = Depends(get_db)):
    doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    if not doc:
        return {"nodes": [], "edges": []}
    return json.loads(doc.data)


@router.put("")
def save_storyboard(pid: str, body: dict, db: Session = Depends(get_db)):
    doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    data_str = json.dumps(body, ensure_ascii=False)
    if doc:
        doc.data = data_str
        doc.version = doc.version + 1
    else:
        doc = Document(project_id=pid, kind="storyboard", data=data_str, version=1)
        db.add(doc)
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

    if not segment_id:
        raise HTTPException(400, "需要 segment_id")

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
    seg_asset_ids = seg.get("asset_ids", []) if seg else []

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
    db.commit()

    asyncio.create_task(_render_image(
        pid, job_id, segment_id, prompt_text, asset_path_map,
        model_name, reference_images, mode,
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
        db.commit()

        asyncio.create_task(_render_image(
            pid, job_id, segment_id, prompt_text, seg_asset_paths,
            model_name, reference_images, mode,
        ))
        jobs.append({"segment_id": segment_id, "job_id": job_id})

    return {"jobs": jobs, "total": len(jobs)}


_MIME_MAP: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def _asset_to_data_uri(pid: str, asset_rel_path: str) -> str | None:
    """将本地资产图片转为 base64 data URI，供图生图 API 使用。

    安全：使用 resolve() + relative_to() 防止路径遍历攻击。
    性能：超过 2048px 的图片自动缩小。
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
    try:
        from PIL import Image
        import io
        img = Image.open(full_path)
        w, h = img.size
        if max(w, h) > 2048:
            ratio = 2048 / max(w, h)
            img = img.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGBA")
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            return f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode()}"
        else:
            img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85, optimize=True)
            return f"data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode()}"
    except Exception:
        ext = full_path.suffix.lower()
        mime = _MIME_MAP.get(ext, "image/png")
        raw = full_path.read_bytes()
        return f"data:{mime};base64,{base64.b64encode(raw).decode()}"


async def _render_image(
    pid: str, job_id: str, segment_id: str, prompt: str,
    asset_path_map: dict[str, str],
    model_name: str = "",
    reference_images: list[dict] | None = None,
    mode: str = "inline",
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
        if reference_images:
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
                                ext = full.suffix.lower()
                                mime = _MIME_MAP.get(ext, "image/png")
                                raw = full.read_bytes()
                                uri = f"data:{mime};base64,{base64.b64encode(raw).decode()}"
                                canvas_data_uris.append((ref_id, uri))
                    elif url.startswith("data:"):
                        # data URI 直传（前端本地 base64 编码，安全）
                        canvas_data_uris.append((ref_id, url))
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
            ref_info = next((r for r in (reference_images or []) if r.get("url")), {})
            role_cn = ref_info.get("role") or "素材参考"
            name = ref_info.get("name") or ref_id
            tag_line = f"@图{i + canvas_offset}：{role_cn} — {name}"
            canvas_tag_lines.append(tag_line)

        # ── 4. 清理 prompt + 注入资产 @imageN 标签 ──
        # 去掉旧的 @imageN 描述行（模型可能已经在提示词里写了），统一替换
        clean_prompt = re.sub(r'@image\d+[：:]\s*[^\n]*\n?', '', prompt)
        # 去掉「当前参考素材」区块（会被我们的 asset_tag_lines 替代）
        clean_prompt = re.sub(
            r'当前参考素材\s*\n(?:.*\n)*?(?=\n\S|\Z)', '',
            clean_prompt, flags=re.MULTILINE,
        )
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

        # 最终 image prompt：用户的中文提示词为主，仅加一行风格标签
        image_prompt = f"""{visual_prompt}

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
                        db.refresh(doc) if doc else None
                        # 在锁内重新读取最新数据
                        doc_locked = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
                        if doc_locked:
                            storyboard = json.loads(doc_locked.data)
                        else:
                            storyboard = {"nodes": [], "edges": []}

                        found = False
                        for node in storyboard.get("nodes", []):
                            if node.get("id") == segment_id:
                                node.setdefault("data", {})["imageUrl"] = image_url_full
                                node["data"]["status"] = "ready"
                                node["data"]["promptUsed"] = image_prompt[:200]
                                found = True
                                break

                        if not found:
                            storyboard.setdefault("nodes", []).append({
                                "id": segment_id,
                                "type": "storyboardNode",
                                "position": {"x": len(storyboard["nodes"]) * 300, "y": 0},
                                "data": {
                                    "segmentId": segment_id,
                                    "imageUrl": image_url_full,
                                    "status": "ready",
                                    "promptUsed": image_prompt[:200],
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
            else:
                raise RuntimeError("Runninghub 任务成功但未返回图片 URL")
        else:
            error_msg = result.get("errorMessage") or result.get("failedReason") or f"状态={status}"
            raise RuntimeError(f"图片生成失败: {error_msg}")

        db.commit()
    except Exception as e:
        try:
            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                job.status = "failed"
                job.error = str(e)[:500]
                job.result = json.dumps({
                    "stage": "error", "segment_id": segment_id,
                    "error": str(e)[:500],
                }, ensure_ascii=False)
            db.commit()
        except Exception:
            pass
    finally:
        db.close()
