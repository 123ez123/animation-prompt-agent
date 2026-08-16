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


def asset_disk_path(
    project_id: str,
    asset: dict,
    original_name: str,
    version: str = "",
) -> tuple[Path, str]:
    """返回资产存储路径。

    ``version`` 只用于平台生成的资产。每次生成带上版本号，避免新图覆盖旧图后
    浏览器仍从缓存读取旧内容，也让 ``gen_history`` 中的历史路径真正可回看。
    手动上传保持原有稳定文件名，兼容既有项目和外部链接。
    """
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
    basename = f"{safe_name(str(asset.get('id', 'A')))}-{safe_name(str(asset.get('name', 'asset')))}"
    version_suffix = f"--{safe_name(version)}" if version else ""
    filename = f"{basename}{version_suffix}{extension}"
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
