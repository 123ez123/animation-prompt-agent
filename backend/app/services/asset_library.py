"""本地系列资产库与资产复用逻辑。"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Iterable

from sqlalchemy.orm import Session

from ..config import settings
from ..models import Document, Project


REUSABLE_STATUSES = {"ready", "none"}


def normalize_series_id(name: str) -> str:
    """把项目名折叠成系列 ID。

    现在前端还没有单独的“系列名”字段，所以先从项目名里去掉常见集数后缀。
    例如“雨锁泵站 第1集”和“雨锁泵站 第2集”会归到同一个系列。
    """
    text = (name or "").strip().lower()
    text = re.sub(r"(第\s*\d+\s*[集话回部章])", "", text)
    text = re.sub(r"\b(ep|episode|e)\s*[-_ ]?\d+\b", "", text, flags=re.I)
    text = re.sub(r"[\s:：\-_/\\|]+", "-", text)
    text = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff\-]+", "", text)
    text = text.strip("-")
    return text or "default-series"


def project_series_id(project: Project | None, episode_data: dict | None = None) -> str:
    episode_data = episode_data or {}
    explicit = (
        episode_data.get("project", {}).get("series_id")
        or episode_data.get("episode", {}).get("series_id")
    )
    if explicit:
        return str(explicit)
    name = (
        episode_data.get("project", {}).get("name")
        or episode_data.get("episode", {}).get("project_name")
        or (project.name if project else "")
    )
    return normalize_series_id(str(name))


def normalize_asset_name(name: str) -> str:
    """资产匹配用名称：去掉状态词和多余符号，避免“林夏 湿身状态”误当新人。"""
    text = (name or "").strip().lower()
    text = re.sub(r"(默认状态|普通状态|基础状态|干净状态|状态|版本|v\d+)", "", text)
    text = re.sub(
        r"(湿身|受伤|战损|破损|修复|雨夜|火灾|换装|便装|病号服|住院服|手术服|泳衣|泳装|校服|睡衣|制服|"
        r"战斗服|礼服|防护服|职业装|囚服|训练服|比赛服|潜水服|消防服|妆容|发型|淋湿|裂纹|裂开)",
        "",
        text,
    )
    text = re.sub(r"[\s:：\-_/\\|·•（）()【】\[\]]+", "", text)
    return text


def asset_library_id(series_id: str, asset: dict) -> str:
    base = normalize_asset_name(str(asset.get("name", ""))) or str(asset.get("id", "")).lower()
    state = str(asset.get("state_name", "")).strip()
    if asset.get("state_variant") or asset.get("base_asset_id"):
        state_key = re.sub(r"\s+", "", state.lower()) or "state"
        return f"{series_id}:{asset.get('type', 'asset')}:{base}:{state_key}"
    return f"{series_id}:{asset.get('type', 'asset')}:{base}"


def _is_reusable(asset: dict) -> bool:
    return str(asset.get("status", "")).strip() in REUSABLE_STATUSES


def _copy_for_reuse(asset: dict, project_id: str, episode_id: str, series_id: str) -> dict:
    copied = dict(asset)
    copied.setdefault("library_asset_id", asset_library_id(series_id, copied))
    copied.setdefault("series_id", series_id)
    copied.setdefault("storage", "cloud" if str(copied.get("path", "")).startswith("http") else "local")
    copied["source_project_id"] = project_id
    copied["source_episode_id"] = episode_id
    return copied


def _library_path(series_id: str) -> Path:
    safe = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff\-]+", "-", series_id).strip("-") or "default-series"
    root = settings.data_dir / "asset_library"
    root.mkdir(parents=True, exist_ok=True)
    return root / f"{safe}.json"


def load_series_library(series_id: str) -> list[dict]:
    path = _library_path(series_id)
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return list(payload.get("assets", []))


def save_assets_to_series_library(series_id: str, assets: Iterable[dict]) -> None:
    """把 ready/none 资产写入本地库；同 library_asset_id 保留最新版本。"""
    existing = {str(a.get("library_asset_id", "")): a for a in load_series_library(series_id)}
    for asset in assets:
        if not _is_reusable(asset):
            continue
        copied = dict(asset)
        copied.setdefault("library_asset_id", asset_library_id(series_id, copied))
        copied.setdefault("series_id", series_id)
        copied.setdefault("storage", "cloud" if str(copied.get("path", "")).startswith("http") else "local")
        copied["library_updated_at"] = datetime.now().isoformat(timespec="seconds")
        existing[str(copied["library_asset_id"])] = copied
    path = _library_path(series_id)
    path.write_text(
        json.dumps(
            {"series_id": series_id, "updated_at": datetime.now().isoformat(timespec="seconds"), "assets": list(existing.values())},
            ensure_ascii=False,
            indent=2,
        ),
        "utf-8",
    )


def collect_reusable_assets(db: Session, current_pid: str, current_data: dict) -> list[dict]:
    """收集当前项目、同系列历史项目、本地库里可复用的资产。"""
    current_project = db.query(Project).filter_by(id=current_pid).first()
    series_id = project_series_id(current_project, current_data)
    episode_id = str(current_data.get("episode", {}).get("episode_id", "EP001"))
    collected: list[dict] = []

    for asset in current_data.get("assets", []):
        if _is_reusable(asset):
            collected.append(_copy_for_reuse(asset, current_pid, episode_id, series_id))

    docs = db.query(Document).filter_by(kind="episode").all()
    for doc in docs:
        if doc.project_id == current_pid:
            continue
        project = db.query(Project).filter_by(id=doc.project_id).first()
        try:
            data = json.loads(doc.data)
        except json.JSONDecodeError:
            continue
        if project_series_id(project, data) != series_id:
            continue
        source_episode_id = str(data.get("episode", {}).get("episode_id", "EP001"))
        for asset in data.get("assets", []):
            if _is_reusable(asset):
                collected.append(_copy_for_reuse(asset, doc.project_id, source_episode_id, series_id))

    collected.extend(load_series_library(series_id))

    # 同一个 library_asset_id 只保留一份；优先保留有图且较新的条目。
    deduped: dict[str, dict] = {}
    for asset in collected:
        key = str(asset.get("library_asset_id") or asset_library_id(series_id, asset))
        old = deduped.get(key)
        if not old:
            deduped[key] = asset
            continue
        old_has_image = old.get("status") == "ready" and bool(old.get("path"))
        new_has_image = asset.get("status") == "ready" and bool(asset.get("path"))
        if new_has_image and not old_has_image:
            deduped[key] = asset
    return list(deduped.values())


def reusable_assets_summary(assets: list[dict], limit: int = 30) -> str:
    if not assets:
        return ""
    lines = []
    for asset in assets[:limit]:
        state = str(asset.get("state_name", "")).strip()
        state_part = f"；状态={state}" if state else ""
        lines.append(
            f"- id={asset.get('id')}；type={asset.get('type')}；name={asset.get('name')}{state_part}；"
            f"status={asset.get('status')}；source_project={asset.get('source_project_id', '')}"
        )
    return "\n".join(lines)


def _base_match_key(asset: dict) -> tuple[str, str]:
    return (str(asset.get("type", "")).strip(), normalize_asset_name(str(asset.get("name", ""))))


def _state_match_key(asset: dict, id_map: dict[str, str] | None = None) -> tuple[str, str, str]:
    id_map = id_map or {}
    base_id = str(asset.get("base_asset_id", "")).strip()
    base_id = id_map.get(base_id, base_id)
    state_name = re.sub(r"\s+", "", str(asset.get("state_name", "")).strip().lower())
    return (str(asset.get("type", "")).strip(), base_id, state_name)


def merge_assets_with_reuse(parsed_assets: list[dict], segments: list[dict], reusable_assets: list[dict], series_id: str) -> tuple[list[dict], dict]:
    """把 AI 新拆出来的资产与已有资产合并。

    规则：
    - 基础资产按 type + 规范化名称匹配，匹配到 ready/none 就复用旧图。
    - 状态资产按 type + 主资产 + state_name 匹配，匹配到就复用。
    - 一旦复用，分段里的 asset_ids 和状态资产 base_asset_id 都会改成旧资产 ID。
    """
    reusable_base: dict[tuple[str, str], dict] = {}
    reusable_state: dict[tuple[str, str, str], dict] = {}
    reusable_by_id = {str(a.get("id", "")): a for a in reusable_assets}
    for asset in reusable_assets:
        if asset.get("state_variant") or asset.get("base_asset_id"):
            reusable_state[_state_match_key(asset)] = asset
        else:
            key = _base_match_key(asset)
            if key[1]:
                reusable_base[key] = asset

    id_map: dict[str, str] = {}
    merged: list[dict] = []
    merged_ids: set[str] = set()
    reuse_count = 0

    for asset in parsed_assets:
        source = None
        if not (asset.get("state_variant") or asset.get("base_asset_id")):
            source = reusable_base.get(_base_match_key(asset))
        if source:
            old_id = str(asset.get("id", ""))
            new_id = str(source.get("id", old_id))
            id_map[old_id] = new_id
            reused = {
                **source,
                "reuse_status": "reused",
                "reused_from_asset_id": source.get("id", ""),
                "reused_from_project_id": source.get("source_project_id", ""),
                "latest_analysis_notes": asset.get("notes", ""),
            }
            reused.setdefault("library_asset_id", asset_library_id(series_id, reused))
            reused.setdefault("series_id", series_id)
            merged.append(reused)
            merged_ids.add(new_id)
            reuse_count += 1
        else:
            fresh = {**asset, "reuse_status": "new", "series_id": series_id}
            fresh.setdefault("library_asset_id", asset_library_id(series_id, fresh))
            merged.append(fresh)
            merged_ids.add(str(fresh.get("id", "")))

    # 主资产 ID 先重写，再匹配状态资产。
    for asset in merged:
        base_id = str(asset.get("base_asset_id", "")).strip()
        if base_id in id_map:
            asset["base_asset_id"] = id_map[base_id]

    for idx, asset in enumerate(list(merged)):
        if not (asset.get("state_variant") or asset.get("base_asset_id")):
            continue
        source = reusable_state.get(_state_match_key(asset, id_map))
        if not source:
            continue
        old_id = str(asset.get("id", ""))
        new_id = str(source.get("id", old_id))
        id_map[old_id] = new_id
        reused = {
            **source,
            "reuse_status": "reused",
            "reused_from_asset_id": source.get("id", ""),
            "reused_from_project_id": source.get("source_project_id", ""),
            "latest_analysis_notes": asset.get("notes", ""),
        }
        reused.setdefault("library_asset_id", asset_library_id(series_id, reused))
        reused.setdefault("series_id", series_id)
        merged[idx] = reused
        merged_ids.discard(old_id)
        merged_ids.add(new_id)
        reuse_count += 1

    for seg in segments:
        rewritten = []
        for aid in seg.get("asset_ids", []):
            rewritten.append(id_map.get(str(aid), str(aid)))
        seg["asset_ids"] = list(dict.fromkeys(rewritten))

    # 如果模型直接在分段里用了已有资产 ID，但 assets 列表没返回它，这里补回资产卡片。
    for seg in segments:
        for aid in seg.get("asset_ids", []):
            if aid in merged_ids:
                continue
            source = reusable_by_id.get(str(aid))
            if not source:
                continue
            reused = {**source, "reuse_status": "reused"}
            reused.setdefault("library_asset_id", asset_library_id(series_id, reused))
            reused.setdefault("series_id", series_id)
            merged.append(reused)
            merged_ids.add(str(aid))
            reuse_count += 1

    return merged, {"reused_asset_count": reuse_count, "series_id": series_id}
