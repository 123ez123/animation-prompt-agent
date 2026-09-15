"""资产和图片上传路由。"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import threading
import time
import base64
import hashlib
import zipfile
import httpx
from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from PIL import Image
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..models import Document, Job, Project
from ..services.storage import asset_disk_path, project_data_dir, safe_file_path
from ..services.asset_library import project_series_id, save_assets_to_series_library
from ..services.operation_logs import add_operation_log
from ..services.project_context import get_project_visual_style, project_style_prefers_live_action
from ..services.provenance import stable_fingerprint
from ..services.storage_backend import get_storage
from ..services.job_submission import ACTIVE_STATUSES, durable_sync_receipt, find_active_duplicate, find_active_target, request_fingerprint, stamp_submission
from ..validators import ALLOWED_AUDIO_EXTENSIONS, ALLOWED_IMAGE_EXTENSIONS, safe_name

logger = logging.getLogger(__name__)


def _error_text(exc: Exception, fallback: str = "未知错误") -> str:
    detail = str(exc).strip()
    return detail or f"{type(exc).__name__}: {fallback}"

router = APIRouter(tags=["assets"])

_ASSET_RECOVERY_BLOCKING_STATUSES = {"unknown", "reconciling", "recovering", "cancel_requested"}


def _reuse_or_block_asset_submission(existing: Job | None, fingerprint: str, asset_label: str) -> dict | None:
    """Never replace a receipt whose external provider outcome is unresolved."""
    if not existing or existing.status not in ACTIVE_STATUSES:
        return None
    if existing.status in _ASSET_RECOVERY_BLOCKING_STATUSES:
        raise HTTPException(
            409,
            f"该{asset_label}任务正在对账或状态未知；请先完成对账，确认无法恢复后再明确授权重新提交",
        )
    if existing.request_fingerprint == fingerprint:
        return {"job_id": existing.id, "reused": True}
    raise HTTPException(409, f"该{asset_label}已有不同参数的生成任务进行中；请等待完成或取消后再明确重新生成")

MAX_UPLOAD = 30 * 1024 * 1024  # 30MB
_MIME_MAP = {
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

ASSET_DESIGN_METHOD_VERSION = "cinematic-asset-design-method-v1"
ASSET_DESIGN_METHOD = """专业资产设计方法（不改变上方既定构图版式）：
- 先拆解资产的叙事功能、主体身份、故事阶段、固定锚点和本次可变项；信息不足时保持克制，不凭空添加抢戏设计。
- 再诊断可能导致生成失败的歧义：主体数量、身份、比例、材质、色彩、光位、背景、视图一致性必须明确；删掉重复、空泛和互相冲突的形容词。
- 用连贯、紧凑的中文描述具体可见事实，不堆砌“杰作、最佳、超高质量”等空泛质量词。
- 材质写清基材与表面处理；灯光写清主光方向、软硬、色温和光比；配色采用主色/辅色/点缀色层级。只有上游已有依据时才使用约 60/30/10 的比例，不得凭空覆盖项目配色。
- 生成主资产时强化可复用身份锚点和稳定剪影；普通外观状态执行“最小变化、完整保留”，只改变 state_changes；变身/变形/巨大化/缩小/合体等 transformation 状态必须保留身份核心锚点，但允许按已确认的 state_changes 与独立体量改变轮廓、结构和身高比例。
- 尽量用正面可见结果表达限制，例如“空旷的纯色棚拍背景”“朴素无品牌的哑光表面”；安全、无人、无文字等平台硬门禁仍必须保留。
- 不使用真实人物姓名、品牌或影视 IP 作为风格捷径；把需要的视觉特征写成可执行描述。"""


def _get_episode_data(pid: str, db: Session) -> tuple[dict, Document]:
    doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not doc:
        raise HTTPException(404, "episode 文档不存在")
    return json.loads(doc.data), doc


def _find_asset(data: dict, asset_id: str) -> dict | None:
    return next((a for a in data.get("assets", []) if a.get("id") == asset_id), None)


def _prepend_asset_style_skill(prompt: str, style_skill: str) -> str:
    """将当前资产风格 Skill 作为提示词第一段，并清除旧版重复段落。"""
    marker = "[资产风格 Skill]"
    core = str(prompt or "").strip()
    if marker in core:
        # 兼容旧版已保存提示词：旧标记后面仍是资产核心描述，不能整段截断。
        # 这里只删除标记本身；下方会再去除与当前 Skill 完全相同的重复前缀。
        core = core.replace(marker, "", 1).strip()
    normalized_style = style_skill.strip()
    # 新版不再向用户或模型输出内部标记；重生成时也避免把同一套风格重复叠加。
    if normalized_style and core.startswith(normalized_style):
        core = core[len(normalized_style):].lstrip()
    return f"{normalized_style}\n\n{core}".strip()


def _visual_style_prefers_2d(visual_style: str) -> bool:
    """Return whether the project's explicit style is a 2D production style."""
    value = str(visual_style or "").lower()
    return any(token in value for token in ("二维", "2d", "cel animation", "cel-shaded", "vector animation"))


def _visual_style_prefers_live_action(visual_style: str) -> bool:
    return project_style_prefers_live_action(visual_style)


def _asset_identity_lock(asset: dict, project_visual_style: str) -> str:
    """Build the highest-priority identity/style block placed first in image prompts."""
    source_notes = str(asset.get("source_notes") or asset.get("notes") or "").strip()
    if _visual_style_prefers_live_action(project_visual_style):
        style_mode = "真人实拍制作资产"
    elif _visual_style_prefers_2d(project_visual_style):
        style_mode = "二维动画制作资产"
    else:
        style_mode = "项目指定风格的动画制作资产"
    return (
        "【最高优先级：资产身份与项目风格硬约束】\n"
        f"资产名称：{asset.get('name') or asset.get('id') or ''}\n"
        f"资产类型：{asset.get('type') or ''}\n"
        f"身份定义：{source_notes}\n"
        f"项目视觉风格：{project_visual_style or '未单独指定'}\n"
        f"必须生成{style_mode}。不得改变物种、人物/非人物属性、年龄、职业、核心结构或剧情身份；"
        "后续通用风格模板与本段冲突时，一律服从本段。"
    )


def _archive_current_asset_version(asset: dict) -> None:
    """将当前图片放入版本历史，供手动替换、AI 重生成与撤销误操作时回看。"""
    old_path = str(asset.get("path") or "")
    old_prompt = str(asset.get("gen_prompt") or "")
    # 只有真实媒体文件才是可回看的版本；旧数据中可能残留“只有提示词、没有路径”的空记录。
    history = [item for item in list(asset.get("gen_history") or []) if item.get("path")]
    if not old_path:
        asset["gen_history"] = history[:20]
        return
    previous = {"path": old_path, "prompt": old_prompt}
    # 同一张图不重复记录，避免反复点操作把版本列表塞满。
    history = [item for item in history if item.get("path") != old_path]
    asset["gen_history"] = [previous, *history][:20]


async def _describe_asset_image(img_bytes: bytes, asset_type: str, asset_name: str) -> str:
    """资产图生成后，用看图模型读图，生成详细视觉描述写回 notes。失败返回空串。

    目的：资产 notes 不再是纯文字脑补，而是「看完图」后的真实视觉记忆点
    （发色/瞳色/脸型/服装颜色款式/辨识记忆点），避免大众脸、图文不符。
    """
    try:
        from ..services.ai_clients import llm_client

        mime = "image/jpeg"
        try:
            img = Image.open(BytesIO(img_bytes))
            w, h = img.size
            if max(w, h) > 1024:
                r = 1024 / max(w, h)
                img = img.resize((int(w * r), int(h * r)), Image.LANCZOS)
            if img.mode in ("RGBA", "P", "LA"):
                img = img.convert("RGBA")
                buf = BytesIO()
                img.save(buf, format="PNG", optimize=True)
                mime = "image/png"
            else:
                img = img.convert("RGB")
                buf = BytesIO()
                img.save(buf, format="JPEG", quality=85, optimize=True)
                mime = "image/jpeg"
            b64 = base64.b64encode(buf.getvalue()).decode()
        except Exception:
            b64 = base64.b64encode(img_bytes).decode()

        type_cn = {"character": "角色", "location": "场景", "prop": "道具", "vehicle": "载具"}.get(asset_type, "资产")
        prompt = (
            f"请仔细观察这张{type_cn}设定图「{asset_name}」，输出一段连贯、信息密度高的中文描述，"
            f"直接写进动画资产设定文档，不要编号、不要分点、不要解释，控制在120字以内。"
        )
        if asset_type == "character":
            prompt += "必须包含：发色和发型、瞳色和眼型、脸型和肤色、服装颜色/款式/材质/配饰、年龄感和体型、1-2个辨识记忆点。"
        elif asset_type == "location":
            prompt += "必须包含：时间/光线、空间结构、标志性地标、材质氛围、颜色基调。"
        else:
            prompt += "必须包含：外形、颜色、材质、尺寸感、关键结构和辨识点。"

        out = await llm_client.chat([
            {"role": "system", "content": "你是动画资产设定师，只输出资产视觉描述文本，不输出其他内容。"},
            {"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
            ]},
        ], max_tokens=600)
        return (out or "").strip()
    except Exception as e:
        logger.warning("读图写资产描述失败 %s: %s", asset_name, e)
        return ""


def _sync_asset_to_library(pid: str, data: dict, asset: dict, db: Session) -> None:
    """资产变成 ready/none 后同步到本地系列库，供后续集数复用。"""
    project = db.query(Project).filter_by(id=pid).first()
    series_id = project_series_id(project, data)
    prepared = {
        **asset,
        "series_id": series_id,
        "source_project_id": pid,
        "source_episode_id": data.get("episode", {}).get("episode_id", "EP001"),
    }
    save_assets_to_series_library(series_id, [prepared])


def _sync_asset_to_storyboard(pid: str, asset: dict, db: Session) -> None:
    """把资产的最新媒体地址同步到已保存画布节点。

    画布节点仅保存 assetId 和当时的展示地址。资产重新生成后地址会变成新版本，
    因此这里直接更新所有同 assetId 的节点，保证重新进入画布、批量构图和视频生成
    都使用新图，而不是依赖浏览器缓存是否失效。
    """
    doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    if not doc:
        return
    try:
        storyboard = json.loads(doc.data)
    except (TypeError, json.JSONDecodeError):
        logger.warning("画布数据损坏，跳过资产节点同步：%s", pid)
        return

    changed = False
    for node in storyboard.get("nodes", []):
        if node.get("type") != "assetNode":
            continue
        node_data = node.setdefault("data", {})
        if node_data.get("assetId") != asset.get("id"):
            continue
        latest_path = str(asset.get("path") or "")
        if node_data.get("imageUrl") != latest_path:
            node_data["imageUrl"] = latest_path
            changed = True

    if changed:
        doc.data = json.dumps(storyboard, ensure_ascii=False)
        doc.version = (doc.version or 0) + 1


def _remove_assets_from_storyboard(pid: str, asset_ids: set[str], db: Session) -> None:
    """Remove deleted asset cards and every connected edge from the saved canvas."""
    doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    if not doc:
        return
    try:
        storyboard = json.loads(doc.data)
    except (TypeError, json.JSONDecodeError):
        return
    removed_node_ids = {
        str(node.get("id")) for node in storyboard.get("nodes", [])
        if node.get("type") == "assetNode" and str((node.get("data") or {}).get("assetId")) in asset_ids
    }
    if not removed_node_ids:
        return
    storyboard["nodes"] = [node for node in storyboard.get("nodes", []) if str(node.get("id")) not in removed_node_ids]
    storyboard["edges"] = [
        edge for edge in storyboard.get("edges", [])
        if str(edge.get("source")) not in removed_node_ids and str(edge.get("target")) not in removed_node_ids
    ]
    doc.data = json.dumps(storyboard, ensure_ascii=False)
    doc.version = (doc.version or 0) + 1


def _asset_reference_uri(pid: str, asset: dict) -> str:
    """返回图生图可用的参考图 URI。

    本地存储的 /files/... 对外部生图服务通常不可访问，所以转成 data URI。
    云存储或公网 http(s) 地址则直接复用。
    """
    path = str(asset.get("path", "")).strip()
    if not path:
        return ""
    if path.startswith("http://") or path.startswith("https://") or path.startswith("data:"):
        return path
    relative = path
    if path.startswith("/files/"):
        rest = path[len("/files/"):]
        parts = rest.split("/", 1)
        if len(parts) != 2:
            return ""
        # 复用上一集资产时，图片可能属于旧项目 ID；按路径里真实 project_id 读取。
        source_pid = parts[0] or pid
        relative = parts[1]
    else:
        source_pid = pid
    full = safe_file_path(source_pid, relative)
    if not full:
        return ""
    mime = _MIME_MAP.get(full.suffix.lower(), "image/png")
    raw = full.read_bytes()
    return f"data:{mime};base64,{base64.b64encode(raw).decode()}"


def _bounded_asset_ledger(rows: list[str], limit: int) -> str:
    """均匀覆盖资产在全剧的首、中、尾用途，避免长剧本只取前段。"""
    rows = [row for row in rows if row.strip()]
    joined = "\n".join(rows)
    if len(joined) <= limit:
        return joined
    if not rows:
        return ""
    average = max(1, len(joined) // len(rows))
    keep_count = max(2, min(len(rows), (limit - 90) // (average + 1)))
    if keep_count >= len(rows):
        return joined[:limit]
    indexes = sorted({round(index * (len(rows) - 1) / (keep_count - 1)) for index in range(keep_count)})
    sampled = [rows[index] for index in indexes]
    note = f"（该资产全剧关联 {len(rows)} 段，受上下文限制均匀保留 {len(sampled)} 段，覆盖首中尾）"
    return (note + "\n" + "\n".join(sampled))[:limit]


def _asset_story_context(data: dict, aid: str, limit: int = 3200) -> str:
    """提取引用该资产的剧本上下文，用于让场景/角色资产贴合故事。"""
    chunks: list[str] = []
    for segment in data.get("segments", []):
        if aid not in set(map(str, segment.get("asset_ids", []))):
            continue
        scene = str(segment.get("scene", "")).strip()
        goal = str(segment.get("beat_goal", "")).strip()
        text = str(segment.get("original_script_text", "")).strip()
        line = f"{segment.get('segment_id', '')}｜{scene}｜{goal}｜{text}"
        chunks.append(line)
    return _bounded_asset_ledger(chunks, limit)


def _confirmed_director_overview(data: dict, limit: int = 4000) -> tuple[str, str]:
    """只采用已确认且内容未变化的总导演阐述，草稿不得静默进入资产链路。"""
    episode = data.get("episode") or {}
    overview = str(episode.get("director_overview") or "").strip()
    expected = str(episode.get("director_overview_confirmed_hash") or "")
    actual = stable_fingerprint({"text": overview}) if overview else ""
    if episode.get("director_overview_status") != "confirmed" or not expected or expected != actual:
        return "", ""
    return overview[:limit], actual


def _asset_director_constraints(overview: str, limit: int = 1200) -> str:
    """Keep only art/identity guidance from a confirmed director overview.

    Passing the complete directing document to an image model makes character
    sheets drift into storyboards: camera moves, locations and action beats are
    visually tempting even when the prompt says to ignore them.  Assets need a
    compact production brief, not the shooting plan.
    """
    text = str(overview or "").strip()
    if not text:
        return ""
    sections = re.split(r"(?m)(?=^\s*(?:\d+[.、]|[一二三四五六七八九十]+[、.])\s*)", text)
    include = ("核心", "主题", "类型", "受众", "人物", "角色", "表演", "光线", "色彩", "材质", "美术", "视觉")
    exclude = ("摄影", "构图", "运镜", "镜头", "空间", "调度", "剪辑", "节奏", "声音", "音乐", "连续性")
    kept: list[str] = []
    for section in sections:
        title = next((line.strip() for line in section.splitlines() if line.strip()), "")
        if any(word in title for word in include) and not any(word in title for word in exclude):
            kept.append(section.strip())
    if kept:
        return "\n\n".join(kept)[:limit].rstrip()
    # Older/custom overviews may not use numbered headings. Keep a short brief;
    # never forward the whole shooting document as a fallback.
    return text[: min(limit, 700)].rstrip()


def _asset_prompt_provenance(
    data: dict,
    asset: dict,
    story_context: str,
    project_visual_style: str,
    style_skill_id: str,
    style_skill: str,
    global_visual: dict | None,
) -> dict:
    overview, overview_hash = _confirmed_director_overview(data)
    return {
        "method_version": ASSET_DESIGN_METHOD_VERSION,
        "asset_definition_hash": stable_fingerprint({
            "name": asset.get("name"), "type": asset.get("type"),
            "notes": asset.get("source_notes") or asset.get("notes"),
            "base_asset_id": asset.get("base_asset_id"), "state_name": asset.get("state_name"),
            "state_changes": asset.get("state_changes"),
        }),
        "story_context_hash": stable_fingerprint(story_context),
        "director_overview_hash": overview_hash,
        "project_visual_style_hash": stable_fingerprint(project_visual_style),
        "asset_style_skill_id": style_skill_id,
        "asset_style_skill_hash": stable_fingerprint(style_skill),
        "global_visual_revision": int((global_visual or {}).get("revision") or 0),
        "global_visual_hash": stable_fingerprint({
            "visual_bible": (global_visual or {}).get("visual_bible") or {},
            "cards": (global_visual or {}).get("cards") or [],
        }) if global_visual else "",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "director_overview_used": bool(overview),
    }


def _asset_prompt_stale_reasons(
    data: dict,
    asset: dict,
    project_visual_style: str,
    style_skill_id: str,
    style_skill: str,
    global_visual: dict | None,
) -> list[str]:
    saved = asset.get("prompt_provenance")
    if not isinstance(saved, dict) or not saved:
        return []
    current = _asset_prompt_provenance(
        data, asset, _asset_story_context(data, str(asset.get("id") or "")),
        project_visual_style, style_skill_id, style_skill, global_visual,
    )
    checks = (
        ("method_version", "资产设计方法已升级"),
        ("asset_definition_hash", "资产设定已修改"),
        ("story_context_hash", "资产关联剧情已修改"),
        ("director_overview_hash", "已确认导演总阐述已修改"),
        ("project_visual_style_hash", "项目视觉风格已修改"),
        ("asset_style_skill_id", "资产风格 Skill 已切换"),
        ("asset_style_skill_hash", "资产风格 Skill 内容已修改"),
        ("global_visual_revision", "全局视觉定调发布版本已更新"),
        ("global_visual_hash", "全局视觉定调内容已修改"),
    )
    return [message for key, message in checks if saved.get(key) != current.get(key)]


def _default_asset_prompt_system() -> str:
    from ..routers.settings import ASSET_GEN_SYSTEM_PROMPT_V3
    return ASSET_GEN_SYSTEM_PROMPT_V3


def _adapt_layout_render_language(type_layout: str, project_visual_style: str) -> str:
    """只替换媒介执行语言，绝不改变资产板构图、视图数量和位置。"""
    if _visual_style_prefers_live_action(project_visual_style):
        replacements = {
            "高端 3D 动画电影": "电影级真人实拍",
            "高端 3D 动画": "电影级真人实拍",
            "3D 动画电影": "真人电影",
            "电影动画角色质感": "真人影视角色定妆照质感",
            "PBR 布料材质、真实皮肤次表面散射、清晰三维体积": "真实服装布料、自然皮肤纹理与毛发、可信实体体积",
            "PBR 金属、玻璃、橡胶材质，真实倒角、接触阴影、电影级棚拍光，清晰三维体积": "真实金属、玻璃与橡胶实体材质，可信倒角、接触阴影和电影级棚拍光",
            "PBR 金属、混凝土、水面材质": "真实金属、混凝土与水面材质",
            "PBR 玻璃/金属/塑料材质": "真实玻璃、金属与塑料实体材质",
            "PBR 金属/玻璃/橡胶材质": "真实金属、玻璃与橡胶实体材质",
            "真实三维体积": "可信实体体积",
            "清晰三维体积": "可信实体体积",
        }
        result = type_layout
        for old, new in replacements.items():
            result = result.replace(old, new)
        return result
    if not _visual_style_prefers_2d(project_visual_style):
        return type_layout
    replacements = {
        "高端 3D 动画电影": "专业二维动画电影",
        "高端 3D 动画": "专业二维动画",
        "PBR 金属、玻璃、橡胶材质，真实倒角、接触阴影、电影级棚拍光，清晰三维体积": "清晰稳定的轮廓线、金属/玻璃/橡胶材质色块、结构转折阴影与统一二维棚拍光色",
        "PBR 金属/玻璃/橡胶材质，真实体积、倒角、反射和接触阴影": "金属/玻璃/橡胶的二维材质区分、稳定高光形状、结构转折和接触阴影",
        "PBR 玻璃/金属/塑料材质，真实折射、反射、厚度和接触阴影": "玻璃/金属/塑料的二维材质区分、可读透明层次、高光形状、厚度和接触阴影",
        "PBR 金属/混凝土/水面材质，体积光，全局光照，真实阴影和景深": "金属/混凝土/水面的二维材质区分、分层光影、空气透视、稳定投影和清晰空间纵深",
        "PBR 布料材质、真实皮肤次表面散射、清晰三维体积、电影动画角色质感": "可制作的布料色块、稳定肤色层次、清晰轮廓和统一二维动画角色质感",
        "PBR 布料、湿润材质、真实皮肤和电影级棚拍光": "布料与湿润表面的二维材质层次、稳定肤色和统一二维棚拍光色",
        "真实体积光": "分层光影",
        "真实三维体积": "清晰二维结构体积",
        "绝对不要二维、赛璐璐、漫画、手绘插画或扁平卡通。": "严格服从项目指定的二维动画媒介、线条、色块与阴影规则，不得转成照片写实或默认三维渲染。",
        "绝对不要二维、赛璐璐、漫画、手绘、厚涂插画、水彩、油画、平面卡通、Q版、低多边形玩具感。": "严格服从项目指定的二维动画媒介、线条、色块与阴影规则，不得转成照片写实、默认三维渲染或塑料玩具感。",
        "不要二维图标、插画或平面设计。": "保持项目二维动画资产的结构清晰度，不得退化成图标、标志或无体积的平面符号。",
        "不要二维插画、线稿或玩具塑料感。": "保持项目二维动画线条和材质规则，不得转成照片写实、默认三维或塑料玩具感。",
    }
    adapted = type_layout
    for source, target in replacements.items():
        adapted = adapted.replace(source, target)
    return adapted


def _global_visual_reference_cards(global_visual: dict | None, asset_type: str) -> list[dict]:
    """资产身份生成不注入全局定调图片，只继承发布版视觉圣经文字。

    通用图生图接口会把融合定调图里的具体人物、机甲或场景当成身份参考，
    导致新角色串脸、厨房复制停车场。定调图片保留给人审与美术定调；资产卡
    使用其结构化文字规则，状态资产则继续严格使用自己的母卡图片。
    """
    return []


def _soften_image_safety_terms(prompt: str) -> str:
    """把容易触发图片服务安全审核的受伤词，降为动画资产可接受的表面痕迹。"""
    replacements = {
        "受伤状态": "服装破损和轻微擦痕状态",
        "受伤": "服装破损和轻微擦痕",
        "血迹": "红色擦痕",
        "血痕": "红色擦痕",
        "血水": "红色水痕",
        "流血": "出现红色擦伤痕迹",
        "少量血": "少量红色擦痕",
        "伤口": "擦伤痕迹",
        "被划伤": "出现擦伤痕迹",
        "划伤": "擦痕",
        "战损": "表面磨损",
        "泳衣": "保守运动训练服",
        "泳装": "保守运动训练服",
        "皮肤水珠": "衣物水痕和发梢水滴",
        "皮肤有水珠": "衣物有水痕、头发有水滴",
        "身体曲线": "服装轮廓",
    }
    softened = prompt
    for src, dst in replacements.items():
        softened = softened.replace(src, dst)
    return softened


def _is_mechanical_or_nonhuman_character(asset: dict) -> bool:
    """判断角色是否不适合使用“正面身体去头”的人类角色版式。"""
    text = f"{asset.get('id', '')} {asset.get('name', '')} {asset.get('notes', '')}"
    return bool(re.search(r"机器人|机甲|机械|履带|无人机|载具|战车|赛车|摩托|车辆|车身|车体|轮胎|动物|怪物|球形|传感器|外壳", text))


def _is_vehicle_character(asset: dict) -> bool:
    """识别会说话但外形仍是纯载具的角色，避免生成为骑手或人形机甲。"""
    text = f"{asset.get('id', '')} {asset.get('name', '')} {asset.get('notes', '')}"
    return bool(re.search(r"载具|战车|赛车|摩托|车辆|车身|车体|轮胎|底盘|排气管", text))


def _normalize_voice_preview_text(text: str) -> str:
    """把 MiniMax 音色试听文本控制在约 3-5 秒。

    MiniMax 音色设计接口没有 duration 参数，只能靠 preview_text 长度控时。
    这里按普通中文试听语速估算：16-28 个中文字符通常足够听出音色，
    内容不参与剧情，只用于辨别年龄感、音色质地、气息和情绪尺度。
    """
    cleaned = re.sub(r"\s+", "", str(text or "")).strip()
    neutral = "我刚才听见那个声音了，你也听见了吗？"
    if not cleaned:
        cleaned = neutral
    while len(cleaned) < 16:
        cleaned += neutral
    if len(cleaned) > 28:
        cleaned = cleaned[:28]
    if cleaned[-1] not in "。！？.!?":
        cleaned += "。"
    return cleaned


@router.get("/api/projects/{pid}/assets")
def list_assets(pid: str, db: Session = Depends(get_db)):
    data, _ = _get_episode_data(pid, db)
    from ..routers.global_visual_direction import effective_asset_style_skill_id, published_visual_direction
    from ..routers.settings import load_asset_style_skill
    global_visual = published_visual_direction(db, pid)
    project_visual_style = get_project_visual_style(db, pid)
    style_id = effective_asset_style_skill_id(db, pid, str(data.get("asset_style_skill_id") or ""))
    style_skill = load_asset_style_skill(style_id)
    result = []
    for source in data.get("assets", []):
        asset = dict(source)
        asset["prompt_stale_reasons"] = _asset_prompt_stale_reasons(
            data, source, project_visual_style, style_id, style_skill, global_visual,
        )
        result.append(asset)
    return result


@router.get("/api/projects/{pid}/assets/download-final")
def download_final_asset_versions(pid: str, db: Session = Depends(get_db)):
    """下载每张资产当前选定的最终版本，并按类型归档到 ZIP。"""
    data, _ = _get_episode_data(pid, db)
    folder_by_type = {
        "location": "场景",
        "character": "角色",
        "prop": "道具",
        "vehicle": "道具",
        "sound": "声音",
    }
    archive_buffer = BytesIO()
    used_names: set[str] = set()
    included = 0

    # 图片、音频通常已是压缩格式；使用存储模式可避免大批量导出时长时间占用服务。
    with zipfile.ZipFile(archive_buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        for asset in data.get("assets", []):
            raw_path = str(asset.get("path") or "").strip()
            if not raw_path or raw_path.startswith(("http://", "https://", "data:")):
                continue

            source_pid = pid
            relative_path = raw_path
            if raw_path.startswith("/files/"):
                parts = raw_path[len("/files/"):].split("/", 1)
                if len(parts) != 2:
                    continue
                source_pid, relative_path = parts

            source_file = safe_file_path(source_pid, relative_path)
            if not source_file:
                continue

            folder = folder_by_type.get(str(asset.get("type") or ""), "其他")
            extension = source_file.suffix.lower()
            base_name = safe_name(str(asset.get("name") or asset.get("id") or "资产"))
            archive_name = f"{folder}/{base_name}{extension}"
            suffix = 2
            while archive_name.casefold() in used_names:
                archive_name = f"{folder}/{base_name} ({suffix}){extension}"
                suffix += 1
            used_names.add(archive_name.casefold())
            archive.write(source_file, archive_name)
            included += 1

    if not included:
        raise HTTPException(400, "没有可下载的最终版本资产")

    archive_buffer.seek(0)
    zip_name = safe_name(str(data.get("episode", {}).get("title") or "资产最终版本"))
    encoded_name = quote(f"{zip_name}-最终版本.zip")
    headers = {"Content-Disposition": f"attachment; filename=assets-final.zip; filename*=UTF-8''{encoded_name}"}
    return StreamingResponse(archive_buffer, media_type="application/zip", headers=headers)


@router.post("/api/projects/{pid}/assets/{aid}/file")
async def upload_asset_file(
    pid: str,
    aid: str,
    file: UploadFile = File(...),
    x_filename: str = Header(default="asset.png", alias="X-Filename"),
    x_asset_source: str = Header(default="", alias="X-Asset-Source"),
    x_asset_provider: str = Header(default="", alias="X-Asset-Provider"),
    x_import_method: str = Header(default="", alias="X-Import-Method"),
    db: Session = Depends(get_db),
):
    data, doc = _get_episode_data(pid, db)
    asset = _find_asset(data, aid)
    if not asset:
        raise HTTPException(404, "资产编号不存在")

    content = await file.read()
    if len(content) > MAX_UPLOAD:
        raise HTTPException(413, "文件超过 30MB")

    original = x_filename or file.filename or "asset.png"
    asset_type = asset.get("type", "prop")

    if asset_type == "sound":
        ext = Path(original).suffix.lower()
        if ext not in ALLOWED_AUDIO_EXTENSIONS:
            raise HTTPException(400, "声音资产只支持 MP3、WAV、M4A、AAC、OGG 或 FLAC")
    else:
        # Validate image before saving
        try:
            Image.open(BytesIO(content)).verify()
        except Exception:
            raise HTTPException(400, "上传内容不是有效图片")

    # 手动替换图片也必须保留真实旧文件：第一次上传保持兼容文件名，之后使用独立版本路径。
    has_previous_image = bool(asset.get("path")) or any(item.get("path") for item in asset.get("gen_history") or [])
    manual_version = ""
    if asset_type != "sound" and has_previous_image:
        manual_version = f"manual-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    target, relative = asset_disk_path(pid, asset, original, version=manual_version)

# 通过存储后端保存（本地/云）
    storage = get_storage()
    url = await storage.save(pid, relative, content)

    def update_uploaded_asset(a: dict) -> None:
        if asset_type != "sound":
            # 手动拖入的图和 AI 重生成一样是一个新版本，旧图必须可回退。
            _archive_current_asset_version(a)
        patch = {
            "path": url,
            "status": "ready",
            "original_filename": original,
            "generation_status": "ready",
            "generation_error": "",
            "renderJobId": "",
        }
        if asset_type == "sound":
            # 中文说明：声音资产常来自 MiniMax 网页端下载，这里只记录来源，
            # 不做网页抓取或候选卡槽，后续跨集复用时能知道样本从哪里来。
            patch.update({
                "provider": x_asset_provider or a.get("provider") or "manual",
                "source_app": x_asset_source or a.get("source_app") or "",
                "import_method": x_import_method or a.get("import_method") or "manual_upload",
            })
        a.update(patch)

    asset, _ = _atomic_asset_update(pid, aid, update_uploaded_asset, db)
    latest_data, _ = _get_episode_data(pid, db)
    _sync_asset_to_library(pid, latest_data, asset, db)
    _sync_asset_to_storyboard(pid, asset, db)
    add_operation_log(
        db,
        project_id=pid,
        action="asset.upload",
        message=f"上传资产：{aid}",
        detail={"asset_id": aid, "asset_type": asset_type, "filename": original},
    )
    db.commit()

    return {"ok": True, "asset": asset}


@router.post("/api/projects/{pid}/assets/{aid}/image")
async def upload_asset_image(
    pid: str,
    aid: str,
    file: UploadFile = File(...),
    x_filename: str = Header(default="asset.png", alias="X-Filename"),
    db: Session = Depends(get_db),
):
    return await upload_asset_file(pid, aid, file, x_filename, "", "", "", db)


@router.post("/api/projects/{pid}/assets/{aid}/none")
def mark_asset_none(pid: str, aid: str, db: Session = Depends(get_db)):
    def mark_none(asset: dict) -> None:
        _archive_current_asset_version(asset)
        asset.update({"path": "", "status": "none"})

    asset, _ = _atomic_asset_update(
        pid, aid,
        mark_none,
        db,
    )
    latest_data, _ = _get_episode_data(pid, db)
    _sync_asset_to_library(pid, latest_data, asset, db)
    _sync_asset_to_storyboard(pid, asset, db)
    add_operation_log(db, project_id=pid, action="asset.none", message=f"标记无资产：{aid}", detail={"asset_id": aid})
    db.commit()
    return {"ok": True, "asset": asset}


@router.post("/api/projects/{pid}/assets/{aid}/restore")
def restore_asset_from_none(pid: str, aid: str, db: Session = Depends(get_db)):
    """撤销“无资产”标记，恢复为空资产状态，允许继续拖入或生成新版本。"""
    asset, _ = _atomic_asset_update(
        pid, aid,
        lambda a: a.update({"path": "", "status": "pending", "generation_status": "ready", "generation_error": "", "renderJobId": ""}),
        db,
    )
    latest_data, _ = _get_episode_data(pid, db)
    _sync_asset_to_library(pid, latest_data, asset, db)
    _sync_asset_to_storyboard(pid, asset, db)
    add_operation_log(db, project_id=pid, action="asset.restore", message=f"撤销无资产标记：{aid}", detail={"asset_id": aid})
    db.commit()
    return {"ok": True, "asset": asset}


@router.post("/api/projects/{pid}/assets/{aid}/select-version")
def select_asset_version(pid: str, aid: str, body: dict, db: Session = Depends(get_db)):
    """将历史图片原子切换为资产当前版本，避免前端刷新后回到最新图。"""
    selected_path = str(body.get("path") or "").strip()
    if not selected_path:
        raise HTTPException(400, "请选择有效的资产版本")

    def _select(asset: dict) -> None:
        current_path = str(asset.get("path") or "")
        history = [item for item in list(asset.get("gen_history") or []) if item.get("path")]
        selected = next((item for item in history if str(item.get("path")) == selected_path), None)
        if selected_path == current_path:
            return
        if not selected:
            raise HTTPException(404, "所选历史版本不存在，请刷新后重试")

        _archive_current_asset_version(asset)
        asset["gen_history"] = [
            item for item in list(asset.get("gen_history") or [])
            if str(item.get("path")) != selected_path
        ][:20]
        asset.update({
            "path": selected_path,
            "gen_prompt": str(selected.get("prompt") or asset.get("gen_prompt") or ""),
            "status": "ready",
            "generation_status": "ready",
            "generation_error": "",
            "renderJobId": "",
        })

    asset, _ = _atomic_asset_update(pid, aid, _select, db)
    latest_data, _ = _get_episode_data(pid, db)
    _sync_asset_to_library(pid, latest_data, asset, db)
    _sync_asset_to_storyboard(pid, asset, db)
    add_operation_log(
        db,
        project_id=pid,
        action="asset.select_version",
        message=f"切换资产版本：{aid}",
        detail={"asset_id": aid, "path": selected_path},
    )
    db.commit()
    return {"ok": True, "asset": asset}


@router.delete("/api/projects/{pid}/assets/{aid}/versions")
def delete_asset_version(pid: str, aid: str, body: dict, db: Session = Depends(get_db)):
    """Forget one visual/audio version; current version falls back atomically."""
    deleted_path = str(body.get("path") or "").strip()
    if not deleted_path:
        raise HTTPException(400, "需要提供要删除的版本路径")

    def _delete_version(asset: dict) -> None:
        current_path = str(asset.get("path") or "")
        history = [item for item in list(asset.get("gen_history") or []) if item.get("path")]
        known = current_path == deleted_path or any(str(item.get("path")) == deleted_path for item in history)
        if not known:
            raise HTTPException(404, "指定版本不存在，请刷新后重试")
        remaining = [item for item in history if str(item.get("path")) != deleted_path]
        if current_path == deleted_path:
            fallback = remaining.pop(0) if remaining else None
            if fallback:
                asset.update({"path": fallback.get("path", ""), "gen_prompt": fallback.get("prompt", ""), "status": "ready"})
            else:
                asset.update({"path": "", "status": "pending", "generation_status": "ready", "generation_error": "", "renderJobId": ""})
        asset["gen_history"] = remaining[:20]

    asset, _ = _atomic_asset_update(pid, aid, _delete_version, db)
    latest_data, _ = _get_episode_data(pid, db)
    _sync_asset_to_library(pid, latest_data, asset, db)
    _sync_asset_to_storyboard(pid, asset, db)
    add_operation_log(db, project_id=pid, action="asset.version.delete", message=f"删除资产版本：{aid}", detail={"asset_id": aid, "path": deleted_path, "fallback_path": asset.get("path", "")})
    db.commit()
    return {"ok": True, "asset": asset}


@router.delete("/api/projects/{pid}/assets/{aid}")
def delete_asset_card(pid: str, aid: str, db: Session = Depends(get_db)):
    """Delete an asset card and its dependent state variants from this project."""
    lock = _get_project_write_lock(pid)
    with lock:
        doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if not doc:
            raise HTTPException(404, "episode 文档不存在")
        db.refresh(doc)
        data = json.loads(doc.data)
        assets = list(data.get("assets") or [])
        target = next((item for item in assets if str(item.get("id")) == aid), None)
        if not target:
            raise HTTPException(404, "资产不存在")
        removed_ids = {aid}
        changed = True
        while changed:
            changed = False
            for item in assets:
                item_id = str(item.get("id") or "")
                if item_id not in removed_ids and str(item.get("base_asset_id") or "") in removed_ids:
                    removed_ids.add(item_id)
                    changed = True
        data["assets"] = [item for item in assets if str(item.get("id")) not in removed_ids]
        for segment in data.get("segments", []):
            segment["asset_ids"] = [str(item) for item in segment.get("asset_ids", []) if str(item) not in removed_ids]
        doc.data = json.dumps(data, ensure_ascii=False)
        doc.version = (doc.version or 0) + 1
        _remove_assets_from_storyboard(pid, removed_ids, db)
        add_operation_log(db, project_id=pid, action="asset.card.delete", message=f"删除资产卡片：{aid}", detail={"asset_ids": sorted(removed_ids), "count": len(removed_ids)})
        db.commit()
    return {"ok": True, "deleted_ids": sorted(removed_ids), "version": doc.version}


@router.post("/api/projects/{pid}/assets/{aid}/voice-design")
async def generate_voice_design_sample(pid: str, aid: str, body: dict = {}, db: Session = Depends(get_db)):
    """用 MiniMax 音色设计 API 生成角色音色样本，并直接保存到当前声音资产。"""
    data, _ = _get_episode_data(pid, db)
    asset = _find_asset(data, aid)
    if not asset:
        raise HTTPException(404, "资产编号不存在")
    if asset.get("type") != "sound" or asset.get("sound_kind") != "voice":
        raise HTTPException(400, "只有角色音色声音资产可以调用音色设计")

    prompt = str(body.get("prompt") or asset.get("voice_profile") or asset.get("notes") or "").strip()
    preview_text = _normalize_voice_preview_text(str(body.get("preview_text") or asset.get("sample_text") or ""))
    if not prompt:
        raise HTTPException(400, "音色资产缺少 voice_profile 或 notes，无法设计音色")
    if not preview_text:
        raise HTTPException(400, "试听文本不能为空")
    if len(preview_text) > 500:
        raise HTTPException(400, "MiniMax preview_text 最多 500 字")

    from ..services.ai_clients import voice_design_client
    if not voice_design_client.is_configured:
        raise HTTPException(400, "MiniMax API Key 未配置")

    try:
        result = await voice_design_client.design_voice(
            prompt=prompt,
            preview_text=preview_text,
            voice_id=str(body.get("voice_id") or ""),
            aigc_watermark=bool(body.get("aigc_watermark", False)),
        )
        audio_bytes = voice_design_client.decode_trial_audio(str(result.get("trial_audio", "")))
    except Exception as exc:
        raise HTTPException(502, f"MiniMax 音色设计失败：{_error_text(exc, '请求超时或连接被中断')}") from exc

    ext = voice_design_client.audio_extension(audio_bytes)
    ts = int(time.time())
    original = f"{asset.get('name') or aid}_minimax_voice_{ts}{ext}"
    target, relative = asset_disk_path(pid, asset, original)

    from ..services.storage_backend import get_storage
    storage = get_storage()
    url = await storage.save(pid, relative, audio_bytes)

    voice_id = str(result.get("voice_id", "")).strip()

    def update_voice_asset(a: dict) -> None:
        # 中文说明：这里直接覆盖当前 V01 音色资产，不创建候选卡槽。
        a.update({
            "path": url,
            "status": "ready",
            "original_filename": original,
            "provider": "minimax_api",
            "source_app": "minimax_voice_design_api",
            "import_method": "api_voice_design",
            "provider_voice_id": voice_id,
            "voice_profile": prompt,
            "voice_design_prompt": prompt,
            "sample_text": preview_text,
            "generation_status": "ready",
            "generation_error": "",
            "renderJobId": "",
        })

    asset, _ = _atomic_asset_update(pid, aid, update_voice_asset, db)
    latest_data, _ = _get_episode_data(pid, db)
    _sync_asset_to_library(pid, latest_data, asset, db)
    add_operation_log(
        db,
        project_id=pid,
        action="asset.voice.generate",
        message=f"生成音色样本：{aid}",
        detail={"asset_id": aid, "voice_id": voice_id, "duration_rule": "3-5s by preview text"},
    )
    db.commit()
    return {"ok": True, "asset": asset, "voice_id": voice_id}


@router.post("/api/projects/{pid}/assets/{aid}/voice-design-job")
async def generate_voice_design_sample_job(pid: str, aid: str, body: dict = {}, db: Session = Depends(get_db)):
    """后台生成声音资产，刷新页面后也能看到生成中状态。"""
    # The record in the episode document is the durable idempotency key for a
    # single asset.  Keep the check and the write under the same project lock:
    # a double click (or a retry after the HTTP response was lost) must return
    # the already-submitted job instead of buying another provider request.
    body = dict(body or {})
    fingerprint = request_fingerprint({"target": aid, "kind": "asset_voice_generate", "body": body})
    def _mark_running(asset_latest: dict) -> None:
        # 中文说明：声音资产也复用 renderJobId/generation_status，
        # 这样用户离开资产页再回来，前端能继续显示“音色生成中”。
        asset_latest.update({
            "generation_status": "generating",
            "generation_error": "",
            "renderJobId": job_id,
            "provider_task_id": "",
            "generation_started_at": datetime.now().isoformat(timespec="seconds"),
            "voice_design_prompt": str(body.get("prompt") or asset_latest.get("voice_profile") or asset_latest.get("notes") or "").strip(),
            "sample_text": _normalize_voice_preview_text(str(body.get("preview_text") or asset_latest.get("sample_text") or "")),
        })

    with _get_project_write_lock(pid):
        data, _ = _get_episode_data(pid, db)
        asset = _find_asset(data, aid)
        if not asset:
            raise HTTPException(404, "资产编号不存在")
        if asset.get("type") != "sound" or asset.get("sound_kind") != "voice":
            raise HTTPException(400, "只有角色音色声音资产可以调用音色设计")
        existing_id = str(asset.get("renderJobId") or "")
        existing = db.query(Job).filter_by(id=existing_id).first() if existing_id else None
        existing = existing if existing and existing.status in ACTIVE_STATUSES else find_active_target(
            db, pid, "asset_voice_generate", "asset_id", aid
        )
        reuse = _reuse_or_block_asset_submission(existing, fingerprint, "音色")
        if reuse:
            return {**reuse, "asset": asset}

        job_id = f"job_{secrets.token_hex(6)}"
        job = Job(id=job_id, project_id=pid, kind="asset_voice_generate", status="running")
        job.result = json.dumps({
            "stage": "submitting",
            "asset_id": aid,
            "asset_name": asset.get("name", aid),
        }, ensure_ascii=False)
        job.resume_data = json.dumps({"asset_id": aid, "body": dict(body or {})}, ensure_ascii=False)
        stamp_submission(job, fingerprint=fingerprint, client_request_id=str(body.get("client_request_id") or ""), provider="minimax", resume_data={"asset_id": aid, "body": body})
        db.add(job)
        updated_asset, _ = _atomic_asset_update(pid, aid, _mark_running, db)
        add_operation_log(
            db,
            project_id=pid,
            action="asset.voice.submit",
            status="running",
            message=f"提交音色样本生成：{aid}",
            detail={"asset_id": aid, "job_id": job_id},
        )
        db.commit()

    asyncio.create_task(_run_voice_design_generation_job(pid, aid, dict(body or {}), job_id))
    return {"job_id": job_id, "asset": updated_asset}


_ASSET_ID_PREFIX = {
    "character": "C",
    "location": "L",
    "prop": "P",
    "vehicle": "V",
    "sound": "V",
}


def _next_asset_id(assets: list[dict], asset_type: str) -> str:
    """按类型生成下一个不冲突的资产 id（C/L/P/V 前缀 + 全局唯一数字序号）。

    sound 和 vehicle 前缀都是 V，靠全局查重避免冲突。
    """
    prefix = _ASSET_ID_PREFIX.get(asset_type, "A")
    max_num = 0
    for a in assets:
        m = re.match(rf"^{re.escape(prefix)}(\d+)$", str(a.get("id", "")))
        if m:
            max_num = max(max_num, int(m.group(1)))
    num = max_num + 1
    existing = {str(a.get("id", "")) for a in assets}
    while f"{prefix}{num:02d}" in existing:
        num += 1
    return f"{prefix}{num:02d}"


@router.post("/api/projects/{pid}/assets")
def create_asset(pid: str, body: dict, db: Session = Depends(get_db)):
    """手动新建一个资产（角色/场景/道具/载具/音色）。"""
    asset_type = str(body.get("type", "")).strip()
    name = str(body.get("name", "")).strip()
    notes = str(body.get("notes", "")).strip()
    segment_ids = [str(s) for s in (body.get("segment_ids") or []) if str(s).strip()]
    if asset_type not in _ASSET_ID_PREFIX:
        raise HTTPException(400, "type 必须是 character/location/prop/vehicle/sound 之一")
    if not name:
        raise HTTPException(400, "请填写资产名称")

    lock = _get_project_write_lock(pid)
    with lock:
        doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if not doc:
            raise HTTPException(404, "episode 文档不存在")
        db.refresh(doc)
        data = json.loads(doc.data)
        assets = data.setdefault("assets", [])

        new_id = _next_asset_id(assets, asset_type)
        new_asset = {
            "id": new_id,
            "type": asset_type,
            "name": name,
            "name_edited": True,
            "status": "",
            "path": "",
            "notes": notes,
            "original_filename": "",
            "state_variant": False,
            "base_asset_id": "",
            "state_name": "",
            "state_changes": "",
            "generation_status": "",
            "generation_error": "",
            "renderJobId": "",
        }
        if asset_type == "sound":
            new_asset.update({
                "sound_kind": "voice",
                "character_asset_id": str(body.get("character_asset_id") or "").strip(),
                "voice_profile": str(body.get("voice_profile") or "").strip(),
                "sample_text": str(body.get("sample_text") or "").strip(),
            })
        assets.append(new_asset)

        # 可选关联分段：把新资产追加到对应 segment 的 asset_ids，画布 load 时自动连线
        if segment_ids:
            for seg in data.get("segments", []):
                if seg.get("segment_id") in segment_ids:
                    ids = list(seg.get("asset_ids") or [])
                    if new_id not in ids:
                        ids.append(new_id)
                    seg["asset_ids"] = ids

        wf = data.setdefault("workflow", {})
        wf.setdefault("approvals", {})["preproduction"] = False
        wf["phase"] = "preproduction_edit"
        doc.data = json.dumps(data, ensure_ascii=False)
        doc.version = doc.version + 1
        doc.updated_at = datetime.now().isoformat(timespec="seconds")
        add_operation_log(
            db,
            project_id=pid,
            action="asset.create",
            message=f"新建资产：{new_id} {name}",
            detail={"asset_id": new_id, "asset_type": asset_type, "segment_ids": segment_ids},
        )
        db.commit()
        return {"ok": True, "asset": new_asset, "assets": assets, "version": doc.version}


@router.post("/api/projects/{pid}/assets/{aid}/state")
def create_state_asset(pid: str, aid: str, body: dict, db: Session = Depends(get_db)):
    """从主资产创建一个状态资产，例如湿身、受伤、战损、雨夜场景。"""
    state_name = str(body.get("state_name", "")).strip()
    state_changes = str(body.get("state_changes", "")).strip()
    custom_name = str(body.get("name", "")).strip()
    if not state_name:
        raise HTTPException(400, "请填写状态名称")
    if not state_changes:
        raise HTTPException(400, "请填写状态变化")

    lock = _get_project_write_lock(pid)
    with lock:
        doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if not doc:
            raise HTTPException(404, "episode 文档不存在")
        db.refresh(doc)
        data = json.loads(doc.data)
        assets = data.setdefault("assets", [])
        base = next((a for a in assets if a.get("id") == aid), None)
        if not base:
            raise HTTPException(404, f"主资产 {aid} 不存在")
        if False and base.get("base_asset_id"):
            raise HTTPException(400, "不能从状态资产继续派生状态；请选择主资产")
        if base.get("type") == "sound":
            raise HTTPException(400, "声音资产不支持新增状态；请直接重新生成或上传新的音色样本")

        index = 1
        existing_ids = {str(a.get("id", "")) for a in assets}
        new_id = f"{aid}_state{index:02d}"
        while new_id in existing_ids:
            index += 1
            new_id = f"{aid}_state{index:02d}"

        state_text = f"{state_name} {state_changes}"
        is_transformation = bool(re.search(r"变身|变形|巨大化|巨化|缩小|微缩|迷你|兽形|机甲形态|完全体|终极形态|合体", state_text))
        new_asset = {
            "id": new_id,
            "type": base.get("type", "prop"),
            "name": custom_name or f"{base.get('name', aid)} {state_name}",
            "name_edited": bool(custom_name),
            "status": "",
            "path": "",
            "notes": (
                f"同一身份的变身形态，保留核心辨识锚点，轮廓、结构与体量按当前状态单独确认：{state_changes}"
                if is_transformation else
                f"同一身份、比例、基础结构或场地几何，只改变当前状态：{state_changes}"
            ),
            "original_filename": "",
            "state_variant": True,
            "base_asset_id": aid,
            "state_name": state_name,
            "state_changes": state_changes,
            "state_kind": "transformation" if is_transformation else "appearance",
            "scale_mode": "unknown" if is_transformation else "inherit",
            "canonical_height_m": None,
            "scale_evidence": state_changes if is_transformation else "",
            "scale_confidence": "low" if is_transformation else "high",
            "scale_requires_confirmation": is_transformation,
        }
        insert_at = assets.index(base) + 1
        assets.insert(insert_at, new_asset)

        wf = data.setdefault("workflow", {})
        wf.setdefault("approvals", {})["preproduction"] = False
        wf["phase"] = "preproduction_edit"
        doc.data = json.dumps(data, ensure_ascii=False)
        doc.version = doc.version + 1
        doc.updated_at = datetime.now().isoformat(timespec="seconds")
        add_operation_log(
            db,
            project_id=pid,
            action="asset.state.create",
            message=f"新增状态资产：{new_id}",
            detail={"asset_id": new_id, "base_asset_id": aid, "state_name": state_name},
        )
        db.commit()
        return {"ok": True, "asset": new_asset, "assets": assets, "version": doc.version}


@router.post("/api/projects/{pid}/assets/{aid}/generate-job")
async def generate_asset_image_job(pid: str, aid: str, body: dict | None = None, db: Session = Depends(get_db)):
    """提交资产图片生成后台任务。

    中文说明：旧接口是同步等待生图完成，用户切页面时前端反馈容易丢。
    这里先把 renderJobId 写进资产数据，再交给后台继续跑，页面回来也能恢复“生成中”。
    """
    body = dict(body or {})
    fingerprint = request_fingerprint({"target": aid, "kind": "asset_image_generate", "body": body})
    def _mark_running(asset_latest: dict) -> None:
        asset_latest.update({
            "generation_status": "generating",
            "generation_error": "",
            "renderJobId": job_id,
            "provider_task_id": "",
            "generation_started_at": datetime.now().isoformat(timespec="seconds"),
        })

    with _get_project_write_lock(pid):
        data, _ = _get_episode_data(pid, db)
        asset = _find_asset(data, aid)
        if not asset:
            raise HTTPException(404, "资产编号不存在")
        if asset.get("type") == "sound":
            raise HTTPException(400, "角色音色资产不走图片生成；请使用音色编辑或上传音频样本")
        existing_id = str(asset.get("renderJobId") or "")
        existing = db.query(Job).filter_by(id=existing_id).first() if existing_id else None
        existing = existing if existing and existing.status in ACTIVE_STATUSES else find_active_target(
            db, pid, "asset_image_generate", "asset_id", aid
        )
        reuse = _reuse_or_block_asset_submission(existing, fingerprint, "资产图片")
        if reuse:
            return {**reuse, "asset": asset}

        job_id = f"job_{secrets.token_hex(6)}"
        job = Job(id=job_id, project_id=pid, kind="asset_image_generate", status="running")
        job.result = json.dumps({
            "stage": "submitting",
            "asset_id": aid,
            "asset_name": asset.get("name", aid),
        }, ensure_ascii=False)
        stamp_submission(job, fingerprint=fingerprint, client_request_id=str(body.get("client_request_id") or ""), provider="runninghub", resume_data={"asset_id": aid, "body": body})
        db.add(job)
        updated_asset, _ = _atomic_asset_update(pid, aid, _mark_running, db)
        add_operation_log(
            db,
            project_id=pid,
            action="asset.image.submit",
            status="running",
            message=f"提交资产图片生成：{aid}",
            detail={"asset_id": aid, "job_id": job_id},
        )
        db.commit()

    asyncio.create_task(_run_asset_image_generation_job(pid, aid, dict(body or {}), job_id))
    return {"job_id": job_id, "asset": updated_asset}


@router.post("/api/projects/{pid}/assets/{aid}/rewrite-prompt-by-style")
@durable_sync_receipt("asset_prompt_rewrite_style")
async def rewrite_asset_prompt_by_style(pid: str, aid: str, body: dict | None = None, db: Session = Depends(get_db)):
    """按项目当前资产风格 Skill 改写单个资产提示词，不生成图片也不重做资产设计。"""
    data, _ = _get_episode_data(pid, db)
    asset = _find_asset(data, aid)
    if not asset:
        raise HTTPException(404, "资产编号不存在")
    if asset.get("type") == "sound":
        raise HTTPException(400, "声音资产没有图片提示词")

    from ..routers.settings import load_asset_style_skill
    from ..services.ai_clients import llm_client

    from ..routers.global_visual_direction import effective_asset_style_skill_id, published_visual_direction
    global_visual = published_visual_direction(db, pid)
    project_visual_style = get_project_visual_style(db, pid)
    style_id = effective_asset_style_skill_id(db, pid, str(data.get("asset_style_skill_id") or ""))
    style_skill = load_asset_style_skill(style_id)
    global_prompt = "\n".join(
        str(item.get("prompt") or "").strip()
        for item in (global_visual or {}).get("cards", [])[:3]
        if item.get("prompt")
    )
    current_prompt = str(asset.get("gen_prompt") or "").strip()
    asset_type = {"character": "角色", "location": "场景", "prop": "道具", "vehicle": "载具"}.get(asset.get("type"), "资产")
    story_context = _asset_story_context(data, aid)
    director_overview, _ = _confirmed_director_overview(data)
    prompt = f"""资产类型：{asset_type}
资产名称：{asset.get("name", aid)}
资产设定：{asset.get("notes", "")}
相关剧情上下文（只用于理解身份和用途，不得重新设计）：
{story_context or "无"}

已确认的导演总阐述（只提取与资产身份、受众、表演定位和美术执行有关的约束，不得把镜头调度画进资产板）：
{director_overview or "暂无已确认总导演阐述；不得使用未确认草稿"}

当前提示词：
{current_prompt or "无；请根据资产设定补全一条可生成的资产提示词"}

当前项目的资产风格 Skill（只控制风格，不改构图）：
{style_skill}

项目视觉风格（用户的项目级创作要求；与通用默认模板冲突时以此为准）：
{project_visual_style or "未填写"}

已发布的全局视觉定调（如有，优先级高于通用模板）：
{global_prompt or "暂无；沿用兼容模式"}

{ASSET_DESIGN_METHOD}
"""
    instruction = """你是资产提示词编辑器。只输出一条可直接生图的中文提示词，不要解释。
任务是按项目视觉风格、项目资产风格 Skill 和已发布的全局视觉定调共同改写当前提示词；项目视觉风格优先于通用默认模板，已发布母版是其具体执行版本。绝不是重新分析剧本或重新设计资产。
必须保留当前资产的身份、名称、服装/材质、道具、状态、场景信息，以及所有既有构图、视图数量、左右版式和镜头要求；尤其角色“左侧大头、右侧三视图”等原有版式不得变动。
只补充或替换风格相关表述，例如角色年龄感、材质渲染、光线、背景质感、整体视觉语言和禁止项。相关剧情上下文只可用于校验身份与用途，不能新增剧情元素或重写设计。"""
    try:
        rewritten = (await llm_client.chat([
            {"role": "system", "content": instruction},
            {"role": "user", "content": prompt},
        ], max_tokens=1100)).strip()
    except Exception as exc:
        raise HTTPException(500, f"提示词改写失败: {exc}")
    if not rewritten:
        raise HTTPException(500, "提示词改写失败：模型未返回内容")
    # Skill 必须作为可见、可编辑的第一段，而非仅隐含在模型改写结果或附在末尾。
    rewritten = _prepend_asset_style_skill(rewritten, style_skill)
    if project_visual_style and project_visual_style not in rewritten:
        rewritten = f"{rewritten.strip()}\n\n【项目视觉风格】\n{project_visual_style}"
    return {
        "prompt": rewritten,
        "asset_id": aid,
        "style_skill_id": style_id,
        "director_overview_used": bool(director_overview),
        "method_version": ASSET_DESIGN_METHOD_VERSION,
    }


@router.post("/api/projects/{pid}/assets/{aid}/rewrite-prompt-by-feedback")
@durable_sync_receipt("asset_prompt_rewrite_feedback")
async def rewrite_asset_prompt_by_feedback(pid: str, aid: str, body: dict, db: Session = Depends(get_db)):
    """按客户意见改写单个图片资产的当前提示词；不生成、不覆盖任何版本。"""
    feedback = str(body.get("feedback") or "").strip()
    submitted_prompt = str(body.get("prompt") or "").strip()
    if not feedback:
        raise HTTPException(400, "请填写客户意见")

    data, _ = _get_episode_data(pid, db)
    asset = _find_asset(data, aid)
    if not asset:
        raise HTTPException(404, "资产编号不存在")
    if asset.get("type") == "sound":
        raise HTTPException(400, "声音资产没有图片提示词")

    from ..services.ai_clients import llm_client
    from ..routers.global_visual_direction import effective_asset_style_skill_id, published_visual_direction

    global_visual = published_visual_direction(db, pid)
    project_visual_style = get_project_visual_style(db, pid)
    global_prompt = "\n".join(
        str(item.get("prompt") or "").strip()
        for item in (global_visual or {}).get("cards", [])[:3]
        if item.get("prompt")
    )
    current_prompt = submitted_prompt or str(asset.get("gen_prompt") or "").strip()
    asset_type = {"character": "角色", "location": "场景", "prop": "道具", "vehicle": "载具"}.get(asset.get("type"), "资产")
    instruction = """你是动画电影资产提示词编辑器。只输出一条可直接生图的中文提示词，不要解释、标题或项目符号。
根据客户意见修改当前资产提示词，只改客户明确要求的可见设计方向。必须保留资产身份、名称、用途、既有状态关系、构图版式、视图数量、左右布局及无文字/无品牌等安全限制；不得新增人物、剧情、地点或未确认资产。已发布全局视觉定调和项目视觉风格是硬约束，不得破坏全片统一性。"""
    context = f"""资产类型：{asset_type}
资产名称：{asset.get("name", aid)}
资产设定：{asset.get("notes", "")}

当前提示词：
{current_prompt or "无；请依据资产设定和客户意见补全"}

客户意见：
{feedback}

项目视觉风格：
{project_visual_style or "未填写"}

已发布全局视觉定调：
{global_prompt or "暂无；沿用当前提示词的视觉语言"}
"""
    try:
        rewritten = (await llm_client.chat([
            {"role": "system", "content": instruction},
            {"role": "user", "content": context},
        ], max_tokens=1100)).strip()
    except Exception as exc:
        raise HTTPException(500, f"按客户意见改写失败: {exc}")
    if not rewritten:
        raise HTTPException(500, "按客户意见改写失败：模型未返回内容")

    # 改写结果是下一次生成的输入，不能只返回给前端内存；否则批量生成会重新
    # 起草一份旧方向的提示词，刷新或切页后也会丢失本次修改。
    def _save_rewritten_prompt(asset_latest: dict) -> None:
        asset_latest["gen_prompt"] = rewritten

    updated_asset, _ = _atomic_asset_update(pid, aid, _save_rewritten_prompt, db)

    add_operation_log(
        db,
        project_id=pid,
        action="asset.prompt.rewrite_feedback",
        message=f"按客户意见改写资产提示词：{aid}",
        detail={"asset_id": aid, "feedback_chars": len(feedback)},
    )
    db.commit()
    return {"prompt": rewritten, "asset_id": aid, "feedback": feedback, "asset": updated_asset}


@router.post("/api/projects/{pid}/assets/{aid}/generate")
async def generate_asset_image(pid: str, aid: str, body: dict | None = None, db: Session = Depends(get_db)):
    """兼容旧同步接口。

    平行状态从主资产母图独立派生；明确的累积状态只读取直接父状态；
    并允许病号服、泳衣、校服、睡衣、制服、战斗服、防护服等状态服装变化；
    儿童或青少年下水状态仍会被安全改写为保守运动训练服。
    """
    return await _generate_asset_image_now(pid, aid, body or {}, db)


async def _generate_asset_image_now(pid: str, aid: str, body: dict, db: Session, job_id: str = ""):
    """AI 生成资产概念图 — LLM 写提示词 + Runninghub 文生图。

    可选 body.prompt：用户手动编辑后的提示词，传入后跳过 LLM 直发 Runninghub。
    """
    existing_task_id = str(body.get("existing_task_id") or "")
    data, doc = _get_episode_data(pid, db)
    asset = _find_asset(data, aid)
    if not asset:
        raise HTTPException(404, "资产编号不存在")

    from ..services.ai_clients import llm_client, image_gen_client

    asset_type = asset.get("type", "prop")
    if asset_type == "sound":
        raise HTTPException(400, "角色音色资产不走图片生成；请上传音频样本，后续可接入配音/音色模型")
    type_cn = {"character": "角色", "location": "场景", "prop": "道具", "vehicle": "载具"}.get(asset_type, "资产")
    asset_name = asset.get("name", aid)
    asset_notes = asset.get("source_notes") or asset.get("notes", "")
    base_asset = _find_asset(data, str(asset.get("base_asset_id", ""))) if asset.get("base_asset_id") else None
    is_state_variant = bool(asset.get("state_variant") or asset.get("base_asset_id"))
    is_transformation_state = is_state_variant and str(asset.get("state_kind") or "").lower() == "transformation"
    is_cumulative_variant = bool(base_asset and base_asset.get("base_asset_id"))
    parent_state_text = " ".join([
        str((base_asset or {}).get("name", "")),
        str((base_asset or {}).get("notes", "")),
        str((base_asset or {}).get("state_name", "")),
        str((base_asset or {}).get("state_changes", "")),
    ]).lower()
    preserve_parent_helmet = is_cumulative_variant and any(
        token in parent_state_text for token in ("头盔", "面罩", "helmet", "visor")
    )
    character_uses_robot_layout = asset_type == "character" and _is_mechanical_or_nonhuman_character(base_asset or asset)
    character_is_vehicle = asset_type == "character" and _is_vehicle_character(base_asset or asset)
    state_name = str(asset.get("state_name", "")).strip()
    state_changes = str(asset.get("state_changes", "")).strip()

    custom_prompt = (body.get("prompt") or "").strip()
    print(f"[资产生成] {aid} body.prompt={custom_prompt[:60]!r}", flush=True)
    # 每个项目可选择一套资产风格 Skill；旧项目没有保存选择时回退截图反推的默认风格。
    from ..routers.settings import load_asset_style_skill
    from ..routers.global_visual_direction import effective_asset_style_skill_id, published_visual_direction
    published_global_visual = published_visual_direction(db, pid)
    project_visual_style = get_project_visual_style(db, pid)
    asset_style_skill_id = effective_asset_style_skill_id(db, pid, str(data.get("asset_style_skill_id") or ""))
    asset_style_skill = load_asset_style_skill(asset_style_skill_id)
    confirmed_director_overview, _director_overview_hash = _confirmed_director_overview(data)
    director_overview = _asset_director_constraints(confirmed_director_overview)

    if custom_prompt:
        # 用户手动编辑了提示词 → 跳过 LLM，直发 Runninghub
        image_prompt = custom_prompt
    else:
        # 加载视觉风格设置
        from ..routers.settings import _load_from_file
        saved_settings = _load_from_file()
        # The canonical project style outranks the legacy built-in asset preset.
        # In particular, never feed a 3D-only default into a project explicitly
        # declared as 2D; contradictory prompt blocks make results nondeterministic.
        style = project_visual_style if _visual_style_prefers_2d(project_visual_style) else asset_style_skill

        # 按资产类型定制构图策略
        if is_state_variant:
            if asset_type == "character" and character_uses_robot_layout:
                type_layout = (
                    "机器人/非人角色状态派生参考图：沿用主资产固定版式，左侧为头部/传感器/核心部件大特写，右侧为完整前视、侧视、背视三视图。"
                    "不要抹头，不要灰色占位圆，不要空白占位符；所有视图都保留完整机械外壳和轮廓，只改变 state_changes 指定状态。"
                    "纯色中性棚拍背景，PBR 金属/玻璃/橡胶材质，电影级布光，真实三维体积。"
                )
            elif asset_type == "character":
                type_layout = (
                    "人类角色状态派生参考图：必须沿用主资产参考图的固定资产板版式，左侧大头肩正脸特写，右侧服装身体三视图。"
                    "背景必须是纯色中性棚拍背景，禁止放入剧情场景、雨夜场景、泵站、走廊或任何环境地标。"
                    "只改变 state_changes 指定的可见状态，锁定同一脸型、体型比例、服装基础结构和红色工具包等身份锚点。"
                    "右侧正面视图仍为无头身体参考（从脖子根部以下，不能出现第二张小正脸），但必须完整保留双臂、双手、双腿、双脚；"
                    "侧面和背面视图必须保留完整正常人头（侧脸五官/后脑勺发型），且脖子以下双手双脚完整，不得截断手脚。"
                    "PBR 布料、湿润材质、真实皮肤和电影级棚拍光。"
                )
            else:
                type_layout = (
                    "状态派生参考图：必须沿用主资产参考图的版式、构图、身份、比例、基础结构、材质体系和场景几何；"
                    "只改变 state_changes 指定的可见状态。场景状态图仍保持同一地点几何，只改变天气、破坏、光线或污损。"
                    "不要重新设计角色、地点、道具或载具。必须保持高端 3D 动画电影质感、PBR 材质、真实体积和电影级布光。画面中不要有任何文字、标签或字幕。"
                )
        else:
            type_layout = {
                "character": (
                    (
                        "16:9 固定机器人/非人角色资产板，纯色浅灰或中性背景。左侧约 38% 画面是头部/传感器/核心部件大特写，材质和发光结构清晰。"
                        "右侧约 62% 画面是完整前视、侧视、背视三视图，三者等高、站姿中性、比例一致、脚底/履带底部对齐。"
                        "所有视图都必须保留完整机械头部/外壳轮廓，不要抹头，不要灰色占位圆，不要空白占位符。"
                        "PBR 金属、玻璃、橡胶材质，真实倒角、接触阴影、电影级棚拍光，清晰三维体积。绝对不要二维、赛璐璐、漫画、手绘插画或扁平卡通。"
                    )
                    if character_uses_robot_layout else
                    (
                        "16:9 固定人类角色资产板，纯色浅灰或中性背景。左侧约 38% 画面是一张超清头肩大特写，只出现一次正脸，五官、发型、表情基准清晰。"
                        "右侧约 62% 画面是角色三视图：正面、侧面、背面三者等高、站姿中性、比例一致、脚底对齐，三个视图都必须保留完整双臂、双手、双腿、双脚，不得截断、省略或以服装/身体挡住手脚。"
                        "正面视图：必须是无头身体参考，从脖子根部以下开始，头部区域留空或被干净裁掉，不能出现脸、眼睛、鼻子、嘴、头发，也不能出现第二张小正脸；但脖子以下的完整躯干、双臂、双手、双腿、双脚都必须画全。"
                        "侧面视图：必须是完整正常人体，保留完整人头（侧脸五官、耳朵、发型），脖子以下躯干、双臂、双手、双腿、双脚完整。"
                        "背面视图：必须是完整正常人体，保留完整人头（后脑勺、头发/发型），脖子以下躯干、双臂、双手、双腿、双脚完整。"
                        "统一柔和棚拍灯光、PBR 布料材质、真实皮肤次表面散射、清晰三维体积、电影动画角色质感，正交视图、无遮挡、无动作姿势、无背景故事场景。"
                        "绝对不要文字、标签、标题、编号或分隔说明；绝对不要二维、赛璐璐、漫画、手绘插画或扁平卡通。"
                    )
                ),
                "location": (
                    "故事场景资产图，必须是一张单一完整定场图，不要多视图、不要拼版、不要小缩略图、不要右侧 inset 图、不要分镜格。"
                    "必须根据剧本上下文设计具体地点：入口、出口、主要行动区、可躲藏/跌落/对峙的位置、前中后景地标、光源方向和运镜通道都要可读。"
                    "使用 3/4 角度定场全景或轻微俯视广角，展示完整空间结构和纵深；必须是高端 3D 动画电影场景，PBR 金属/混凝土/水面材质，体积光，全局光照，真实阴影和景深。"
                    "没有人物，除非剧本地点必须有固定雕像/机器等非角色物。环境细节必须服务故事事件和时代风格，不要通用漂亮场景。"
                    "画面中绝对不要文字、路牌文字、标签、水印或说明框；绝对不要二维插画、厚涂概念图、漫画线稿或扁平动画背景。"
                ),
                "prop": (
                    "固定道具资产板，纯色背景，三视图展示：正面、侧面、背面或打开/闭合状态；主体完整居中，材质、磨损、尺寸参照和关键可动结构清楚。"
                    "必须是高端 3D 动画电影道具，PBR 玻璃/金属/塑料材质，真实折射、反射、厚度和接触阴影。"
                    "如果道具在故事中会破损、发光或被携带，只画默认干净状态，状态变化另建状态资产。绝对不要文字、标签或说明线；不要二维图标、插画或平面设计。"
                ),
                "vehicle": (
                    "固定载具资产板，纯色背景，前侧 3/4 主视图加侧面和背面小视图；比例、轮廓、材质、驾驶舱/入口、功能部件清晰。"
                    "必须是高端 3D 动画电影载具，PBR 金属/玻璃/橡胶材质，真实体积、倒角、反射和接触阴影。"
                    "不要海报化速度线，不要驾驶员，不要场景背景。绝对不要文字、标签或说明线；不要二维插画、线稿或玩具塑料感。"
                ),
            }.get(asset_type, "前侧 3/4 视图,纯色背景,概念设计图风格,展示完整设计。")

        # 加载用户自定义的系统提示词模板
        default_system_prompt = _default_asset_prompt_system()
        system_template = saved_settings.get("asset_gen_system_prompt") or default_system_prompt
        if "ASSET_PROMPT_SYSTEM_V3" not in system_template:
            system_template = default_system_prompt

        type_layout = _adapt_layout_render_language(type_layout, project_visual_style)

        prompt_system = (
            system_template.format(style=style, type_layout=type_layout)
            + "\n\n"
            + ASSET_DESIGN_METHOD
        )
        story_context = _asset_story_context(data, aid)

        if is_state_variant:
            base_name = base_asset.get("name", asset.get("base_asset_id", "")) if base_asset else asset.get("base_asset_id", "")
            base_notes = base_asset.get("notes", "") if base_asset else ""
            base_context = _asset_story_context(data, str(asset.get("base_asset_id", "")))
            state_story_context = story_context or base_context or "无"
            if asset_type == "character":
                state_story_context = "仅用于理解状态来源；生成图必须是纯色棚拍资产板，不允许出现剧情场景。"
            if is_transformation_state:
                height = asset.get("canonical_height_m")
                scale_rule = (
                    f"变身后标准站立高度固定为 {float(height):g}m，不得继承父状态身高"
                    if str(asset.get("scale_mode") or "").lower() == "override" and height not in (None, "")
                    else "变身后体量尚未确认；资产图只建立形态身份，不得在图中伪造具体米制尺寸"
                )
                state_reference_rule = (
                    "参考图只锁定同一身份的脸部/核心徽记、主配色和关键机械记忆点；"
                    "允许严格按照 state_changes 改变整体剪影、骨架结构、肢体比例、装备和体量。"
                    f"{scale_rule}。"
                )
            elif is_cumulative_variant:
                state_reference_rule = (
                    "参考图是本状态的直接父状态，必须完整保留父状态已经确定的身份、脸型、体型比例、结构、"
                    "服装、头盔、装备和材质；本次只增加 state_changes 指定的新变化。不得退回最初母体，也不得重新设计。"
                )
            else:
                state_reference_rule = (
                    "参考图是主资产母图，只用于锁定基础身份、脸型、体型比例、结构或场景几何；"
                    "本次只增加 state_changes 指定的新变化，不使用无关状态变体作为参考。"
                )
            state_edit_rule = (
                "这是体量或结构会变化的变身形态：允许按已确认状态改变身高、体型比例、骨架和结构；不得换成无关身份，必须保留核心辨识锚点。"
                if is_transformation_state else
                "不要换脸、不要改变身高体型比例、不要改变角色核心辨识特征、不要换地点结构或重新设计。"
            )
            prompt_user = f"""资产类型: {type_cn}状态资产
状态资产名称: {asset_name}
基础资产: {asset.get("base_asset_id", "")} {base_name}
基础资产描述: {base_notes}
状态名称: {state_name or asset_name}
状态变化: {state_changes or asset_notes}
补充描述: {asset_notes}
故事上下文:
{state_story_context}
已确认的导演总阐述（只用于锁定受众、人物定位、美术和材质气质，不得改变父级身份与版式）:
{director_overview or "暂无已确认总导演阐述；不得使用未确认草稿"}
视觉风格: {style}

请写一条中文 image-to-image prompt。必须明确：{state_reference_rule}允许改变当前状态需要的服装或装备，例如病号服、泳衣/下水训练服、校服、睡衣、制服、战斗服、礼服、防护服、职业装；但如果角色可能是儿童或青少年，泳池/游泳/下水状态必须写成保守运动训练服或下水训练服，只描述湿发、衣物水痕、发梢水滴，不强调皮肤、裸露、身体曲线或性感。{state_edit_rule}"""
        else:
            memory_hook = ""
            if asset_type == "character":
                memory_hook = (
                    "\n\n角色记忆点设计法则（必须遵守，记忆点必须从故事人设推导，禁止凭空加装饰）：\n"
                    "- 从人设推导：先看该角色在故事里的身份、职业、性格、爱好、习惯，把其中最鲜明的一点转成一个「看得见」的记忆点。\n"
                    "  例如：房东/管家→腰间一大串钥匙；游戏宅→随身游戏耳机/掌机；急性子粗心→两只袜子颜色不一样、衣领没翻好。\n"
                    "- 职业/爱好道具优先：工具、乐器、厨具、医疗包、随身物等职业或爱好道具，优先做成固定随身锚点，并在三视图里体现。\n"
                    "- 强剪影：记忆点要能形成「从纯黑剪影一眼认出」的轮廓（夸张发型、独特衣形、标志配饰/道具的轮廓）。\n"
                    "- 单一锚点：全角色只保留 1 个最抢眼的记忆点，不要堆砌多个互相竞争的细节。\n"
                    "- 形状语言：用几何形状传达性格——圆润曲线=亲和温和、锐角直线=精干危险强势、矩形=稳重可靠。\n"
                    "- 夸张比例：适当夸张某个身体/服饰比例（肩宽、袖口、发量、鞋型、身高体型），打破标准身材的无聊感。\n"
                    "- 标志色：给角色一个贯穿识别色（主色 + 1 个对比点缀色），配色不要平均用力。\n"
                    "- 保持简单：记忆点要「简单到能凭记忆画出来」，不要复杂花纹、不要大量装饰堆叠。\n"
                )
            elif asset_type == "location":
                memory_hook = (
                    "\n\n场景服务故事法则（必须遵守，场景要能读出一个具体的人，禁止通用漂亮场景）：\n"
                    "- 先确定「谁住在这里 / 谁在这里活动」，场景细节必须符合这个人的身份、职业、性格、爱好。\n"
                    "  例如：游戏宅的房间→主机+手柄、屏幕、手办/游戏海报周边、零食饮料；房东→玄关挂满钥匙、信箱、账本。\n"
                    "- 每个场景至少 1 处「人物生活痕迹」锚点（桌上没收拾的东西、墙上贴的爱好、随手放的职业工具），让人一眼看出主人是谁。\n"
                    "- 环境细节服务故事事件和时代风格，不要为了好看堆砌无意义元素。\n"
                )
            prompt_user = f"""资产类型: {type_cn}
资产名称: {asset_name}
描述: {asset_notes}
故事上下文:
{story_context or "无"}
已确认的导演总阐述（只用于锁定叙事功能、受众、人物定位和美术气质，不得把镜头调度或剧情动作画进资产板）:
{director_overview or "暂无已确认总导演阐述；不得使用未确认草稿"}
视觉风格: {style}
{memory_hook}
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

    # 保存用户/LLM 的核心提示词（不含固定硬约束），下次编辑时展示这个，而不是带固定规则的长文本
    # 手动提示词也必须继承项目选中的风格，并以第一段优先约束生成。
    effective_style_skill = project_visual_style if _visual_style_prefers_2d(project_visual_style) else asset_style_skill
    image_prompt = _prepend_asset_style_skill(image_prompt, effective_style_skill)
    # Identity and the user's project style must be the first block seen by the image
    # model. Built-in style skills are reusable suggestions and may never turn a human
    # into a robot or force a 2D project back to the legacy 3D default.
    image_prompt = f"{_asset_identity_lock(asset, project_visual_style)}\n\n{image_prompt}".strip()
    if director_overview:
        image_prompt = (
            f"{image_prompt.strip()}\n\n"
            "【已确认导演资产约束（已自动裁除拍摄与剧情调度）】仅继承下列受众、资产身份、角色定位、"
            "材质和美术气质要求；不得补画其中提及的地点、动作、事件或镜头，不得把资产板变成分镜/海报/剧情拼贴。\n"
            f"{director_overview}"
        )
    prompt_core = image_prompt.strip()
    image_prompt = _soften_image_safety_terms(image_prompt)
    fixed_negative_rules = (
        "\n\n固定硬约束：画面绝对无文字、无标签、无标题、无编号、无水印、无签名、无UI、无标尺、无箭头、无说明线、无注释框。"
        "保持资产参考板版式稳定，构图干净，主体完整清晰，背景不抢戏。"
        "视觉必须是高端 3D 动画电影质感，PBR 材质，真实三维体积，电影级灯光，全局光照，真实阴影；"
        "禁止二维、赛璐璐、漫画、手绘、厚涂插画、水彩、油画、平面卡通、Q版、低多边形玩具感。"
    )
    if _visual_style_prefers_2d(project_visual_style):
        fixed_negative_rules = (
            "\n\n固定硬约束：画面绝对无文字、无标签、无标题、无编号、无水印、无签名、无UI、无标尺、无箭头、无说明线、无注释框。"
            "保持资产参考板版式稳定，构图干净，主体完整清晰，背景不抢戏。"
            "视觉必须服从项目指定的二维动画风格：清晰轮廓、稳定色块、统一造型语言与可制作的细节层级；"
            "禁止照片写实、真人摄影感、默认PBR三维写实、塑料玩具感以及擅自改成机器人或机甲。"
        )
    elif _visual_style_prefers_live_action(project_visual_style):
        fixed_negative_rules = (
            "\n\n固定硬约束：画面绝对无文字、无标签、无标题、无编号、无水印、无签名、无UI、无标尺、无箭头、无说明线、无注释框。"
            "保持资产参考板版式、画幅、镜位、视图数量、排列顺序和主体位置稳定，构图干净，主体完整清晰，背景不抢戏。"
            "视觉必须是电影级真人实拍或真实实体摄影质感：自然皮肤与毛发、真实服装和道具材质、有动机的摄影棚光、可信曝光与阴影；"
            "禁止三维动画、CG 渲染感、卡通、二次元、赛璐璐、漫画、黏土、公仔、低多边形、塑料玩具感和过度磨皮。"
        )
    if asset_type == "character":
        if character_uses_robot_layout and "机器人角色版式硬约束" not in image_prompt:
            image_prompt = (
                f"{image_prompt.strip()}\n\n"
                "机器人角色版式硬约束：左侧是头部/传感器/核心部件大特写；右侧是完整前视、侧视、背视三视图。"
                "所有视图都保留完整机械外壳，不得抹头，不得出现灰色占位圆、空白头部占位符或缺失头部。"
            )
        elif "右侧正面身体必须无头" not in image_prompt:
            image_prompt = (
                f"{image_prompt.strip()}\n\n"
                "角色版式硬约束：左侧只允许一张大头肩正脸特写；右侧正面身体必须无头，只显示脖子根部以下的完整躯干、双臂、双手、双腿、双脚，"
                "不得出现第二张小正脸、不得出现正面小头、不得出现正面头发或五官；"
                "侧面视图和背面视图必须保留完整正常人头（侧脸五官/后脑勺发型），脖子以下躯干、双手、双脚完整，不得截断手脚。"
            )
        if is_state_variant and "角色状态背景硬约束" not in image_prompt:
            image_prompt = (
                f"{image_prompt.strip()}\n\n"
                "角色状态背景硬约束：必须使用纯色中性棚拍背景，禁止出现剧情场景、建筑、雨夜环境、泵站、楼梯、护栏、井口或控制台。"
            )
        if is_state_variant and not is_cumulative_variant and "母图派生硬约束" not in image_prompt:
            mother_rule = (
                "母图派生硬约束：本变身状态只能以主资产母图锁定同一身份的核心徽记、主配色、脸部或机械记忆点；"
                "允许按 state_changes 和已确认体量重构剪影、骨架、肢体比例与机械结构，不得变成无关角色。"
                if is_transformation_state else
                "母图派生硬约束：本状态图只能以主资产母图为参考分叉生成，锁定同一脸型、五官、发际线、体型比例、骨架和核心辨识特征；"
                "不得使用任何其他状态变体作为参考，不得连续多代图生图，不得让清晰度、脸型或比例随状态累积漂移。"
            )
            image_prompt = (
                f"{image_prompt.strip()}\n\n"
                f"{mother_rule}"
            )
        if is_state_variant and "状态安全硬约束" not in image_prompt:
            image_prompt = (
                f"{image_prompt.strip()}\n\n"
                "状态安全硬约束：如果状态来自受伤、划伤或战损，只表现为服装袖口破损、表面污渍、轻微红色擦痕和疲惫姿态；"
                "禁止红色液体、明显创面、医疗创伤细节、暴力过程或疼痛特写。"
            )
        if character_is_vehicle and "载具角色无人硬约束" not in image_prompt:
            image_prompt = (
                f"{image_prompt.strip()}\n\n"
                "载具角色无人硬约束：该角色虽然具有意识、情绪和对白，但视觉本体始终是纯载具，不是人类、骑手、可穿戴盔甲或人形机甲。"
                "画面所有视图只能出现同一辆载具及其自身机械零部件；禁止出现人物、人体、人脸、人眼、头发、人形身体、"
                "人形装甲、无头人体、骑手、驾驶员、操作者、手或手臂。所谓前脸仅指车头造型，所谓性格和表情只能通过车灯、车身姿态与机械结构表现。"
            )
    if asset_type == "location" and "场景单图硬约束" not in image_prompt:
        image_prompt = (
            f"{image_prompt.strip()}\n\n"
            "场景单图硬约束：只生成一张完整的 16:9 定场全景图，禁止多视图、禁止拼版、禁止右侧小图条、禁止 inset 缩略图、禁止分镜格、禁止示意图面板。"
        )
    if asset_type == "prop" and "道具无人硬约束" not in image_prompt:
        image_prompt = (
            f"{image_prompt.strip()}\n\n"
            "道具无人硬约束：画面只能出现道具本体、道具自身的可拆卸部件，以及用于尺寸对比的无生命纯灰几何块。"
            "禁止出现人物、角色、人体、人形剪影、人形模型、人体模特、手、手臂、脸、服装、驾驶员或操作者；"
            "禁止使用任何比例参照物；不得出现纯灰立方体、长方体、圆柱体、比例尺、尺寸标记或其他占位几何体。"
            "即使剧本描述角色手持、穿戴或操作该道具，也绝对不得把角色或任何身体部位画入资产图。"
        )
    if "固定硬约束" not in image_prompt:
        image_prompt = f"{image_prompt.strip()}{fixed_negative_rules}"

    # 全局视觉定调只读取显式发布的冻结快照；候选图和未发布改动不会影响资产。
    from ..routers.global_visual_direction import published_visual_direction
    global_visual = published_visual_direction(db, pid)
    if global_visual:
        global_cards = global_visual.get("cards", [])
        global_prompts = [str(item.get("prompt") or "").strip() for item in global_cards if item.get("prompt")]
        visual_bible = global_visual.get("visual_bible") if isinstance(global_visual.get("visual_bible"), dict) else {}
        if global_prompts or visual_bible:
            image_prompt = (
                f"{image_prompt.strip()}\n\n"
                "【已发布的全局视觉母版约束】以下内容只统一画风、材质、色彩与摄影气质，"
                "不得改变本资产身份、结构、服装、状态与既定版式：\n"
                + (f"视觉圣经：{json.dumps(visual_bible, ensure_ascii=False)}\n" if visual_bible else "")
                + "\n".join(f"- {text}" for text in global_prompts[:3])
            )

    if project_visual_style:
        image_prompt = (
            f"{image_prompt.strip()}\n\n"
            "【项目视觉风格】这是用户明确的项目级创作要求；若与通用默认风格措辞冲突，"
            "以本要求为准。已发布的全局视觉母版是它的具体执行版本，仍须保持一致。\n"
            f"{project_visual_style}"
        )

    reference_images: list[str] = []
    # 普通主资产按类型读取定调图；状态派生仍严格只读直属母资产。
    if global_visual and not is_state_variant:
        from ..routers.ai import _asset_to_data_uri
        for visual in _global_visual_reference_cards(global_visual, asset_type):
            uri = _asset_to_data_uri(pid, {"path": visual.get("image_path", "")})
            if uri:
                reference_images.append(uri)
    if is_state_variant:
        if not base_asset:
            raise HTTPException(400, f"状态资产 {aid} 缺少有效 base_asset_id，无法从主资产派生")
        if base_asset.get("status") != "ready" or not base_asset.get("path"):
            raise HTTPException(400, f"请先为主资产 {base_asset.get('id')} 生成或上传图片，再生成状态资产 {aid}")
        ref_uri = _asset_reference_uri(pid, base_asset)
        if not ref_uri:
            raise HTTPException(400, f"无法读取主资产 {base_asset.get('id')} 的参考图")
        reference_images.append(ref_uri)
        print(
            f"[asset generation] {aid} direct_reference={base_asset.get('id')} "
            f"cumulative={is_cumulative_variant} reference_count=1",
            flush=True,
        )
        if is_cumulative_variant:
            image_prompt = (
                f"{image_prompt.strip()}\n\n"
                "累积状态继承规则：唯一参考图是必须直接继承的上一状态，须完整保留其服装、装备、材质和造型。"
                "身份母卡不得作为第二张图片输入，只能通过文字描述辅助校准身份。"
                "本次只叠加当前 state_changes，不得退回母卡服装，也不得重新设计上一状态。"
            )
        if preserve_parent_helmet:
            image_prompt = (
                f"{image_prompt.strip()}\n\n"
                "头盔继承硬约束：直接父级参考图包含完整头盔和面罩，因此本图所有视图都必须佩戴同一款完整头盔与面罩，"
                "包括左侧大特写、正面、侧面和背面；禁止摘下头盔，禁止露出头发、头顶、额头或完整面部，禁止把头盔改成护目镜。"
                "香蕉皮必须挂在头盔外壳顶部，污损与水渍叠加在竞赛服和头盔表面。"
            )

    submitted_task_id = ""

    def _record_runninghub_task(task_id: str) -> None:
        """任务一提交即落库；进程重启后仍可让用户核查外部任务。"""
        nonlocal submitted_task_id
        if not task_id:
            return
        submitted_task_id = task_id

        def _apply_submitted(asset_latest: dict) -> None:
            if not job_id or asset_latest.get("renderJobId") == job_id:
                asset_latest["provider_task_id"] = task_id

        _atomic_asset_update(pid, aid, _apply_submitted, db)
        if job_id:
            job_latest = db.query(Job).filter_by(id=job_id).first()
            if job_latest:
                # 单资产任务可直接用于重启后的供应商续查；批量任务的明细仍保留在
                # 对应资产 provider_task_id，避免一个字段错误覆盖多个子任务。
                if job_latest.kind == "asset_image_generate":
                    job_latest.runninghub_task_id = task_id
                try:
                    job_result = json.loads(job_latest.result or "{}")
                except (TypeError, json.JSONDecodeError):
                    job_result = {}
                job_result["provider_task_id"] = task_id
                job_latest.result = json.dumps(job_result, ensure_ascii=False)
        db.commit()

    # 提交生图任务。状态资产走图生图，确保只从主资产演变，不重新设计。
    for submit_attempt in range(2):
        try:
            if reference_images:
                result = await image_gen_client.generate_image_to_image(
                    prompt=image_prompt,
                    image_urls=reference_images,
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
            break
        except Exception as e:
            detail = str(e or "")
            safe_to_retry = (
                not existing_task_id
                and not submitted_task_id
                and any(token in detail.lower() for token in ("connecterror", "无法建立连接"))
            )
            if submit_attempt == 0 and safe_to_retry:
                await asyncio.sleep(2)
                continue
            raise HTTPException(500, f"图片生成失败: {e}")

    if result.get("status") != "SUCCESS":
        reason = (
            result.get("failedReason")
            or result.get("errorMessage")
            or result.get("errorMsg")
            or result.get("message")
            or f"状态={result.get('status')}"
        )
        raise HTTPException(500, f"图片生成失败: {reason}")

    if job_id:
        job_state = db.query(Job).filter_by(id=job_id).first()
        if job_state and job_state.status == "canceled":
            raise HTTPException(409, "任务已取消，外部生成结果未写入项目")

    # 下载图片 → 保存
    urls = [r.get("url") for r in result.get("results", []) if r.get("url")]
    if not urls:
        raise HTTPException(500, "Runninghub 返回结果中未找到图片 URL")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    # 生成图必须保留独立版本文件，避免覆盖旧图后 URL 不变造成画布缓存错图。
    target, relative = asset_disk_path(
        pid,
        asset,
        f"{asset_name}_{ts}.png",
        version=f"{ts}-{job_id[-8:] if job_id else secrets.token_hex(4)}",
    )

    # 通过存储后端下载并保存（本地/云）
    from ..services.storage_backend import get_storage
    storage = get_storage()
    last_download_error: Exception | None = None
    for attempt in range(3):
        try:
            image_url = await storage.save_from_url(pid, relative, urls[0])
            break
        except httpx.HTTPError as exc:
            last_download_error = exc
            if attempt == 2:
                raise HTTPException(502, f"生成图已返回但下载保存失败：{type(exc).__name__}") from exc
            await asyncio.sleep(2 * (attempt + 1))
    else:  # pragma: no cover
        raise HTTPException(502, "生成图已返回但下载保存失败") from last_download_error

    # ── 图生成后，读图生成详细视觉描述写回 notes（仅主资产，状态资产保留状态说明）──
    detailed_note = ""
    if not is_state_variant:
        try:
            img_bytes = target.read_bytes() if target.is_file() else None
            if img_bytes is None:
                async with httpx.AsyncClient(timeout=60) as _c:
                    _r = await _c.get(urls[0])
                    _r.raise_for_status()
                    img_bytes = _r.content
            detailed_note = await _describe_asset_image(img_bytes, asset_type, asset_name)
        except Exception as e:
            logger.warning("资产图读图描述生成失败 %s: %s", aid, e)

    # ── 原子写入（持锁 + 重读 DB 最新版本，避免并发覆盖）──
    final_prompt = image_prompt
    generation_story_context = _asset_story_context(data, aid)
    prompt_provenance = _asset_prompt_provenance(
        data,
        asset,
        generation_story_context,
        project_visual_style,
        asset_style_skill_id,
        asset_style_skill,
        published_global_visual,
    )

    def _apply(asset_latest: dict) -> str:
        if job_id and asset_latest.get("renderJobId") and asset_latest.get("renderJobId") != job_id:
            logger.warning("丢弃过期资产任务结果 aid=%s stale_job=%s active_job=%s", aid, job_id, asset_latest.get("renderJobId"))
            return final_prompt
        provider_task_id = str(result.get("task_id") or "")
        # The provider id is persisted immediately after submission while an
        # older image may still be present. That is not proof that this result
        # has already been written back.
        if (
            provider_task_id
            and asset_latest.get("path")
            and str(asset_latest.get("provider_task_id") or "") == provider_task_id
            and asset_latest.get("generation_status") == "ready"
            and not asset_latest.get("renderJobId")
        ):
            return final_prompt
        # 旧图 + 旧 prompt 推入 gen_history（基于 DB 最新数据）
        _archive_current_asset_version(asset_latest)

        # `notes` is the canonical story/identity definition and must never be
        # overwritten by a vision model. Keep observations separately so a bad
        # generation cannot poison every downstream prompt and director decision.
        if not asset_latest.get("source_notes"):
            asset_latest["source_notes"] = asset_latest.get("notes", "")
        if detailed_note:
            asset_latest["visual_notes"] = detailed_note
        asset_latest.update({
            "path": image_url,
            "status": "ready",
            "original_filename": f"{asset_name}.png",
            "gen_prompt": prompt_core,
            "prompt_provenance": prompt_provenance,
            "generation_status": "ready",
            "generation_error": "",
            "provider_task_id": provider_task_id,
        })
        if not job_id or asset_latest.get("renderJobId") == job_id:
            asset_latest["renderJobId"] = ""
        return final_prompt

    asset, prompt_used = _atomic_asset_update(pid, aid, _apply, db)
    latest_data, _ = _get_episode_data(pid, db)
    _sync_asset_to_library(pid, latest_data, asset, db)
    _sync_asset_to_storyboard(pid, asset, db)
    add_operation_log(
        db,
        project_id=pid,
        action="asset.image.generate",
        message=f"生成资产图片：{aid}",
        detail={"asset_id": aid, "asset_type": asset_type, "mode": "image-to-image" if reference_images else "text-to-image", "task_id": result.get("task_id")},
    )
    db.commit()

    return {
        "ok": True,
        "asset": asset,
        "prompt_used": prompt_used,
    }


async def _run_asset_image_generation_job(pid: str, aid: str, body: dict, job_id: str):
    """后台生成资产图片，并把结果写回 Job 和资产。

    中文说明：这里使用新的数据库会话，避免复用已经随请求关闭的 db。
    """
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({
                "stage": "generating",
                "asset_id": aid,
                "message": "正在生成资产图片...",
            }, ensure_ascii=False)
            db.commit()

        result = await _generate_asset_image_now(pid, aid, body, db, job_id=job_id)
        job = db.query(Job).filter_by(id=job_id).first()
        if job and job.status != "canceled":
            job.status = "success"
            job.result = json.dumps({
                "stage": "done",
                "asset_id": aid,
                "asset": result.get("asset"),
                "prompt_used": result.get("prompt_used"),
            }, ensure_ascii=False)
        add_operation_log(
            db,
            project_id=pid,
            action="asset.image.complete",
            message=f"资产图片生成完成：{aid}",
            detail={"asset_id": aid, "job_id": job_id},
        )
        db.commit()
    except Exception as exc:
        detail = getattr(exc, "detail", None) or str(exc) or "资产图片生成失败"
        if body.get("existing_task_id"):
            db.rollback()
            job = db.query(Job).filter_by(id=job_id).first()
            if job and job.status != "canceled":
                job.status = "reconciling"
                job.error = ""
                job.result = json.dumps({"stage": "reconcile_retry", "asset_id": aid, "message": str(detail)[:500]}, ensure_ascii=False)
                db.commit()
            return

        def _mark_failed(asset_latest: dict) -> None:
            if asset_latest.get("renderJobId") == job_id:
                asset_latest.update({
                    "generation_status": "failed",
                    "generation_error": str(detail),
                    "renderJobId": "",
                })

        try:
            _atomic_asset_update(pid, aid, _mark_failed, db)
        except Exception:
            db.rollback()

        job = db.query(Job).filter_by(id=job_id).first()
        if job and job.status != "canceled":
            job.status = "failed"
            job.error = str(detail)
            job.result = json.dumps({
                "stage": "error",
                "asset_id": aid,
            }, ensure_ascii=False)
        add_operation_log(
            db,
            project_id=pid,
            action="asset.image.failed",
            status="failed",
            message=f"资产图片生成失败：{aid}",
            detail={"asset_id": aid, "job_id": job_id, "error": str(detail)},
        )
        db.commit()
    finally:
        db.close()


async def _run_voice_design_generation_job(pid: str, aid: str, body: dict, job_id: str):
    """后台生成 MiniMax 音色样本，并把成功/失败状态写回声音资产。"""
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({
                "stage": "generating",
                "asset_id": aid,
                "message": "正在生成音色样本...",
            }, ensure_ascii=False)
            db.commit()

        result = await generate_voice_design_sample(pid, aid, body, db)

        job = db.query(Job).filter_by(id=job_id).first()
        if job and job.status != "canceled":
            job.status = "success"
            job.result = json.dumps({
                "stage": "done",
                "asset_id": aid,
                "asset": result.get("asset"),
                "voice_id": result.get("voice_id", ""),
            }, ensure_ascii=False)
        add_operation_log(
            db,
            project_id=pid,
            action="asset.voice.complete",
            message=f"音色样本生成完成：{aid}",
            detail={"asset_id": aid, "job_id": job_id, "voice_id": result.get("voice_id", "")},
        )
        db.commit()
    except Exception as exc:
        detail = getattr(exc, "detail", None) or str(exc) or "音色样本生成失败"

        def _mark_failed(asset_latest: dict) -> None:
            if asset_latest.get("renderJobId") == job_id:
                asset_latest.update({
                    "generation_status": "failed",
                    "generation_error": str(detail),
                    "renderJobId": "",
                })

        try:
            _atomic_asset_update(pid, aid, _mark_failed, db)
        except Exception:
            db.rollback()

        job = db.query(Job).filter_by(id=job_id).first()
        if job and job.status != "canceled":
            job.status = "failed"
            job.error = str(detail)
            job.result = json.dumps({
                "stage": "error",
                "asset_id": aid,
            }, ensure_ascii=False)
        add_operation_log(
            db,
            project_id=pid,
            action="asset.voice.failed",
            status="failed",
            message=f"音色样本生成失败：{aid}",
            detail={"asset_id": aid, "job_id": job_id, "error": str(detail)},
        )
        db.commit()
    finally:
        db.close()


@router.post("/api/projects/{pid}/assets/batch-generate")
async def batch_generate_assets(pid: str, body: dict | None = None, db: Session = Depends(get_db)):
    """批量生成所有还没有图的资产：主资产先、状态资产后，已有图跳过。"""
    data, _ = _get_episode_data(pid, db)
    assets = data.get("assets", [])
    todo: list[str] = []
    for a in assets:
        atype = a.get("type", "")
        if atype == "sound":
            # 环境音/动作音效写进视频提示词即可，由视频模型生成；只有角色音色才需要
            # 调用 MiniMax 音色设计。否则会把“空调底噪”错误生成为一段人声。
            if a.get("sound_kind") == "voice" and not a.get("path"):
                todo.append(a.get("id"))
        else:
            if a.get("status") != "ready" or not a.get("path"):
                todo.append(a.get("id"))

    body = dict(body or {})
    fingerprint = request_fingerprint({"target": sorted(todo), "kind": "asset_batch_generate"})
    existing = find_active_duplicate(db, pid, "asset_batch_generate", fingerprint, str(body.get("client_request_id") or ""))
    if existing:
        return {"job_id": existing.id, "todo": todo, "total": len(todo), "reused": True}
    job_id = f"job_{secrets.token_hex(6)}"
    job = Job(id=job_id, project_id=pid, kind="asset_batch_generate", status="running")
    job.result = json.dumps({
        "stage": "submitting",
        "todo": todo,
        "total": len(todo),
    }, ensure_ascii=False)
    stamp_submission(job, fingerprint=fingerprint, client_request_id=str(body.get("client_request_id") or ""), provider="mixed", resume_data={"todo": todo})
    db.add(job)

    # 标记待生成资产为 generating，前端卡片立即显示毛玻璃动画，切页回来也能恢复轮询
    todo_set = set(todo)
    lock = _get_project_write_lock(pid)
    with lock:
        doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if doc:
            db.refresh(doc)
            data2 = json.loads(doc.data)
            for a in data2.get("assets", []):
                if a.get("id") in todo_set:
                    a["generation_status"] = "generating"
                    a["generation_error"] = ""
                    a["renderJobId"] = job_id
                    a["provider_task_id"] = ""
                    a["generation_started_at"] = datetime.now().isoformat(timespec="seconds")
            doc.data = json.dumps(data2, ensure_ascii=False)
            doc.version = doc.version + 1
            doc.updated_at = datetime.now().isoformat(timespec="seconds")

    add_operation_log(
        db,
        project_id=pid,
        action="asset.batch.submit",
        status="running",
        message=f"提交批量资产生成：{len(todo)} 个待生成",
        detail={"todo": todo, "job_id": job_id},
    )
    db.commit()

    asyncio.create_task(_run_batch_generate(pid, job_id))
    return {"job_id": job_id, "todo": todo, "total": len(todo)}


async def _run_batch_generate(pid: str, job_id: str):
    """后台批量生成：保守串行提交，主资产完成后再生成状态资产。

    RunningHub/音色线路在并发提交时容易出现 ConnectError；批量任务宁可慢，
    也不能把同一项目的一组资产同时打到外部服务。每次外部任务之间间隔 2 秒。
    """
    db = SessionLocal()
    sem = asyncio.Semaphore(1)

    def _is_retryable_network_error(exc: Exception) -> bool:
        text = str(getattr(exc, "detail", None) or exc or "").lower()
        return any(token in text for token in (
            "connecterror", "network", "网络原因", "无法建立连接", "连接被中断", "连接超时", "请求超时",
        ))

    def _has_provider_task(asset_id: str, session: Session) -> bool:
        try:
            latest, _ = _get_episode_data(pid, session)
            asset_latest = _find_asset(latest, asset_id) or {}
            return bool(asset_latest.get("provider_task_id"))
        except Exception:
            return False

    async def gen_one(asset: dict) -> dict:
        aid = str(asset.get("id", ""))
        atype = str(asset.get("type", ""))
        child = None
        async with sem:
            # 避免连续建连压垮代理/供应商边缘节点；首项不等待。
            if gen_one.started:
                await asyncio.sleep(2)
            gen_one.started = True
            s = SessionLocal()
            try:
                batch_job = s.query(Job).filter_by(id=job_id).first()
                if batch_job and batch_job.status == "canceled":
                    return {"asset_id": aid, "status": "canceled", "error": "用户取消任务"}
                for candidate in s.query(Job).filter(Job.project_id == pid, Job.kind.in_(["asset_image_generate", "asset_voice_generate"])).order_by(Job.created_at.desc()).all():
                    try:
                        snapshot = json.loads(candidate.resume_data or "{}")
                    except (TypeError, json.JSONDecodeError):
                        snapshot = {}
                    if snapshot.get("batch_id") == job_id and snapshot.get("asset_id") == aid:
                        child = candidate
                        break
                if child and child.status == "success":
                    return {"asset_id": aid, "status": "succeeded", "error": ""}
                saved_prompt = str(asset.get("gen_prompt") or "").strip()
                child_body = {"prompt": saved_prompt} if saved_prompt else {}
                if child and child.runninghub_task_id and atype != "sound":
                    child_body["existing_task_id"] = str(child.runninghub_task_id)
                elif child:
                    raise RuntimeError("子任务缺少供应商 taskId，已停止以避免重复提交")
                else:
                    child = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="asset_voice_generate" if atype == "sound" else "asset_image_generate", status="running")
                    stamp_submission(child, fingerprint=request_fingerprint({"target": aid, "kind": child.kind, "body": child_body}), provider="minimax" if atype == "sound" else "runninghub", resume_data={"asset_id": aid, "body": child_body, "batch_id": job_id})
                    s.add(child)
                    s.commit()
                    def _assign_child(a: dict) -> None:
                        if a.get("renderJobId") == job_id:
                            a["renderJobId"] = child.id
                    _atomic_asset_update(pid, aid, _assign_child, s)
                    s.commit()
                if atype == "sound":
                    result = await generate_voice_design_sample(pid, aid, {}, s)
                else:
                    result = await _generate_asset_image_now(pid, aid, child_body, s, job_id=child.id)
                child = s.query(Job).filter_by(id=child.id).first()
                if child:
                    child.status = "success"
                    child.result = json.dumps({"stage": "done", "asset_id": aid, "asset": result.get("asset")}, ensure_ascii=False)
                    s.commit()
                return {"asset_id": aid, "status": "succeeded", "error": "", "child_job_id": child.id if child else ""}
            except Exception as exc:
                detail = getattr(exc, "detail", None) or str(exc) or "生成失败"
                if child:
                    current_child = s.query(Job).filter_by(id=child.id).first()
                    if current_child and current_child.status not in {"success", "canceled"}:
                        if current_child.runninghub_task_id:
                            current_child.status = "reconciling"
                            current_child.result = json.dumps({"stage": "reconcile_retry", "asset_id": aid, "message": str(detail)[:500]}, ensure_ascii=False)
                        else:
                            # We cannot prove whether a provider accepted the request. Keep this
                            # non-terminal so duplicate detection blocks an accidental paid retry.
                            current_child.status = "unknown"
                            current_child.result = json.dumps({"stage": "unknown", "asset_id": aid, "message": "缺少供应商任务 ID，需人工确认后才能重新提交"}, ensure_ascii=False)
                        current_child.error = ""
                        s.commit()
                def _mark_failed(a: dict) -> None:
                    if a.get("renderJobId") in {job_id, child.id if child else ""}:
                        a.update({
                            "generation_status": "failed",
                            "generation_error": str(detail),
                            "renderJobId": child.id if child else "",
                        })
                try:
                    _atomic_asset_update(pid, aid, _mark_failed, s)
                except Exception:
                    s.rollback()
                return {"asset_id": aid, "status": "failed", "error": str(detail)[:300], "child_job_id": child.id if child else ""}
            finally:
                s.close()

    gen_one.started = False

    def _update_job(stage: str, **fields) -> None:
        job = db.query(Job).filter_by(id=job_id).first()
        if job and job.status != "canceled":
            job.result = json.dumps({"stage": stage, **fields}, ensure_ascii=False)
            db.commit()

    try:
        doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if not doc:
            raise RuntimeError("episode 文档不存在")
        db.refresh(doc)
        data = json.loads(doc.data)
        all_assets = list(data.get("assets", []))

        # 筛选待生成（已有图跳过）
        todo: list[dict] = []
        skipped: list[dict] = []
        for a in all_assets:
            atype = a.get("type", "")
            if atype == "sound" and a.get("sound_kind") != "voice":
                skipped.append({"asset_id": a.get("id"), "reason": "环境音/音效由视频模型生成"})
                continue
            has_ready = bool(a.get("path")) if atype == "sound" else (a.get("status") == "ready" and bool(a.get("path")))
            if has_ready:
                skipped.append({"asset_id": a.get("id"), "reason": "已有图"})
            else:
                todo.append(a)

        # 拓扑排序：主资产在前，状态资产在后
        main_assets = [a for a in todo if not a.get("base_asset_id")]
        state_assets = [a for a in todo if a.get("base_asset_id")]

        _update_job("generating", todo=[a.get("id") for a in todo], progress=0, total=len(todo),
                    main=[a.get("id") for a in main_assets], state=[a.get("id") for a in state_assets])

        succeeded: list[dict] = []
        failed: list[dict] = []

        def record_result(result: dict) -> None:
            if result["status"] == "canceled":
                return
            (succeeded if result["status"] == "succeeded" else failed).append(result)
            completed = len(succeeded) + len(failed)
            _update_job(
                "generating",
                progress=completed,
                total=len(todo),
                message=f"已完成 {completed}/{len(todo)} 项资产（成功 {len(succeeded)}，失败 {len(failed)}）",
                succeeded_count=len(succeeded),
                failed_count=len(failed),
            )

        # 阶段 1：主资产
        if main_assets:
            for task in asyncio.as_completed([gen_one(a) for a in main_assets]):
                record_result(await task)

        # 阶段 2：状态资产（此时主资产已 ready）
        pending_states = list(state_assets)
        while pending_states:
            pending_ids = {str(a.get("id", "")) for a in pending_states}
            level = [a for a in pending_states if str(a.get("base_asset_id", "")) not in pending_ids]
            if not level:
                level = list(pending_states)
            for task in asyncio.as_completed([gen_one(a) for a in level]):
                record_result(await task)
            level_ids = {str(a.get("id", "")) for a in level}
            pending_states = [a for a in pending_states if str(a.get("id", "")) not in level_ids]

        job = db.query(Job).filter_by(id=job_id).first()
        if job and job.status != "canceled":
            job.status = "failed" if failed else "success"
            job.error = f"{len(failed)} 项资产生成失败，请查看失败卡片并重试" if failed else ""
            job.result = json.dumps({
                "stage": "partial_failure" if failed else "done",
                "progress": len(succeeded) + len(failed),
                "succeeded": succeeded,
                "failed": failed,
                "skipped": skipped,
                "total": len(todo),
            }, ensure_ascii=False)
        if not job or job.status != "canceled":
            add_operation_log(
                db,
                project_id=pid,
                action="asset.batch.complete",
                message=f"批量资产生成完成：成功 {len(succeeded)}，失败 {len(failed)}，跳过 {len(skipped)}",
                detail={"job_id": job_id, "succeeded": len(succeeded), "failed": len(failed), "skipped": len(skipped)},
            )
        db.commit()
    except Exception as exc:
        job = db.query(Job).filter_by(id=job_id).first()
        if job and job.status != "canceled":
            job.status = "failed"
            job.error = str(exc)[:500]
            job.result = json.dumps({"stage": "error", "error": str(exc)[:500]}, ensure_ascii=False)
        db.commit()
    finally:
        db.close()


@router.get("/files/{project_id}/{relative_path:path}")
def serve_file(project_id: str, relative_path: str, thumb: int | None = None):
    path = safe_file_path(project_id, relative_path)
    if not path:
        raise HTTPException(404, "文件不存在")
    from fastapi.responses import FileResponse
    if thumb and path.suffix.lower() in ALLOWED_IMAGE_EXTENSIONS:
        size = max(128, min(int(thumb), 1024))
        cache_dir = project_data_dir(project_id) / ".thumbnails"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_key = hashlib.sha1(
            f"{path.resolve()}:{path.stat().st_mtime_ns}:{size}".encode("utf-8")
        ).hexdigest()
        cached = cache_dir / f"{cache_key}.webp"
        if not cached.exists():
            with Image.open(path) as image:
                image.thumbnail((size, size), Image.Resampling.LANCZOS)
                if image.mode not in ("RGB", "RGBA"):
                    image = image.convert("RGBA" if "transparency" in image.info else "RGB")
                image.save(cached, "WEBP", quality=78, method=4)
        return FileResponse(
            cached,
            media_type="image/webp",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )
    # 生成结果用 job ID 固化在文件名中，不会被覆盖，可以长期缓存；
    # 手工上传等兼容路径可能被同名替换，只做短缓存并要求重新验证。
    versioned = "-job_" in path.name or bool(re.search(r"--\d{8}(?:[_-]\d{6})?[-_]", path.name))
    cache_control = (
        "private, max-age=31536000, immutable"
        if versioned
        else "private, max-age=60, must-revalidate"
    )
    return FileResponse(path, headers={"Cache-Control": cache_control})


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
_write_locks: dict[str, threading.RLock] = {}
_write_locks_guard = threading.Lock()


def _get_project_write_lock(pid: str) -> threading.RLock:
    with _write_locks_guard:
        if pid not in _write_locks:
            _write_locks[pid] = threading.RLock()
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
