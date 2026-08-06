#!/usr/bin/env python3
"""制作准备编辑器和便携审核包的共享工具。"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path


ASSET_FOLDERS = {
    "character": "characters",
    "location": "locations",
    "prop": "props",
    "vehicle": "vehicles",
}
ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
DIRECTOR_FIELD_LABELS = {
    "emotion_intent": "情绪",
    "spatial_relationship": "空间",
    "camera_must_show": "镜头",
    "performance_scale": "表演",
}


def compose_director_description(fields: dict) -> str:
    """把四项导演提示合成为稳定、易读的短格式。"""
    return "\n".join(
        f"{label}：{str(fields.get(key, '')).strip()}"
        for key, label in DIRECTOR_FIELD_LABELS.items()
    )


def parse_director_description(description: str) -> dict[str, str]:
    """把合并输入框中的四行导演提示还原为结构化字段。"""
    text = str(description).strip()
    label_to_key = {label: key for key, label in DIRECTOR_FIELD_LABELS.items()}
    matches = list(re.finditer(r"(?m)^(情绪|空间|镜头|表演)\s*[：:]\s*", text))
    labels = [match.group(1) for match in matches]
    if len(matches) != 4 or set(labels) != set(label_to_key):
        raise ValueError("每段导演提示必须保留情绪、空间、镜头、表演四个标题")
    fields: dict[str, str] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        value = text[match.end():end].strip()
        if not value:
            raise ValueError(f"导演提示“{match.group(1)}”不能为空")
        fields[label_to_key[match.group(1)]] = value
    return fields


def load_episode(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path: Path, data: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def project_root(episode_path: Path) -> Path:
    resolved = episode_path.resolve()
    if resolved.parent.parent.name != "episodes":
        raise ValueError("episode.json 必须位于 <project>/episodes/EP###/ 中")
    return resolved.parent.parent.parent


def safe_name(value: str, fallback: str = "asset") -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", value.strip()).strip(". ")
    return value or fallback


def find_asset(data: dict, asset_id: str) -> dict | None:
    return next((item for item in data.get("assets", []) if item.get("id") == asset_id), None)


def asset_disk_path(episode_path: Path, asset: dict, original_name: str) -> tuple[Path, str]:
    extension = Path(original_name).suffix.lower()
    if extension not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError("只支持 PNG、JPG、JPEG 或 WEBP 图片")
    folder = ASSET_FOLDERS.get(asset.get("type"))
    if not folder:
        raise ValueError(f"无效资产类型：{asset.get('type')}")
    filename = f"{safe_name(str(asset.get('id', 'A')))}-{safe_name(str(asset.get('name', 'asset')))}{extension}"
    relative = Path("assets") / folder / filename
    return project_root(episode_path) / relative, relative.as_posix()


def sync_project_asset(episode_path: Path, asset: dict) -> None:
    project_file = project_root(episode_path) / "project.json"
    if not project_file.exists():
        return
    project = json.loads(project_file.read_text(encoding="utf-8"))
    assets = project.setdefault("assets", [])
    current = next((item for item in assets if item.get("id") == asset.get("id")), None)
    snapshot = {key: asset.get(key) for key in ("id", "type", "name", "path", "status", "notes")}
    if current:
        current.update(snapshot)
    else:
        assets.append(snapshot)
    write_json_atomic(project_file, project)
