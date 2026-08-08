"""画布和构图图生成路由。"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import secrets
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import Document, Job, Project
from ..services.ai_clients import image_gen_client
from ..services.storage import project_data_dir, storyboard_dir

router = APIRouter(prefix="/api/projects/{pid}/storyboard", tags=["storyboard"])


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
    return {"ok": True}


@router.post("/render")
async def render_storyboard(pid: str, body: dict, db: Session = Depends(get_db)):
    """为指定 segment 生成构图图 — 自动拉取视频提示词 + 资产参考图。"""
    segment_id = body.get("segment_id", "")
    prompt_text = body.get("prompt", "")
    model_name = body.get("model", "")  # 可选：用户指定的模型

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
        if a.get("id") in seg_asset_ids and a.get("path"):
            asset_path_map[a["id"]] = a["path"]

    job_id = f"job_{secrets.token_hex(6)}"
    job = Job(id=job_id, project_id=pid, kind="render_storyboard", status="running")
    ref_count = len(asset_path_map)
    job.result = json.dumps({
        "stage": "submitting", "segment_id": segment_id,
        "prompt_source": "video_prompt" if prompt_text else "none",
        "reference_assets": list(asset_path_map.keys()),
    }, ensure_ascii=False)
    db.add(job)
    db.commit()

    asyncio.create_task(_render_image(pid, job_id, segment_id, prompt_text, asset_path_map, model_name))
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

        if not segment_id:
            continue

        # 如果没有传入 prompt，从预加载的 map 中查找
        if not prompt_text:
            prompt_text = prompt_map.get(segment_id, "")
            if not prompt_text:
                continue  # skip if no prompt

        # 找到当前 segment 的资产
        seg = next((s for s in all_segments if s.get("segment_id") == segment_id), None)
        seg_asset_ids = seg.get("asset_ids", []) if seg else []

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
        }, ensure_ascii=False)
        db.add(job)
        db.commit()

        asyncio.create_task(_render_image(pid, job_id, segment_id, prompt_text, seg_asset_paths, model_name))
        jobs.append({"segment_id": segment_id, "job_id": job_id})

    return {"jobs": jobs, "total": len(jobs)}


_MIME_MAP: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def _asset_to_data_uri(pid: str, asset_rel_path: str) -> str | None:
    """将本地资产图片转为 base64 data URI，供图生图 API 使用。"""
    full_path = project_data_dir(pid) / asset_rel_path
    if not full_path.exists():
        return None
    ext = full_path.suffix.lower()
    mime = _MIME_MAP.get(ext, "image/png")
    raw = full_path.read_bytes()
    return f"data:{mime};base64,{base64.b64encode(raw).decode()}"


async def _render_image(
    pid: str, job_id: str, segment_id: str, prompt: str,
    asset_path_map: dict[str, str],
    model_name: str = "",
):
    """后台生成构图图：视频提示词 + 资产参考图 → 16:9 2K 图片。
    有资产图时走图生图（上传参考图），无资产时走文生图。"""
    from ..database import SessionLocal
    db = SessionLocal()
    try:
        ref_labels: list[str] = list(asset_path_map.keys())

        # ── 1. 准备资产参考图（base64 data URI） ──
        asset_data_uris: list[tuple[str, str]] = []  # [(asset_id, data_uri), ...]
        for aid, rel_path in asset_path_map.items():
            uri = _asset_to_data_uri(pid, rel_path)
            if uri:
                asset_data_uris.append((aid, uri))

        # ── 2. 清理 prompt + 注入资产描述 ──
        asset_descriptions: list[str] = []
        def _collect_desc(m):
            asset_descriptions.append(m.group(1).strip())
            return ""
        clean_prompt = re.sub(r'@image\d+[：:]\s*([^\n]+)\n?', _collect_desc, prompt)
        clean_prompt = re.sub(r'当前参考素材\s*\n?', '', clean_prompt)
        # 去掉纯音频/非视觉段落，避免干扰图片模型
        clean_prompt = re.sub(r'声音[：:][^\n]*(?:\n(?!\n|镜头|机位|动作|表演|灯光|气氛|首帧|场面|关键帧|生成规格|构图)[^\n]*)*', '', clean_prompt)
        clean_prompt = re.sub(r'本片段全程无BGM[^\n]*\n?', '', clean_prompt)
        clean_prompt = re.sub(r'\n{3,}', '\n\n', clean_prompt).strip()

        # 构建资产描述块（拼在 prompt 末尾，中文）
        asset_block = ""
        if asset_descriptions:
            asset_block = "\n\n角色与环境参考：\n" + "\n".join(
                f"- {d}" for d in asset_descriptions[:5]
            )

        # 使用用户的完整 prompt（上限 4000 字），不加英文模板覆盖
        visual_prompt = (clean_prompt + asset_block).strip()[:4000]

        # 最终 image prompt：用户的中文提示词为主，仅加一行风格标签
        image_prompt = f"""{visual_prompt}

Style: 3D anime cinematic keyframe, 16:9 widescreen, cinematic lighting, rich color, detailed textures."""

        # ── 3. 选择模式：有资产图 → 图生图，无资产 → 文生图 ──
        ref_image_uris = [uri for _, uri in asset_data_uris]  # 所有资产图
        mode = "image-to-image" if ref_image_uris else "text-to-image"

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({
                "stage": "generating", "segment_id": segment_id,
                "mode": mode,
                "ref_assets": ref_labels,
                "asset_count": len(ref_image_uris),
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

                # 更新 or 创建 storyboard 节点
                doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
                if doc:
                    storyboard = json.loads(doc.data)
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

                if doc:
                    doc.data = json.dumps(storyboard, ensure_ascii=False)
                    doc.version = doc.version + 1
                else:
                    db.add(Document(project_id=pid, kind="storyboard",
                                   data=json.dumps(storyboard, ensure_ascii=False), version=1))

                job = db.query(Job).filter_by(id=job_id).first()
                if job:
                    job.status = "success"
                    job.result = json.dumps({
                        "stage": "done", "segment_id": segment_id,
                        "image_url": image_url_full,
                        "mode": mode,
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
