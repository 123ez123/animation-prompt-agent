"""文件存储和路径工具。"""
from __future__ import annotations

import re
from pathlib import Path

from ..config import settings
from ..validators import ASSET_FOLDERS, ALLOWED_AUDIO_EXTENSIONS, ALLOWED_IMAGE_EXTENSIONS, safe_name


def project_data_dir(project_id: str) -> Path:
    p = settings.data_dir / "projects" / project_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def storyboard_dir(project_id: str) -> Path:
    p = project_data_dir(project_id) / "storyboard"
    p.mkdir(parents=True, exist_ok=True)
    return p


def asset_disk_path(project_id: str, asset: dict, original_name: str) -> tuple[Path, str]:
    extension = Path(original_name).suffix.lower()
    asset_type = asset.get("type")
    allowed = ALLOWED_AUDIO_EXTENSIONS if asset_type == "sound" else ALLOWED_IMAGE_EXTENSIONS
    if extension not in allowed:
        if asset_type == "sound":
            raise ValueError("声音资产只支持 MP3、WAV、M4A、AAC、OGG 或 FLAC")
        raise ValueError("只支持 PNG、JPG、JPEG 或 WEBP 图片")
    folder = ASSET_FOLDERS.get(asset.get("type"))
    if not folder:
        raise ValueError(f"无效资产类型：{asset.get('type')}")
    filename = f"{safe_name(str(asset.get('id', 'A')))}-{safe_name(str(asset.get('name', 'asset')))}{extension}"
    relative = f"assets/{folder}/{filename}"
    target = project_data_dir(project_id) / relative
    return target, relative


def safe_file_path(project_id: str, relative: str) -> Path | None:
    """返回安全的文件路径，防止路径遍历攻击。"""
    root = project_data_dir(project_id).resolve()
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None
