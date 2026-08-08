"""资产和图片上传路由。"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from io import BytesIO
from pathlib import Path

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from PIL import Image
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Document, Project
from ..services.storage import asset_disk_path, project_data_dir, safe_file_path
from ..validators import ALLOWED_IMAGE_EXTENSIONS

router = APIRouter(tags=["assets"])

MAX_UPLOAD = 30 * 1024 * 1024  # 30MB


def _get_episode_data(pid: str, db: Session) -> tuple[dict, Document]:
    doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not doc:
        raise HTTPException(404, "episode 文档不存在")
    return json.loads(doc.data), doc


def _find_asset(data: dict, asset_id: str) -> dict | None:
    return next((a for a in data.get("assets", []) if a.get("id") == asset_id), None)


@router.get("/api/projects/{pid}/assets")
def list_assets(pid: str, db: Session = Depends(get_db)):
    data, _ = _get_episode_data(pid, db)
    return data.get("assets", [])


@router.post("/api/projects/{pid}/assets/{aid}/image")
async def upload_asset_image(
    pid: str,
    aid: str,
    file: UploadFile = File(...),
    x_filename: str = Header(default="asset.png", alias="X-Filename"),
    db: Session = Depends(get_db),
):
    data, doc = _get_episode_data(pid, db)
    asset = _find_asset(data, aid)
    if not asset:
        raise HTTPException(404, "资产编号不存在")

    content = await file.read()
    if len(content) > MAX_UPLOAD:
        raise HTTPException(413, "图片超过 30MB")

    original = x_filename or file.filename or "asset.png"

    # Validate image before saving
    try:
        Image.open(BytesIO(content)).verify()
    except Exception:
        raise HTTPException(400, "上传内容不是有效图片")

    # 计算存储路径（仅用于校验扩展名和路径格式）
    target, relative = asset_disk_path(pid, asset, original)

    # 通过存储后端保存（本地/云）
    from ..services.storage_backend import get_storage
    storage = get_storage()
    url = await storage.save(pid, relative, content)

    asset, _ = _atomic_asset_update(
        pid, aid,
        lambda a: a.update({"path": url, "status": "ready", "original_filename": original}),
        db,
    )

    return {"ok": True, "asset": asset}


@router.post("/api/projects/{pid}/assets/{aid}/none")
def mark_asset_none(pid: str, aid: str, db: Session = Depends(get_db)):
    asset, _ = _atomic_asset_update(
        pid, aid,
        lambda a: a.update({"path": "", "status": "none"}),
        db,
    )
    return {"ok": True, "asset": asset}


@router.post("/api/projects/{pid}/assets/{aid}/generate")
async def generate_asset_image(pid: str, aid: str, body: dict = {}, db: Session = Depends(get_db)):
    """AI 生成资产概念图 — LLM 写提示词 + Runninghub 文生图。

    可选 body.prompt：用户手动编辑后的提示词，传入后跳过 LLM 直发 Runninghub。
    """
    data, doc = _get_episode_data(pid, db)
    asset = _find_asset(data, aid)
    if not asset:
        raise HTTPException(404, "资产编号不存在")

    from ..services.ai_clients import llm_client, image_gen_client

    asset_type = asset.get("type", "prop")
    type_cn = {"character": "角色", "location": "场景", "prop": "道具", "vehicle": "载具"}.get(asset_type, "资产")
    asset_name = asset.get("name", aid)
    asset_notes = asset.get("notes", "")

    custom_prompt = (body.get("prompt") or "").strip()

    if custom_prompt:
        # 用户手动编辑了提示词 → 跳过 LLM，直发 Runninghub
        image_prompt = custom_prompt
    else:
        # 加载视觉风格设置
        from ..routers.settings import _load_from_file
        saved_settings = _load_from_file()
        style = saved_settings.get("asset_gen_style") or "3D 渲染风格"

        # 按资产类型定制构图策略
        type_layout = {
            "character": "分屏构图：左侧=脸部近景特写（头肩,五官细节清晰）,右侧=三视图全身（正面居中,侧面,背面,站姿,统一光线）。角色设计参考图,正交视图。画面中不要有任何文字、标签或字幕。",
            "location": "3/4 角度定场全景镜头,大景深广角展示完整环境和空间纵深感。电影感构图,哑光绘画风格。画面中不要有人物或角色。",
            "prop": "三视图（正面居中,侧面,背面）,纯色背景,产品展示风格,展示完整物体,清晰轮廓和材质细节。",
            "vehicle": "前侧 3/4 角度,纯色背景,展示完整载具设计,清晰轮廓,类似汽车概念设计图。",
        }.get(asset_type, "前侧 3/4 视图,纯色背景,概念设计图风格,展示完整设计。")

        # 加载用户自定义的系统提示词模板
        default_system_prompt = (
            "你是专业的动画概念设计师。请根据资产信息，用中文写一条 text-to-image prompt，"
            "用于生成 {style} 的概念设计图。\n\n"
            "关键构图要求：\n{type_layout}\n\n"
            "额外要求：\n"
            "- 中文提示词，适合 Flux / Kolors 等支持中文的生图模型\n"
            "- 突出设计细节，材质，比例，氛围\n"
            "- 纯色或简洁背景（concept art / reference sheet 风格）\n"
            "- 约 80-150 字\n"
            "- 只输出提示词文本，不要加引号，代码块或解释"
        )
        system_template = saved_settings.get("asset_gen_system_prompt") or default_system_prompt

        prompt_system = system_template.format(style=style, type_layout=type_layout)

        prompt_user = f"""资产类型: {type_cn}
资产名称: {asset_name}
描述: {asset_notes}
视觉风格: {style}

请写一条中文 text-to-image prompt:"""

        # LLM 写提示词（最多重试 3 次）
        for _attempt in range(3):
            try:
                image_prompt = await llm_client.chat([
                    {"role": "system", "content": prompt_system},
                    {"role": "user", "content": prompt_user},
                ], max_tokens=512)
            except Exception as e:
                raise HTTPException(500, f"LLM 提示词生成失败: {e}")
            if image_prompt.strip():
                break
        else:
            raise HTTPException(500, "LLM 连续 3 次返回空结果，请重试")

        # 清理 LLM 可能包裹的引号
        image_prompt = image_prompt.strip()
        for _q in ["\u201c", "\u201d", "\u2018", "\u2019", "\u300c", "\u300d"]:
            image_prompt = image_prompt.strip(_q)

        if not image_prompt:
            raise HTTPException(500, "LLM 未返回有效提示词,请重试")

    # 提交生图任务
    try:
        result = await image_gen_client.generate_image(
            prompt=image_prompt,
            aspect_ratio="16:9",
            resolution="2k",
        )
    except Exception as e:
        raise HTTPException(500, f"图片生成失败: {e}")

    if result.get("status") != "SUCCESS":
        raise HTTPException(500, f"图片生成失败: {result.get('errorMessage', '未知错误')}")

    # 下载图片 → 保存
    urls = [r.get("url") for r in result.get("results", []) if r.get("url")]
    if not urls:
        raise HTTPException(500, "Runninghub 返回结果中未找到图片 URL")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    target, relative = asset_disk_path(pid, asset, f"{asset_name}_{ts}.png")

    # 通过存储后端下载并保存（本地/云）
    from ..services.storage_backend import get_storage
    storage = get_storage()
    image_url = await storage.save_from_url(pid, relative, urls[0])

    # ── 原子写入（持锁 + 重读 DB 最新版本，避免并发覆盖）──
    final_prompt = image_prompt

    def _apply(asset_latest: dict) -> str:
        # 旧图 + 旧 prompt 推入 gen_history（基于 DB 最新数据）
        old_path = asset_latest.get("path", "")
        old_prompt_val = asset_latest.get("gen_prompt", "")
        prev_entry = None
        if old_path or old_prompt_val:
            prev_entry = {"path": old_path, "prompt": old_prompt_val}
        history = list(asset_latest.get("gen_history") or [])
        if prev_entry:
            history.insert(0, prev_entry)
        asset_latest["gen_history"] = history[:20]

        asset_latest.update({
            "path": image_url,
            "status": "ready",
            "original_filename": f"{asset_name}.png",
            "gen_prompt": final_prompt,
        })
        return final_prompt

    asset, prompt_used = _atomic_asset_update(pid, aid, _apply, db)

    return {
        "ok": True,
        "asset": asset,
        "prompt_used": prompt_used,
    }

@router.get("/files/{project_id}/{relative_path:path}")
def serve_file(project_id: str, relative_path: str):
    path = safe_file_path(project_id, relative_path)
    if not path:
        raise HTTPException(404, "文件不存在")
    from fastapi.responses import FileResponse
    return FileResponse(path)


@router.post("/api/projects/{pid}/upload-image")
async def upload_canvas_image(
    pid: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """上传画布拖入的图片,保存到 canvas-drops 目录。"""
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")

    content = await file.read()
    if len(content) > MAX_UPLOAD:
        raise HTTPException(413, "图片超过 30MB")

    # Validate image
    try:
        Image.open(BytesIO(content)).verify()
    except Exception:
        raise HTTPException(400, "上传内容不是有效图片")

    # Save to canvas-drops directory
    original = file.filename or "drop.png"
    safe_ext = Path(original).suffix.lower()
    if safe_ext not in ALLOWED_IMAGE_EXTENSIONS:
        safe_ext = ".png"
    ts = int(time.time() * 1000)
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", Path(original).stem.strip())[:40]
    filename = f"drop_{ts}_{safe_name}{safe_ext}"
    drop_dir = project_data_dir(pid) / "canvas-drops"
    drop_dir.mkdir(parents=True, exist_ok=True)
    relative = f"canvas-drops/{filename}"

    # 通过存储后端保存（本地/云）
    from ..services.storage_backend import get_storage
    storage = get_storage()
    url = await storage.save(pid, relative, content)

    return {"ok": True, "path": relative, "url": url}


# ── 并发安全：每个 project 一把写入锁 ──
_write_locks: dict[str, threading.Lock] = {}
_write_locks_guard = threading.Lock()


def _get_project_write_lock(pid: str) -> threading.Lock:
    with _write_locks_guard:
        if pid not in _write_locks:
            _write_locks[pid] = threading.Lock()
        return _write_locks[pid]


def _atomic_asset_update(
    pid: str, aid: str, update_fn, db: Session,
):
    """原子更新单个资产 — 持有 project 级写锁，重新读取后写入。

    update_fn(asset: dict) 在锁内被调用，负责修改资产字段。
    返回 update_fn 的返回值。
    """
    lock = _get_project_write_lock(pid)
    with lock:
        # 重新从 DB 读取最新版本（避免覆盖并发写入）
        doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if not doc:
            raise HTTPException(404, "episode 文档不存在")
        db.refresh(doc)

        data = json.loads(doc.data)
        asset = next((a for a in data.get("assets", []) if a.get("id") == aid), None)
        if not asset:
            raise HTTPException(404, f"资产 {aid} 不存在")

        result = update_fn(asset)

        wf = data.setdefault("workflow", {})
        wf.setdefault("approvals", {})["preproduction"] = False
        wf["phase"] = "preproduction_edit"
        doc.data = json.dumps(data, ensure_ascii=False)
        doc.version = doc.version + 1
        doc.updated_at = datetime.now().isoformat(timespec="seconds")
        db.commit()
        return asset, result
