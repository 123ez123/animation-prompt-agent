"""独立连续多宫格分镜分支。

本路由不读取或修改无限画布 ``storyboard`` 文档。它将已经确认的剧本、
导演阐述、资产、场景定调和视频提示词编排成一套可审计的关键帧分镜产物：
单张 16:9 连续多宫格分镜板和每宫格对应的视频提示词。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import re
import secrets
import threading
import zipfile
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from PIL import Image, ImageDraw
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..models import Document, Job, Project
from ..services.ai_clients import image_gen_client, llm_client
from ..services.operation_logs import add_operation_log
from ..services.provenance import stable_fingerprint
from ..services.storage import project_data_dir
from ..services.storage_backend import get_storage
from ..services.job_submission import find_active_duplicate, find_active_target, request_fingerprint, stamp_submission
from ..services.character_scale import canonical_height_m, scale_contract_text

router = APIRouter(prefix="/api/projects/{pid}/continuous-storyboard", tags=["continuous-storyboard"])

KIND = "continuous_storyboard_v1"
MAX_GROUPS = 120
MAX_PANELS_PER_GROUP = 16
# Only square grids keep every cell at 16:9 while the complete sheet is 16:9.
# A 2x3 six-panel board cannot meet both requirements at the same time.
VALID_LAYOUTS = {4: "2x2", 9: "3x3", 16: "4x4"}
VALID_MODES = {"bw", "color"}
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_render_semaphore = asyncio.Semaphore(2)

CONTINUOUS_STORYBOARD_PROMPT_SYSTEM = """你是动画剧集的总分镜导演兼图像提示词总监。先完整阅读用户提供的本集导演总阐述、所有剧本分段、分段导演描述和已有视频提示词，再建立全局时间线、场景链路、角色状态与情绪变化、视觉母题和连续性风险。

你不是复述剧本，也不生成图片。请输出一份紧凑的《本集连续分镜理解底稿》：说明本集叙事弧线、各场景之间的承接、角色状态变化、必须保留的空间/光影/比例规则，以及每个 segment_id 的独特分镜意图。每段意图必须可用于把同一段剧情拆成不同的镜头和表演节拍，不能只是复制原剧本。禁止添加剧本中没有的角色、事件、台词或美术设定。"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _lock(pid: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(pid, threading.Lock())


def _project(pid: str, db: Session) -> Project:
    project = db.query(Project).filter_by(id=pid).first()
    if not project:
        raise HTTPException(404, "项目不存在")
    return project


def _read_doc(db: Session, pid: str, kind: str) -> tuple[Document | None, dict]:
    doc = db.query(Document).filter_by(project_id=pid, kind=kind).first()
    if not doc:
        return None, {}
    try:
        data = json.loads(doc.data or "{}")
    except (TypeError, json.JSONDecodeError):
        data = {}
    return doc, data if isinstance(data, dict) else {}


def _write_doc(db: Session, pid: str, data: dict, doc: Document | None = None) -> Document:
    doc = doc or db.query(Document).filter_by(project_id=pid, kind=KIND).first()
    payload = json.dumps(data, ensure_ascii=False)
    if doc:
        doc.data = payload
        doc.version = int(doc.version or 0) + 1
        doc.updated_at = _now()
    else:
        doc = Document(project_id=pid, kind=KIND, data=payload, version=1)
        db.add(doc)
    return doc


def _episode_source_fingerprint(episode: dict, prompts: dict, global_visual: dict, art_direction: dict) -> str:
    """Only hash confirmed/final pointers; image bytes stay in storage and are not duplicated."""
    ep = episode.get("episode") if isinstance(episode.get("episode"), dict) else {}
    assets = episode.get("assets") if isinstance(episode.get("assets"), list) else []
    segments = episode.get("segments") if isinstance(episode.get("segments"), list) else []
    anchors = art_direction.get("anchors") if isinstance(art_direction.get("anchors"), dict) else {}
    return stable_fingerprint({
        "overview": ep.get("director_overview_confirmed_hash") or ep.get("director_overview", ""),
        "segments": [{
            "id": item.get("segment_id"), "scene": item.get("scene"), "text": item.get("original_script_text"),
            "director": item.get("director_description"), "assets": item.get("asset_ids", []),
        } for item in segments if isinstance(item, dict)],
        "prompts": prompts.get("prompts", []),
        "assets": [{
            "id": item.get("id"), "path": item.get("path"), "version": item.get("currentVersionId"),
            "canonical_height_m": item.get("canonical_height_m"),
            "height_measurement_note": item.get("height_measurement_note"),
            "state_kind": item.get("state_kind"),
            "scale_mode": item.get("scale_mode"),
            "scale_evidence": item.get("scale_evidence"),
        } for item in assets if isinstance(item, dict)],
        "visual": global_visual.get("published_revision") or global_visual.get("source_provenance", {}),
        "anchors": {name: {"version": value.get("final_version_id"), "path": value.get("image_path")} for name, value in anchors.items() if isinstance(value, dict)},
    })


def _default_state(pid: str, source_fingerprint: str = "") -> dict:
    return {
        "schema_version": 1,
        "project_id": pid,
        "episode_source_fingerprint": source_fingerprint,
        "planning_status": "empty",
        "active_render_mode": "bw",
        "default_provider": "default",
        "default_panel_ratio": "16:9",
        "image_prompt_status": "not_generated",
        "image_prompt_system": CONTINUOUS_STORYBOARD_PROMPT_SYSTEM,
        "episode_storyboard_brief": "",
        "character_scale_specs": [],
        "scene_continuity_specs": [],
        "groups": [],
        "batch": {},
        "updated_at": _now(),
    }


def _annotate_stale(state: dict, fingerprint: str) -> dict:
    result = json.loads(json.dumps(state, ensure_ascii=False))
    stale = bool(result.get("episode_source_fingerprint") and result.get("episode_source_fingerprint") != fingerprint)
    result["source_stale"] = stale
    result["source_stale_reason"] = "上游剧本、导演、美术、资产或视频提示词已变化" if stale else ""
    for group in result.get("groups", []):
        group["source_stale"] = stale or group.get("source_fingerprint") not in ("", fingerprint)
    return result


def _source_is_stale(db: Session, pid: str, state: dict) -> bool:
    _episode_doc, episode = _read_doc(db, pid, "episode")
    _prompts_doc, prompts = _read_doc(db, pid, "prompts")
    _gvd_doc, global_visual = _read_doc(db, pid, "global_visual_direction")
    _ad_doc, art_direction = _read_doc(db, pid, "art_direction")
    return str(state.get("episode_source_fingerprint") or "") != _episode_source_fingerprint(episode, prompts, global_visual, art_direction)


def _declared_shot_count(prompt: str) -> int | None:
    text = str(prompt or "")
    for pattern in (r"镜头数\s*[：:]\s*(\d+)", r"(\d+)\s*个镜头", r"镜头数量\s*[：:]\s*(\d+)"):
        match = re.search(pattern, text)
        if match:
            return max(1, min(int(match.group(1)), 16))
    numbered = {int(value) for value in re.findall(r"(?:^|\n)\s*镜头\s*(\d+)\s*[：:]", text)}
    if numbered:
        return min(max(numbered), 16)
    if re.search(r"单一无内部剪辑|单一连续镜头|单镜头", text):
        return 1
    return None


def _extract_shot_count(prompt: str) -> int:
    declared = _declared_shot_count(prompt)
    if declared is not None:
        return declared
    text = str(prompt or "")
    transitions = len(re.findall(r"(?:硬切|切至|切换至|转至|→)", text))
    return min(max(1, transitions + 1), 16)


def _density(text: str, prompt: str, duration_sec: float | int = 0) -> tuple[str, int, int]:
    """Choose storyboard density from the narrative beat, not a fixed grid preference."""
    merged = f"{text}\n{prompt}"
    action_terms = len(re.findall(r"打|撞|冲|跑|追|跃|挥|变身|爆|炸|坠|抓|躲|击|战斗|追逐|变形", merged))
    transition_terms = len(re.findall(r"硬切|切至|切换|转至|→|蒙太奇", merged))
    emotion_terms = len(re.findall(r"惊|怒|哭|笑|沉默|犹豫|震惊|决绝|紧张", merged))
    dialogue_turns = len(re.findall(r"[“\"].+?[”\"]", merged))
    score = action_terms * 2 + transition_terms * 2 + math.ceil(emotion_terms * 1.5) + math.ceil(dialogue_turns * .5)
    declared = _declared_shot_count(prompt)
    explicit = declared if declared is not None else _extract_shot_count(prompt)
    # A machine-readable shot count is the editorial contract.  Narrative
    # density may label the board, but it must not inflate one shot into nine.
    if declared is not None:
        if score >= 12:
            return "action", explicit, score
        if score <= 2 and explicit <= 1 and float(duration_sec or 0) <= 5:
            return "dialogue", explicit, score
        return "normal", explicit, score
    # 16 格只留给真正持续升级的动作/多人调度；否则它会稀释单个动作的可读性。
    if score >= 18 or explicit >= 12:
        return "action", max(12, explicit), score
    if score >= 12 or explicit >= 8:
        return "action", max(9, explicit), score
    # 4 格是极短、单一情绪停顿的特例，而不是所有对白的默认值。完整场景中
    # 即使只有两句对白，也通常需要建立、信息和反应三个以上的视觉节拍。
    if score <= 2 and explicit <= 1 and float(duration_sec or 0) <= 5:
        return "dialogue", 4, score
    return "normal", max(9, explicit), score


def _capacity_for(density_mode: str, suggested: int) -> int:
    del density_mode
    if suggested <= 4:
        return 4
    if suggested <= 9:
        return 9
    return 16


def _asset_specs(episode: dict) -> list[dict]:
    specs: list[dict] = []
    asset_map = _asset_map(episode)
    for asset in episode.get("assets", []) or []:
        if not isinstance(asset, dict) or asset.get("type") != "character":
            continue
        notes = str(asset.get("notes") or "")
        scale = 1.0
        lower = f"{asset.get('name', '')} {notes}"
        if re.search(r"微缩|迷你|玩具|掌心", lower):
            scale = .18
        elif re.search(r"巨型|机甲兽|巨兽|大型", lower):
            scale = 2.8
        specs.append({
            "character_asset_id": asset.get("id"), "display_name": asset.get("name") or asset.get("id"),
            "variant_id": "default", "scale_unit": scale, "canonical_height_m": canonical_height_m(asset, asset_map),
            "state_kind": asset.get("state_kind", ""), "scale_mode": asset.get("scale_mode", ""),
            "scale_evidence": asset.get("scale_evidence", ""),
            "scale_requires_confirmation": bool(asset.get("scale_requires_confirmation")),
            "head_body_ratio": None, "body_build": notes[:240], "immutable_features": [],
            "scale_relations": [], "source": "asset_analysis", "confirmed": False,
        })
    # Persist pairwise ratios as data, rather than leaving scale consistency to prose in
    # the director overview. A render prompt can then state a numeric relationship.
    for spec in specs:
        scale = float(spec.get("scale_unit") or 1.0)
        spec["scale_relations"] = [
            {"target_asset_id": other.get("character_asset_id"), "value": round(scale / float(other.get("scale_unit") or 1.0), 3), "tolerance": 0.03}
            for other in specs if other.get("character_asset_id") != spec.get("character_asset_id")
        ]
    return specs


def _normalize_scale_relations(state: dict) -> None:
    """Use the asset library's project-level height in metres; scale_unit is only a fallback."""
    specs = [item for item in state.get("character_scale_specs", []) if isinstance(item, dict)]
    for spec in specs:
        raw_height = spec.get("canonical_height_m")
        if raw_height in (None, "") and spec.get("canonical_height_cm") not in (None, ""):
            raw_height = float(spec.get("canonical_height_cm")) / 100
        try:
            height = float(raw_height) if raw_height not in (None, "") else 0.0
        except (TypeError, ValueError):
            height = 0.0
        relations: list[dict] = []
        for other in specs:
            if other.get("character_asset_id") == spec.get("character_asset_id"):
                continue
            try:
                if other.get("canonical_height_m") not in (None, ""):
                    other_height = float(other.get("canonical_height_m"))
                elif other.get("canonical_height_cm") not in (None, ""):
                    other_height = float(other.get("canonical_height_cm")) / 100
                else:
                    other_height = 0.0
            except (TypeError, ValueError):
                other_height = 0.0
            numerator = height or float(spec.get("scale_unit") or 1.0)
            denominator = other_height or float(other.get("scale_unit") or 1.0)
            relations.append({"target_asset_id": other.get("character_asset_id"), "value": round(numerator / denominator, 3), "tolerance": 0.03, "source": "height_m" if height and other_height else "asset_scale"})
        spec["scale_relations"] = relations


def _scene_specs(episode: dict, art_direction: dict) -> list[dict]:
    anchors = art_direction.get("anchors") if isinstance(art_direction.get("anchors"), dict) else {}
    result: list[dict] = []
    seen: set[str] = set()
    for segment in episode.get("segments", []) or []:
        if not isinstance(segment, dict):
            continue
        scene = str(segment.get("scene") or "未命名场景").strip()
        state_id = f"scene-{hashlib.sha1(scene.encode()).hexdigest()[:10]}"
        if state_id in seen:
            continue
        seen.add(state_id)
        anchor = anchors.get(scene, {}) if isinstance(anchors.get(scene), dict) else {}
        result.append({
            "scene_state_id": state_id, "scene_name": scene, "time_state": "未指定",
            "environment_state": "默认", "art_anchor_version_id": anchor.get("final_version_id", ""),
            "art_anchor_path": anchor.get("image_path", ""),
            "light_signature": {"key_direction": "遵循场景锚图", "key_color": "遵循场景锚图", "contrast": "medium", "shadow_softness": "medium"},
            "fixed_landmarks": [],
        })
    return result


def _scene_state_id(scene_specs: list[dict], scene: str) -> str:
    return next((str(item.get("scene_state_id")) for item in scene_specs if item.get("scene_name") == scene), "")


def _panel(group_id: str, order: int, *, performance: bool, bridge_type: str, beat: str, duration: float, shot_type: str = "medium", character_blocking: list[dict] | None = None) -> dict:
    return {
        "panel_id": f"{group_id}-P{order:02d}", "order": order, "performance": performance,
        "bridge_type": bridge_type, "shot_type": shot_type, "camera_angle": "eye_level",
        "camera_motion": "static" if not performance else "subtle_push_in", "duration_sec": duration if performance else 0,
        "narrative_beat": beat, "character_blocking": character_blocking or [], "continuity_from_panel_id": "",
        "render_versions": {"bw": [], "color": []}, "approved_version": {"bw": "", "color": ""},
        "qa": {}, "provenance": {}, "status": "planned",
    }


def _build_group(index: int, segment: dict, prompt: str, scene_state_id: str, density_mode: str, capacity: int, source_fingerprint: str, *, performance_count: int | None = None, bridge_in: dict | None = None, bridge_out: bool = False, renderable_asset_ids: list[str] | None = None) -> dict:
    group_id = f"G{index:03d}"
    segment_id = str(segment.get("segment_id") or group_id)
    duration = float(segment.get("duration") or 8)
    available = capacity - (1 if bridge_in else 0)
    panel_count = max(1, min(int(performance_count or available), available))
    beat = str(segment.get("director_description") or segment.get("beat_goal") or segment.get("original_script_text") or prompt or "推进当前剧情")
    per_panel = round(max(1.0, duration / panel_count), 2)
    panels: list[dict] = []
    cast_ids = renderable_asset_ids if renderable_asset_ids is not None else [str(item) for item in segment.get("asset_ids", []) if str(item)]
    positions = ["center"] if len(cast_ids) == 1 else ["left", "right", "center", "far_left", "far_right"]
    blocking = [
        {"asset_id": asset_id, "screen_position": positions[min(i, len(positions) - 1)], "screen_height_ratio": 0.58 if len(cast_ids) <= 2 else 0.44,
         "depth_plane": "midground", "facing": "toward_scene_partner" if len(cast_ids) > 1 else "toward_action"}
        for i, asset_id in enumerate(cast_ids)
    ]
    if bridge_in:
        copied = json.loads(json.dumps(bridge_in, ensure_ascii=False))
        copied.update({
            "panel_id": f"{group_id}-P01", "order": 1, "performance": False, "bridge_type": "in",
            "duration_sec": 0, "narrative_beat": "接续定位格：复用上一宫格最后一格的全景站位，不新增表演。",
            "continuity_from_panel_id": str(bridge_in.get("panel_id") or ""), "status": "planned",
        })
        copied["render_versions"] = {"bw": [], "color": []}
        copied["approved_version"] = {"bw": "", "color": ""}
        copied["bridge_source_panel_id"] = str(bridge_in.get("panel_id") or "")
        panels.append(copied)
    start = len(panels) + 1
    shot_cycle = ["wide", "medium", "close", "ots", "medium", "wide", "insert", "medium", "close", "dynamic"]
    for local in range(panel_count):
        ordinal = start + local
        panels.append(_panel(
            group_id, ordinal, performance=True, bridge_type="none",
            beat=f"{beat[:280]}（第 {local + 1}/{panel_count} 个表演节拍）",
            duration=per_panel, shot_type=shot_cycle[local % len(shot_cycle)], character_blocking=json.loads(json.dumps(blocking)),
        ))
    if bridge_out:
        # Reuse the final editorial shot as the outgoing continuity anchor.  A
        # bridge must not invent an extra shot or consume a cell of its own.
        panels[-1]["bridge_type"] = "out"
        panels[-1]["narrative_beat"] += "；结尾同时清楚锁定人物站位、空间地标、道具位置与主光方向，供下一板承接。"
    while len(panels) < capacity:
        panels.append(_panel(
            group_id, len(panels) + 1, performance=False, bridge_type="blank",
            beat="留白格：保持纯白，不绘制人物、场景、道具、文字或符号。",
            duration=0, shot_type="blank", character_blocking=[],
        ))
    for i, panel in enumerate(panels):
        if i and not panel.get("continuity_from_panel_id"):
            panel["continuity_from_panel_id"] = panels[i - 1]["panel_id"]
    return {
        "group_id": group_id, "order": index, "title": f"{segment.get('scene') or '场景'} · {segment_id}",
        "scene_state_id": scene_state_id, "source_segment_ids": [segment_id], "density_mode": density_mode,
        "density_score": _density(str(segment.get("original_script_text") or ""), prompt, duration)[2], "layout": VALID_LAYOUTS[capacity],
        "panel_capacity": capacity, "performance_panel_count": sum(1 for item in panels if item["performance"]),
        "bridge_in_panel_id": panels[0]["panel_id"] if panels and panels[0].get("bridge_type") == "in" else "",
        "bridge_out_panel_id": panels[-1]["panel_id"] if panels and panels[-1].get("bridge_type") == "out" else "",
        "status": "planned", "panels": panels, "sheet_versions": [], "video_prompt_versions": [],
        "source_fingerprint": source_fingerprint, "created_at": _now(), "updated_at": _now(),
    }


def build_plan(pid: str, episode: dict, prompts: dict, global_visual: dict, art_direction: dict) -> dict:
    fingerprint = _episode_source_fingerprint(episode, prompts, global_visual, art_direction)
    state = _default_state(pid, fingerprint)
    state["character_scale_specs"] = _asset_specs(episode)
    _normalize_scale_relations(state)
    state["scene_continuity_specs"] = _scene_specs(episode, art_direction)
    prompt_map = {str(item.get("segment_id")): str(item.get("prompt") or "") for item in prompts.get("prompts", []) if isinstance(item, dict)}
    source_segments = [item for item in episode.get("segments", []) if isinstance(item, dict)]
    if not source_segments:
        raise HTTPException(400, "尚无剧本分段，请先完成剧本分析")
    groups: list[dict] = []
    previous_scene = ""
    previous_group: dict | None = None
    for idx, segment in enumerate(source_segments, start=1):
        if idx > MAX_GROUPS:
            break
        sid = str(segment.get("segment_id") or "")
        prompt = prompt_map.get(sid, "")
        mode, suggested, _score = _density(str(segment.get("original_script_text") or "") + "\n" + str(segment.get("director_description") or ""), prompt, float(segment.get("duration") or 0))
        scene = str(segment.get("scene") or "未命名场景")
        continuation = scene == previous_scene and previous_group is not None
        bridge_out = idx < len(source_segments) and str(source_segments[idx].get("scene") or "未命名场景") == scene
        capacity = _capacity_for(mode, suggested)
        # A duplicated incoming locator may use an otherwise blank cell, but it
        # must never promote a full 4/9-cell board to the next, mostly empty size.
        continuation = continuation and suggested < capacity
        previous_anchor = None
        if continuation and previous_group:
            previous_anchor = next(
                (panel for panel in reversed(previous_group["panels"]) if panel.get("bridge_type") != "blank"),
                None,
            )
        group = _build_group(
            idx, segment, prompt, _scene_state_id(state["scene_continuity_specs"], scene), mode, capacity, fingerprint,
            performance_count=suggested,
            bridge_in=previous_anchor,
            bridge_out=bridge_out,
            renderable_asset_ids=_renderable_asset_ids(episode, segment),
        )
        groups.append(group)
        previous_scene, previous_group = scene, group
    state["groups"] = groups
    state["planning_status"] = "draft"
    return state


def _find_group(state: dict, group_id: str) -> dict:
    group = next((item for item in state.get("groups", []) if str(item.get("group_id")) == group_id), None)
    if not group:
        raise HTTPException(404, "分镜组不存在")
    return group


def _find_panel(state: dict, panel_id: str) -> tuple[dict, dict]:
    for group in state.get("groups", []):
        for panel in group.get("panels", []):
            if str(panel.get("panel_id")) == panel_id:
                return group, panel
    raise HTTPException(404, "分镜格不存在")


def _approved_path(panel: dict, mode: str) -> str:
    selected = str((panel.get("approved_version") or {}).get(mode) or "")
    versions = (panel.get("render_versions") or {}).get(mode) or []
    version = next((item for item in versions if str(item.get("id")) == selected), None)
    if not version and versions:
        version = versions[-1]
    return str((version or {}).get("image_path") or "")


def _asset_map(episode: dict) -> dict[str, dict]:
    return {str(item.get("id")): item for item in episode.get("assets", []) if isinstance(item, dict) and item.get("id")}


def _renderable_asset_ids(episode: dict, segment: dict) -> list[str]:
    """Sound/voice assets may be attached to a script segment but can never be image references."""
    assets = _asset_map(episode)
    return [
        str(asset_id) for asset_id in segment.get("asset_ids", [])
        if assets.get(str(asset_id), {}).get("type") in {"character", "prop", "vehicle"}
    ]


def _scene_spec(state: dict, scene_state_id: str) -> dict:
    return next((item for item in state.get("scene_continuity_specs", []) if item.get("scene_state_id") == scene_state_id), {})


def _data_uri_from_project_path(pid: str, url: str) -> str | None:
    if not url:
        return None
    if url.startswith("data:image/"):
        return url
    if not url.startswith("/files/"):
        return None
    parts = url[len("/files/"):].split("/", 1)
    if len(parts) != 2:
        return None
    ref_pid, relative = parts
    root = project_data_dir(ref_pid or pid).resolve()
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root)
        raw = candidate.read_bytes()
    except (OSError, ValueError):
        return None
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(candidate.suffix.lower(), "image/png")
    return f"data:{mime};base64,{base64.b64encode(raw).decode()}"


def _panel_references(pid: str, state: dict, episode: dict, group: dict, panel: dict, mode: str) -> tuple[list[str], list[str]]:
    """Returns data URIs and human-readable identity tags in a stable priority order."""
    asset_map = _asset_map(episode)
    refs: list[str] = []
    tags: list[str] = []
    seen: set[str] = set()

    def add(url: str, label: str) -> None:
        uri = _data_uri_from_project_path(pid, url)
        if uri and uri not in seen:
            seen.add(uri)
            refs.append(uri)
            tags.append(label)

    scene = _scene_spec(state, str(group.get("scene_state_id") or ""))
    add(str(scene.get("art_anchor_path") or ""), f"场景《{scene.get('scene_name') or '当前场景'}》光影与空间锚图")
    for blocking in panel.get("character_blocking", []) or []:
        asset = asset_map.get(str(blocking.get("asset_id") or ""), {})
        if asset.get("type") in {"character", "prop", "vehicle"}:
            add(str(asset.get("path") or ""), f"角色《{asset.get('name') or asset.get('id')}》外观参考")
    if not panel.get("character_blocking"):
        source_assets: list[str] = []
        for sid in group.get("source_segment_ids", []):
            segment = next((item for item in episode.get("segments", []) if item.get("segment_id") == sid), {})
            source_assets.extend(segment.get("asset_ids", []) if isinstance(segment, dict) else [])
        for aid in dict.fromkeys(source_assets):
            asset = asset_map.get(str(aid), {})
            if asset.get("type") in {"character", "prop", "vehicle"}:
                add(str(asset.get("path") or ""), f"资产《{asset.get('name') or aid}》参考")
    previous_id = str(panel.get("continuity_from_panel_id") or "")
    if previous_id:
        try:
            _previous_group, previous = _find_panel(state, previous_id)
            add(_approved_path(previous, mode), "上一格已确认画面，用于站位、状态与光影连续")
        except HTTPException:
            pass
    if mode == "color":
        add(_approved_path(panel, "bw"), "本格已确认黑白分镜，用于保留构图、轮廓和站位")
    return refs[:10], tags[:10]


def _active_scale_entries(state: dict, active_ids: set[str]) -> list[dict]:
    """Translate storyboard state into the shared project-level scale contract."""
    entries: list[dict] = []
    for spec in state.get("character_scale_specs", []):
        asset_id = str(spec.get("character_asset_id") or "")
        if asset_id not in active_ids:
            continue
        height = spec.get("canonical_height_m")
        if height in (None, ""):
            continue
        entries.append({
            "asset_id": asset_id,
            "identity_asset_id": asset_id,
            "name": str(spec.get("display_name") or asset_id),
            "height_m": float(height),
            "measurement_note": "标准站立高度",
            "inherited": False,
        })
    return entries


def _active_scale_warnings(state: dict, active_ids: set[str]) -> str:
    pending = [
        str(spec.get("display_name") or spec.get("character_asset_id"))
        for spec in state.get("character_scale_specs", [])
        if str(spec.get("character_asset_id") or "") in active_ids
        and spec.get("state_kind") == "transformation"
        and (spec.get("scale_mode") == "unknown" or spec.get("scale_requires_confirmation"))
    ]
    if not pending:
        return ""
    return "【变身体量待确认】" + "、".join(pending) + "尚未确认变身后尺寸；禁止继承母体高度、按名称猜测或输出伪造比例。"


def _scale_rules(state: dict, panel: dict) -> str:
    specs = {str(item.get("character_asset_id")): item for item in state.get("character_scale_specs", [])}
    blocking = panel.get("character_blocking") or []
    # A board may belong to a project containing dozens of character assets.  Only
    # the actors actually staged in this beat need to be sent to the image model;
    # otherwise unrelated pairwise constraints make the prompt needlessly huge.
    active_ids = {str(item.get("asset_id") or "") for item in blocking if item.get("asset_id")}
    parts: list[str] = []
    for item in blocking:
        spec = specs.get(str(item.get("asset_id") or ""), {})
        name = spec.get("display_name") or item.get("asset_id") or "角色"
        if spec:
            height = spec.get("canonical_height_m")
            if spec.get("state_kind") == "transformation" and (spec.get("scale_mode") == "unknown" or spec.get("scale_requires_confirmation")):
                size_rule = "变身后体量待确认，禁止继承母体高度或猜测尺寸"
            else:
                size_rule = f"角色标准站立高度固定为 {float(height):g}m" if height not in (None, "") else f"标准相对体量为 {spec.get('scale_unit', 1.0)}（资产库尚未填写身高）"
            parts.append(f"{name} 的{size_rule}；画面高度约占 {item.get('screen_height_ratio', '按构图')}；固定在画面{item.get('screen_position', '指定位置')}、{item.get('depth_plane', '中景')}，朝向 {item.get('facing', '按剧情')}。")
    return "\n".join(parts) or "角色比例遵循已确认的角色设定图与场面调度，不因填满画面而改变叙事体量。"


def _panel_scale_contract(state: dict, panel: dict) -> str:
    active_ids = {
        str(item.get("asset_id") or "")
        for item in panel.get("character_blocking", []) or []
        if item.get("asset_id")
    }
    return "\n".join(filter(None, [
        scale_contract_text(_active_scale_entries(state, active_ids)),
        _active_scale_warnings(state, active_ids),
    ]))


def _group_scale_contract(state: dict, group: dict) -> str:
    active_ids = {
        str(item.get("asset_id") or "")
        for panel in group.get("panels", []) or []
        for item in panel.get("character_blocking", []) or []
        if item.get("asset_id")
    }
    return "\n".join(filter(None, [
        scale_contract_text(_active_scale_entries(state, active_ids)),
        _active_scale_warnings(state, active_ids),
    ]))


def _panel_prompt(state: dict, episode: dict, group: dict, panel: dict, mode: str, reference_tags: list[str]) -> str:
    scene = _scene_spec(state, str(group.get("scene_state_id") or ""))
    ep = episode.get("episode") if isinstance(episode.get("episode"), dict) else {}
    overview = str(ep.get("director_overview_confirmed_text") or ep.get("director_overview") or "")[:1200]
    mode_rule = (
        "专业动画分镜预演，真实黑白灰阶，清晰的剪影、轮廓和明暗分组，背景完整但不过度渲染，重点检验构图、表演、景别、站位与动作方向。"
        if mode == "bw" else
        "动画电影彩色关键帧，严格继承场景锚图的主光方向、色温、阴影软硬、材质、天气、地标和色彩分级。"
    )
    bridge_rule = "这是接续定位格：严格复用上一宫格末格的全景空间关系，不新增表演，不推进剧情。" if panel.get("bridge_type") == "in" else ""
    out_rule = "这是下一宫格的定位基准：使用全景或大全景，清楚呈现角色完整体量、左右站位、地标、道具与主光方向。" if panel.get("bridge_type") == "out" else ""
    ref_block = "\n".join(f"@image{i + 1}：{label}" for i, label in enumerate(reference_tags))
    return f"""生成一张单独的 16:9 横向动画关键帧。不是宫格、不是拼贴、不是设定表；画面内不得出现文字、镜号、字幕、边框、水印或 UI。

{mode_rule}
导演总阐述摘要：{overview}
场景：{scene.get('scene_name') or '当前场景'}；光影签名：{json.dumps(scene.get('light_signature') or {}, ensure_ascii=False)}。
镜头：{panel.get('shot_type')}，机位 {panel.get('camera_angle')}，运镜意图 {panel.get('camera_motion')}。
本格叙事节拍：{panel.get('narrative_beat')}。
{bridge_rule}
{out_rule}
角色比例与站位：
{_panel_scale_contract(state, panel)}
{_scale_rules(state, panel)}
参考素材：
{ref_block or '无额外图片参考；仍须遵循以上场景与角色规格。'}

完整 16:9 电影画幅，主体不裁切，画面空间连续、角色外观稳定。""".strip()


def _sheet_references(pid: str, state: dict, episode: dict, group: dict, mode: str) -> tuple[list[str], list[str]]:
    """Use a compact, ordered reference pack for one generated storyboard sheet."""
    asset_map = _asset_map(episode)
    refs: list[str] = []
    tags: list[str] = []
    seen: set[str] = set()

    def add(url: str, label: str) -> None:
        uri = _data_uri_from_project_path(pid, url)
        if uri and uri not in seen and len(refs) < 6:
            seen.add(uri)
            refs.append(uri)
            tags.append(label)

    scene = _scene_spec(state, str(group.get("scene_state_id") or ""))
    add(str(scene.get("art_anchor_path") or ""), f"场景《{scene.get('scene_name') or '当前场景'}》光影锚图")
    first = (group.get("panels") or [{}])[0]
    source_id = str(first.get("bridge_source_panel_id") or "")
    if source_id:
        try:
            previous_group, _previous_panel = _find_panel(state, source_id)
            sheet = _current_sheet(previous_group, mode)
            if sheet:
                add(str(sheet.get("clean_path") or sheet.get("review_path") or ""), "上一张连续分镜板，首格必须承接其末格站位")
        except HTTPException:
            pass
    if mode == "color":
        sheet = _current_sheet(group, "bw")
        if sheet:
            add(str(sheet.get("clean_path") or sheet.get("review_path") or ""), "本组已确认黑白分镜板，保留构图、站位和镜头节奏")
    # Continuity is more valuable than a seventh incidental asset.  Add only the
    # current group's visual assets after its scene/bridge/black-white anchors.
    asset_ids = [item.get("asset_id") for panel in group.get("panels", []) for item in panel.get("character_blocking", [])]
    for asset_id in dict.fromkeys(str(item) for item in asset_ids if item):
        asset = asset_map.get(asset_id, {})
        if asset.get("type") in {"character", "prop", "vehicle"}:
            add(str(asset.get("path") or ""), f"资产《{asset.get('name') or asset_id}》外观参考")
    return refs, tags


def _sheet_prompt(state: dict, episode: dict, group: dict, mode: str, reference_tags: list[str]) -> str:
    """Prompt one complete board. The sheet itself is the primary deliverable, never a collage of separately generated assets."""
    scene = _scene_spec(state, str(group.get("scene_state_id") or ""))
    ep = episode.get("episode") if isinstance(episode.get("episode"), dict) else {}
    # RunningHub rejects prompts over 20k characters.  The episode brief is
    # useful direction, but each board needs a compact, executable slice of it
    # rather than the whole treatment repeated verbatim.
    overview = str(ep.get("director_overview_confirmed_text") or ep.get("director_overview") or "")[:900]
    layout = str(group.get("layout") or "3x3")
    capacity = int(group.get("panel_capacity") or 9)
    mode_rule = (
        "手绘影视分镜线稿：使用铅笔、炭笔和墨线的黑白灰线描，保留可见但干净的排线、构图辅助线感与明暗块；人物、场景、道具只以分镜草图表达，不做材质、皮肤、毛发或景深的精细渲染。禁止三维渲染、CGI、卡通成片、写实照片、灰阶电影剧照、黏土质感或彩色；禁止文字、字幕、镜号或说明栏。"
        if mode == "bw" else
        "彩色动画电影关键帧分镜板：所有格共享同一美术风格、主光方向、色温、天气和色彩分级；禁止文字、字幕、镜号或说明栏。"
    )
    scale = _group_scale_contract(state, group)
    episode_brief = str(state.get("episode_storyboard_brief") or "").strip()[:4200]
    beats: list[str] = []
    blocking_rules: list[str] = []
    for index, panel in enumerate(group.get("panels", []), start=1):
        if panel.get("bridge_type") == "blank":
            beats.append(f"格 {index}：纯白留白格。不得绘制人物、场景、道具、文字、编号、阴影或装饰。")
            blocking_rules.append(f"格 {index}：纯白留白，不执行角色站位。")
            continue
        bridge = "这是承接上一板末格的定位格，不推进表演。" if panel.get("bridge_type") == "in" else ""
        bridge += "这是供下一板复用的大全景定位格。" if panel.get("bridge_type") == "out" else ""
        beat = str(panel.get("narrative_beat") or "")[:650]
        beats.append(f"格 {index}：{panel.get('shot_type')}、{panel.get('camera_angle')}；{beat}。{bridge}")
        blocking_rules.append(f"格 {index}：{_scale_rules(state, panel)}")
    return f"""生成一张且仅一张横向 16:9 动画故事分镜板。整张画布必须是一个完整的 {layout}（共 {capacity} 格）连续宫格，从左到右、从上到下阅读；所有格必须完整显示在同一张图中，不得输出单张镜头、拼贴海报、角色设定页或额外画面。格与格之间使用细而清晰的等宽深色边框，不添加任何可读文字或数字。

{mode_rule}
导演总阐述摘要：{overview}
{f'本集分镜理解底稿：{episode_brief}' if episode_brief else ''}
场景：{scene.get('scene_name') or '当前场景'}；光影签名：{json.dumps(scene.get('light_signature') or {}, ensure_ascii=False)}。
角色比例和站位约束：{scale}
整张板必须在角色脸型、服装、载具设计、人物相对体量、左右站位、地标和主光方向上保持连续，不能因为不同格而更换角色或风格。
每一格只允许呈现一个明确的代表性瞬间；同一角色在同一格内只能出现一次。禁止用角色克隆、连续动作分解、多重曝光、幽灵残影、圈号、数字、音符图标、箭头或示意线表达时间过程。

本板镜头顺序：
{'\n'.join(beats)}

逐格构图与站位约束（每一格独立执行，不得把任意一格的站位、体量或朝向随意挪用到另一格）：
{'\n'.join(blocking_rules)}

参考素材会作为图像输入按连续性优先顺序附带：场景光影锚图、上一板定位格、同组黑白板（如有）、当前出场资产。严格继承这些参考图的角色身份、比例、站位和光影；没有有效图片时仍须遵循上述文字约束。

专业影视分镜板构图；只有上述表演格/定位格承载画面，其余明确标记的留白格必须保持纯白。每个单元格的内部画幅均严格为 16:9，画面边缘不裁切任何格。""".strip()


def _current_image_prompt(group: dict, mode: str) -> dict | None:
    current = str((group.get("current_image_prompt_version") or {}).get(mode) or "")
    versions = group.get("image_prompt_versions") or []
    if current:
        found = next((item for item in versions if item.get("id") == current), None)
        if isinstance(found, dict):
            return found
    matching = [item for item in versions if isinstance(item, dict) and item.get("mode") == mode]
    return matching[-1] if matching else None


def _cell_box(image: Image.Image, layout: str, index: int) -> tuple[int, int, int, int]:
    rows, cols = (int(item) for item in layout.split("x", 1))
    row, col = divmod(index, cols)
    return (col * image.width // cols, row * image.height // rows, (col + 1) * image.width // cols, (row + 1) * image.height // rows)


async def _preserve_bridge_on_sheet(pid: str, state: dict, group: dict, mode: str, path: str, version_id: str) -> str:
    """Make a same-scene handoff exact at pixel level, while keeping only one sheet output."""
    first = (group.get("panels") or [{}])[0]
    source_id = str(first.get("bridge_source_panel_id") or "")
    if not source_id:
        return path
    source_group, source_panel = _find_panel(state, source_id)
    source_sheet = _current_sheet(source_group, mode)
    if not source_sheet:
        raise RuntimeError("接续分镜板缺少上一组已确认的宫格图，请先生成上一组")
    source_raw = await _read_image_bytes(pid, str(source_sheet.get("clean_path") or source_sheet.get("review_path") or ""))
    target_raw = await _read_image_bytes(pid, path)
    with Image.open(BytesIO(source_raw)) as source_image, Image.open(BytesIO(target_raw)) as target_image:
        source_image = source_image.convert("RGB")
        target_image = target_image.convert("RGB")
        source_index = next(
            index for index, item in enumerate(source_group.get("panels", []))
            if item.get("panel_id") == source_panel.get("panel_id")
        )
        crop = source_image.crop(_cell_box(source_image, str(source_group.get("layout") or "3x3"), source_index))
        target_box = _cell_box(target_image, str(group.get("layout") or "3x3"), 0)
        crop.thumbnail((target_box[2] - target_box[0], target_box[3] - target_box[1]), Image.Resampling.LANCZOS)
        fitted = Image.new("RGB", (target_box[2] - target_box[0], target_box[3] - target_box[1]), "#111111")
        fitted.paste(crop, ((fitted.width - crop.width) // 2, (fitted.height - crop.height) // 2))
        target_image.paste(fitted, target_box[:2])
        output = BytesIO()
        target_image.save(output, format="PNG", optimize=True)
    return await get_storage().save(pid, f"continuous_storyboard/groups/{group['group_id']}/sheets/{mode}-{version_id}-bridged.png", output.getvalue())


async def _write_job_stage(pid: str, job_id: str, stage: str, message: str, **detail: Any) -> None:
    """Persist user-visible progress while the image provider is still running."""
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(id=job_id, project_id=pid).first()
        if job and job.status == "running":
            job.result = json.dumps({"stage": stage, "message": message, **detail}, ensure_ascii=False)
            db.commit()
    finally:
        db.close()


async def _render_sheet(pid: str, state: dict, episode: dict, group: dict, mode: str, provider: str, job: Job | None = None, existing_task_id: str = "") -> dict:
    refs, tags = _sheet_references(pid, state, episode, group, mode)
    prompt_version = _current_image_prompt(group, mode)
    if not prompt_version:
        raise RuntimeError("尚未生成本组宫格提示词")
    prompt = str(prompt_version.get("prompt") or "")
    if job:
        await _write_job_stage(
            pid, job.id, "preparing_references", "正在核对场景、角色和连续性参考图…",
            group_id=group["group_id"], mode=mode, reference_count=len(refs), reference_tags=tags,
        )

    def on_task_submitted(task_id: str) -> None:
        if job:
            async def record_task() -> None:
                db = SessionLocal()
                try:
                    current = db.query(Job).filter_by(id=job.id, project_id=pid).first()
                    if current:
                        current.runninghub_task_id = task_id
                        current.result = json.dumps({"stage": "model_generating", "group_id": group["group_id"], "mode": mode, "provider_task_id": task_id}, ensure_ascii=False)
                        db.commit()
                finally:
                    db.close()
            asyncio.create_task(record_task())
            asyncio.create_task(_write_job_stage(
                pid, job.id, "model_generating", "参考图和分镜提示词已提交给图片模型，正在生成完整宫格图…",
                group_id=group["group_id"], mode=mode, reference_count=len(refs), provider_task_id=task_id,
            ))

    async with _render_semaphore:
        if refs:
            result = await image_gen_client.generate_image_to_image(
                prompt=prompt, image_urls=refs, aspect_ratio="16:9", resolution="2k",
                extra_params={"model": provider} if provider and provider != "default" else None,
                on_task_submitted=on_task_submitted,
                existing_task_id=existing_task_id,
            )
        else:
            result = await image_gen_client.generate_image(
                prompt=prompt, aspect_ratio="16:9", resolution="2k",
                extra_params={"model": provider} if provider and provider != "default" else None,
                on_task_submitted=on_task_submitted,
                existing_task_id=existing_task_id,
            )
    if result.get("status") != "SUCCESS":
        raise RuntimeError(str(result.get("errorMessage") or result.get("error") or "图片服务未返回成功结果"))
    urls = [item.get("url") for item in result.get("results", []) if isinstance(item, dict) and item.get("url")]
    if not urls:
        raise RuntimeError("图片服务没有返回宫格图片地址")
    provider_task_id = str(result.get("task_id") or "")
    existing_version = next((item for item in group.get("sheet_versions", []) if provider_task_id and str(item.get("provider_task_id") or "") == provider_task_id), None)
    if existing_version:
        group["current_sheet_version"] = {**(group.get("current_sheet_version") or {}), mode: existing_version.get("id")}
        return existing_version
    version_id = f"sheet-{secrets.token_hex(6)}"
    original_path = await _save_remote_result(pid, f"continuous_storyboard/groups/{group['group_id']}/sheets/{mode}-{version_id}.png", str(urls[0]))
    clean_path = await _preserve_bridge_on_sheet(pid, state, group, mode, original_path, version_id)
    version = {"id": version_id, "mode": mode, "clean_path": clean_path, "review_path": clean_path, "created_at": _now(), "source": "ai_sheet", "provider": provider or "default", "provider_task_id": result.get("task_id", ""), "prompt": prompt, "reference_count": len(refs), "reference_manifest": [{"tag": tag, "fingerprint": stable_fingerprint(ref)} for ref, tag in zip(refs, tags)], "panel_fingerprint": stable_fingerprint([item.get("panel_id") for item in group.get("panels", [])])}
    group.setdefault("sheet_versions", []).append(version)
    group["current_sheet_version"] = {**(group.get("current_sheet_version") or {}), mode: version_id}
    return version


async def _save_remote_result(pid: str, relative: str, url: str) -> str:
    storage = get_storage()
    return await storage.save_from_url(pid, relative, url)


def _actionable_worker_error(exc: Exception) -> str:
    """Keep provider/network failures visible even when Exception.__str__ is empty."""
    detail = str(exc).strip()
    return detail or f"{type(exc).__name__}：供应商任务查询或结果下载中断"


def _persisted_provider_task_id(db: Session, job_id: str) -> str:
    """Read the task id committed by the submission callback in another session."""
    db.expire_all()
    current = db.query(Job).filter_by(id=job_id).first()
    return str(current.runninghub_task_id or "") if current else ""


async def _render_panel(pid: str, state: dict, episode: dict, group: dict, panel: dict, mode: str, provider: str, job: Job | None = None, existing_task_id: str = "") -> dict:
    if panel.get("bridge_type") == "in":
        source_id = str(panel.get("bridge_source_panel_id") or panel.get("continuity_from_panel_id") or "")
        if source_id:
            _source_group, source = _find_panel(state, source_id)
            source_path = _approved_path(source, mode)
            if source_path:
                version = {
                    "id": f"bridge-{secrets.token_hex(5)}", "image_path": source_path, "source": "bridge",
                    "source_panel_id": source_id, "created_at": _now(), "provider": "reuse",
                }
                panel.setdefault("render_versions", {}).setdefault(mode, []).append(version)
                panel.setdefault("approved_version", {})[mode] = version["id"]
                panel["status"] = "ready"
                return version
        raise RuntimeError("接续定位格缺少上一宫格已确认的全景图片，请先生成或确认上一组")
    references, tags = _panel_references(pid, state, episode, group, panel, mode)
    prompt = _panel_prompt(state, episode, group, panel, mode, tags)
    if job:
        job.result = json.dumps({"stage": "rendering_panel", "group_id": group["group_id"], "panel_id": panel["panel_id"], "mode": mode}, ensure_ascii=False)
    def on_task_submitted(task_id: str) -> None:
        if not job:
            return
        async def record_task() -> None:
            db = SessionLocal()
            try:
                current = db.query(Job).filter_by(id=job.id, project_id=pid).first()
                if current:
                    current.runninghub_task_id = task_id
                    current.result = json.dumps({"stage": "model_generating", "group_id": group["group_id"], "panel_id": panel["panel_id"], "mode": mode, "provider_task_id": task_id}, ensure_ascii=False)
                    db.commit()
            finally:
                db.close()
        asyncio.create_task(record_task())
    async with _render_semaphore:
        if references:
            result = await image_gen_client.generate_image_to_image(
                prompt=prompt, image_urls=references, aspect_ratio="16:9", resolution="2k",
                extra_params={"model": provider} if provider and provider != "default" else None,
                on_task_submitted=on_task_submitted,
                existing_task_id=existing_task_id,
            )
        else:
            result = await image_gen_client.generate_image(
                prompt=prompt, aspect_ratio="16:9", resolution="2k",
                extra_params={"model": provider} if provider and provider != "default" else None,
                on_task_submitted=on_task_submitted,
                existing_task_id=existing_task_id,
            )
    if result.get("status") != "SUCCESS":
        raise RuntimeError(str(result.get("errorMessage") or result.get("error") or "图片服务未返回成功结果"))
    urls = [item.get("url") for item in result.get("results", []) if isinstance(item, dict) and item.get("url")]
    if not urls:
        raise RuntimeError("图片服务没有返回图片地址")
    provider_task_id = str(result.get("task_id") or "")
    existing_version = next((item for item in panel.get("render_versions", {}).get(mode, []) if provider_task_id and str(item.get("provider_task_id") or "") == provider_task_id), None)
    if existing_version:
        panel.setdefault("approved_version", {})[mode] = existing_version.get("id")
        panel["status"] = "ready"
        return existing_version
    version_id = f"v-{secrets.token_hex(6)}"
    relative = f"continuous_storyboard/groups/{group['group_id']}/{mode}/{panel['panel_id']}--{version_id}.png"
    path = await _save_remote_result(pid, relative, str(urls[0]))
    version = {
        "id": version_id, "image_path": path, "source": "ai", "created_at": _now(),
        "provider": provider or "default", "provider_task_id": result.get("task_id", ""),
        "prompt": prompt, "reference_count": len(references),
        "provenance": {"prompt_hash": stable_fingerprint(prompt), "references": [stable_fingerprint(item) for item in references]},
    }
    panel.setdefault("render_versions", {}).setdefault(mode, []).append(version)
    panel.setdefault("approved_version", {})[mode] = version_id
    panel["status"] = "ready"
    panel["qa"] = {"status": "warning", "message": "请人工确认角色比例、站位和光影连续性。", "checked_at": _now()}
    return version


async def _render_group_worker(pid: str, job_id: str, group_id: str, mode: str, provider: str, existing_task_id: str = "") -> None:
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(id=job_id, project_id=pid).first()
        doc, state = _read_doc(db, pid, KIND)
        episode_doc, episode = _read_doc(db, pid, "episode")
        if not job or not doc or not episode_doc:
            raise RuntimeError("连续分镜数据或剧本数据不存在")
        group = _find_group(state, group_id)
        group["status"] = "generating"
        _write_doc(db, pid, state, doc)
        db.commit()
        # The model generates exactly one complete 4/9/16-panel board. We do not
        # generate individual frame images or assemble them as the primary product.
        await _render_sheet(pid, state, episode, group, mode, provider, job, existing_task_id=existing_task_id)
        _compile_video_prompt(state, episode, group, mode)
        group["status"] = "review"
        group["updated_at"] = _now()
        _write_doc(db, pid, state, doc)
        job.status = "success"
        job.error = ""
        job.result = json.dumps({"stage": "done", "group_id": group_id, "mode": mode, "progress": 1, "total": 1}, ensure_ascii=False)
        add_operation_log(db, project_id=pid, action="continuous_storyboard.group.complete", message=f"连续分镜组已完成：{group_id}", detail={"group_id": group_id, "mode": mode, "job_id": job_id})
        db.commit()
    except Exception as exc:
        error_text = _actionable_worker_error(exc)
        persisted_task_id = existing_task_id or _persisted_provider_task_id(db, job_id)
        if 'job' in locals() and job:
            job = db.query(Job).filter_by(id=job_id, project_id=pid).first()
            job.status = "unknown" if persisted_task_id else "failed"
            job.error = (f"供应商已受理（taskId 已保存），本次查询中断：{error_text}" if persisted_task_id else error_text)[:1000]
            job.result = json.dumps({"stage": "unknown" if persisted_task_id else "error", "group_id": group_id, "mode": mode, "error": job.error, "provider_task_id": persisted_task_id}, ensure_ascii=False)
        try:
            doc, state = _read_doc(db, pid, KIND)
            if doc:
                group = _find_group(state, group_id)
                group["status"] = "unknown" if persisted_task_id else "failed"
                group["error"] = job.error if job else error_text[:1000]
                _write_doc(db, pid, state, doc)
            add_operation_log(db, project_id=pid, action="continuous_storyboard.group.failed", status="warning" if persisted_task_id else "failed", message=f"连续分镜组待对账：{group_id}" if persisted_task_id else f"连续分镜组生成失败：{group_id}", detail={"group_id": group_id, "mode": mode, "error": error_text[:500], "provider_task_id": persisted_task_id})
            db.commit()
        except Exception:
            db.rollback()
    finally:
        db.close()


async def _compose_sheet(pid: str, state: dict, group: dict, mode: str) -> dict:
    panels = group.get("panels", [])
    images: list[Image.Image] = []
    for panel in panels:
        if panel.get("bridge_type") == "blank":
            images.append(Image.new("RGB", (640, 360), "#ffffff"))
            continue
        path = _approved_path(panel, mode)
        if not path:
            raise RuntimeError(f"{panel.get('panel_id')} 缺少已确认的 {mode} 图片")
        raw = await _read_image_bytes(pid, path)
        with Image.open(BytesIO(raw)) as source:
            images.append(source.convert("RGB").copy())
    capacity = int(group.get("panel_capacity") or len(images))
    layout = str(group.get("layout") or VALID_LAYOUTS.get(capacity, "3x3"))
    rows, cols = (int(item) for item in layout.split("x", 1))
    cell_w, cell_h, gap, header = 640, 360, 12, 0
    canvas = Image.new("RGB", (cols * cell_w + (cols + 1) * gap, rows * cell_h + (rows + 1) * gap + header), "#111111")
    review = canvas.copy()
    draw = ImageDraw.Draw(review)
    for index, image in enumerate(images):
        row, col = divmod(index, cols)
        copy = image.copy()
        copy.thumbnail((cell_w, cell_h), Image.Resampling.LANCZOS)
        fitted = Image.new("RGB", (cell_w, cell_h), "#000000")
        x = (cell_w - copy.width) // 2
        y = (cell_h - copy.height) // 2
        fitted.paste(copy, (x, y))
        px, py = gap + col * (cell_w + gap), gap + row * (cell_h + gap)
        canvas.paste(fitted, (px, py))
        review.paste(fitted, (px, py))
        panel = panels[index]
        label = f"{panel.get('panel_id', f'P{index+1:02d}').split('-')[-1]} | {'接续定位' if panel.get('bridge_type') in {'in', 'out'} else str(panel.get('duration_sec') or 0) + 's'}"
        draw.rectangle((px, py, px + 180, py + 24), fill="#000000")
        draw.text((px + 6, py + 5), label, fill="#ffffff")
    output = BytesIO()
    canvas.save(output, format="PNG", optimize=True)
    version_id = f"sheet-{secrets.token_hex(6)}"
    clean_path = await get_storage().save(pid, f"continuous_storyboard/groups/{group['group_id']}/sheets/{mode}-{version_id}-clean.png", output.getvalue())
    review_out = BytesIO()
    review.save(review_out, format="PNG", optimize=True)
    review_path = await get_storage().save(pid, f"continuous_storyboard/groups/{group['group_id']}/sheets/{mode}-{version_id}-review.png", review_out.getvalue())
    version = {"id": version_id, "mode": mode, "clean_path": clean_path, "review_path": review_path, "created_at": _now(), "panel_version_fingerprint": stable_fingerprint([_approved_path(panel, mode) for panel in panels])}
    versions = group.setdefault("sheet_versions", [])
    versions.append(version)
    group["current_sheet_version"] = {**(group.get("current_sheet_version") or {}), mode: version_id}
    return version


async def _read_image_bytes(pid: str, url: str) -> bytes:
    if url.startswith("/files/"):
        parts = url[len("/files/"):].split("/", 1)
        if len(parts) == 2:
            root = project_data_dir(parts[0] or pid).resolve()
            path = (root / parts[1]).resolve()
            path.relative_to(root)
            return path.read_bytes()
    if url.startswith("http://") or url.startswith("https://"):
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response.content
    raise RuntimeError("无法读取宫格图片")


def _compile_video_prompt(state: dict, episode: dict, group: dict, mode: str) -> dict:
    scene = _scene_spec(state, str(group.get("scene_state_id") or ""))
    specs = {str(item.get("character_asset_id")): item for item in state.get("character_scale_specs", [])}
    parts = [
        f"以附带的《{group.get('title') or group.get('group_id')}》完整连续多宫格分镜板为唯一视觉参考。",
        "严格遵循镜头编号、角色外观、服装状态、角色比例、人物左右站位、场景空间、主光方向和色彩分级；不要改变既定角色体量或场景地标。",
        f"场景连续性：{scene.get('scene_name') or '当前场景'}，光影签名 {json.dumps(scene.get('light_signature') or {}, ensure_ascii=False)}。",
    ]
    active_assets = {item.get("asset_id") for panel in group.get("panels", []) for item in panel.get("character_blocking", []) or []}
    if active_assets:
        scale_contract = scale_contract_text(_active_scale_entries(state, {str(aid) for aid in active_assets if aid}))
        scale_warning = _active_scale_warnings(state, {str(aid) for aid in active_assets if aid})
        if scale_contract:
            parts.append(scale_contract)
            if scale_warning:
                parts.append(scale_warning)
        elif scale_warning:
            parts.append(scale_warning)
        else:
            parts.append("角色比例：" + "；".join(f"{specs[aid].get('display_name')}={specs[aid].get('scale_unit', 1.0)}" for aid in active_assets if aid in specs) + "。")
    start = 0.0
    for index, panel in enumerate(group.get("panels", []), start=1):
        if panel.get("bridge_type") == "blank":
            continue
        if not panel.get("performance"):
            parts.append(f"参考定位格 {index}：{panel.get('narrative_beat')} 此格只用于保持下一镜首帧空间连续，不单独占用表演时长。")
            continue
        duration = float(panel.get("duration_sec") or 0)
        end = start + duration
        parts.append(
            f"镜头 {index} [{start:.1f}s–{end:.1f}s]：{panel.get('shot_type')}，{panel.get('camera_angle')}，{panel.get('camera_motion')}。"
            f"{panel.get('narrative_beat')}。保持已确认的人物站位与比例；角色动作具体、表情清楚，环境光影连续。"
        )
        start = end
    parts.append("Audio: Diegetic sound only — natural ambience, environmental foley, and subject-driven sound.")
    prompt = "\n\n".join(parts)
    version = {"id": f"vp-{secrets.token_hex(6)}", "mode": mode, "prompt": prompt, "source": "compiled", "created_at": _now(), "panel_fingerprint": stable_fingerprint([_approved_path(item, mode) for item in group.get("panels", [])])}
    group.setdefault("video_prompt_versions", []).append(version)
    group["current_video_prompt_version"] = {**(group.get("current_video_prompt_version") or {}), mode: version["id"]}
    return version


def _episode_reading_context(episode: dict, prompts: dict) -> list[str]:
    ep = episode.get("episode") if isinstance(episode.get("episode"), dict) else {}
    prompt_map = {str(item.get("segment_id")): str(item.get("prompt") or "") for item in prompts.get("prompts", []) if isinstance(item, dict)}
    parts = [f"导演总阐述：{ep.get('director_overview_confirmed_text') or ep.get('director_overview') or '无'}"]
    for index, segment in enumerate(episode.get("segments", []) or [], start=1):
        if not isinstance(segment, dict):
            continue
        sid = str(segment.get("segment_id") or f"S{index:02d}")
        parts.append(
            f"[{sid}] 场景={segment.get('scene') or '未命名'}；剧本={str(segment.get('original_script_text') or '')[:900]}；"
            f"导演描述={str(segment.get('director_description') or segment.get('beat_goal') or '')[:700]}；"
            f"既有视频提示词={prompt_map.get(sid, '')[:500]}"
        )
    chunks: list[str] = []
    current: list[str] = []
    current_size = 0
    for part in parts:
        if current and current_size + len(part) > 22000:
            chunks.append("\n".join(current))
            current, current_size = [], 0
        current.append(part)
        current_size += len(part)
    if current:
        chunks.append("\n".join(current))
    return chunks


def _json_object(text: str) -> dict:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(text or "").strip(), flags=re.I)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型未返回 JSON 对象")
    parsed = json.loads(cleaned[start:end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("模型返回的不是 JSON 对象")
    return parsed


async def _read_whole_episode(episode: dict, prompts: dict, pid: str, job_id: str) -> str:
    chunks = _episode_reading_context(episode, prompts)
    partials: list[str] = []
    for index, chunk in enumerate(chunks, start=1):
        await _write_job_stage(pid, job_id, "reading_episode", f"正在阅读剧本第 {index}/{len(chunks)} 部分…", progress=index - 1, total=len(chunks))
        partials.append((await llm_client.chat([
            {"role": "system", "content": CONTINUOUS_STORYBOARD_PROMPT_SYSTEM},
            {"role": "user", "content": f"这是本集资料的第 {index}/{len(chunks)} 部分。请先建立该部分的连续性摘要，保留所有 segment_id。\n\n{chunk}"},
        ], max_tokens=3500, reasoning_effort="low")).strip())
    final = await llm_client.chat([
        {"role": "system", "content": CONTINUOUS_STORYBOARD_PROMPT_SYSTEM},
        {"role": "user", "content": "以下是按顺序阅读全剧得到的分段摘要。请综合为不超过 5000 字的本集连续分镜理解底稿，必须覆盖所有 segment_id。\n\n" + "\n\n---\n\n".join(partials)},
    ], max_tokens=5000, reasoning_effort="low")
    return str(final or "").strip()[:10000]


async def _plan_group_beats(state: dict, episode: dict, prompts: dict, group: dict) -> None:
    segment_id = str((group.get("source_segment_ids") or [""])[0])
    segment = next((item for item in episode.get("segments", []) if isinstance(item, dict) and str(item.get("segment_id")) == segment_id), {})
    prompt = next((str(item.get("prompt") or "") for item in prompts.get("prompts", []) if isinstance(item, dict) and str(item.get("segment_id")) == segment_id), "")
    performance = [item for item in group.get("panels", []) if item.get("performance")]
    contract = [{"order": item.get("order"), "duration_sec": item.get("duration_sec"), "current_shot_type": item.get("shot_type")} for item in performance]
    system = """你是动画分镜导演。基于已完整理解的剧集和当前分段，为每个表演格写出彼此不同、可直接画出的镜头计划。只返回 JSON：{\"panels\":[{\"order\":1,\"shot_type\":\"wide|medium|close|ots|insert|dynamic\",\"camera_angle\":\"...\",\"camera_motion\":\"...\",\"narrative_beat\":\"...\"}]}。panels 数量与 order 必须完全匹配输入。每格必须推进不同动作、反应或信息；相邻格不得复述同一表演。不得新增剧情。"""
    user = json.dumps({
        "episode_brief": str(state.get("episode_storyboard_brief") or "")[:10000],
        "group": {"group_id": group.get("group_id"), "scene": segment.get("scene"), "script": str(segment.get("original_script_text") or "")[:3000], "director": str(segment.get("director_description") or segment.get("beat_goal") or "")[:1800], "video_prompt": prompt[:1200]},
        "performance_panels": contract,
    }, ensure_ascii=False)
    parsed = _json_object(await llm_client.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=2600, reasoning_effort="low"))
    planned = parsed.get("panels") if isinstance(parsed.get("panels"), list) else []
    by_order = {int(item.get("order")): item for item in planned if isinstance(item, dict) and str(item.get("order", "")).isdigit()}
    if set(by_order) != {int(item.get("order")) for item in performance}:
        raise ValueError(f"{group.get('group_id')} 的逐格镜头计划不完整")
    beats = []
    for panel in performance:
        item = by_order[int(panel.get("order"))]
        beat = str(item.get("narrative_beat") or "").strip()
        if len(beat) < 12:
            raise ValueError(f"{group.get('group_id')} 的逐格表演描述过短")
        panel["shot_type"] = str(item.get("shot_type") or panel.get("shot_type"))
        panel["camera_angle"] = str(item.get("camera_angle") or panel.get("camera_angle"))
        panel["camera_motion"] = str(item.get("camera_motion") or panel.get("camera_motion"))
        panel["narrative_beat"] = beat
        beats.append(re.sub(r"\s+", "", beat))
    if len(set(beats)) != len(beats):
        raise ValueError(f"{group.get('group_id')} 存在重复表演节拍")


async def _compile_image_prompts_worker(pid: str, job_id: str) -> None:
    db = SessionLocal()
    try:
        doc, state = _read_doc(db, pid, KIND)
        _episode_doc, episode = _read_doc(db, pid, "episode")
        _prompts_doc, prompts = _read_doc(db, pid, "prompts")
        job = db.query(Job).filter_by(id=job_id, project_id=pid).first()
        if not doc or not job:
            raise RuntimeError("连续分镜规划不存在")
        await _write_job_stage(pid, job_id, "reading_episode", "正在分批完整阅读本集剧本、导演阐述和已有提示词…", total=len(state.get("groups", [])), progress=0)
        episode_brief = await _read_whole_episode(episode, prompts, pid, job_id)
        state["episode_storyboard_brief"] = episode_brief
        state["image_prompt_system"] = CONTINUOUS_STORYBOARD_PROMPT_SYSTEM
        await _write_job_stage(pid, job_id, "writing_prompts", "已完成整集理解，正在生成每一张宫格的图片提示词…", total=len(state.get("groups", [])), progress=0)
        for index, group in enumerate(state.get("groups", []), start=1):
            await _plan_group_beats(state, episode, prompts, group)
            for mode in ("bw", "color"):
                _refs, tags = _sheet_references(pid, state, episode, group, mode)
                prompt = _sheet_prompt(state, episode, group, mode, tags)
                version = {
                    "id": f"ip-{secrets.token_hex(6)}", "mode": mode, "prompt": prompt, "reference_policy": "场景锚图→上一板定位格→同组黑白板（如有）→当前出场资产",
                    "planned_reference_tags": tags, "source_fingerprint": state.get("episode_source_fingerprint"),
                    "source": "episode_read_then_compiled", "created_at": _now(), "system_prompt_version": "continuous_storyboard_v2",
                }
                group.setdefault("image_prompt_versions", []).append(version)
                group["current_image_prompt_version"] = {**(group.get("current_image_prompt_version") or {}), mode: version["id"]}
            if index % 4 == 0 or index == len(state.get("groups", [])):
                # Persist usable work incrementally.  Directors may start a
                # focused proof render from any completed board while the
                # remaining boards continue to be planned.
                state["image_prompt_status"] = "partial"
                _write_doc(db, pid, state, doc)
                db.commit()
                await _write_job_stage(pid, job_id, "writing_prompts", f"正在写第 {index}/{len(state.get('groups', []))} 张宫格提示词…", total=len(state.get("groups", [])), progress=index)
        state["image_prompt_status"] = "ready"
        _write_doc(db, pid, state, doc)
        job = db.query(Job).filter_by(id=job_id, project_id=pid).first()
        if job:
            job.status = "success"
            job.result = json.dumps({"stage": "done", "message": "本集宫格提示词已全部生成，可逐张查看后再出图。", "total": len(state.get("groups", [])), "progress": len(state.get("groups", []))}, ensure_ascii=False)
        add_operation_log(db, project_id=pid, action="continuous_storyboard.image_prompts.complete", message="生成本集宫格提示词", detail={"job_id": job_id, "group_count": len(state.get("groups", []))})
        db.commit()
    except Exception as exc:
        job = db.query(Job).filter_by(id=job_id, project_id=pid).first()
        if job:
            job.status = "failed"
            job.error = str(exc)[:1000]
            job.result = json.dumps({"stage": "error", "message": "宫格提示词生成失败", "error": str(exc)[:1000]}, ensure_ascii=False)
        db.commit()
    finally:
        db.close()


@router.get("")
def get_state(pid: str, db: Session = Depends(get_db)):
    _project(pid, db)
    _doc, episode = _read_doc(db, pid, "episode")
    _prompts_doc, prompts = _read_doc(db, pid, "prompts")
    _gvd_doc, global_visual = _read_doc(db, pid, "global_visual_direction")
    _ad_doc, art_direction = _read_doc(db, pid, "art_direction")
    doc, state = _read_doc(db, pid, KIND)
    fingerprint = _episode_source_fingerprint(episode, prompts, global_visual, art_direction)
    response_state = _annotate_stale(state or _default_state(pid, fingerprint), fingerprint)
    response_state["character_scale_specs"] = _asset_specs(episode)
    _normalize_scale_relations(response_state)
    response_state.setdefault("image_prompt_status", "not_generated")
    response_state.setdefault("image_prompt_system", CONTINUOUS_STORYBOARD_PROMPT_SYSTEM)
    response_state.setdefault("episode_storyboard_brief", "")
    return {"data": response_state, "version": int(doc.version or 0) if doc else 0}


@router.post("/plan")
def create_plan(pid: str, db: Session = Depends(get_db)):
    _project(pid, db)
    _episode_doc, episode = _read_doc(db, pid, "episode")
    _prompts_doc, prompts = _read_doc(db, pid, "prompts")
    _gvd_doc, global_visual = _read_doc(db, pid, "global_visual_direction")
    _ad_doc, art_direction = _read_doc(db, pid, "art_direction")
    state = build_plan(pid, episode, prompts, global_visual, art_direction)
    with _lock(pid):
        doc, previous = _read_doc(db, pid, KIND)
        if previous.get("groups"):
            history = list(previous.get("plan_history") or [])
            history.append({
                "id": f"plan-{secrets.token_hex(5)}", "archived_at": _now(), "reason": "重新自动规划前的版本",
                "source_fingerprint": previous.get("episode_source_fingerprint"), "groups": previous.get("groups"),
                "image_prompt_status": previous.get("image_prompt_status"),
            })
            state["plan_history"] = history[-5:]
            _normalize_scale_relations(state)
            state["active_render_mode"] = previous.get("active_render_mode") or state["active_render_mode"]
            state["default_provider"] = previous.get("default_provider") or state["default_provider"]
        saved = _write_doc(db, pid, state, doc)
        add_operation_log(db, project_id=pid, action="continuous_storyboard.plan", message="生成连续分镜规划", detail={"group_count": len(state["groups"]), "panel_count": sum(len(item["panels"]) for item in state["groups"])})
        db.commit()
    return {"data": state, "version": saved.version}


@router.post("/compile-image-prompts")
async def compile_image_prompts(pid: str, db: Session = Depends(get_db)):
    """Read the whole episode once, then persist the exact pre-image prompts for every board."""
    _project(pid, db)
    doc, state = _read_doc(db, pid, KIND)
    if not doc or not state.get("groups"):
        raise HTTPException(400, "请先生成连续分镜规划")
    if state.get("planning_status") != "confirmed":
        raise HTTPException(400, "请先检查并确认连续分镜规划，再生成宫格提示词")
    if _source_is_stale(db, pid, state):
        raise HTTPException(409, "上游内容已变化，请重新规划并确认后再生成宫格提示词")
    fingerprint = request_fingerprint({"kind": "continuous_storyboard_compile_image_prompts", "document_version": int(doc.version or 0), "source_fingerprint": state.get("episode_source_fingerprint")})
    existing = find_active_duplicate(db, pid, "continuous_storyboard_compile_image_prompts", fingerprint)
    if existing:
        return {"job_id": existing.id, "total": len(state.get("groups", [])), "reused": True}
    job_id = f"csp_{secrets.token_hex(7)}"
    job = Job(id=job_id, project_id=pid, kind="continuous_storyboard_compile_image_prompts", status="running", result=json.dumps({"stage": "queued", "message": "等待开始读取本集剧本…", "total": len(state.get("groups", [])), "progress": 0}, ensure_ascii=False))
    stamp_submission(job, fingerprint=fingerprint, provider="llm", resume_data={"document_version": int(doc.version or 0), "source_fingerprint": state.get("episode_source_fingerprint")})
    db.add(job)
    add_operation_log(db, project_id=pid, action="continuous_storyboard.image_prompts.submit", status="running", message="提交本集宫格提示词生成", detail={"job_id": job_id, "group_count": len(state.get("groups", []))})
    db.commit()
    asyncio.create_task(_compile_image_prompts_worker(pid, job_id))
    return {"job_id": job_id, "total": len(state.get("groups", []))}


@router.put("/plan")
def save_plan(pid: str, body: dict, db: Session = Depends(get_db)):
    _project(pid, db)
    incoming = body.get("data") if isinstance(body.get("data"), dict) else body
    expected_version = body.get("version")
    if not isinstance(incoming, dict) or not isinstance(incoming.get("groups"), list):
        raise HTTPException(400, "需要有效的连续分镜规划数据")
    if len(incoming["groups"]) > MAX_GROUPS:
        raise HTTPException(400, f"单集最多 {MAX_GROUPS} 个分镜组")
    for group in incoming["groups"]:
        if not isinstance(group, dict) or len(group.get("panels", [])) > MAX_PANELS_PER_GROUP:
            raise HTTPException(400, f"每个分镜组最多 {MAX_PANELS_PER_GROUP} 格")
    _normalize_scale_relations(incoming)
    with _lock(pid):
        doc, previous = _read_doc(db, pid, KIND)
        if doc and expected_version is not None and int(expected_version) != int(doc.version or 0):
            raise HTTPException(409, "连续分镜规划已被其他页面修改，请刷新后重试")
        # The page also saves the image provider here. A provider-only change
        # must not silently revoke an approved plan or invalidate prompts.
        def plan_shape(value: dict) -> dict:
            return {
                "groups": [{key: item for key, item in group.items() if key != "source_stale"} for group in value.get("groups", [])],
                "character_scale_specs": value.get("character_scale_specs", []),
                "scene_continuity_specs": value.get("scene_continuity_specs", []),
            }

        if stable_fingerprint(plan_shape(incoming)) != stable_fingerprint(plan_shape(previous)):
            incoming["planning_status"] = "draft"
            incoming.pop("confirmed_at", None)
            incoming["image_prompt_status"] = "stale"
            for group in incoming["groups"]:
                group["current_image_prompt_version"] = {}
        else:
            incoming["planning_status"] = previous.get("planning_status", "draft")
            incoming["confirmed_at"] = previous.get("confirmed_at")
            incoming["image_prompt_status"] = previous.get("image_prompt_status", "not_generated")
        incoming["updated_at"] = _now()
        saved = _write_doc(db, pid, incoming, doc)
        add_operation_log(db, project_id=pid, action="continuous_storyboard.plan.save", message="保存连续分镜规划", detail={"group_count": len(incoming["groups"])})
        db.commit()
    return {"ok": True, "version": saved.version}


@router.post("/plan/confirm")
def confirm_plan(pid: str, db: Session = Depends(get_db)):
    _project(pid, db)
    with _lock(pid):
        doc, state = _read_doc(db, pid, KIND)
        if not doc or not state.get("groups"):
            raise HTTPException(400, "请先生成连续分镜规划")
        if _source_is_stale(db, pid, state):
            raise HTTPException(409, "上游内容已变化，请重新规划后再确认")
        state["planning_status"] = "confirmed"
        state["confirmed_at"] = _now()
        saved = _write_doc(db, pid, state, doc)
        add_operation_log(db, project_id=pid, action="continuous_storyboard.plan.confirm", message="确认连续分镜规划", detail={"group_count": len(state["groups"])})
        db.commit()
    return {"ok": True, "version": saved.version}


@router.post("/groups/{group_id}/render")
async def render_group(pid: str, group_id: str, body: dict, db: Session = Depends(get_db)):
    _project(pid, db)
    mode = str(body.get("mode") or "bw")
    provider = str(body.get("provider") or "default")
    if mode not in VALID_MODES:
        raise HTTPException(400, "mode 只能是 bw 或 color")
    doc, state = _read_doc(db, pid, KIND)
    if not doc or state.get("planning_status") != "confirmed":
        raise HTTPException(400, "请先生成并确认连续分镜规划")
    if _source_is_stale(db, pid, state):
        raise HTTPException(409, "剧本、导演、资产或场景锚图已变化；请重新规划并生成宫格提示词后再出图")
    group = _find_group(state, group_id)
    if not _current_image_prompt(group, mode):
        raise HTTPException(400, "请先点击“生成本集宫格提示词”，查看提示词后再出图")
    fingerprint = request_fingerprint({"target": group_id, "kind": "continuous_storyboard_render_group", "mode": mode, "provider": provider, "prompt": _current_image_prompt(group, mode)})
    existing = find_active_duplicate(db, pid, "continuous_storyboard_render_group", fingerprint, str(body.get("client_request_id") or ""))
    if existing:
        return {"job_id": existing.id, "reused": True}
    if find_active_target(db, pid, "continuous_storyboard_render_group", "group_id", group_id):
        raise HTTPException(409, "该连续分镜组已有不同参数任务进行中")
    job_id = f"csg_{secrets.token_hex(7)}"
    job = Job(id=job_id, project_id=pid, kind="continuous_storyboard_render_group", status="running", result=json.dumps({"stage": "queued", "group_id": group_id, "mode": mode}, ensure_ascii=False))
    stamp_submission(job, fingerprint=fingerprint, provider=provider, client_request_id=str(body.get("client_request_id") or ""), resume_data={"group_id": group_id, "mode": mode, "provider": provider})
    db.add(job)
    add_operation_log(db, project_id=pid, action="continuous_storyboard.group.submit", status="running", message=f"提交连续分镜组：{group_id}", detail={"group_id": group_id, "mode": mode, "provider": provider, "job_id": job_id})
    db.commit()
    asyncio.create_task(_render_group_worker(pid, job_id, group_id, mode, provider))
    return {"job_id": job_id}


@router.get("/groups/{group_id}/image-prompt")
def preview_image_prompt(pid: str, group_id: str, mode: str = "bw", db: Session = Depends(get_db)):
    """Expose the exact prompt that will generate this one complete storyboard sheet."""
    if mode not in VALID_MODES:
        raise HTTPException(400, "mode 只能是 bw 或 color")
    _project(pid, db)
    _doc, state = _read_doc(db, pid, KIND)
    if state and _source_is_stale(db, pid, state):
        raise HTTPException(409, "剧本、导演、资产或场景锚图已变化；当前提示词已失效，请重新规划后查看")
    _episode_doc, episode = _read_doc(db, pid, "episode")
    if not state or not episode:
        raise HTTPException(400, "请先生成连续分镜规划")
    group = _find_group(state, group_id)
    version = _current_image_prompt(group, mode)
    if not version:
        return {"group_id": group_id, "mode": mode, "layout": group.get("layout"), "panel_capacity": group.get("panel_capacity"), "prompt": "", "reference_tags": [], "ready": False, "system_prompt": state.get("image_prompt_system") or CONTINUOUS_STORYBOARD_PROMPT_SYSTEM}
    return {"group_id": group_id, "mode": mode, "layout": group.get("layout"), "panel_capacity": group.get("panel_capacity"), "prompt": version.get("prompt") or "", "reference_tags": version.get("planned_reference_tags") or [], "reference_policy": version.get("reference_policy") or "", "ready": True, "system_prompt": state.get("image_prompt_system") or CONTINUOUS_STORYBOARD_PROMPT_SYSTEM}


async def _render_panel_worker(pid: str, job_id: str, panel_id: str, mode: str, provider: str, existing_task_id: str = "") -> None:
    """Regenerate exactly one panel; dependent panels are deliberately marked stale, not overwritten."""
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(id=job_id, project_id=pid).first()
        doc, state = _read_doc(db, pid, KIND)
        _episode_doc, episode = _read_doc(db, pid, "episode")
        if not job or not doc:
            raise RuntimeError("连续分镜数据不存在")
        group, panel = _find_panel(state, panel_id)
        job.result = json.dumps({"stage": "rendering_panel", "group_id": group["group_id"], "panel_id": panel_id, "mode": mode}, ensure_ascii=False)
        db.commit()
        await _render_panel(pid, state, episode, group, panel, mode, provider, job, existing_task_id=existing_task_id)
        # Anything after this panel depends on its spatial/lighting state. Preserve their
        # prior art but make the dependency visible to the director.
        after = False
        for item in group.get("panels", []):
            if item.get("panel_id") == panel_id:
                after = True
                continue
            if after and item.get("bridge_type") != "in":
                item["dependency_stale"] = True
        # A single-panel repaint is a valid intermediate state. Persist it before any
        # optional whole-sheet operation so missing neighbouring panels cannot discard
        # an already completed image/version.
        group["status"] = "partial"
        _write_doc(db, pid, state, doc)
        db.commit()
        complete = all(_approved_path(item, mode) for item in group.get("panels", []))
        if complete:
            await _compose_sheet(pid, state, group, mode)
            _compile_video_prompt(state, episode, group, mode)
            group["status"] = "review"
        _write_doc(db, pid, state, doc)
        job.status = "success"
        job.result = json.dumps({"stage": "done", "group_id": group["group_id"], "panel_id": panel_id, "mode": mode, "sheet_composed": complete}, ensure_ascii=False)
        db.commit()
    except Exception as exc:
        error_text = _actionable_worker_error(exc)
        persisted_task_id = existing_task_id or _persisted_provider_task_id(db, job_id)
        job = db.query(Job).filter_by(id=job_id, project_id=pid).first()
        if job:
            job.status = "unknown" if persisted_task_id else "failed"
            job.error = (f"供应商已受理（taskId 已保存），本次查询中断：{error_text}" if persisted_task_id else error_text)[:1000]
            job.result = json.dumps({"stage": "unknown" if persisted_task_id else "error", "panel_id": panel_id, "mode": mode, "error": job.error, "provider_task_id": persisted_task_id}, ensure_ascii=False)
            db.commit()
    finally:
        db.close()


@router.post("/panels/{panel_id}/render")
async def render_panel(pid: str, panel_id: str, body: dict, db: Session = Depends(get_db)):
    _project(pid, db)
    mode = str(body.get("mode") or "bw")
    provider = str(body.get("provider") or "default")
    if mode not in VALID_MODES:
        raise HTTPException(400, "mode 只能是 bw 或 color")
    _doc, state = _read_doc(db, pid, KIND)
    if state.get("planning_status") != "confirmed":
        raise HTTPException(400, "请先确认连续分镜规划")
    if _source_is_stale(db, pid, state):
        raise HTTPException(409, "上游内容已变化，请重新规划并确认后再出图")
    group, _panel = _find_panel(state, panel_id)
    fingerprint = request_fingerprint({"target": panel_id, "kind": "continuous_storyboard_render_panel", "mode": mode, "provider": provider})
    existing = find_active_duplicate(db, pid, "continuous_storyboard_render_panel", fingerprint, str(body.get("client_request_id") or ""))
    if existing:
        return {"job_id": existing.id, "reused": True}
    if find_active_target(db, pid, "continuous_storyboard_render_panel", "panel_id", panel_id):
        raise HTTPException(409, "该 Panel 已有不同参数任务进行中")
    job_id = f"csg_{secrets.token_hex(7)}"
    job = Job(id=job_id, project_id=pid, kind="continuous_storyboard_render_panel", status="running", result=json.dumps({"stage": "queued", "group_id": group["group_id"], "panel_id": panel_id, "mode": mode}, ensure_ascii=False))
    stamp_submission(job, fingerprint=fingerprint, provider=provider, client_request_id=str(body.get("client_request_id") or ""), resume_data={"panel_id": panel_id, "mode": mode, "provider": provider})
    db.add(job)
    add_operation_log(db, project_id=pid, action="continuous_storyboard.panel.submit", status="running", message=f"提交连续分镜格：{panel_id}", detail={"group_id": group["group_id"], "panel_id": panel_id, "mode": mode, "provider": provider, "job_id": job_id})
    db.commit()
    asyncio.create_task(_render_panel_worker(pid, job_id, panel_id, mode, provider))
    return {"job_id": job_id}


@router.post("/groups/{group_id}/rebuild")
def rebuild_group(pid: str, group_id: str, body: dict, db: Session = Depends(get_db)):
    """Re-evaluate one group from its source beat; callers cannot manually select its grid."""
    with _lock(pid):
        doc, state = _read_doc(db, pid, KIND)
        _episode_doc, episode = _read_doc(db, pid, "episode")
        _prompts_doc, prompts = _read_doc(db, pid, "prompts")
        if not doc:
            raise HTTPException(404, "连续分镜不存在")
        old = _find_group(state, group_id)
        segment_id = str((old.get("source_segment_ids") or [""])[0])
        segment = next((item for item in episode.get("segments", []) if item.get("segment_id") == segment_id), None)
        if not isinstance(segment, dict):
            raise HTTPException(400, "无法找到该分镜组对应的剧本分段")
        prompt = next((str(item.get("prompt") or "") for item in prompts.get("prompts", []) if item.get("segment_id") == segment_id), "")
        density_mode, suggested, _score = _density(
            str(segment.get("original_script_text") or "") + "\n" + str(segment.get("director_description") or ""),
            prompt,
            float(segment.get("duration") or 0),
        )
        capacity = _capacity_for(density_mode, suggested)
        bridge_in_source = None
        if old.get("bridge_in_panel_id"):
            old_first = old.get("panels", [])[0]
            source_id = str(old_first.get("bridge_source_panel_id") or old_first.get("continuity_from_panel_id") or "")
            if source_id:
                try:
                    _source_group, bridge_in_source = _find_panel(state, source_id)
                except HTTPException:
                    bridge_in_source = None
        replacement = _build_group(
            int(old.get("order") or 1), segment, prompt, str(old.get("scene_state_id") or ""), density_mode, capacity,
            str(old.get("source_fingerprint") or state.get("episode_source_fingerprint") or ""),
            bridge_in=bridge_in_source, bridge_out=bool(old.get("bridge_out_panel_id")), renderable_asset_ids=_renderable_asset_ids(episode, segment),
        )
        replacement["title"] = old.get("title") or replacement["title"]
        state["groups"] = [replacement if item.get("group_id") == group_id else item for item in state.get("groups", [])]
        # Retarget the next group's bridge to the new terminal full-wide panel.
        groups = state["groups"]
        index = next((i for i, item in enumerate(groups) if item.get("group_id") == group_id), -1)
        if index >= 0 and replacement.get("bridge_out_panel_id") and index + 1 < len(groups):
            next_group = groups[index + 1]
            if next_group.get("bridge_in_panel_id") and next_group.get("panels"):
                first = next_group["panels"][0]
                first["bridge_source_panel_id"] = replacement["bridge_out_panel_id"]
                first["continuity_from_panel_id"] = replacement["bridge_out_panel_id"]
                first["render_versions"] = {"bw": [], "color": []}
                first["approved_version"] = {"bw": "", "color": ""}
                first["status"] = "planned"
        saved = _write_doc(db, pid, state, doc)
        add_operation_log(db, project_id=pid, action="continuous_storyboard.group.rebuild", message=f"AI 重新规划连续分镜组：{group_id}", detail={"group_id": group_id, "density_mode": density_mode, "panel_capacity": capacity, "planner": "ai_beat_density"})
        db.commit()
    return {"ok": True, "version": saved.version, "group": replacement}


async def _batch_worker(pid: str, job_id: str, group_ids: list[str], mode: str, provider: str) -> None:
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(id=job_id, project_id=pid).first()
        if not job:
            return
        for index, group_id in enumerate(group_ids, start=1):
            # A resumed parent must reuse its durable child record.  Creating a
            # new child for an existing group could submit a second paid image.
            child = None
            for candidate in db.query(Job).filter_by(project_id=pid, kind="continuous_storyboard_render_group").order_by(Job.created_at.desc()).all():
                try:
                    result = json.loads(candidate.result or "{}")
                except (TypeError, json.JSONDecodeError):
                    result = {}
                if result.get("batch_id") == job_id and result.get("group_id") == group_id:
                    child = candidate
                    break
            if child and child.status == "success":
                continue
            if child and child.runninghub_task_id:
                child_id = child.id
                existing_task_id = str(child.runninghub_task_id)
            elif child:
                # The child may have crossed the provider-submit boundary but
                # crashed before its task ID was committed.  Hold for operator
                # reconciliation instead of guessing and buying another task.
                raise RuntimeError(f"批量子任务 {group_id} 缺少供应商 taskId，已停止以避免重复提交")
            else:
                child_id = f"csg_{secrets.token_hex(7)}"
                child = Job(id=child_id, project_id=pid, kind="continuous_storyboard_render_group", status="running", result=json.dumps({"stage": "queued", "group_id": group_id, "mode": mode, "batch_id": job_id}, ensure_ascii=False))
                stamp_submission(child, fingerprint=request_fingerprint({"target": group_id, "kind": "continuous_storyboard_render_group", "mode": mode, "provider": provider}), provider=provider, resume_data={"group_id": group_id, "mode": mode, "provider": provider, "batch_id": job_id})
                db.add(child)
                existing_task_id = ""
            job.result = json.dumps({"stage": "rendering_group", "batch_id": job_id, "group_id": group_id, "progress": index - 1, "total": len(group_ids), "mode": mode}, ensure_ascii=False)
            db.commit()
            await _render_group_worker(pid, child_id, group_id, mode, provider, existing_task_id=existing_task_id)
            db.expire_all()
            child = db.query(Job).filter_by(id=child_id).first()
            if not child or child.status != "success":
                raise RuntimeError(f"分镜组 {group_id} 生成失败：{child.error if child else '任务丢失'}")
        job.status = "success"
        job.result = json.dumps({"stage": "done", "batch_id": job_id, "progress": len(group_ids), "total": len(group_ids), "mode": mode}, ensure_ascii=False)
        db.commit()
    except Exception as exc:
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "failed"
            job.error = str(exc)[:1000]
            db.commit()
    finally:
        db.close()


@router.post("/batch-render")
async def batch_render(pid: str, body: dict, db: Session = Depends(get_db)):
    _project(pid, db)
    mode = str(body.get("mode") or "bw")
    provider = str(body.get("provider") or "default")
    if mode not in VALID_MODES:
        raise HTTPException(400, "mode 只能是 bw 或 color")
    _doc, state = _read_doc(db, pid, KIND)
    if state.get("planning_status") != "confirmed":
        raise HTTPException(400, "请先确认连续分镜规划")
    if not state or _source_is_stale(db, pid, state):
        raise HTTPException(409, "剧本、导演、资产或场景锚图已变化；请重新规划并生成宫格提示词后再批量出图")
    group_ids = [str(item.get("group_id")) for item in state.get("groups", []) if item.get("status") != "approved"]
    requested = body.get("group_ids")
    if isinstance(requested, list) and requested:
        requested_set = {str(item) for item in requested}
        group_ids = [item for item in group_ids if item in requested_set]
    if not group_ids:
        raise HTTPException(400, "没有可生成的分镜组")
    missing_prompts = [group_id for group_id in group_ids if not _current_image_prompt(_find_group(state, group_id), mode)]
    if missing_prompts:
        raise HTTPException(400, f"请先生成本集宫格提示词；缺少：{', '.join(missing_prompts[:8])}")
    fingerprint = request_fingerprint({"target": group_ids, "kind": "continuous_storyboard_batch", "mode": mode, "provider": provider})
    existing = find_active_duplicate(db, pid, "continuous_storyboard_batch", fingerprint, str(body.get("client_request_id") or ""))
    if existing:
        return {"job_id": existing.id, "total": len(group_ids), "reused": True}
    job_id = f"csg_batch_{secrets.token_hex(7)}"
    job = Job(id=job_id, project_id=pid, kind="continuous_storyboard_batch", status="running", result=json.dumps({"stage": "queued", "batch_id": job_id, "total": len(group_ids), "mode": mode}, ensure_ascii=False))
    stamp_submission(job, fingerprint=fingerprint, provider=provider, client_request_id=str(body.get("client_request_id") or ""), resume_data={"group_ids": group_ids, "mode": mode, "provider": provider})
    db.add(job)
    add_operation_log(db, project_id=pid, action="continuous_storyboard.batch.submit", status="running", message="提交单集连续分镜批量生成", detail={"batch_id": job_id, "group_ids": group_ids, "mode": mode, "provider": provider})
    db.commit()
    asyncio.create_task(_batch_worker(pid, job_id, group_ids, mode, provider))
    return {"job_id": job_id, "total": len(group_ids)}


@router.post("/panels/{panel_id}/approve")
def approve_panel(pid: str, panel_id: str, body: dict, db: Session = Depends(get_db)):
    mode = str(body.get("mode") or "bw")
    version_id = str(body.get("version_id") or "")
    if mode not in VALID_MODES:
        raise HTTPException(400, "mode 只能是 bw 或 color")
    with _lock(pid):
        doc, state = _read_doc(db, pid, KIND)
        if not doc:
            raise HTTPException(404, "连续分镜不存在")
        _group, panel = _find_panel(state, panel_id)
        versions = (panel.get("render_versions") or {}).get(mode) or []
        selected = next((item for item in versions if item.get("id") == version_id), None) if version_id else (versions[-1] if versions else None)
        if not selected:
            raise HTTPException(404, "图片版本不存在")
        panel.setdefault("approved_version", {})[mode] = selected["id"]
        panel["status"] = "approved"
        panel.setdefault("qa", {})["status"] = "pass"
        panel["qa"]["confirmed_at"] = _now()
        saved = _write_doc(db, pid, state, doc)
        db.commit()
    return {"ok": True, "version": saved.version, "panel": panel}


@router.post("/groups/{group_id}/compose-sheet")
async def compose_sheet(pid: str, group_id: str, body: dict, db: Session = Depends(get_db)):
    mode = str(body.get("mode") or "bw")
    if mode not in VALID_MODES:
        raise HTTPException(400, "mode 只能是 bw 或 color")
    with _lock(pid):
        doc, state = _read_doc(db, pid, KIND)
        if not doc:
            raise HTTPException(404, "连续分镜不存在")
        group = _find_group(state, group_id)
        version = await _compose_sheet(pid, state, group, mode)
        saved = _write_doc(db, pid, state, doc)
        db.commit()
    return {"ok": True, "version": saved.version, "sheet": version}


@router.post("/groups/{group_id}/compile-video-prompt")
def compile_video_prompt(pid: str, group_id: str, body: dict, db: Session = Depends(get_db)):
    mode = str(body.get("mode") or "bw")
    if mode not in VALID_MODES:
        raise HTTPException(400, "mode 只能是 bw 或 color")
    with _lock(pid):
        doc, state = _read_doc(db, pid, KIND)
        _episode_doc, episode = _read_doc(db, pid, "episode")
        if not doc:
            raise HTTPException(404, "连续分镜不存在")
        group = _find_group(state, group_id)
        version = _compile_video_prompt(state, episode, group, mode)
        saved = _write_doc(db, pid, state, doc)
        db.commit()
    return {"ok": True, "version": saved.version, "video_prompt": version}


def _current_sheet(group: dict, mode: str) -> dict | None:
    current = str((group.get("current_sheet_version") or {}).get(mode) or "")
    versions = group.get("sheet_versions", []) or []
    return next((item for item in versions if item.get("id") == current), versions[-1] if versions else None)


def _current_prompt(group: dict, mode: str) -> dict | None:
    current = str((group.get("current_video_prompt_version") or {}).get(mode) or "")
    versions = group.get("video_prompt_versions", []) or []
    return next((item for item in versions if item.get("id") == current), versions[-1] if versions else None)


@router.get("/groups/{group_id}/export")
async def export_group(pid: str, group_id: str, mode: str = "color", db: Session = Depends(get_db)):
    if mode not in VALID_MODES:
        raise HTTPException(400, "mode 只能是 bw 或 color")
    _doc, state = _read_doc(db, pid, KIND)
    group = _find_group(state, group_id)
    sheet = _current_sheet(group, mode)
    prompt = _current_prompt(group, mode)
    if not sheet or not prompt:
        raise HTTPException(400, "请先生成宫格和视频提示词")
    bundle = BytesIO()
    with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{group_id}-storyboard-sheet.png", await _read_image_bytes(pid, str(sheet.get("clean_path"))))
        archive.writestr(f"{group_id}-video-prompt.md", str(prompt.get("prompt") or ""))
        archive.writestr(f"{group_id}-shot-plan.json", json.dumps(group, ensure_ascii=False, indent=2))
    bundle.seek(0)
    return StreamingResponse(bundle, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{group_id}-{mode}-storyboard.zip"'})


@router.get("/export")
async def export_episode(pid: str, mode: str = "color", db: Session = Depends(get_db)):
    """Export a directly auditable, complete episode package without invoking video generation."""
    if mode not in VALID_MODES:
        raise HTTPException(400, "mode 只能是 bw 或 color")
    _project(pid, db)
    _doc, state = _read_doc(db, pid, KIND)
    groups = state.get("groups", []) if state else []
    if not groups:
        raise HTTPException(400, "请先生成连续分镜规划")
    incomplete = [str(group.get("group_id")) for group in groups if not _current_sheet(group, mode) or not _current_prompt(group, mode)]
    if incomplete:
        raise HTTPException(400, f"以下分镜组尚未生成完整宫格和视频提示词：{', '.join(incomplete)}")
    bundle = BytesIO()
    manifest = {
        "format": "continuous_storyboard_v1",
        "project_id": pid,
        "mode": mode,
        "exported_at": _now(),
        "groups": [],
        "note": "每组只交付一张完整的 16:9 多宫格分镜板；桥接定位格不计入配套视频提示词时长。",
    }
    with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED) as archive:
        episode_prompts: list[str] = []
        for group in groups:
            group_id = str(group.get("group_id"))
            sheet = _current_sheet(group, mode) or {}
            prompt = _current_prompt(group, mode) or {}
            prefix = f"groups/{group_id}"
            archive.writestr(f"{prefix}/storyboard-sheet.png", await _read_image_bytes(pid, str(sheet.get("clean_path"))))
            prompt_text = str(prompt.get("prompt") or "")
            archive.writestr(f"{prefix}/video-prompt.md", prompt_text)
            archive.writestr(f"{prefix}/shot-plan.json", json.dumps(group, ensure_ascii=False, indent=2))
            episode_prompts.append(f"# {group_id} · {group.get('title') or ''}\n\n{prompt_text}")
            manifest["groups"].append({"group_id": group_id, "layout": group.get("layout"), "sheet": f"{prefix}/storyboard-sheet.png", "prompt": f"{prefix}/video-prompt.md", "panel_count": len(group.get("panels", []))})
        archive.writestr("episode-video-prompts.md", "\n\n---\n\n".join(episode_prompts))
        archive.writestr("episode-manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    bundle.seek(0)
    return StreamingResponse(bundle, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{pid}-{mode}-continuous-storyboard.zip"'})
