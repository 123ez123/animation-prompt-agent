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
    # ``_`` is a regex word character, so a word-boundary expression does not
    # recognize the common ``MJ_E13`` form. Match separators explicitly and
    # keep compact names such as ``MJE13`` untouched because they may be real
    # series titles rather than episode suffixes.
    text = re.sub(
        r"(?<![0-9a-z])(?:episode|ep|e)\s*[-_ ]?\d+(?=$|[^0-9a-z])",
        "",
        text,
        flags=re.I,
    )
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
        # Older projects persisted the pre-normalized episode-specific value
        # (for example ``mj-e12``). Canonicalize it on read so subsequent
        # episodes can reuse their established assets without a data migration.
        return normalize_series_id(str(explicit))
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


def reconcile_asset_relations(
    assets: list[dict],
    segments: list[dict],
    reusable_assets: list[dict],
    series_id: str,
    _depth: int = 0,
) -> dict:
    """Deterministically close asset relationships before final validation.

    The analysis model works in batches and older episodes use episode-local
    IDs.  Consequently a state or voice can retain an ID that is valid in a
    previous episode but absent in the current candidate.  This function only
    applies unique, name-supported repairs; ambiguous relationships remain for
    validation instead of being guessed.  It is safe to call repeatedly after
    bounded model metadata patches.
    """
    asset_ids = {str(item.get("id") or "") for item in assets if str(item.get("id") or "")}
    repaired = 0
    reused = 0

    def entity_name(item: dict) -> str:
        return normalize_asset_name(str(item.get("name") or ""))

    def current_roots(asset_type: str) -> list[dict]:
        return [
            item for item in assets
            if str(item.get("type") or "") == asset_type
            and not item.get("base_asset_id")
            and not item.get("state_variant")
        ]

    def unique_current_parent(dependents: list[dict]) -> dict | None:
        types = {str(item.get("type") or "") for item in dependents}
        if len(types) != 1:
            return None
        names = [entity_name(item) for item in dependents]
        matches = [
            item for item in current_roots(next(iter(types)))
            if len(entity_name(item)) >= 2
            and names
            and all(name.startswith(entity_name(item)) for name in names)
        ]
        return matches[0] if len(matches) == 1 else None

    def unique_reusable_by_id(asset_id: str, expected_types: set[str], dependents: list[dict]) -> dict | None:
        candidates = [
            item for item in reusable_assets
            if str(item.get("id") or "") == asset_id
            and str(item.get("type") or "") in expected_types
        ]
        if not candidates:
            return None
        preferred_projects = {
            str(item.get("source_project_id") or item.get("reused_from_project_id") or "")
            for item in dependents
            if str(item.get("source_project_id") or item.get("reused_from_project_id") or "")
        }
        same_source = [
            item for item in candidates
            if str(item.get("source_project_id") or "") in preferred_projects
        ]
        if same_source:
            candidates = same_source
        names = [entity_name(item) for item in dependents]
        named = [
            item for item in candidates
            if entity_name(item) and any(name.startswith(entity_name(item)) for name in names)
        ]
        if named:
            candidates = named
        semantic_keys = {
            (str(item.get("type") or ""), entity_name(item), str(item.get("base_asset_id") or ""))
            for item in candidates
        }
        if len(semantic_keys) != 1:
            return None
        return max(candidates, key=lambda item: (
            bool(item.get("status") == "ready" and item.get("path")),
            bool(item.get("path")),
        ))

    # Repair missing direct segment references when the historical ID has one
    # unambiguous semantic meaning in this series.
    for segment in segments:
        for asset_id in [str(value) for value in segment.get("asset_ids", [])]:
            if asset_id in asset_ids:
                continue
            source = unique_reusable_by_id(
                asset_id, {"character", "location", "prop", "vehicle", "sound"}, []
            )
            if source is None:
                continue
            copied = {
                **source,
                "id": asset_id,
                "reuse_status": "reused",
                "reused_from_asset_id": source.get("id", ""),
                "reused_from_project_id": source.get("source_project_id", ""),
                "series_id": series_id,
            }
            copied["library_asset_id"] = asset_library_id(series_id, copied)
            assets.append(copied)
            asset_ids.add(asset_id)
            reused += 1

    # Resolve missing state parents. Repeat because a restored parent can itself
    # be a state in a cumulative chain.
    for _ in range(4):
        missing: dict[str, list[dict]] = {}
        for item in assets:
            base_id = str(item.get("base_asset_id") or "").strip()
            if base_id and base_id not in asset_ids:
                missing.setdefault(base_id, []).append(item)
        if not missing:
            break
        progress = False
        for base_id, dependents in missing.items():
            parent = unique_current_parent(dependents)
            if parent is not None:
                parent_id = str(parent.get("id") or "")
                for item in dependents:
                    item["base_asset_id"] = parent_id
                    item["schema_repair"] = "unique_current_entity_name_binding"
                    repaired += 1
                progress = True
                continue
            expected_types = {str(item.get("type") or "") for item in dependents}
            source = unique_reusable_by_id(base_id, expected_types, dependents)
            if source is None:
                continue
            copied = {
                **source,
                "id": base_id,
                "reuse_status": "reused",
                "reused_from_asset_id": source.get("id", ""),
                "reused_from_project_id": source.get("source_project_id", ""),
                "series_id": series_id,
            }
            copied["library_asset_id"] = asset_library_id(series_id, copied)
            assets.append(copied)
            asset_ids.add(base_id)
            reused += 1
            progress = True
        if not progress:
            break

    reusable_entities: dict[str, list[dict]] = {}
    for item in reusable_assets:
        if item.get("type") not in {"character", "vehicle", "prop"} or item.get("base_asset_id"):
            continue
        key = entity_name(item)
        if key:
            reusable_entities.setdefault(key, []).append(item)

    def allocate_entity_id(asset_type: str) -> str:
        prefix = {"character": "C", "vehicle": "VHC", "prop": "P"}.get(asset_type, "A")
        numbers = [
            int(match.group(1)) for asset_id in asset_ids
            if (match := re.fullmatch(rf"{re.escape(prefix)}(\d+)", asset_id, re.I))
        ]
        number = max(numbers, default=0) + 1
        candidate = f"{prefix}{number:02d}"
        while candidate in asset_ids:
            number += 1
            candidate = f"{prefix}{number:02d}"
        return candidate

    def root_id(asset_id: str) -> str:
        by_id = {str(item.get("id") or ""): item for item in assets if item.get("id")}
        cursor = asset_id
        visited: set[str] = set()
        while cursor and cursor not in visited:
            visited.add(cursor)
            parent = by_id.get(cursor)
            base_id = str((parent or {}).get("base_asset_id") or "").strip()
            if not base_id:
                return cursor
            cursor = base_id
        return asset_id

    # Repair entity voices using an exact current entity, a unique current form,
    # or an unambiguous exact-name entity from the series library.
    for voice in list(assets):
        if voice.get("type") != "sound" or str(voice.get("voice_scope") or "entity").lower() == "global":
            continue
        voice_name = normalize_asset_name(re.sub(r"\s*音色\s*$", "", str(voice.get("name") or "")))
        if not voice_name:
            continue
        owner_id = str(voice.get("character_asset_id") or "").strip()
        owner = next((item for item in assets if str(item.get("id") or "") == owner_id), None)
        owner_valid = bool(owner and owner.get("type") in {"character", "vehicle", "prop"} and not owner.get("base_asset_id"))
        if owner_valid and entity_name(owner) == voice_name:
            continue
        roots = [
            item for item in assets
            if item.get("type") in {"character", "vehicle", "prop"}
            and not item.get("base_asset_id")
            and not item.get("state_variant")
        ]
        exact = [item for item in roots if entity_name(item) == voice_name]
        chosen = exact[0] if len(exact) == 1 else None
        reason = "current_entity_name_binding" if chosen else ""
        if chosen is None and not exact and len(voice_name) >= 2:
            forms = [item for item in roots if entity_name(item).startswith(voice_name)]
            if len(forms) == 1:
                chosen = forms[0]
                reason = "unique_current_entity_name_binding"
        if chosen is None and not exact and owner_id and len(voice_name) >= 2:
            # Episode-local IDs collide across the series, so an old owner ID
            # alone is unsafe. Require the stale ID and the voice subject name
            # to identify exactly one historical entity together.
            stale_matches = [
                item for item in reusable_assets
                if str(item.get("id") or "") == owner_id
                and item.get("type") in {"character", "vehicle", "prop"}
                and not item.get("base_asset_id")
                and entity_name(item).startswith(voice_name)
            ]
            stale_semantics = {
                (str(item.get("type") or ""), entity_name(item)) for item in stale_matches
            }
            if stale_matches and len(stale_semantics) == 1:
                source = max(stale_matches, key=lambda item: (
                    bool(item.get("status") == "ready" and item.get("path")),
                    bool(item.get("path")),
                ))
                source_id = owner_id
                collision = next((item for item in assets if str(item.get("id") or "") == source_id), None)
                collision_matches = bool(
                    collision
                    and str(collision.get("type") or "") == str(source.get("type") or "")
                    and entity_name(collision) == entity_name(source)
                )
                if collision_matches:
                    chosen = collision
                else:
                    if collision:
                        source_id = allocate_entity_id(str(source.get("type") or ""))
                    chosen = {
                        **source,
                        "id": source_id,
                        "reuse_status": "reused",
                        "reused_from_asset_id": source.get("id", ""),
                        "reused_from_project_id": source.get("source_project_id", ""),
                        "series_id": series_id,
                    }
                    chosen["library_asset_id"] = asset_library_id(series_id, chosen)
                    assets.append(chosen)
                    asset_ids.add(source_id)
                    reused += 1
                reason = "stale_owner_id_and_name_binding"
        if chosen is None and not exact:
            candidates = reusable_entities.get(voice_name, [])
            types = {str(item.get("type") or "") for item in candidates}
            semantic_names = {entity_name(item) for item in candidates}
            if candidates and len(types) == 1 and len(semantic_names) == 1:
                source = max(candidates, key=lambda item: (
                    bool(item.get("status") == "ready" and item.get("path")),
                    bool(item.get("path")),
                ))
                source_id = str(source.get("id") or "")
                collision = next((item for item in assets if str(item.get("id") or "") == source_id), None)
                collision_matches = bool(
                    collision
                    and str(collision.get("type") or "") == str(source.get("type") or "")
                    and entity_name(collision) == voice_name
                )
                if collision_matches:
                    chosen = collision
                else:
                    if collision:
                        source_id = allocate_entity_id(str(source.get("type") or ""))
                    chosen = {
                        **source,
                        "id": source_id,
                        "reuse_status": "reused",
                        "reused_from_asset_id": source.get("id", ""),
                        "reused_from_project_id": source.get("source_project_id", ""),
                        "series_id": series_id,
                    }
                    chosen["library_asset_id"] = asset_library_id(series_id, chosen)
                    assets.append(chosen)
                    asset_ids.add(source_id)
                    reused += 1
                reason = "reused_entity_name_binding"
        if chosen is None:
            if owner_valid:
                continue
            continue
        chosen_id = str(chosen.get("id") or "")
        if owner_id != chosen_id or not owner_valid:
            voice["character_asset_id"] = chosen_id
            voice["voice_scope"] = "entity"
            voice["schema_repair"] = reason
            repaired += 1
        voice_id = str(voice.get("id") or "")
        for segment in segments:
            ids = [str(value) for value in segment.get("asset_ids", [])]
            owner_already_represented = any(root_id(asset_id) == chosen_id for asset_id in ids)
            if voice_id in ids and not owner_already_represented:
                ids.insert(ids.index(voice_id), chosen_id)
                segment["asset_ids"] = ids
                segment["asset_refs_repaired"] = True
                repaired += 1

    if _depth < 2 and (repaired or reused):
        followup = reconcile_asset_relations(assets, segments, reusable_assets, series_id, _depth + 1)
        repaired += int(followup.get("repaired_relation_count") or 0)
        reused += int(followup.get("reused_asset_count") or 0)
    return {"repaired_relation_count": repaired, "reused_asset_count": reused}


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
    reserved_parsed_ids = {
        str(asset.get("id") or "") for asset in parsed_assets if str(asset.get("id") or "")
    }
    reuse_count = 0

    for asset in parsed_assets:
        source = None
        if not (asset.get("state_variant") or asset.get("base_asset_id")):
            source = reusable_base.get(_base_match_key(asset))
        if source:
            old_id = str(asset.get("id", ""))
            new_id = str(source.get("id", old_id))
            # Asset numbers are episode-local in older projects. Reusing a
            # previous episode's C03/V03 must not overwrite an unrelated C03/V03
            # already assigned in the current analysis.
            if new_id != old_id and (new_id in reserved_parsed_ids or new_id in merged_ids):
                new_id = old_id
            id_map[old_id] = new_id
            reused = {
                **source,
                "id": new_id,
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
        if new_id != old_id and (new_id in reserved_parsed_ids or new_id in merged_ids):
            new_id = old_id
        id_map[old_id] = new_id
        reused = {
            **source,
            "id": new_id,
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

    # Batched analysis may emit only a state card while relying on a base card
    # established in an earlier episode (for example ``C01_race`` with
    # ``base_asset_id=C01``). Segments normally reference the state card rather
    # than its inherited base, so the later segment-reference recovery cannot
    # see that C01 is required. Restore a missing parent from the series assets
    # before validation. Never choose between semantically different assets
    # that happen to share an episode-local ID.
    def select_reusable_parent(base_id: str, dependents: list[dict]) -> dict | None:
        dependent_types = {str(item.get("type") or "") for item in dependents}
        candidates = [
            item for item in reusable_assets
            if str(item.get("id") or "") == base_id
            and str(item.get("type") or "") in dependent_types
        ]
        if not candidates:
            return None

        preferred_projects = {
            str(item.get("source_project_id") or item.get("reused_from_project_id") or "")
            for item in dependents
            if str(item.get("source_project_id") or item.get("reused_from_project_id") or "")
        }
        same_source = [
            item for item in candidates
            if str(item.get("source_project_id") or "") in preferred_projects
        ]
        if same_source:
            candidates = same_source

        name_matches = []
        for candidate in candidates:
            candidate_name = normalize_asset_name(str(candidate.get("name") or ""))
            if candidate_name and any(
                normalize_asset_name(str(item.get("name") or "")).startswith(candidate_name)
                for item in dependents
            ):
                name_matches.append(candidate)
        if name_matches:
            candidates = name_matches

        semantic_keys = {
            (
                str(item.get("type") or ""),
                normalize_asset_name(str(item.get("name") or "")),
                str(item.get("base_asset_id") or ""),
            )
            for item in candidates
        }
        if len(semantic_keys) != 1:
            return None
        return max(
            candidates,
            key=lambda item: (
                bool(item.get("status") == "ready" and item.get("path")),
                bool(item.get("path")),
            ),
        )

    def select_current_parent(dependents: list[dict]) -> dict | None:
        dependent_types = {str(item.get("type") or "") for item in dependents}
        dependent_names = [
            normalize_asset_name(str(item.get("name") or ""))
            for item in dependents
        ]
        candidates = []
        for item in merged:
            if item.get("base_asset_id") or item.get("state_variant"):
                continue
            if str(item.get("type") or "") not in dependent_types:
                continue
            candidate_name = normalize_asset_name(str(item.get("name") or ""))
            if len(candidate_name) < 2:
                continue
            if dependent_names and all(name.startswith(candidate_name) for name in dependent_names):
                candidates.append(item)
        return candidates[0] if len(candidates) == 1 else None

    while True:
        missing_parents: dict[str, list[dict]] = {}
        for asset in merged:
            base_id = str(asset.get("base_asset_id") or "").strip()
            if base_id and base_id not in merged_ids:
                missing_parents.setdefault(base_id, []).append(asset)
        restored = False
        for base_id, dependents in missing_parents.items():
            current_parent = select_current_parent(dependents)
            if current_parent is not None:
                current_parent_id = str(current_parent.get("id") or "")
                for dependent in dependents:
                    dependent["base_asset_id"] = current_parent_id
                    dependent["schema_repair"] = "unique_current_entity_name_binding"
                restored = True
                continue
            source = select_reusable_parent(base_id, dependents)
            if source is None:
                continue
            reused = {
                **source,
                "id": base_id,
                "reuse_status": "reused",
                "reused_from_asset_id": source.get("id", ""),
                "reused_from_project_id": source.get("source_project_id", ""),
                "series_id": series_id,
            }
            reused["library_asset_id"] = asset_library_id(series_id, reused)
            merged.append(reused)
            merged_ids.add(base_id)
            reuse_count += 1
            restored = True
        if not restored:
            break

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

    # A long-script batch can emit a named entity voice while omitting the
    # corresponding visual entity card (for example ``卡博士 音色`` without
    # ``卡博士``). If the exact named entity already exists in this series,
    # reuse it deterministically and bind the voice. This is intentionally an
    # exact-name repair: ambiguous character/vehicle/prop matches remain
    # blocking instead of being guessed.
    reusable_entities_by_name: dict[str, list[dict]] = {}
    for asset in reusable_assets:
        if asset.get("type") not in {"character", "vehicle", "prop"} or asset.get("base_asset_id"):
            continue
        key = normalize_asset_name(str(asset.get("name") or ""))
        if key:
            reusable_entities_by_name.setdefault(key, []).append(asset)

    def allocate_entity_id(asset_type: str) -> str:
        prefix = {"character": "C", "vehicle": "VHC", "prop": "P"}.get(asset_type, "A")
        numbers = [
            int(match.group(1))
            for asset_id in merged_ids
            if (match := re.fullmatch(rf"{re.escape(prefix)}(\d+)", asset_id, re.I))
        ]
        number = max(numbers, default=0) + 1
        candidate = f"{prefix}{number:02d}"
        while candidate in merged_ids:
            number += 1
            candidate = f"{prefix}{number:02d}"
        return candidate

    for voice in list(merged):
        if voice.get("type") != "sound" or str(voice.get("voice_scope") or "entity").lower() == "global":
            continue
        voice_name = normalize_asset_name(re.sub(r"\s*音色\s*$", "", str(voice.get("name") or "")))
        if not voice_name:
            continue
        current_owner_id = str(voice.get("character_asset_id") or "").strip()
        current_owner = next(
            (asset for asset in merged if str(asset.get("id") or "") == current_owner_id),
            None,
        )
        current_owner_valid = bool(
            current_owner
            and current_owner.get("type") in {"character", "vehicle", "prop"}
            and not current_owner.get("base_asset_id")
        )
        if current_owner_valid and normalize_asset_name(str(current_owner.get("name") or "")) == voice_name:
            continue
        current_matches = [
            asset for asset in merged
            if asset.get("type") in {"character", "vehicle", "prop"}
            and not asset.get("base_asset_id")
            and normalize_asset_name(str(asset.get("name") or "")) == voice_name
        ]
        owner: dict | None = current_matches[0] if len(current_matches) == 1 else None
        repair_reason = "current_entity_name_binding" if owner is not None else ""
        if owner is None and not current_matches and len(voice_name) >= 2:
            form_matches = [
                asset for asset in merged
                if asset.get("type") in {"character", "vehicle", "prop"}
                and not asset.get("base_asset_id")
                and normalize_asset_name(str(asset.get("name") or "")).startswith(voice_name)
            ]
            if len(form_matches) == 1:
                owner = form_matches[0]
                repair_reason = "unique_current_entity_name_binding"
        if owner is None and not current_matches:
            candidates = reusable_entities_by_name.get(voice_name, [])
            candidate_types = {str(item.get("type") or "") for item in candidates}
            if candidates and len(candidate_types) == 1:
                source = max(
                    candidates,
                    key=lambda item: (
                        bool(item.get("status") == "ready" and item.get("path")),
                        bool(item.get("path")),
                    ),
                )
                source_id = str(source.get("id") or "")
                existing = next((item for item in merged if str(item.get("id") or "") == source_id), None)
                if existing and (
                    existing.get("type") != source.get("type")
                    or normalize_asset_name(str(existing.get("name") or "")) != voice_name
                ):
                    source_id = allocate_entity_id(str(source.get("type") or ""))
                owner = {
                    **source,
                    "id": source_id,
                    "reuse_status": "reused",
                    "reused_from_asset_id": source.get("id", ""),
                    "reused_from_project_id": source.get("source_project_id", ""),
                    "series_id": series_id,
                }
                owner["library_asset_id"] = asset_library_id(series_id, owner)
                merged.append(owner)
                merged_ids.add(source_id)
                reuse_count += 1
                repair_reason = "reused_entity_name_binding"
        if owner is None:
            # Preserve an explicit valid binding when the names are aliases and
            # no exact deterministic replacement exists.
            if current_owner_valid:
                continue
            continue
        owner_id = str(owner.get("id") or "")
        voice["character_asset_id"] = owner_id
        voice["voice_scope"] = "entity"
        voice["schema_repair"] = repair_reason or "current_entity_name_binding"
        voice_id = str(voice.get("id") or "")
        for segment in segments:
            ids = [str(item) for item in segment.get("asset_ids", [])]
            if voice_id not in ids or owner_id in ids:
                continue
            ids.insert(ids.index(voice_id), owner_id)
            segment["asset_ids"] = ids
            segment["asset_refs_repaired"] = True

    return merged, {"reused_asset_count": reuse_count, "series_id": series_id}
