"""AI 分析和提示词生成路由。"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import re
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case
from sqlalchemy.orm import Session

from ..config import settings
from ..database import SessionLocal, get_db
from ..models import Document, Job, Project, User
from ..schemas import JobListItem, JobResponse
from ..services.ai_clients import llm_client
from ..validators import compose_director_description
from ..services.asset_library import (
    collect_reusable_assets,
    merge_assets_with_reuse,
    normalize_asset_name,
    project_series_id,
    reconcile_asset_relations,
    reusable_assets_summary,
    save_assets_to_series_library,
)
from ..services.operation_logs import add_operation_log
from ..services.auth import current_user, can_access_project
from ..services.project_context import get_project_visual_style
from ..services.provenance import stable_fingerprint
from ..services.job_recovery import get_resume_data, set_resume_data
from ..services.character_scale import canonical_height_m, character_scale_entries, normalize_height_m, scale_contract_text
from ..services.job_submission import ACTIVE_STATUSES, durable_sync_receipt, find_active_duplicate, request_fingerprint, stamp_submission

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["ai"])


def _sync_storyboard_prompt_nodes(
    storyboard: dict,
    results: list[dict],
    previous_prompts: dict[str, str],
) -> int:
    """Refresh untouched scripted canvas nodes after AI rewrites prompts.

    The prompt document is authoritative for automatic segment nodes, but a
    user-edited canvas prompt must survive. A node is refreshed only when its
    current text is empty or still equals the previous generated text.
    """
    latest = {
        str(item.get("segment_id") or ""): str(item.get("prompt") or "")
        for item in results
        if item.get("segment_id") and item.get("prompt")
    }
    changed = 0
    for node in storyboard.get("nodes", []):
        if not isinstance(node, dict) or node.get("type") != "storyboardNode":
            continue
        data = node.get("data") if isinstance(node.get("data"), dict) else {}
        segment_id = str(data.get("segmentId") or node.get("id") or "")
        new_text = latest.get(segment_id, "")
        if not new_text:
            continue
        old_text = str(previous_prompts.get(segment_id) or "")
        current_text = str(data.get("preview") or data.get("prompt") or "")
        if data.get("promptUserEdited") and current_text and (not old_text or current_text != old_text):
            continue
        data["preview"] = new_text
        data["prompt"] = new_text
        prompt_document = data.get("promptDocument")
        if isinstance(prompt_document, dict):
            references = prompt_document.get("references") if isinstance(prompt_document.get("references"), list) else []
            data["promptDocument"] = {
                "text": new_text,
                "segments": [{"type": "text", "text": new_text}],
                "references": references,
            }
        data["promptSourceHash"] = stable_fingerprint(new_text)
        data["promptUserEdited"] = False
        node["data"] = data
        changed += 1
    return changed

ANALYSIS_LONG_SCRIPT_THRESHOLD = 3000
ANALYSIS_BATCH_CHAR_LIMIT = 2000
PROMPT_GENERATION_CHUNK_MAX_SEGMENTS = 8
DIRECTOR_OVERVIEW_REQUIRED_HEADINGS = (
    "创作核心与主题",
    "类型、受众与观看体验",
    "人物与表演原则",
    "全片情绪弧",
    "摄影、构图与运镜语法",
    "空间与调度",
    "光线与色彩叙事",
    "剪辑与节奏",
    "声音与音乐原则",
    "连续性要求",
    "禁止事项",
    "高潮与关键段落策略",
)

# 视频提示词的事实裁决规则。它必须同时进入批量和单条重生成功能，
# 否则同一个项目第一次生成与之后修订的行为会不一致。
PROMPT_SOURCE_PRIORITY = """\
职责优先级（必须严格遵守）：
1. 剧本原文锁定剧情事实：人物做什么、说什么、发生什么、时间地点、人物关系、因果与结果都不得改写。
2. 本段已关联的资产和参考图锁定角色/场景/道具的身份、外形、服装或状态、比例与音色；不得串脸、换身份或忽略已关联的状态资产。
3. 导演阐述拥有表演与摄影的最高决定权：本段导演阐述优先于整集导演总阐述，决定景别、镜头角度、运镜、剪辑、调度、表演尺度、节奏、光线和氛围；整集导演总阐述提供世界观、长期角色性格、总体风格和全局情绪基调。
冲突处理：剧本中出现的“特写、广角、全景、俯拍、主观镜头”等属于编剧的镜头建议，不是剧情事实；与导演阐述冲突时，执行导演阐述。例如剧本写“特写”、导演阐述写“广角”时，执行广角。导演也不得借此改写对白、事件、地点、时间、人物关系或结局。"""


DIRECTING_STATEMENT_RULES = """\
你是动画项目的导演。你的职责是在不改写剧情事实的前提下，阅读剧本、已完成的视觉资产和用户确认的创作方向，设计每一段“怎么拍”。

硬规则：
1. 剧本锁定人物、事件、对白、地点、时间、关系与结果，不能改写。
2. 资产参考图锁定角色身份、外形、服装/状态、场景与道具；只能围绕已给资产设计调度。
3. 用户已确认的创作方向优先于导演方法；导演方法只是提供构图、运镜、调度、表演和节奏的思考方式。
4. 分段阐述必须短、可执行。每段只说明情绪重点、镜头/运镜、人物调度、表演尺度四件事；不要复述剧本，不要写散文，不要写模型参数。
5. 若剧本中的镜头建议与用户确认的导演方向冲突，摄影执行导演方向；但不能借此改变剧情事实。
6. 收到参考图时，必须先依据图片中可见的角色外观、服装、空间、道具、色彩或光线作出“资产观察”，再提出拍摄建议。不得只根据资产名称或文字 notes 假装看过图片。
"""


# 美术定调只以文字约束进入视频提示词，定调图片不上传给提示词或视频模型。
_ART_ANCHOR_INSTRUCTION = """\
- 若提供了「美术定调文字约束」：把该场景的光照、主色调、对比度、空气/氛围写进对应段提示词；机位与构图仍按导演阐述执行。美术定调图片不属于模型输入，不得写成 @imageN。
"""




def _pid() -> str:
    return f"job_{secrets.token_hex(6)}"


def _split_script_for_analysis(text: str, limit: int = ANALYSIS_BATCH_CHAR_LIMIT) -> list[str]:
    """按自然行边界拆分长剧本，并保证拼接后与原文逐字一致。"""
    if limit <= 0 or len(text) <= ANALYSIS_LONG_SCRIPT_THRESHOLD:
        return [text]

    chunks: list[str] = []
    buffer = ""
    for line in text.splitlines(keepends=True):
        if buffer and len(buffer) + len(line) > limit:
            chunks.append(buffer)
            buffer = ""
        if len(line) <= limit:
            buffer += line
            continue

        # 极端情况下单行本身超过阈值，按句号等自然标点继续拆，仍不丢字符。
        pieces = max(2, math.ceil(len(line) / limit))
        for part in _split_text_by_natural_units(line, pieces):
            if buffer and len(buffer) + len(part) > limit:
                chunks.append(buffer)
                buffer = ""
            if len(part) > limit:
                for start in range(0, len(part), limit):
                    fragment = part[start:start + limit]
                    if buffer:
                        chunks.append(buffer)
                        buffer = ""
                    chunks.append(fragment)
            else:
                buffer += part
    if buffer:
        chunks.append(buffer)

    if "".join(chunks) != text:
        raise ValueError("长剧本分批失败：分批文本与原剧本不一致")
    return chunks


def _clean_analysis_json(raw: str) -> dict:
    """提取模型回复中的 JSON；允许前后夹带一句说明或 Markdown 代码块。"""
    text = raw.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        text = "\n".join(lines[1:]) if len(lines) > 1 else text
    if text.endswith("```"):
        text = text.rsplit("```", 1)[0]
    start = text.find("{")
    if start < 0:
        raise ValueError("AI 未返回 JSON 对象")
    try:
        value, _ = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError:
        # 保留原始 JSONDecodeError（含行列位置）给重试逻辑和任务日志。
        raise
    if not isinstance(value, dict):
        raise ValueError("AI 返回的 JSON 顶层不是对象")
    return value


def _numbered_scene_preamble_start(
    source_text: str,
    lower_bound: int,
    anchor_position: int,
    segment: dict,
) -> int | None:
    """Return the numbered scene heading that belongs to an action anchor.

    Models often anchor a segment at its first action line and omit the scene
    heading, cast and prop preamble from ``source_anchor``.  When a trustworthy
    numbered heading matching the model's scene label exists immediately before
    that anchor, the heading is the real segment boundary.
    """
    scene = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", str(segment.get("scene") or ""))
    if not scene or anchor_position <= lower_bound:
        return None

    candidate: int | None = None
    for match in re.finditer(r"(?m)^[ \t]*(?:\d{1,4}|第[一二三四五六七八九十百千]+[场幕段集])\s*[^\r\n]+", source_text[lower_bound:anchor_position]):
        heading = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", match.group(0))
        if scene in heading:
            candidate = lower_bound + match.start()
    return candidate


def _restore_batch_original_text(parsed: dict, source_text: str) -> None:
    """用本地原文重新锚定模型分段，消除模型漏抄或轻微改写造成的字符损失。"""
    segments = list(parsed.get("segments", []))
    if not segments:
        raise ValueError("模型未返回任何分段")
    if len(segments) == 1:
        segments[0]["original_script_text"] = source_text
        return

    cursor = 0
    restored: list[str] = []
    exact_alignment = True
    uses_source_anchors = any(str(segment.get("source_anchor") or "").strip() for segment in segments)

    if uses_source_anchors:
        # source_anchor 表示“当前段的开头”，所以真正的分段边界是下一段的
        # source_anchor，而不是当前段锚点的末尾。旧实现把当前锚点当成段尾，
        # 会造成段落在句中被截断。
        first_anchor = str(segments[0].get("source_anchor") or "").strip()
        search_cursor = 0
        if first_anchor:
            first_position = source_text.find(first_anchor)
            if first_position >= 0:
                search_cursor = first_position + len(first_anchor)
        for segment in segments[1:]:
            anchor = str(segment.get("source_anchor") or "").strip()
            position = source_text.find(anchor, search_cursor) if anchor else -1
            if position <= cursor:
                exact_alignment = False
                break
            preamble_position = _numbered_scene_preamble_start(source_text, cursor, position, segment)
            boundary = preamble_position if preamble_position is not None else position
            if boundary <= cursor:
                exact_alignment = False
                break
            restored.append(source_text[cursor:boundary])
            cursor = boundary
            search_cursor = position + len(anchor)
        if exact_alignment:
            restored.append(source_text[cursor:])
    else:
        # 兼容旧协议：original_script_text 是模型返回的整段文本，本段文本的
        # 末尾可继续作为边界；遗漏的原文会被并入下一段。
        for segment in segments[:-1]:
            returned = str(segment.get("original_script_text", ""))
            position = source_text.find(returned, cursor) if returned else -1
            if position < cursor:
                exact_alignment = False
                break
            end = position + len(returned)
            restored.append(source_text[cursor:end])
            cursor = end
        if exact_alignment and cursor < len(source_text):
            restored.append(source_text[cursor:])

    if not exact_alignment or len(restored) != len(segments):
        restored = _split_text_by_natural_units(source_text, len(segments))
        if len(restored) != len(segments):
            restored = []
            for index in range(len(segments)):
                start = round(len(source_text) * index / len(segments))
                end = round(len(source_text) * (index + 1) / len(segments))
                restored.append(source_text[start:end])

    for segment, original in zip(segments, restored):
        segment["original_script_text"] = original
    if "".join(restored) != source_text:
        raise ValueError("本地原文重新锚定失败")


def _analysis_asset_key(asset: dict, base_id: str = "") -> tuple[str, str, str, str]:
    asset_type = str(asset.get("type", "")).strip()
    name = normalize_asset_name(str(asset.get("name", "")))
    state = re.sub(r"\s+", "", str(asset.get("state_name", "")).strip().lower())
    return asset_type, name, state, base_id


def _repair_analysis_asset_schema(result: dict) -> None:
    """修复模型把 name 写进 type 等可确定的字段漂移，避免整批长剧本被污染。"""
    allowed = {"character", "location", "prop", "vehicle", "sound"}
    for asset in result.get("assets", []):
        asset_id = str(asset.get("id") or "").strip()
        current_type = str(asset.get("type") or "").strip().lower()
        if current_type not in allowed:
            prefix = asset_id[:1].upper()
            if prefix == "C":
                current_type = "character"
            elif prefix == "L":
                current_type = "location"
            elif prefix == "P":
                current_type = "prop"
            elif prefix == "V":
                voice_text = " ".join(str(asset.get(key) or "") for key in ("name", "notes", "sound_kind", "character_asset_id"))
                current_type = "sound" if re.search(r"音色|声音|声线|voice", voice_text, re.I) else "vehicle"
            else:
                # 无法可靠判断时保留原值，让后续校验明确阻断，不做危险猜测。
                continue
            asset["type"] = current_type
            asset["schema_repair"] = "type_inferred_from_id_and_fields"
        if current_type == "sound":
            asset["sound_kind"] = "voice"
        asset.setdefault("status", "")
        asset.setdefault("path", "")


_GLOBAL_VOICE_NAME_RE = re.compile(
    r"赛事解说|现场解说|解说|旁白|画外音|系统倒计时|系统提示|系统播报|广播|报幕|导航语音",
    re.I,
)

_GROUP_VOICE_NAME_RE = re.compile(r"群声|群杂|合声|合唱|齐声|众人音色|集体音色|group\s+voice|chorus", re.I)


def _repair_analysis_variant_types(assets: list[dict]) -> None:
    """显式状态链继承身份类型；形态差异仍由状态字段表达，不猜测新关联。"""
    by_id: dict[str, dict] = {}
    duplicates: set[str] = set()
    for asset in assets:
        aid = str(asset.get("id") or "").strip()
        if aid in by_id:
            duplicates.add(aid)
        by_id[aid] = asset
    identity_types = {"character", "vehicle", "prop"}
    for asset in assets:
        node = asset
        visited: set[str] = set()
        while True:
            aid = str(node.get("id") or "").strip()
            if not aid or aid in visited or aid in duplicates or node.get("type") not in identity_types:
                break
            visited.add(aid)
            parent_id = str(node.get("base_asset_id") or "").strip()
            if not parent_id:
                if node is not asset and asset.get("type") != node["type"]:
                    asset["type_repair"] = {
                        "reason": "explicit_variant_identity_type",
                        "previous_type": asset.get("type"),
                        "root_asset_id": aid,
                    }
                    asset["type"] = node["type"]
                break
            if parent_id not in by_id:
                break
            node = by_id[parent_id]


def _repair_analysis_voice_scopes(assets: list[dict]) -> None:
    """Normalize entity-bound and global voices without guessing unknown owners."""
    by_id = {
        str(asset.get("id") or "").strip(): asset
        for asset in assets
        if str(asset.get("id") or "").strip()
    }
    entity_types = {"character", "vehicle", "prop"}
    for asset in assets:
        if asset.get("type") != "sound":
            continue
        asset["sound_kind"] = "voice"
        owner_id = str(asset.get("character_asset_id") or "").strip()
        owner = by_id.get(owner_id)
        if owner and owner.get("type") in entity_types:
            asset["voice_scope"] = "entity"
            continue

        scope = str(asset.get("voice_scope") or "").strip().lower()
        name = str(asset.get("name") or "")
        # Explicit global declaration also covers names not in the example vocabulary.
        notes = str(asset.get("notes") or "").strip()
        explicit_global = bool(re.match(r"^(?:本资产[是为：:]?\s*)?全局[^。\n]{0,30}(?:音色|声音|合声)", notes))
        # 明确命名的多人合声没有单一主体；已有有效角色绑定仍优先保留。
        if scope == "global" or _GLOBAL_VOICE_NAME_RE.search(name) or _GROUP_VOICE_NAME_RE.search(name) or explicit_global:
            asset["voice_scope"] = "global"
            asset["character_asset_id"] = ""
            asset["schema_repair"] = "global_voice_scope_normalized"
        elif not scope:
            # Keep invalid/missing non-global owners blocking in validation.
            asset["voice_scope"] = "entity"
        if asset.get("voice_scope") != "global" and not owner_id:
            voice_name = normalize_asset_name(re.sub(r"\s*音色\s*$", "", name))
            matches = [a for a in assets if a.get("type") in entity_types and not a.get("base_asset_id")
                       and voice_name and normalize_asset_name(str(a.get("name") or "")) == voice_name]
            if len(matches) == 1:
                asset["character_asset_id"] = matches[0]["id"]
                asset["voice_scope"] = "entity"
                asset["schema_repair"] = "unique_entity_name_binding"


_TRANSFORMATION_STATE_RE = re.compile(
    r"变身|变形|巨大化|巨化|缩小|微缩|迷你形态|兽形|机甲形态|神将形态|完全体|终极形态|合体|解体|展开为|切换为.{0,8}形态"
)
_EXPLICIT_SCALE_CHANGE_RE = re.compile(r"变大|增大|长高|膨胀|巨大|缩小|微缩|迷你|体型.{0,6}(?:变化|改变)|尺寸.{0,6}(?:变化|改变)")
_EXPLICIT_SAME_SCALE_RE = re.compile(r"尺寸不变|身高不变|体量不变|等比例变身|保持原(?:有)?身高|不改变身高")


def _scale_evidence_sentence(text: str, match: re.Match[str] | None = None) -> str:
    compact = re.sub(r"\s+", " ", str(text or "")).strip()
    if not compact:
        return ""
    if match:
        start = max(0, match.start() - 45)
        end = min(len(compact), match.end() + 45)
        return compact[start:end].strip(" ，。；;：:")
    for sentence in re.split(r"[。！？!?；;\n]", compact):
        if _TRANSFORMATION_STATE_RE.search(sentence) or _EXPLICIT_SCALE_CHANGE_RE.search(sentence):
            return sentence.strip()[:140]
    return compact[:140]


def _explicit_transformation_height(text: str) -> tuple[float | None, str, str]:
    """Read only explicit size statements; never treat travel distance as height."""
    patterns = [
        re.compile(r"(?:身高|高度|高达|高约|变高到|长到|增大到|放大到|变为|变成|达到)\s*(\d+(?:\.\d+)?)\s*(?:米|m)(?:高|的高度)?", re.I),
        re.compile(r"(\d+(?:\.\d+)?)\s*(?:米|m)\s*(?:高|身高|高度)", re.I),
    ]
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            height = normalize_height_m(match.group(1))
            if height is not None:
                return height, _scale_evidence_sentence(text, match), "high"
    floor_pattern = re.compile(r"(?:高达|约有|相当于|等于|约等于|足有)\s*(\d+(?:\.\d+)?)\s*层(?:楼|建筑)?(?:高|的高度)?")
    match = floor_pattern.search(text)
    if match:
        floors = float(match.group(1))
        height = normalize_height_m(floors * 3)
        if height is not None:
            return height, _scale_evidence_sentence(text, match) + "（按每层约3m换算）", "medium"
    return None, "", ""


def _classify_analysis_state_scales(parsed: dict) -> None:
    """Classify only real character states and mark uncertain transformation scale.

    Script analysis may identify a visual form without proving its height.  Such a
    form is deliberately marked ``unknown`` so the asset page asks for confirmation
    instead of silently inheriting or hallucinating a number.
    """
    assets = parsed.get("assets", [])
    segments = parsed.get("segments", [])
    for asset in assets:
        if asset.get("type") != "character" or not asset.get("base_asset_id"):
            continue
        asset_id = str(asset.get("id") or "")
        base_id = str(asset.get("base_asset_id") or "")
        context_parts = [
            str(asset.get("name") or ""), str(asset.get("state_name") or ""),
            str(asset.get("state_changes") or ""), str(asset.get("notes") or ""),
            str(asset.get("scale_evidence") or ""),
        ]
        asset_context = "\n".join(part for part in context_parts if part)
        preliminary_transformation = (
            str(asset.get("state_kind") or "").strip().lower() == "transformation"
            or str(asset.get("scale_mode") or "").strip().lower() in {"override", "unknown"}
            or bool(_TRANSFORMATION_STATE_RE.search(asset_context))
        )
        for segment in segments:
            ids = {str(value) for value in segment.get("asset_ids", [])}
            if asset_id in ids or (
                preliminary_transformation and base_id in ids
                and _TRANSFORMATION_STATE_RE.search(str(segment.get("original_script_text") or ""))
            ):
                context_parts.append(str(segment.get("original_script_text") or ""))
        context = "\n".join(part for part in context_parts if part)

        declared_kind = str(asset.get("state_kind") or "").strip().lower()
        declared_mode = str(asset.get("scale_mode") or "").strip().lower()
        transformation = (
            declared_kind == "transformation"
            or declared_mode in {"override", "unknown"}
            or bool(_TRANSFORMATION_STATE_RE.search(context))
        )
        if not transformation:
            asset["state_kind"] = "appearance"
            asset["scale_mode"] = "inherit"
            asset["scale_confidence"] = str(asset.get("scale_confidence") or "high")
            asset["scale_requires_confirmation"] = False
            continue

        asset["state_kind"] = "transformation"
        explicit_height = normalize_height_m(asset.get("canonical_height_m"))
        evidence = str(asset.get("scale_evidence") or "").strip()
        confidence = str(asset.get("scale_confidence") or "").strip().lower()
        if explicit_height is None:
            explicit_height, extracted_evidence, extracted_confidence = _explicit_transformation_height(context)
            evidence = evidence or extracted_evidence
            confidence = confidence or extracted_confidence

        if _EXPLICIT_SAME_SCALE_RE.search(context) and explicit_height is None:
            mode = "inherit"
            confidence = confidence or "high"
        elif explicit_height is not None:
            mode = "override"
            asset["canonical_height_m"] = explicit_height
            confidence = confidence or "high"
        else:
            # A named transformation is a real visual state, but it does not prove
            # a size change or a usable number. Keep it pending for human review.
            mode = "unknown"
            confidence = confidence or ("medium" if _EXPLICIT_SCALE_CHANGE_RE.search(context) else "low")

        asset["scale_mode"] = mode
        asset["scale_evidence"] = evidence or _scale_evidence_sentence(context)
        asset["scale_confidence"] = confidence
        asset["scale_requires_confirmation"] = mode == "unknown" or not bool(asset.get("height_confirmed"))


def _repair_analysis_variant_lineage(assets: list[dict]) -> None:
    """Re-parent explicit transformations to their direct source state.

    A model often attaches every state to the mother card even when it writes
    "由雄狮形态重组为人形机甲".  That loses the already established geometry
    in image-to-image generation.  Only repair an explicit textual source that
    uniquely matches a sibling state; ambiguous cases remain untouched.
    """
    by_id = {str(item.get("id") or ""): item for item in assets if item.get("id")}

    def root_id(item: dict) -> str:
        cursor = str(item.get("base_asset_id") or "")
        seen: set[str] = set()
        while cursor and cursor not in seen:
            seen.add(cursor)
            parent = by_id.get(cursor)
            if not parent or not parent.get("base_asset_id"):
                return cursor
            cursor = str(parent.get("base_asset_id") or "")
        return cursor

    for item in assets:
        if not item.get("base_asset_id"):
            continue
        text = " ".join(str(item.get(key) or "") for key in ("state_changes", "notes"))
        sources = re.findall(r"由([^，。；;]{2,18}?)(?:重组|变形|转化|变化|直立|展开|切换|进入)", text)
        if not sources:
            continue
        root = root_id(item)
        matches: list[dict] = []
        for candidate in assets:
            if candidate is item or not candidate.get("base_asset_id") or root_id(candidate) != root:
                continue
            candidate_text = re.sub(r"[\s·_-]|机械|形态|状态|模式", "", " ".join([
                str(candidate.get("name") or ""), str(candidate.get("state_name") or "")
            ]))
            if any(
                len(source_key) >= 2 and source_key in candidate_text
                for source in sources
                for source_key in [re.sub(r"[\s·_-]|机械|形态|状态|模式", "", source)]
            ):
                matches.append(candidate)
        if len(matches) == 1:
            item["base_asset_id"] = str(matches[0].get("id"))
            item["lineage_repair"] = "explicit_source_state"


def _repair_analysis_timing_methods(result: dict) -> None:
    """用结构化时长拆解补齐模型偶发遗漏的文字依据。

    timing_breakdown 才是可计算的真值；当模型已经给出五项合法秒数，却在
    timing_method 少写“反应/镜头”等类别时，不应让整部长剧本在末端失败。
    """
    evidence_re = re.compile(r"对白|台词|反应|停顿|动作|镜头|转场|口型|眼神|运镜|读图")
    for segment in result.get("segments", []):
        timing = segment.get("timing_breakdown")
        if not isinstance(timing, dict):
            continue
        values: dict[str, float] = {}
        valid = True
        for key in ("dialogue_sec", "pause_reaction_sec", "action_sec", "camera_transition_sec", "safety_buffer_sec"):
            try:
                value = float(timing.get(key))
            except (TypeError, ValueError):
                valid = False
                break
            if value < 0:
                valid = False
                break
            values[key] = value
        if not valid:
            continue
        method = str(segment.get("timing_method") or "").strip()
        if len(method) >= 12 and len(evidence_re.findall(method)) >= 2:
            continue
        segment["timing_method"] = (
            f"{values['dialogue_sec']:g}秒对白与口型，"
            f"{values['pause_reaction_sec']:g}秒停顿反应，"
            f"{values['action_sec']:g}秒动作完成，"
            f"{values['camera_transition_sec']:g}秒镜头转场，"
            f"{values['safety_buffer_sec']:g}秒表演安全余量"
        )
        segment["timing_method_repaired"] = True


def _repair_segment_character_and_voice_refs(assets: list[dict], segments: list[dict]) -> None:
    """Restore character/voice bindings that a batched analysis omitted.

    Long-script batches occasionally describe a speaker correctly in the
    original segment but forget to repeat that character in ``asset_ids``.
    Later prompt generation can still write the dialogue name, leaving an
    ``@AudioN`` token with no uploaded sample.  The script text and the asset
    registry are deterministic, so repair only unambiguous name matches.
    Existing state variants win over their mother card.
    """
    by_id = {str(item.get("id") or ""): item for item in assets if item.get("id")}
    roots: list[dict] = [
        item for item in assets
        if item.get("type") in {"character", "vehicle", "prop"}
        and not item.get("base_asset_id")
        and len(normalize_asset_name(str(item.get("name") or ""))) >= 2
    ]
    voice_by_entity: dict[str, list[str]] = {}
    for item in assets:
        if item.get("type") != "sound":
            continue
        owner = str(item.get("character_asset_id") or "")
        if owner:
            voice_by_entity.setdefault(owner, []).append(str(item.get("id") or ""))

    def root_of(asset_id: str) -> str:
        cursor = asset_id
        seen: set[str] = set()
        while cursor and cursor not in seen:
            seen.add(cursor)
            parent = by_id.get(cursor)
            base = str((parent or {}).get("base_asset_id") or "")
            if not base:
                return cursor
            cursor = base
        return asset_id

    named_roots = [
        (str(item.get("name") or "").strip(), str(item.get("id") or ""))
        for item in roots
    ]
    for segment in segments:
        text = "\n".join(str(segment.get(key) or "") for key in (
            "original_script_text", "source_anchor", "beat_goal", "director_description"
        ))
        speakers: set[str] = set()
        for name, asset_id in named_roots:
            if re.search(rf"{re.escape(name)}\s*[：:]", text):
                speakers.add(asset_id)

        ids = [str(value) for value in segment.get("asset_ids", []) if str(value)]
        existing_roots = {root_of(asset_id) for asset_id in ids if asset_id in by_id}
        for root_id in speakers:
            if root_id not in existing_roots:
                ids.append(root_id)
                existing_roots.add(root_id)
                segment["asset_refs_repaired"] = True
            for voice_id in voice_by_entity.get(root_id, []):
                if voice_id and voice_id not in ids:
                    ids.append(voice_id)
                    segment["asset_refs_repaired"] = True
        segment["asset_ids"] = list(dict.fromkeys(ids))


def _prior_analysis_asset_registry(results: list[dict], limit: int = 7000) -> str:
    """给后续批次提供已识别资产注册表，防止同一实体因分批而重复建卡。"""
    rows: list[str] = []
    seen: set[tuple[str, str, str]] = set()
    for result in results:
        for asset in result.get("assets", []):
            key = (
                str(asset.get("type") or ""),
                normalize_asset_name(str(asset.get("name") or "")),
                re.sub(r"\s+", "", str(asset.get("state_name") or "").lower()),
            )
            if not key[1] or key in seen:
                continue
            seen.add(key)
            rows.append(
                f"- {asset.get('id', '')}｜{asset.get('type', '')}｜{asset.get('name', '')}｜"
                f"base={asset.get('base_asset_id', '')}｜state={asset.get('state_name', '')}｜"
                f"state_kind={asset.get('state_kind', '')}｜scale_mode={asset.get('scale_mode', '')}｜"
                f"height_m={asset.get('canonical_height_m', '')}｜scale_evidence={asset.get('scale_evidence', '')}｜"
                f"voice_of={asset.get('character_asset_id', '')}"
            )
    return "\n".join(rows)[:limit]


def _merge_analysis_batches(results: list[dict], original_script: str) -> dict:
    """合并分批结果，去重资产、消除批次内 ID 撞号并统一分段顺序。"""
    assets: list[dict] = []
    segments: list[dict] = []
    asset_by_key: dict[tuple[str, str, str, str], str] = {}
    used_ids: set[str] = set()
    overviews: list[str] = []

    for batch_no, result in enumerate(results, start=1):
        overview = str(result.get("overview", "")).strip()
        if overview:
            overviews.append(overview)
        local_assets = list(result.get("assets", []))
        id_map: dict[str, str] = {}

        # 先处理基础资产，确保状态资产和音色资产能绑定到统一主资产。
        ordered_assets = sorted(
            local_assets,
            key=lambda a: (
                2 if (a.get("state_variant") or a.get("base_asset_id"))
                else 1 if str(a.get("type")) == "sound"
                else 0
            ),
        )
        for source in ordered_assets:
            asset = dict(source)
            old_id = str(asset.get("id", "")).strip() or f"A{len(assets) + 1:02d}"
            base_id = id_map.get(str(asset.get("base_asset_id", "")).strip(), str(asset.get("base_asset_id", "")).strip())
            character_id = id_map.get(str(asset.get("character_asset_id", "")).strip(), str(asset.get("character_asset_id", "")).strip())
            if base_id:
                asset["base_asset_id"] = base_id
            if character_id:
                asset["character_asset_id"] = character_id
            key_base = base_id or (character_id if str(asset.get("type")) == "sound" else "")
            key = _analysis_asset_key(asset, key_base)
            existing_id = asset_by_key.get(key) if key[1] else None
            if existing_id:
                id_map[old_id] = existing_id
                continue

            new_id = old_id
            if new_id in used_ids:
                new_id = f"{old_id}_B{batch_no}"
                suffix = 2
                while new_id in used_ids:
                    new_id = f"{old_id}_B{batch_no}_{suffix}"
                    suffix += 1
            asset["id"] = new_id
            id_map[old_id] = new_id
            used_ids.add(new_id)
            if key[1]:
                asset_by_key[key] = new_id
            assets.append(asset)

        for source in result.get("segments", []):
            segment = dict(source)
            segment["asset_ids"] = list(dict.fromkeys(
                id_map.get(str(asset_id), str(asset_id))
                for asset_id in segment.get("asset_ids", [])
            ))
            segment["order"] = len(segments) + 1
            segment["segment_id"] = f"S{len(segments) + 1:02d}"
            segments.append(segment)

    reconstructed = "".join(str(s.get("original_script_text", "")) for s in segments)
    if reconstructed != original_script:
        raise ValueError(
            f"长剧本分批分析原文闭环失败：原文 {len(original_script)} 字，返回 {len(reconstructed)} 字"
        )
    # 批次概述只作为全剧导演综合的中间材料，不能拼接截断后冒充总导演阐述。
    return {"overview": "", "batch_overviews": overviews, "assets": assets, "segments": segments}


def _director_overview_input(project: Project | None, parsed: dict, script_text: str) -> str:
    """为全剧导演综合构造完整、可控的层级摘要，超长剧本也覆盖全部分段。"""
    batch_summary = "\n".join(
        f"- 第{index}批：{text}"
        for index, text in enumerate(parsed.get("batch_overviews", []), start=1)
        if str(text).strip()
    )
    segment_ledger = "\n".join(
        f"- {segment.get('segment_id', '')}｜{segment.get('scene', '')}｜{segment.get('duration', '')}秒｜"
        f"{segment.get('beat_goal', '')}｜{segment.get('starting_state', '')}→{segment.get('ending_beat', '')}｜"
        f"原文摘录：{str(segment.get('original_script_text', ''))[:240]}"
        for segment in parsed.get("segments", [])
    )
    asset_ledger = "\n".join(
        f"- {asset.get('id', '')}｜{asset.get('type', '')}｜{asset.get('name', '')}｜"
        f"{asset.get('notes', '')} {asset.get('state_changes', '')}".strip()
        for asset in parsed.get("assets", [])
    )
    # 常规短/中篇直接附完整剧本；极长剧本依靠逐批摘要和覆盖全部段落的台账，
    # 避免简单截取前半部导致高潮、结局和人物弧丢失。
    full_script = script_text if len(script_text) <= 30000 else "（剧本超过30000字符；请依据全部批次摘要和全段落台账综合，不得只概括开头。）"
    return f"""项目名称：{project.name if project else ''}
项目视觉风格：{project.visual_style if project else ''}
目标视频模型：{project.target_model if project else ''}

## 完整剧本
{full_script}

## 全部批次剧情摘要
{batch_summary or '（无）'}

## 覆盖全剧的分段台账
{segment_ledger}

## 全剧资产与状态台账
{asset_ledger or '（无）'}"""


async def _generate_director_overview_draft(project: Project | None, parsed: dict, script_text: str) -> str:
    """在全部批次合并后，独立生成一份等待导演确认的专业总阐述初稿。"""
    headings = "\n".join(f"{index}. {heading}" for index, heading in enumerate(DIRECTOR_OVERVIEW_REQUIRED_HEADINGS, start=1))
    system = f"""你是负责专业故事片、MV与高质量短片的电影导演。你已经收到完整剧本或覆盖全剧的层级分析材料。请写一份能真正指导表演、摄影、调度、剪辑、声音和后续分段导演工作的《整集导演总阐述》初稿。

硬规则：
- 剧本锁定人物、事件、对白、地点、时间、关系和结果，不得改写剧情。
- 这是全片统一创作原则，不写逐镜头提示词，不写模型参数，不替代后续美术定调。
- 必须结合具体人物、关系、场景、高潮和结局，禁止空泛地写“节奏紧凑、情绪丰富、画面电影感”。
- 项目视觉风格是用户要求，只用于确定媒介和总体表达，不得凭空改变故事类型。
- 全文建议 900–1800 个中文字符，使用以下固定标题且每项都必须有实际内容：
{headings}

只返回 JSON：{{"director_overview":"包含以上固定标题的完整中文阐述"}}，不要 Markdown 代码块，不要额外解释。"""
    user = _director_overview_input(project, parsed, script_text)
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            correction = "\n这是纠错重试：必须只返回合法 JSON，并完整包含全部固定标题。" if attempt else ""
            raw = await llm_client.chat(
                [{"role": "system", "content": system + correction}, {"role": "user", "content": user}],
                max_tokens=6000,
                reasoning_effort="low",
            )
            result = _clean_analysis_json(raw)
            overview = str(result.get("director_overview") or "").strip()
            missing = [heading for heading in DIRECTOR_OVERVIEW_REQUIRED_HEADINGS if heading not in overview]
            if len(overview) < 600:
                raise ValueError(f"总导演阐述过短：{len(overview)} 字，至少需要 600 字")
            if missing:
                raise ValueError("总导演阐述缺少栏目：" + "、".join(missing))
            return overview
        except (json.JSONDecodeError, ValueError) as exc:
            last_error = exc
            logger.warning("总导演阐述第 %s 次生成未通过结构校验: %s", attempt + 1, exc)
    raise last_error or ValueError("总导演阐述生成失败")


def _project_video_prompt_skill_id(db: Session, pid: str) -> str:
    """读取项目选中的视频提示词 Skill；仅旧项目无记录时默认动画。"""
    doc = db.query(Document).filter_by(project_id=pid, kind="video_prompt_skill").first()
    if not doc:
        return "animation"
    try:
        payload = json.loads(doc.data)
        skill_id = str(payload.get("skill_id") or "").strip()
    except (json.JSONDecodeError, TypeError, AttributeError) as exc:
        raise HTTPException(409, "项目的视频 Skill 配置已损坏，请重新选择 Skill") from exc
    if not skill_id:
        raise HTTPException(400, "请先选择视频生成 Skill")
    # 不在这里写死 animation/live-action。设置页允许创建任意自定义 Skill，
    # 项目保存什么 ID，后续就必须精确解析什么 ID，禁止静默换成默认动画 Skill。
    return skill_id


def _require_video_prompt_skill(db: Session, pid: str) -> tuple[str, str]:
    """读取当前项目的视频 Skill；空内容绝不能退化成无规则生成。"""
    from ..routers.settings import list_video_prompt_skills

    skill_id = _project_video_prompt_skill_id(db, pid)
    selected = next(
        (item for item in list_video_prompt_skills() if str(item.get("id") or "") == skill_id),
        None,
    )
    if not selected:
        raise HTTPException(
            409,
            f"项目选择的视频 Skill“{skill_id}”已不存在，请重新选择后再生成",
        )
    skill_text = str(selected.get("content") or "").strip()
    if not skill_text:
        raise HTTPException(
            503,
            f"当前视频生成 Skill“{selected.get('name') or skill_id}”内容为空，已拒绝生成。请在设置 → 视频 Skill 中填写规则后再试。",
        )
    return skill_id, skill_text


def _video_prompt_provenance(
    *, skill_id: str, skill_text: str, visual_style: str,
    segment: dict, asset_map: dict[str, dict], art_anchors: dict[str, dict],
    director_overview: str = "", global_visual_text: str = "", full_script: str = "",
) -> dict:
    assets = []
    for asset_id in segment.get("asset_ids", []):
        asset = asset_map.get(asset_id) or {}
        assets.append({
            "asset_id": asset_id,
            "type": asset.get("type", ""),
            "name": asset.get("name", ""),
            "notes": asset.get("notes", ""),
            "gen_prompt": asset.get("gen_prompt", ""),
            "voice_profile": asset.get("voice_profile", ""),
            "sample_text": asset.get("sample_text", ""),
            "path": asset.get("path", ""),
            "status": asset.get("status", ""),
            "canonical_height_m": canonical_height_m(asset, asset_map),
            "height_measurement_note": asset.get("height_measurement_note", ""),
            "state_kind": asset.get("state_kind", ""),
            "scale_mode": asset.get("scale_mode", ""),
            "scale_evidence": asset.get("scale_evidence", ""),
        })
    anchor = art_anchors.get(str(segment.get("scene") or ""), {})
    return {
        "video_prompt_skill_id": skill_id,
        "video_prompt_skill_hash": stable_fingerprint(skill_text),
        "project_visual_style_hash": stable_fingerprint(visual_style),
        "director_overview_hash": stable_fingerprint(director_overview),
        "global_visual_direction_hash": stable_fingerprint(global_visual_text),
        "full_script_hash": stable_fingerprint(full_script),
        "prompt_detail_mode_hash": stable_fingerprint(settings.prompt_detail_mode or "auto"),
        "assets": assets,
        "assets_fingerprint": stable_fingerprint(assets),
        "art_direction_prompt_hash": stable_fingerprint(str(anchor.get("prompt") or "")),
        "segment_source_hash": stable_fingerprint({
            "script": segment.get("original_script_text", ""),
            "director_description": segment.get("director_description", ""),
            "director_fields": segment.get("director_fields", {}),
            "duration": segment.get("duration"),
            "state_transitions": segment.get("state_transitions", []),
        }),
    }


def _published_global_visual_prompt_text(db: Session, pid: str) -> str:
    from ..routers.global_visual_direction import published_visual_direction

    snapshot = published_visual_direction(db, pid)
    if not snapshot:
        return ""
    return json.dumps({
        "visual_bible": snapshot.get("visual_bible") or {},
        "cards": [
            {"title": item.get("title"), "prompt": item.get("prompt")}
            for item in snapshot.get("cards", []) if item.get("prompt")
        ],
    }, ensure_ascii=False)


@router.get("/projects/{pid}/ai/prompt-input-status")
def get_prompt_input_status(pid: str, db: Session = Depends(get_db)):
    prompt_doc = db.query(Document).filter_by(project_id=pid, kind="prompts").first()
    if not prompt_doc:
        return {"outdated_count": 0, "items": []}
    episode_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    episode_data = json.loads(episode_doc.data) if episode_doc else {}
    segment_by_id = {str(item.get("segment_id") or ""): item for item in episode_data.get("segments", [])}
    asset_map = {str(item.get("id") or ""): item for item in episode_data.get("assets", [])}
    anchors = _load_art_direction_anchors(db, pid)
    project = db.query(Project).filter_by(id=pid).first()
    overview = str((episode_data.get("episode") or {}).get("director_overview") or "")
    visual_style = get_project_visual_style(db, pid)
    global_visual_text = _published_global_visual_prompt_text(db, pid)
    try:
        skill_id, skill_text = _require_video_prompt_skill(db, pid)
        skill_error = ""
    except HTTPException as exc:
        skill_id, skill_text = "", ""
        skill_error = str(exc.detail)

    labels = {
        "video_prompt_skill_id": "视频提示词 Skill 已切换",
        "video_prompt_skill_hash": "视频提示词 Skill 内容已变化",
        "project_visual_style_hash": "项目视觉风格已变化",
        "director_overview_hash": "总导演阐述已变化",
        "global_visual_direction_hash": "全局视觉定调已变化",
        "full_script_hash": "完整剧本已变化",
        "prompt_detail_mode_hash": "提示词详细度设置已变化",
        "assets_fingerprint": "关联资产已变化",
        "art_direction_prompt_hash": "场景美术定调已变化",
        "segment_source_hash": "剧本分段或分段导演阐述已变化",
    }
    items = []
    for item in json.loads(prompt_doc.data).get("prompts", []):
        if not isinstance(item, dict):
            continue
        segment_id = str(item.get("segment_id") or "")
        if not item.get("prompt"):
            continue
        reasons = []
        segment = segment_by_id.get(segment_id)
        old = item.get("provenance") if isinstance(item.get("provenance"), dict) else {}
        if not segment:
            reasons.append("对应剧本分段已删除")
        elif not old:
            reasons.append("此提示词没有可校验的生成来源")
        elif skill_error:
            reasons.append(skill_error)
        else:
            current = _video_prompt_provenance(
                skill_id=skill_id, skill_text=skill_text, visual_style=visual_style,
                segment=segment, asset_map=asset_map, art_anchors=anchors,
                director_overview=overview, global_visual_text=global_visual_text,
                full_script=project.script_text if project else "",
            )
            reasons = [label for key, label in labels.items() if old.get(key) != current.get(key)]
        items.append({"segment_id": segment_id, "input_outdated": bool(reasons), "reasons": reasons})
    return {"outdated_count": sum(bool(item["input_outdated"]) for item in items), "items": items}


def _normalize_state_asset_bases(assets: list[dict]) -> None:
    # Preserve intentional cumulative chains such as base -> race suit -> post-race dirt.
    # Generation uses the direct parent image, so flattening here would lose inherited clothing.
    return
    """把状态资产统一归到根主资产，避免 C01_wet_injured -> C01_wet 这种状态套状态。

    这样湿身、受伤、战损等都是从同一个主资产身份派生，状态变化写进
    state_changes，而不是让图片参考链越串越远。
    """
    asset_map = {str(asset.get("id", "")): asset for asset in assets}
    for asset in assets:
        base_id = str(asset.get("base_asset_id", "")).strip()
        if not base_id:
            continue
        visited: set[str] = {str(asset.get("id", ""))}
        root_id = base_id
        while root_id in asset_map:
            base = asset_map[root_id]
            next_base = str(base.get("base_asset_id", "")).strip()
            if not next_base or next_base in visited:
                break
            visited.add(root_id)
            root_id = next_base
        if root_id != base_id:
            previous = asset.get("base_asset_id", "")
            asset["base_asset_id"] = root_id
            asset["notes"] = (
                f"{str(asset.get('notes', '')).strip()} "
                f"已从状态链 {previous} 归一到主资产 {root_id}，只改变 state_changes 指定状态。"
            ).strip()


def _split_text_by_natural_units(text: str, pieces: int) -> list[str]:
    """按自然句/换行拆文本，尽量不切断对白和表演节拍。"""
    if pieces <= 1:
        return [text]
    units = [u for u in re.split(r"(?<=[。！？.!?])(\n*)", text) if u]
    merged: list[str] = []
    i = 0
    while i < len(units):
        current = units[i]
        if i + 1 < len(units) and re.fullmatch(r"\n+", units[i + 1] or ""):
            current += units[i + 1]
            i += 1
        merged.append(current)
        i += 1
    if len(merged) < pieces:
        paragraphs = [p for p in re.split(r"(\n\n+)", text) if p]
        merged = []
        buf = ""
        for part in paragraphs:
            buf += part
            if part.startswith("\n"):
                merged.append(buf)
                buf = ""
        if buf:
            merged.append(buf)
    if len(merged) < pieces:
        # A long action paragraph may contain no sentence punctuation. Preserve
        # every source character and still honor the video model's hard limit
        # by falling back to deterministic contiguous slices.
        if not text:
            return [text]
        width = max(1, math.ceil(len(text) / pieces))
        return [text[index:index + width] for index in range(0, len(text), width)]

    total_len = max(1, sum(len(u) for u in merged))
    target = total_len / pieces
    chunks: list[str] = []
    buf = ""
    for unit in merged:
        should_flush = buf and len(chunks) < pieces - 1 and len(buf) + len(unit) > target
        if should_flush:
            chunks.append(buf)
            buf = unit
        else:
            buf += unit
    if buf:
        chunks.append(buf)
    if len(chunks) > pieces:
        chunks = chunks[:pieces - 1] + ["".join(chunks[pieces - 1:])]
    return [c for c in chunks if c]


def _scaled_timing_breakdown(source: dict, duration: float) -> dict:
    """把原 timing_breakdown 按新时长缩放，保证五项合计等于 duration。"""
    keys = ("dialogue_sec", "pause_reaction_sec", "action_sec", "camera_transition_sec", "safety_buffer_sec")
    tb = source.get("timing_breakdown") or {}
    values = []
    for key in keys:
        try:
            value = float(tb.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        values.append(max(0, value))
    total = sum(values)
    if total <= 0:
        values = [0, max(duration - 2, 0), 1 if duration >= 3 else 0, 1 if duration >= 4 else 0, 0]
        total = sum(values) or 1
    scaled = [round(v * duration / total, 1) for v in values]
    diff = round(duration - sum(scaled), 1)
    scaled[-1] = round(max(0, scaled[-1] + diff), 1)
    return dict(zip(keys, scaled))


def _enforce_segment_duration_limit(segments: list[dict], hard_max: int) -> list[dict]:
    """模型输出后硬校正 4s 下限、模型上限与时长拆解。"""
    if hard_max <= 0:
        return segments
    result: list[dict] = []
    for seg in segments:
        try:
            duration = float(seg.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0
        if duration < 4:
            previous = duration
            duration = 4.0
            seg["duration"] = 4
            seg["timing_breakdown"] = _scaled_timing_breakdown(seg, duration)
            seg["timing_method"] = (
                f"原分析时长 {previous:g} 秒低于模型最小 4 秒，保留完整对白与动作，"
                "补足停顿反应、镜头建立和安全余量至 4 秒。"
            )
            seg["timing_confidence"] = str(seg.get("timing_confidence") or "medium")
            seg["duration_repaired"] = True
        if duration <= hard_max:
            timing = seg.get("timing_breakdown") if isinstance(seg.get("timing_breakdown"), dict) else {}
            try:
                timing_values = [float(timing.get(key)) for key in (
                    "dialogue_sec", "pause_reaction_sec", "action_sec", "camera_transition_sec", "safety_buffer_sec"
                )]
                timing_valid = all(value >= 0 for value in timing_values) and abs(sum(timing_values) - duration) <= 0.25
            except (TypeError, ValueError):
                timing_valid = False
            if not timing_valid:
                seg["timing_breakdown"] = _scaled_timing_breakdown(seg, duration)
                seg["timing_breakdown_repaired"] = True
            if seg.get("timing_confidence") not in {"low", "medium", "high"}:
                seg["timing_confidence"] = "medium"
            result.append(seg)
            continue
        pieces = max(2, math.ceil(duration / hard_max))
        chunks = _split_text_by_natural_units(str(seg.get("original_script_text", "")), pieces)
        if len(chunks) < pieces:
            result.append(seg)
            continue
        per_duration = max(4, math.ceil(duration / len(chunks)))
        for idx, chunk in enumerate(chunks, start=1):
            new_seg = dict(seg)
            new_seg["segment_id"] = f"{seg.get('segment_id', 'S')}-{idx}"
            new_seg["original_script_text"] = chunk
            new_seg["duration"] = min(hard_max, per_duration)
            new_seg["timing_breakdown"] = _scaled_timing_breakdown(seg, int(new_seg["duration"]))
            new_seg["beat_goal"] = f"{seg.get('beat_goal', '')}（自然拆分第{idx}段）".strip()
            new_seg["starting_state"] = seg.get("starting_state", "")
            new_seg["ending_beat"] = seg.get("ending_beat", "")
            new_seg["forced_split"] = True
            new_seg["split_reason"] = f"原片段约 {duration}s，超过当前模型单段 {hard_max}s 上限，按自然句/动作落点拆分。"
            new_seg["timing_method"] = (
                f"从原 {duration}s 片段按自然句、对白完成点和动作落点拆分；"
                f"本段保留原片段的对白/反应/动作/镜头比例，缩放到 {new_seg['duration']}s。"
            )
            result.append(new_seg)
    for order, seg in enumerate(result, start=1):
        seg["order"] = order
    return result


def _ensure_context_state_assets(parsed: dict) -> None:
    """根据剧本文本兜底补状态资产，并把对应片段指向状态资产。

    中文说明：LLM 有时会把“病号服”直接写进角色主资产，导致后续没有
    “普通母图 -> 病号服状态”的结构。这里做一次结构化补救，保证状态
    资产可以从主资产母图独立派生，不靠连续变体。
    """
    assets = parsed.setdefault("assets", [])
    segments = parsed.setdefault("segments", [])
    asset_map = {str(a.get("id", "")): a for a in assets}

    state_rules = [
        ("hospital", re.compile(r"病号服|住院服|病房|住院|医院|病床|手术"), "病号服状态", "换成病号服/住院服，保留同一身份、脸型、体型比例和核心辨识特征", "appearance", "inherit"),
        ("swim", re.compile(r"泳衣|泳装|泳池|游泳|海边下水|潜水|湿身"), "泳池训练状态", "换成保守运动训练服或下水训练服，加入湿发、衣物水痕和发梢水滴，保留同一身份、脸型和体型比例；不要强调皮肤和身体曲线", "appearance", "inherit"),
        ("transformed", _TRANSFORMATION_STATE_RE, "变身后形态", "按剧本建立变身后的可见轮廓、结构与装备状态；身份核心锚点保持一致，体量必须根据剧本证据单独确认", "transformation", "unknown"),
    ]

    existing = {
        (str(a.get("base_asset_id", "")), str(a.get("state_name", "")))
        for a in assets
        if a.get("state_variant") or a.get("base_asset_id")
    }
    for seg in segments:
        text = str(seg.get("original_script_text", ""))
        ids = [str(aid) for aid in seg.get("asset_ids", [])]
        rewritten = list(ids)
        for base_id in ids:
            base = asset_map.get(base_id)
            if not base or base.get("type") != "character" or base.get("base_asset_id"):
                continue
            if str(base.get("name", "")) and str(base.get("name", "")) not in text:
                continue
            for suffix, trigger, state_name, changes, state_kind, scale_mode in state_rules:
                trigger_match = trigger.search(text)
                if not trigger_match:
                    continue
                if state_kind == "transformation":
                    # A transformation word in a multi-character segment belongs
                    # only to the named subject in the same punctuation clause.
                    clause_start = max(text.rfind(mark, 0, trigger_match.start()) for mark in ("，", "。", "；", "！", "？", "\n")) + 1
                    clause_ends = [text.find(mark, trigger_match.end()) for mark in ("，", "。", "；", "！", "？", "\n")]
                    clause_end = min((value for value in clause_ends if value >= 0), default=len(text))
                    if str(base.get("name") or "") not in text[clause_start:clause_end]:
                        continue
                state_id = f"{base_id}_{suffix}"
                resolved_state_id = state_id
                if state_id not in asset_map and (base_id, state_name) not in existing:
                    state_asset = {
                        "id": state_id,
                        "type": "character",
                        "name": f"{base.get('name', base_id)} {state_name}",
                        "notes": f"同一身份、脸型、体型比例和基础结构，只改变当前状态：{changes}",
                        "state_variant": True,
                        "base_asset_id": base_id,
                        "state_name": state_name,
                        "state_changes": changes,
                        "state_kind": state_kind,
                        "scale_mode": scale_mode,
                        "scale_evidence": _scale_evidence_sentence(text) if state_kind == "transformation" else "",
                        "scale_confidence": "low" if state_kind == "transformation" else "high",
                        "scale_requires_confirmation": state_kind == "transformation",
                        "status": "",
                        "path": "",
                        "original_filename": "",
                    }
                    assets.append(state_asset)
                    asset_map[state_id] = state_asset
                    existing.add((base_id, state_name))
                elif state_id not in asset_map:
                    resolved_state_id = next((
                        str(item.get("id") or "") for item in assets
                        if str(item.get("base_asset_id") or "") == base_id
                        and str(item.get("state_name") or "") == state_name
                    ), "")
                if resolved_state_id in asset_map:
                    if state_kind == "transformation":
                        if resolved_state_id not in rewritten:
                            rewritten.append(resolved_state_id)
                        transitions = seg.setdefault("state_transitions", [])
                        if not any(str(item.get("to_asset_id") or "") == resolved_state_id for item in transitions if isinstance(item, dict)):
                            transitions.append({
                                "from_asset_id": base_id,
                                "to_asset_id": resolved_state_id,
                                "trigger": _scale_evidence_sentence(text),
                                "timing": "按剧本动作落点，待视频提示词细化",
                            })
                    else:
                        rewritten = [resolved_state_id if aid == base_id else aid for aid in rewritten]
        seg["asset_ids"] = list(dict.fromkeys(rewritten))


def _normalize_segment_state_asset_refs(assets: list[dict], segments: list[dict]) -> None:
    """同一画面引用状态资产时，移除它已经继承的祖先资产。

    模型偶尔会同时返回 ``C01`` 与 ``C01_dirty``。这不是缺失资产，而是
    对“用状态资产替代母体”的执行偏差。这里只处理明确的祖先关系；声音、
    场景、道具、不同角色和没有继承关系的并列状态均保持原样。
    """
    parent_by_id = {
        str(asset.get("id", "")): str(asset.get("base_asset_id", "")).strip()
        for asset in assets
        if str(asset.get("id", "")).strip()
        and str(asset.get("base_asset_id", "")).strip()
    }
    for segment in segments:
        ids = list(dict.fromkeys(str(value) for value in segment.get("asset_ids", []) if str(value)))
        referenced = set(ids)
        preserved_transition_pairs = {
            (str(item.get("from_asset_id") or ""), str(item.get("to_asset_id") or ""))
            for item in segment.get("state_transitions", []) or []
            if isinstance(item, dict)
        }
        inherited_ancestors: set[str] = set()
        for asset_id in ids:
            cursor = parent_by_id.get(asset_id, "")
            visited = {asset_id}
            while cursor and cursor not in visited:
                visited.add(cursor)
                if cursor in referenced and (cursor, asset_id) not in preserved_transition_pairs:
                    inherited_ancestors.add(cursor)
                cursor = parent_by_id.get(cursor, "")
        segment["asset_ids"] = [asset_id for asset_id in ids if asset_id not in inherited_ancestors]


# ═══════════════════════════════════════════════════════
# 资产图片 → base64 data URI（直接发给 Kimi 多模态）
# ═══════════════════════════════════════════════════════

ASSET_TYPE_CN: dict[str, str] = {
    "character": "角色", "location": "场景", "prop": "道具", "vehicle": "载具", "sound": "声音",
}


def _safe_visual_asset_text(value: object) -> str:
    """把会触发图像安全审核的伤害词，改成可画的非血腥表面状态。"""
    text = str(value or "")
    replacements = {
        "受伤状态": "服装破损和轻微擦痕状态",
        "受伤": "服装破损和轻微擦痕",
        "伤口": "擦痕",
        "被划伤": "出现擦痕",
        "划伤": "擦痕",
        "血迹": "红色擦痕",
        "血痕": "红色擦痕",
        "血水": "红色水痕",
        "流血": "出现红色擦痕",
        "少量血": "少量红色擦痕",
        "疼痛表情": "紧张疲惫表情",
        "战损": "表面磨损",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text


def _is_usable_voice_asset(asset: dict | None) -> bool:
    """Only a ready, readable voice file may receive an @AudioN reference tag."""
    item = asset or {}
    return bool(
        item.get("type") == "sound"
        and item.get("sound_kind") == "voice"
        and item.get("status") == "ready"
        and str(item.get("path") or "").strip()
    )


def _voice_tag_map_for_segments(
    segments: list[dict], asset_map: dict[str, dict],
) -> dict[str, str]:
    """Return the exact @Audio numbering exposed to one prompt-generation batch."""
    ordered_asset_ids: list[str] = []
    seen: set[str] = set()
    for segment in segments:
        for asset_id in segment.get("asset_ids", []):
            if asset_id not in seen:
                seen.add(asset_id)
                ordered_asset_ids.append(asset_id)

    result: dict[str, str] = {}
    for asset_id in ordered_asset_ids:
        if _is_usable_voice_asset(asset_map.get(asset_id)):
            result[asset_id] = f"@Audio{len(result) + 1}"
    return result


def _strip_unavailable_audio_refs(prompt: str, allowed_tags: set[str]) -> str:
    """Remove hallucinated @AudioN tokens while retaining dialogue and role text."""
    allowed = {tag.lower() for tag in allowed_tags}

    def unavailable(match: re.Match[str]) -> bool:
        tag = match.group(1) if match.lastindex else match.group(0)
        return tag.lower() not in allowed

    text = re.sub(
        r"[（(]\s*(@Audio\d+)\s*[）)]",
        lambda match: "" if unavailable(match) else match.group(0),
        prompt,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"@Audio\d+",
        lambda match: "" if unavailable(match) else match.group(0),
        text,
        flags=re.IGNORECASE,
    )
    return re.sub(r"[ \t]{2,}", " ", text)


def _asset_to_data_uri(pid: str, asset: dict, max_px: int = 1536) -> str | None:
    """将资产参考图转为 base64 data URI。失败返回 None。

    安全：使用 resolve() + relative_to() 防止路径遍历攻击。
    性能：超过 max_px 的图片会自动缩小，减少 API 请求体大小。
    """
    asset_path = asset.get("path", "")
    if not asset_path:
        return None
    if not asset_path.startswith("/files/"):
        return None
    rest = asset_path[len("/files/"):]
    parts = rest.split("/", 1)
    if len(parts) != 2:
        return None
    source_pid, relative_path = parts
    # 安全：解析真实路径并确保在项目数据目录内
    root = (settings.data_dir / "projects" / source_pid).resolve()
    try:
        local_path = (root / relative_path).resolve()
        local_path.relative_to(root)
    except (ValueError, OSError):
        return None
    if not local_path.is_file():
        return None
    try:
        img_bytes = local_path.read_bytes()
        # ── 图片压缩：超过 max_px 时缩小，减少 API 请求体 ──
        from PIL import Image
        import io
        img = Image.open(io.BytesIO(img_bytes))
        w, h = img.size
        if max(w, h) > max_px:
            ratio = max_px / max(w, h)
            img = img.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)
        # 转 RGB + JPEG 压缩（比 PNG 小 5-10x）
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGBA")
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            b64 = base64.b64encode(buf.getvalue()).decode()
            return f"data:image/png;base64,{b64}"
        else:
            img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85, optimize=True)
            b64 = base64.b64encode(buf.getvalue()).decode()
            return f"data:image/jpeg;base64,{b64}"
    except Exception:
        # PIL 处理失败时回退到原始字节（兼容 SVG 等非位图格式）
        try:
            b64 = base64.b64encode(img_bytes).decode()
            ext = local_path.suffix.lstrip(".") or "jpeg"
            return f"data:image/{ext};base64,{b64}"
        except Exception:
            return None


def _load_art_direction_anchors(db: Session, pid: str) -> dict[str, dict]:
    """读取美术定调文档，只返回 ready 且有文字提示词的锚点。

    无文档 / 异常一律返回空 dict —— 保证「可选」特性：没有定调图时整条流程零改动。
    """
    try:
        doc = db.query(Document).filter_by(project_id=pid, kind="art_direction").first()
        if not doc:
            return {}
        data = json.loads(doc.data)
        anchors = data.get("anchors") if isinstance(data.get("anchors"), dict) else {}
        return {
            scene: a for scene, a in anchors.items()
            if isinstance(a, dict) and a.get("status") == "ready" and str(a.get("prompt") or "").strip()
        }
    except Exception:
        return {}


def _detail_mode_instruction() -> str:
    """按 prompt_detail_mode 设置，向提示词注入显式模式要求。

    Skill 文档（prompt_skill.md）会按任务复杂度在「精简 / 标准 / 电影」三种模式间
    自动选择，默认倾向最短模式。用户可通过设置强制指定某种模式，避免收敛到精简版。
    """
    mode = (settings.prompt_detail_mode or "auto").strip()
    if not mode or mode in ("auto", "自动"):
        return ""
    if mode in ("电影", "movie", "full", "详细"):
        return (
            "\n- 用户已明确指定「电影模式」「完整结构」「电影化分镜」："
            "本批所有分段都必须按电影模式完整展开全部相关区块"
            "（生成规格、当前参考素材、首帧/场面调度、光学与景别、摄影机、表演、动作、"
            "物理效果、灯光、服装、风格与输出设置、GEO 空间图、正向锁定、声音），"
            "禁止使用精简模式或省略有内容价值的区块。"
        )
    if mode in ("标准", "standard"):
        return (
            "\n- 用户已明确指定「标准模式」：本批所有分段按标准模式展开"
            "（保留 6–9 个关键区块），不要收敛到精简模式，也不必强行填满电影模式的全部区块。"
        )
    if mode in ("精简", "simple", "short", "简短"):
        return (
            "\n- 用户已明确指定「精简模式」「简短」：本批所有分段只保留 4–6 个关键区块，"
            "直接可生成，不展开完整电影结构。"
        )
    return ""


def _build_batch_multimodal_prompt(
    *,
    skill_text: str,
    full_script: str,
    overview: str,
    visual_style: str,
    segments: list[dict],
    asset_map: dict[str, dict],
    pid: str,
    art_anchors: dict[str, dict] | None = None,
    global_visual_text: str = "",
) -> list[dict[str, Any]]:
    """构建批量多模态消息 — 全部段落 + 全部资产图片一次发给 Kimi。

    资产图片只传一次，Kimi 一次调用输出所有段落的提示词。
    """

    # ── 收集所有段落关联的资产 ID（去重）──
    all_asset_ids: list[str] = []
    seen_aids = set()
    for seg in segments:
        for aid in seg.get("asset_ids", []):
            if aid not in seen_aids:
                seen_aids.add(aid)
                all_asset_ids.append(aid)

    # ── 预读取资产图并建立 @imageN 标签；角色音色建立 @AudioN 标签 ──
    image_refs: list[tuple[str, str, str, str]] = []  # (aid, tag, type_cn, data_uri)
    image_tag_by_aid: dict[str, str] = {}
    voice_tag_by_aid = _voice_tag_map_for_segments(segments, asset_map)
    for aid in all_asset_ids:
        a = asset_map.get(aid)
        if not a:
            continue
        if str(a.get("status") or "") == "none":
            continue
        if aid in voice_tag_by_aid:
            continue
        if not a.get("path"):
            continue
        data_uri = _asset_to_data_uri(pid, a)
        if not data_uri:
            continue
        tag = f"@image{len(image_refs) + 1}"
        atype = a.get("type", "other")
        type_cn = ASSET_TYPE_CN.get(atype, "资产")
        image_refs.append((aid, tag, type_cn, data_uri))
        image_tag_by_aid[aid] = tag

    # ── 资产文字清单 ──
    asset_text_lines: list[str] = []
    for aid in all_asset_ids:
        a = asset_map.get(aid)
        if not a:
            continue
        if str(a.get("status") or "") == "none":
            continue
        atype = a.get("type", "other")
        type_cn = ASSET_TYPE_CN.get(atype, "资产")
        name = _safe_visual_asset_text(a.get("name", aid))
        line = f"@资产 {name} [{type_cn}] id={aid}"
        if image_tag_by_aid.get(aid):
            line += f"；参考图={image_tag_by_aid[aid]}"
        if voice_tag_by_aid.get(aid):
            line += f"；角色音色={voice_tag_by_aid[aid]}"
        if a.get("notes"):
            line += f" — {_safe_visual_asset_text(a['notes'])}"
        height_m = canonical_height_m(a, asset_map)
        if a.get("type") == "character" and height_m is not None:
            line += f"；标准站立高度={height_m:g}m"
        if a.get("type") == "character" and a.get("state_kind") == "transformation":
            line += f"；形态体量模式={a.get('scale_mode') or 'unknown'}"
            if a.get("scale_evidence"):
                line += f"；体量证据={_safe_visual_asset_text(a.get('scale_evidence'))}"
            if a.get("scale_mode") == "unknown" or a.get("scale_requires_confirmation"):
                line += "；体量待人工确认，AI预填值仅供审核，确认前禁止作为生成事实或继承母体高度"
        if a.get("state_changes"):
            line += f"；状态变化={_safe_visual_asset_text(a.get('state_changes'))}"
        if a.get("type") == "sound" and a.get("voice_profile"):
            line += f"；voice_profile={a.get('voice_profile')}"
        if a.get("type") == "sound" and a.get("sample_text"):
            line += f"；sample_text={a.get('sample_text')}"
        if a.get("type") == "sound":
            line += "；音色资料=已上传音频样本" if a.get("path") else "；音色资料=文字描述，待上传音频样本"
        else:
            line += " 📎有参考图" if a.get("path") else " (文字描述，无参考图)"
        asset_text_lines.append(line)

    asset_text_block = "\n".join(f"- {l}" for l in asset_text_lines) if asset_text_lines else "（无）"
    scale_entries = character_scale_entries(all_asset_ids, asset_map)
    scale_text = scale_contract_text(scale_entries, image_tag_by_aid)

    # ── 每段上下文 ──
    total = len(segments)
    segment_blocks: list[str] = []
    for i, seg in enumerate(segments):
        seg_id = seg.get("segment_id", f"seg{i}")
        # 前段
        prev_text = ""
        if i > 0:
            prev = segments[i - 1]
            prev_text = f"前段 {prev.get('segment_id','')}：{prev.get('original_script_text','')[:200]}"
        # 后段
        next_text = ""
        if i < total - 1:
            nxt = segments[i + 1]
            next_text = f"后段 {nxt.get('segment_id','')}：{nxt.get('original_script_text','')[:200]}"
        # 资产
        seg_aids = seg.get("asset_ids", [])
        seg_asset_names = []
        for aid in seg_aids:
            a = asset_map.get(aid)
            if a:
                tag = image_tag_by_aid.get(aid) or voice_tag_by_aid.get(aid) or "无参考图"
                seg_asset_names.append(f"@资产 {_safe_visual_asset_text(a.get('name', aid))}({tag})")
        asset_refs = "、".join(seg_asset_names) if seg_asset_names else "（无）"

        block = f"""### 分段 {i+1}/{total}：{seg_id}
原文：{seg.get('original_script_text', '')}
导演阐述：{seg.get('director_description', '')}
戏剧目标：{seg.get('beat_goal', '')}
时长：{seg.get('duration', '?')}s
关联资产：{asset_refs}
形态切换：{json.dumps(seg.get('state_transitions') or [], ensure_ascii=False)}
{prev_text}
{next_text}"""
        segment_blocks.append(block)

    segments_text = "\n\n".join(segment_blocks)

    # ── 文本上下文 ──
    text_context = f"""## 完整剧本（全局上下文）
{full_script[:8000]}{"…(剧本过长已截断)" if len(full_script) > 8000 else ""}

## 整集导演总阐述
{overview}

## 视觉风格
{visual_style}

## 已发布的全局视觉圣经与定调文字
{global_visual_text or '暂无已发布全局视觉定调；仅按项目视觉风格执行'}

## 全部资产清单
{asset_text_block}

## 全局角色体量设定
{scale_text or '当前关联角色尚未填写标准站立高度；不得自行编造精确身高或比例。'}

## 所有分段（共 {total} 段）
{segments_text}
"""

    # ── 构建 user message 的 content 数组 ──
    user_content: list[dict[str, Any]] = [
        {"type": "text", "text": text_context},
    ]

    # ── 嵌入全部资产图片（每张图只传一次）──
    for aid, tag, type_cn, data_uri in image_refs:
        a = asset_map.get(aid) or {}
        name = a.get("name", aid)
        height_m = canonical_height_m(a, asset_map)
        height_note = f"；标准站立高度={height_m:g}m" if a.get("type") == "character" and height_m is not None else ""
        user_content.append({
            "type": "text",
            "text": f"📷 {tag} = @资产「{name}」({type_cn}) 参考图{height_note}：",
        })
        user_content.append({
            "type": "image_url",
            "image_url": {"url": data_uri},
        })

    # ── 注入美术定调的文字化光色约束；绝不上传定调图片 ──
    embedded_anchor = False
    if art_anchors:
        anchor_scenes: list[str] = []
        seen_scenes: set[str] = set()
        for seg in segments:
            sc = seg.get("scene", "")
            if sc and sc not in seen_scenes:
                seen_scenes.add(sc)
                anchor_scenes.append(sc)
        for sc in anchor_scenes:
            anchor = art_anchors.get(sc)
            if not anchor:
                continue
            anchor_prompt = str(anchor.get("prompt") or "").strip()
            if not anchor_prompt:
                continue
            user_content.append({
                "type": "text",
                "text": f"🎨 美术定调文字约束（场景《{sc}》；只控制光照/色彩/氛围，不控制构图）：\n{anchor_prompt}",
            })
            embedded_anchor = True

    # ── 最终指令（一次生成全部段落）──
    instruction = f"""
请根据以上 Skill 规则、完整剧本、导演阐述、所有分段信息，以及资产参考图，为以下 {total} 个分段逐一生成视频提示词。

输出格式要求——每个分段必须严格按照以下标记分隔：
========== {segments[0].get('segment_id', 'S001') if segments else 'SEGMENT'} ==========
（该段的完整提示词）

========== {segments[1].get('segment_id', 'S002') if len(segments) > 1 else 'SEGMENT'} ==========
（该段的完整提示词）

（以此类推，共 {total} 个分段）

要求：
- {PROMPT_SOURCE_PRIORITY}
- 每段必须包含“当前参考素材”区块，逐条写清本段使用的 @imageN 与 @资产名，例如“@image1 @资产林夏：红发、金黄色上衣，锁定脸型和体型比例”
- 如果本段有角色对白，必须在“当前参考素材”区块写入该角色的 @AudioN 音色资产，例如“@Audio1 @资产林夏音色：清亮但克制的少女声线，锁定音色、语速和情绪尺度”
- 只要存在 @AudioN，本段还必须写“对白 / 音色绑定”区块：按实际发生顺序逐轮列出`角色名（@AudioN）：“原文台词”`，每一句原文台词只能绑定一个角色音色；没有对白的角色必须明确“无台词，不发声”。禁止只写“使用对应音色”这类笼统描述。
- 严禁引用当前分段“关联资产”中未声明的 @AudioN。无台词角色只写“角色名：无台词，不发声”，不得给该角色添加音色标签。
- “声音”区块必须重申：对白期间只保留当前说话角色的音色，不得串音、换音、添加旁白或路人台词；环境声和音乐只能做低位衬底，不得覆盖对白。
- 结合参考图的视觉特征，用 @imageN + @资产名 标注各资产的关键视觉描述；不要把多个角色共用同一个 @imageN
- 已提供“全局角色体量设定”时，最终提示词必须原样保留每个角色的米制标准高度、身体落点参照和同框比例，并明确景别/透视不得改变真实体量；禁止根据图片画面占比重新猜测身高
- 每段必须增加“体量参照物”区块：先观察本段真正上传的场景/道具参考图，选择图中确实可见的门框、工作台、车辆、楼层或家具作为第三尺度证据，写成“角色A头顶约到角色B膝盖”“角色C约等于图中两扇门叠高/约5层楼高（15m）”；严禁引用图中不存在的物体
- 如果真实比例导致原动作够不到工作台、门把手或另一角色，必须保持剧情目的并重新设计合理调度，例如让大角色俯身递到地面附近；禁止发明踏板、梯子或垫脚物，也禁止缩放角色迁就动作
- 分段存在“形态切换”时，必须按 state_transitions 明确写出变身前资产、变身后资产和发生时段；切换前后分别使用各自已确认高度，禁止把两个形态混成同一尺寸。体量模式为 unknown 时不得猜测具体高度，应明确标记体量尚未确认
- 三人以上、多人同房间、正反打、桌边对坐、门窗/桌椅/杯子等位置关系必须包含“GEO 空间图”区块，写清画面左/右、门/窗/桌/椅地标、角色坐站位置、朝向、距离和道具移动路径
- 同一物理房间的连续分段必须重复或明确更新 GEO 空间图，禁止只写“延续上一段”
- 输出设置不得臆造界面没有提供的帧率、分辨率或编码参数；未提供时只写“使用平台当前设置/最高可用原生分辨率”，不要写 24fps、25fps、30fps 等具体帧率
- 每段开头必须有且只能有一行机器可读的生成规格：`片段：segment_id；镜头数：N；总时长：Ns；画幅：16:9。`。N 必须是实际剪辑镜头数；一镜到底写 1，不得因同一镜头内推拉、摇移或变焦增加镜头数。
- 每段必须紧接“镜头规划”区块，逐条使用 `镜头 1：…`、`镜头 2：…` 描述关键帧；镜头数为 N 时必须恰好有 N 条。该结构将直接决定构图检查图的格数，不能省略、不能改成自然语言概述。
- 镜头数先由本段的情绪强度、情绪变化次数和叙事动作密度决定，严禁默认每段 3 镜头，也不得只因时长较长而切碎。安静观察、犹豫、悲伤余韵、单一情绪保持或单个缓慢动作，可用 1 镜到底；一次触发→一次反应、短促的两人交流或动作起点→落点，通常用 2 镜头；只有“建立→事件→反应”的明确因果、多人轮流对白、连续战术/动作变化或空间转换，才使用 3 镜头；追逐、冲突升级、多人复杂调度或多个连续关键动作，可用 4–5 镜头。高情绪不等于快速碎切：悲伤、紧张、敬畏也可用少镜头和停顿承载；轻松或喜剧需要反应时再增加镜头。`单段视频`只表示一次交付，绝不等于必须一镜到底或固定三镜头。
{_detail_mode_instruction()}{_ART_ANCHOR_INSTRUCTION if embedded_anchor else ""}- 不要输出思考过程、分析或解释
- 严格使用 ========== segment_id ========== 作为分隔标记"""
    user_content.append({"type": "text", "text": instruction})

    return [
        {"role": "system", "content": skill_text},
        {"role": "user", "content": user_content},
    ]


def _build_single_multimodal_prompt(
    *,
    skill_text: str,
    full_script: str,
    overview: str,
    visual_style: str,
    segments: list[dict],
    current_idx: int,
    total: int,
    asset_map: dict[str, dict],
    seg_asset_ids: list[str],
    pid: str,
    art_anchors: dict[str, dict] | None = None,
    global_visual_text: str = "",
) -> list[dict[str, Any]]:
    """构建单段多模态消息 — 给 regenerate 接口用。"""

    seg = segments[current_idx]
    seg_id = seg.get("segment_id", f"seg{current_idx}")

    prev_text = ""
    if current_idx > 0:
        prev = segments[current_idx - 1]
        prev_text = f"前段 {prev.get('segment_id', '')}：{prev.get('original_script_text', '')}"

    next_text = ""
    if current_idx < total - 1:
        nxt = segments[current_idx + 1]
        next_text = f"后段 {nxt.get('segment_id', '')}：{nxt.get('original_script_text', '')}"

    image_refs: list[tuple[str, str, str, str]] = []
    image_tag_by_aid: dict[str, str] = {}
    voice_tag_by_aid: dict[str, str] = {}
    for aid in seg_asset_ids:
        a = asset_map.get(aid)
        if not a:
            continue
        if str(a.get("status") or "") == "none":
            continue
        if _is_usable_voice_asset(a):
            voice_tag_by_aid[aid] = f"@Audio{len(voice_tag_by_aid) + 1}"
            continue
        if not a.get("path"):
            continue
        data_uri = _asset_to_data_uri(pid, a)
        if not data_uri:
            continue
        tag = f"@image{len(image_refs) + 1}"
        atype = a.get("type", "other")
        type_cn = ASSET_TYPE_CN.get(atype, "资产")
        image_refs.append((aid, tag, type_cn, data_uri))
        image_tag_by_aid[aid] = tag

    asset_text_lines: list[str] = []
    for aid in seg_asset_ids:
        a = asset_map.get(aid)
        if not a:
            continue
        if str(a.get("status") or "") == "none":
            continue
        atype = a.get("type", "other")
        type_cn = ASSET_TYPE_CN.get(atype, "资产")
        name = _safe_visual_asset_text(a.get("name", aid))
        line = f"@资产 {name} [{type_cn}] id={aid}"
        if image_tag_by_aid.get(aid):
            line += f"；参考图={image_tag_by_aid[aid]}"
        if voice_tag_by_aid.get(aid):
            line += f"；角色音色={voice_tag_by_aid[aid]}"
        if a.get("notes"):
            line += f" — {_safe_visual_asset_text(a['notes'])}"
        height_m = canonical_height_m(a, asset_map)
        if a.get("type") == "character" and height_m is not None:
            line += f"；标准站立高度={height_m:g}m"
        if a.get("type") == "character" and a.get("state_kind") == "transformation":
            line += f"；形态体量模式={a.get('scale_mode') or 'unknown'}"
            if a.get("scale_evidence"):
                line += f"；体量证据={_safe_visual_asset_text(a.get('scale_evidence'))}"
            if a.get("scale_mode") == "unknown" or a.get("scale_requires_confirmation"):
                line += "；体量待人工确认，AI预填值仅供审核，确认前禁止作为生成事实或继承母体高度"
        if a.get("state_changes"):
            line += f"；状态变化={_safe_visual_asset_text(a.get('state_changes'))}"
        if a.get("type") == "sound" and a.get("voice_profile"):
            line += f"；voice_profile={a.get('voice_profile')}"
        if a.get("type") == "sound" and a.get("sample_text"):
            line += f"；sample_text={a.get('sample_text')}"
        if a.get("type") == "sound":
            line += "；音色资料=已上传音频样本" if a.get("path") else "；音色资料=文字描述，待上传音频样本"
        else:
            line += " 📎有参考图" if a.get("path") else " (文字描述，无参考图)"
        asset_text_lines.append(line)

    asset_text_block = "\n".join(f"- {l}" for l in asset_text_lines) if asset_text_lines else "（无）"
    scale_entries = character_scale_entries(seg_asset_ids, asset_map)
    scale_text = scale_contract_text(scale_entries, image_tag_by_aid)

    text_context = f"""## 完整剧本（全局上下文）
{full_script[:8000]}{"…(剧本过长已截断)" if len(full_script) > 8000 else ""}

## 整集导演总阐述
{overview}

## 当前分段 ({seg_id}) ← 生成目标 ({current_idx + 1}/{total})
原文：{seg.get('original_script_text', '')}
导演阐述：{seg.get('director_description', '')}
戏剧目标：{seg.get('beat_goal', '')}
形态切换：{json.dumps(seg.get('state_transitions') or [], ensure_ascii=False)}
{prev_text}
{next_text}

## 视觉风格
{visual_style}

## 已发布全局视觉定调
{global_visual_text or '暂无已发布全局视觉定调；仅按项目视觉风格执行'}

## 关联资产清单
{asset_text_block}

## 全局角色体量设定
{scale_text or '当前关联角色尚未填写标准站立高度；不得自行编造精确身高或比例。'}
"""

    user_content: list[dict[str, Any]] = [
        {"type": "text", "text": text_context},
    ]

    for aid, tag, type_cn, data_uri in image_refs:
        a = asset_map.get(aid) or {}
        name = _safe_visual_asset_text(a.get("name", aid))
        height_m = canonical_height_m(a, asset_map)
        height_note = f"；标准站立高度={height_m:g}m" if a.get("type") == "character" and height_m is not None else ""
        user_content.append({
            "type": "text",
            "text": f"📷 {tag} = @资产「{name}」({type_cn}) 参考图{height_note}：",
        })
        user_content.append({
            "type": "image_url",
            "image_url": {"url": data_uri},
        })

    # ── 注入本段场景的美术定调文字；绝不上传定调图片 ──
    embedded_anchor = False
    if art_anchors:
        sc = seg.get("scene", "")
        anchor = art_anchors.get(sc)
        if anchor:
            anchor_prompt = str(anchor.get("prompt") or "").strip()
            if anchor_prompt:
                user_content.append({
                    "type": "text",
                    "text": f"🎨 美术定调文字约束（场景《{sc}》；只控制光照/色彩/氛围，不控制构图）：\n{anchor_prompt}",
                })
                embedded_anchor = True

    instruction = f"""
请根据以上 Skill 规则、完整剧本、分段信息，以及资产参考图，为当前分段生成视频生成提示词。

要求：
- {PROMPT_SOURCE_PRIORITY}
- 时长硬约束：当前分段的既定时长是 {seg.get('duration', '')} 秒。提示词中的“总时长”和所有时间轴的最终落点必须与这个时长一致，绝不自行缩短、延长或改写时长。
- 必须包含“当前参考素材”区块，逐条写清本段使用的 @imageN 与 @资产名，例如“@image1 @资产林夏：红发、金黄色上衣，锁定脸型和体型比例”
- 如果本段有角色对白，必须在“当前参考素材”区块写入该角色的 @AudioN 音色资产，例如“@Audio1 @资产林夏音色：清亮但克制的少女声线，锁定音色、语速和情绪尺度”
- 只要存在 @AudioN，本段还必须写“对白 / 音色绑定”区块：按实际发生顺序逐轮列出`角色名（@AudioN）：“原文台词”`，每一句原文台词只能绑定一个角色音色；没有对白的角色必须明确“无台词，不发声”。禁止只写“使用对应音色”这类笼统描述。
- “声音”区块必须重申：对白期间只保留当前说话角色的音色，不得串音、换音、添加旁白或路人台词；环境声和音乐只能做低位衬底，不得覆盖对白。
- 结合参考图的视觉特征，在提示词中用 @imageN + @资产名 标注各资产的关键视觉描述；不要把多个角色共用同一个 @imageN
- 已提供“全局角色体量设定”时，最终提示词必须原样保留每个角色的米制标准高度、身体落点参照和同框比例，并明确景别/透视不得改变真实体量；禁止根据图片画面占比重新猜测身高
- 必须增加“体量参照物”区块：先观察真正上传的场景/道具参考图，选择图中确实可见的门框、工作台、车辆、楼层或家具作为第三尺度证据，写清角色与该物体的具体高度关系；严禁引用图中不存在的物体
- 如果真实比例导致动作够不到工作台、门把手或另一角色，必须保持剧情目的并重新设计合理调度；禁止发明踏板、梯子或垫脚物，也禁止缩放角色迁就动作
- 当前分段存在“形态切换”时，必须按 state_transitions 明确写出变身前资产、变身后资产和发生时段；切换前后分别使用各自已确认高度，禁止混成同一尺寸。体量模式为 unknown 时不得猜测具体高度
- 三人以上、多人同房间、正反打、桌边对坐、门窗/桌椅/杯子等位置关系必须包含“GEO 空间图”区块，写清画面左/右、门/窗/桌/椅地标、角色坐站位置、朝向、距离和道具移动路径
- 同一物理房间的连续分段必须重复或明确更新 GEO 空间图，禁止只写“延续上一段”
- 输出设置不得臆造界面没有提供的帧率、分辨率或编码参数；未提供时只写“使用平台当前设置/最高可用原生分辨率”，不要写 24fps、25fps、30fps 等具体帧率
- 开头必须有且只能有一行机器可读的生成规格：`片段：{seg_id}；镜头数：N；总时长：{seg.get('duration', '')}s；画幅：16:9。`。N 是实际剪辑镜头数；一镜到底写 1，不得因同一镜头内推拉、摇移或变焦增加镜头数。
- 必须输出“镜头规划”区块，逐条写 `镜头 1：…`、`镜头 2：…`。镜头数为 N 时必须恰好有 N 条；每条都要说明景别/机位、主体动作和该镜头的关键帧状态。不能只输出 GEO 空间图、站位图或 ASCII 示意图。
- 镜头数先由本段的情绪强度、情绪变化次数和叙事动作密度决定，严禁默认每段 3 镜头，也不得只因时长较长而切碎。安静观察、犹豫、悲伤余韵、单一情绪保持或单个缓慢动作，可用 1 镜到底；一次触发→一次反应、短促的两人交流或动作起点→落点，通常用 2 镜头；只有“建立→事件→反应”的明确因果、多人轮流对白、连续战术/动作变化或空间转换，才使用 3 镜头；追逐、冲突升级、多人复杂调度或多个连续关键动作，可用 4–5 镜头。高情绪不等于快速碎切：悲伤、紧张、敬畏也可用少镜头和停顿承载；轻松或喜剧需要反应时再增加镜头。`单段视频`只表示一次交付，绝不等于必须一镜到底或固定三镜头。
{_detail_mode_instruction()}{_ART_ANCHOR_INSTRUCTION if embedded_anchor else ""}- 不要输出思考过程、分析或解释——只输出最终提示词文本。"""
    user_content.append({"type": "text", "text": instruction})

    return [
        {"role": "system", "content": skill_text},
        {"role": "user", "content": user_content},
    ]


def _messages_without_images(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把多模态消息降级成纯文本消息。

    Kimi 多模态不可用时，DeepSeek 不能接收 image_url。这里保留全部文字、
    @imageN 标签、资产 notes 和空间规则，只移除图片二进制内容。
    """
    stripped: list[dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content", "")
        if not isinstance(content, list):
            stripped.append(dict(msg))
            continue
        text_parts: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                text_parts.append(str(block.get("text", "")))
            elif block.get("type") == "image_url":
                text_parts.append("（参考图因多模态服务不可用未能读取；请使用上方资产名称、notes 和空间规则锁定。）")
        stripped.append({"role": msg.get("role", "user"), "content": "\n".join(text_parts)})
    return stripped


def _build_video_prompt_feedback_messages(
    messages: list[dict[str, Any]],
    *,
    segment_id: str,
    current_prompt: str,
    feedback: str,
) -> list[dict[str, Any]]:
    """Turn a normal single-segment multimodal request into a scoped edit request."""
    edited = [dict(message) for message in messages]
    base_system = str(edited[0].get("content") or "") if edited else ""
    edit_system = f"""{base_system}

当前任务不是从零生成，而是按客户意见定向修改一条已经存在的视频提示词。
只允许修改客户明确点名的摄影、景别、机位、运镜、调度、表演或节奏表达。
必须保留剧本事件、原文对白、人物关系、场景、既定总时长、角色形态与体量、全部 @imageN / @AudioN / @资产引用及音色绑定。
只输出修改后的完整提示词，不输出差异说明、分析或解释。"""
    edit_instruction = f"""

## 当前提示词（唯一待修改对象：{segment_id}）
{current_prompt}

## 客户修改意见
{feedback}

## 编辑边界（最高优先级）
- 只修改 {segment_id}，不要生成或复述其他分段。
- 以“当前提示词”为底稿做最小必要改动；未被客户点名的内容保持原意和结构。
- 可以按意见修改镜头景别（例如把镜头 1 改为大特写）、机位、运镜、调度、表演或节奏。
- 不得改写、删减或新增剧情事实与原文台词；不得改变总时长。
- 不得删除、替换或重新编号任何 @imageN、@AudioN、@资产引用；对白与音色的对应关系必须原样保留。
- 若客户意见与上述事实约束冲突，保留事实，只执行其中不冲突的摄影表达部分。
- 输出修改后的完整可执行视频提示词；不要输出“修改如下”、解释、分析或 Markdown 代码块。
"""
    if edited:
        edited[0] = {**edited[0], "content": edit_system}
    else:
        edited.append({"role": "system", "content": edit_system})
    if len(edited) < 2:
        edited.append({"role": "user", "content": edit_instruction})
    else:
        user_content = edited[1].get("content", "")
        if isinstance(user_content, list):
            edited[1] = {
                **edited[1],
                "content": [*user_content, {"type": "text", "text": edit_instruction}],
            }
        else:
            edited[1] = {**edited[1], "content": f"{user_content}{edit_instruction}"}
    return edited


def _voice_bound_dialogue(prompt: str) -> set[str]:
    """Extract dialogue text that is explicitly bound to an @Audio reference."""
    return {
        match.strip()
        for match in re.findall(r"@Audio\d+[^\n]{0,80}?[：:]\s*[“\"]([^”\"\n]+)[”\"]", prompt, flags=re.IGNORECASE)
        if match.strip()
    }


def _video_prompt_feedback_violations(original: str, revised: str, expected_duration: Any) -> list[str]:
    violations: list[str] = []
    if not revised.strip():
        return ["返回结果为空"]
    if _prompt_declares_wrong_duration(revised, expected_duration):
        violations.append(f"总时长必须保持为 {expected_duration} 秒")
    if not _has_usable_shot_plan(revised):
        violations.append("必须保留可执行的生成规格和逐镜头规划")

    ref_pattern = re.compile(r"@(image\d+|audio\d+|资产[^\s：:；，,。\n]+)", flags=re.IGNORECASE)
    original_refs = {value.lower() for value in ref_pattern.findall(original)}
    revised_refs = {value.lower() for value in ref_pattern.findall(revised)}
    missing_refs = sorted(original_refs - revised_refs)
    if missing_refs:
        violations.append(f"不得丢失或改号的资产引用：{', '.join('@' + value for value in missing_refs)}")

    missing_dialogue = sorted(_voice_bound_dialogue(original) - _voice_bound_dialogue(revised))
    if missing_dialogue:
        violations.append("不得删改已绑定音色的原文台词：" + "；".join(missing_dialogue))
    return violations


def _directing_asset_errors(episode_data: dict) -> list[str]:
    """导演在正式写镜头前必须看见本段会用到的视觉资产图。"""
    assets = {str(item.get("id", "")): item for item in episode_data.get("assets", [])}
    used_ids = {
        str(aid) for segment in episode_data.get("segments", [])
        for aid in segment.get("asset_ids", [])
    }
    errors: list[str] = []
    visual_asset_count = 0
    for aid in sorted(used_ids):
        asset = assets.get(aid)
        if not asset:
            errors.append(f"{aid} 不存在")
            continue
        # 音色不属于构图参考；导演讨论不因音频未生成而被阻断。
        if asset.get("type") == "sound":
            continue
        visual_asset_count += 1
        if asset.get("status") != "ready" or not asset.get("path"):
            errors.append(f"{aid}「{asset.get('name', aid)}」尚未生成或上传参考图")
    if visual_asset_count == 0:
        errors.append("当前分段没有可供导演查看的视觉资产，请先关联并生成角色、场景或道具参考图")
    return errors


def _directing_visual_reference_count(pid: str, episode_data: dict) -> int:
    """只统计能够实际读到本地文件的视觉参考，避免把空路径算作已看资产。"""
    assets = {str(item.get("id", "")): item for item in episode_data.get("assets", [])}
    used_ids = {
        str(aid) for segment in episode_data.get("segments", [])
        for aid in segment.get("asset_ids", [])
    }
    return sum(
        1 for aid in used_ids
        if assets.get(aid, {}).get("type") != "sound" and _asset_to_data_uri(pid, assets.get(aid, {}))
    )


def _parse_json_response(raw: str) -> dict:
    """兼容模型偶尔包上的 Markdown 代码块，只接受 JSON 对象。"""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
    if text.endswith("```"):
        text = text.rsplit("```", 1)[0].strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型没有返回 JSON 对象")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("模型返回格式不正确")
    return data


def _normalize_directing_discussion(raw: str) -> dict:
    """把讨论输出收束成前端可清晰展示的固定结构。"""
    try:
        data = _parse_json_response(raw)
    except (ValueError, json.JSONDecodeError):
        return {"summary": (raw or "请补充导演方向后重试。").strip()[:800], "observations": [], "ideas": [], "questions": []}

    observations = []
    for item in data.get("observations", []):
        if not isinstance(item, dict):
            continue
        asset_id = str(item.get("asset_id", "")).strip()
        observation = str(item.get("observation", "")).strip()
        if asset_id and observation:
            observations.append({"asset_id": asset_id, "observation": observation[:120]})
    ideas = [str(item).strip()[:120] for item in data.get("ideas", []) if str(item).strip()][:4]
    questions = [str(item).strip()[:120] for item in data.get("questions", []) if str(item).strip()][:3]
    return {
        "summary": str(data.get("summary", data.get("reply", ""))).strip()[:500],
        "observations": observations[:8],
        "ideas": ideas,
        "questions": questions,
    }


def _normalize_generated_director_fields(fields: dict) -> dict[str, str]:
    """把模型的合规同义表达收敛为下游可稳定校验的四字段结构。"""
    clean = {
        key: str(fields.get(key, "")).strip()[:80]
        for key in ("emotion_intent", "spatial_relationship", "camera_must_show", "performance_scale")
    }
    performance = clean["performance_scale"]
    if performance and not re.search(r"夸张|克制", performance) and re.search(r"自然|细腻|微反应|写实", performance):
        clean["performance_scale"] = f"自然克制。{performance}"[:80]
    missing = [key for key, value in clean.items() if not value]
    if missing:
        raise ValueError("导演阐述字段为空：" + "、".join(missing))
    return clean


def _build_directing_reference_message(
    *,
    pid: str,
    project: Project,
    episode_data: dict,
    conversation: list[dict],
    selected_skill_id: str,
    task: str,
) -> list[dict[str, Any]]:
    """将剧本、已关联资产图与导演讨论上下文交给模型。"""
    from ..routers.settings import get_directing_skill

    assets = {str(item.get("id", "")): item for item in episode_data.get("assets", [])}
    used_ids: list[str] = []
    for segment in episode_data.get("segments", []):
        for aid in segment.get("asset_ids", []):
            if aid not in used_ids:
                used_ids.append(aid)

    asset_lines: list[str] = []
    image_blocks: list[dict[str, Any]] = []
    for aid in used_ids:
        asset = assets.get(str(aid), {})
        if not asset:
            continue
        if asset.get("type") == "sound":
            continue
        asset_lines.append(
            f"- {aid}｜{asset.get('type', 'asset')}｜{asset.get('name', '')}："
            f"{asset.get('notes', '')} {asset.get('state_changes', '')}".strip()
        )
        data_uri = _asset_to_data_uri(pid, asset)
        if data_uri:
            image_blocks.extend([
                {"type": "text", "text": f"参考图：{aid}《{asset.get('name', aid)}》"},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ])

    segment_lines = []
    for segment in episode_data.get("segments", []):
        segment_lines.append(
            f"【{segment.get('segment_id', '')}｜{segment.get('duration', '')}秒｜{segment.get('scene', '')}】\n"
            f"原文：{segment.get('original_script_text', '')}\n"
            f"戏剧变化：{segment.get('beat_goal', '')}\n"
            f"关联资产：{'、'.join(segment.get('asset_ids', []))}"
        )

    dialogue = "\n".join(
        f"{'用户' if item.get('role') == 'user' else '导演助手'}：{str(item.get('content', ''))[:1600]}"
        for item in conversation[-12:]
        if item.get("role") in {"user", "assistant"}
    ) or "（尚未讨论）"
    selected = get_directing_skill(selected_skill_id)
    skill_name = selected.get("name", "无风格 Skill") if selected else "无风格 Skill"
    skill_content = selected.get("content", "保持叙事清晰、镜头服务人物与情绪。") if selected else "保持叙事清晰、镜头服务人物与情绪。"
    text = f"""## 当前剧本
{project.script_text[:12000]}

## 整集导演总阐述
{episode_data.get('episode', {}).get('director_overview', '')}

## 已完成的视觉资产
{chr(10).join(asset_lines)}

## 已拆分段落
{chr(10).join(segment_lines)}

## 选中的导演 Skill
名称：{skill_name}
方法：{skill_content}

## 当前导演讨论
{dialogue}

## 当前任务
{task}
"""
    return [
        {"role": "system", "content": DIRECTING_STATEMENT_RULES},
        {"role": "user", "content": [{"type": "text", "text": text}, *image_blocks]},
    ]


def _save_directing_session(db: Session, pid: str, data: dict) -> Document:
    doc = db.query(Document).filter_by(project_id=pid, kind="directing_session").first()
    if doc:
        doc.data = json.dumps(data, ensure_ascii=False)
        doc.version += 1
        doc.updated_at = datetime.now().isoformat(timespec="seconds")
        return doc
    doc = Document(project_id=pid, kind="directing_session", data=json.dumps(data, ensure_ascii=False), version=1)
    db.add(doc)
    return doc


def _director_overview_confirmation_error(episode_data: dict) -> str:
    episode = episode_data.get("episode") or {}
    overview = str(episode.get("director_overview") or "").strip()
    if not overview:
        return "总导演阐述为空，请先完成剧本分析并填写总阐述"
    if episode.get("director_overview_status") != "confirmed":
        return "总导演阐述尚未确认，请先在导演阐述页面确认并锁定"
    expected = str(episode.get("director_overview_confirmed_hash") or "")
    actual = stable_fingerprint({"text": overview})
    if not expected or expected != actual:
        return "总导演阐述已发生修改，请重新确认后再生成分段阐述"
    return ""


def _require_confirmed_director_overview(episode_data: dict) -> None:
    error = _director_overview_confirmation_error(episode_data)
    if error:
        raise HTTPException(400, error)


@router.post("/projects/{pid}/ai/director-overview/confirm")
def confirm_director_overview(
    pid: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """导演确认当前总阐述版本；确认哈希是所有分段导演入口的后端门禁。"""
    doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not doc:
        raise HTTPException(400, "请先完成剧本分析")
    data = json.loads(doc.data)
    episode = data.setdefault("episode", {})
    overview = str(episode.get("director_overview") or "").strip()
    if len(overview) < 180:
        raise HTTPException(400, "总导演阐述过短，请完善后再确认")
    confirmed_at = datetime.now().isoformat(timespec="seconds")
    confirmed_hash = stable_fingerprint({"text": overview})
    episode.update({
        "director_overview_status": "confirmed",
        "director_overview_confirmed_hash": confirmed_hash,
        "director_overview_confirmed_text": overview,
        "director_overview_confirmed_at": confirmed_at,
        "director_overview_confirmed_by": user.id,
        "director_overview_confirmed_by_name": user.name,
        "director_overview_draft_hash": confirmed_hash,
    })
    doc.data = json.dumps(data, ensure_ascii=False)
    doc.version = (doc.version or 0) + 1
    doc.updated_at = confirmed_at
    add_operation_log(
        db,
        project_id=pid,
        action="director.overview.confirm",
        message="确认并锁定总导演阐述",
        detail={
            "document_version": doc.version,
            "director_overview_version": episode.get("director_overview_version", 1),
            "confirmed_hash": confirmed_hash,
        },
        actor_id=user.id,
        actor_name=user.name,
    )
    db.commit()
    return {
        "ok": True,
        "version": doc.version,
        "status": "confirmed",
        "confirmed_at": confirmed_at,
        "confirmed_by": user.name,
        "confirmed_hash": confirmed_hash,
    }


@router.get("/projects/{pid}/ai/directing-session")
def get_directing_session(pid: str, db: Session = Depends(get_db)):
    """读取导演讨论草稿；独立保存，不污染普通 Agent 聊天记录。"""
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    doc = db.query(Document).filter_by(project_id=pid, kind="directing_session").first()
    return {"data": json.loads(doc.data) if doc else {}, "version": doc.version if doc else 0}


@router.post("/projects/{pid}/ai/directing-session/start")
@durable_sync_receipt("directing_session_start")
async def start_directing_session(pid: str, body: dict, db: Session = Depends(get_db)):
    """导演先看剧本与资产，提出创作想法和必须确认的问题，不写入分段阐述。"""
    project = db.query(Project).filter_by(id=pid).first()
    episode_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not project or not episode_doc:
        raise HTTPException(400, "请先完成剧本分析")
    episode_data = json.loads(episode_doc.data)
    _require_confirmed_director_overview(episode_data)
    errors = _directing_asset_errors(episode_data)
    allow_missing_assets = bool(body.get("allow_missing_assets", False))
    if errors and not allow_missing_assets:
        raise HTTPException(400, {"message": "请先补齐关联视觉资产，再开始导演讨论", "missing_assets": errors})

    skill_id = str(body.get("style_skill_id", "")).strip()
    if not skill_id:
        raise HTTPException(400, "请先选择导演 Skill，再开始导演讨论")
    from ..routers.settings import get_directing_skill
    selected_skill = get_directing_skill(skill_id)
    if not selected_skill:
        raise HTTPException(400, "所选导演 Skill 不存在，请重新选择")
    if not str(selected_skill.get("content", "")).strip():
        raise HTTPException(400, "所选导演 Skill 内容为空，请先在设置中完善")
    user_note = str(body.get("message", "")).strip()[:2000]
    conversation = []
    if user_note:
        conversation.append({"role": "user", "content": user_note})
    messages = _build_directing_reference_message(
        pid=pid, project=project, episode_data=episode_data, conversation=conversation,
        selected_skill_id=skill_id,
        task="先阅读附带的资产参考图。只输出 JSON：{\"summary\":\"一句总判断\",\"observations\":[{\"asset_id\":\"C01\",\"observation\":\"只写图片中可见的关键视觉事实\"}],\"ideas\":[\"不超过4条简洁导演想法\"],\"questions\":[\"最多3个必须由用户确认的问题\"]}。不要生成分段导演阐述。若没有附带图，必须明确说明哪些资产未看见，只能给暂定建议。",
    )
    raw = await llm_client.chat(messages, max_tokens=4000, reasoning_effort="low")
    discussion = _normalize_directing_discussion(raw)
    conversation.append({"role": "assistant", "content": discussion["summary"], **discussion})
    session = {
        "style_skill_id": skill_id,
        "messages": conversation,
        "status": "discussing",
        "asset_warnings": errors,
        "allow_missing_assets": allow_missing_assets,
        "visual_reference_count": _directing_visual_reference_count(pid, episode_data),
    }
    _save_directing_session(db, pid, session)
    add_operation_log(db, project_id=pid, action="ai.directing.discussion.start", status="warning" if errors else "success", message="导演已阅读剧本与资产，提出创作讨论", detail={"skill_id": skill_id, "visual_reference_count": session["visual_reference_count"], "asset_warning_count": len(errors)})
    db.commit()
    return {"session": session}


@router.post("/projects/{pid}/ai/directing-session/message")
@durable_sync_receipt("directing_session_message")
async def continue_directing_session(pid: str, body: dict, db: Session = Depends(get_db)):
    """在同一个导演讨论内回应用户，继续收敛创作方向。"""
    project = db.query(Project).filter_by(id=pid).first()
    episode_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    session_doc = db.query(Document).filter_by(project_id=pid, kind="directing_session").first()
    message = str(body.get("message", "")).strip()
    if not project or not episode_doc or not session_doc:
        raise HTTPException(400, "请先开始导演讨论")
    if not message:
        raise HTTPException(400, "请输入你的想法或对问题的回答")
    episode_data = json.loads(episode_doc.data)
    _require_confirmed_director_overview(episode_data)
    session = json.loads(session_doc.data)
    conversation = list(session.get("messages", [])) + [{"role": "user", "content": message[:2000]}]
    messages = _build_directing_reference_message(
        pid=pid, project=project, episode_data=episode_data, conversation=conversation,
        selected_skill_id=str(session.get("style_skill_id", "")),
        task="回应用户的最新想法。只输出 JSON：{\"summary\":\"一句当前共识\",\"observations\":[{\"asset_id\":\"C01\",\"observation\":\"本轮新增的图片观察；无新增则空数组\"}],\"ideas\":[\"最多4条可执行拍法\"],\"questions\":[\"最多2个仍需确认的问题\"]}。不要生成分段导演阐述。",
    )
    raw = await llm_client.chat(messages, max_tokens=4000, reasoning_effort="low")
    discussion = _normalize_directing_discussion(raw)
    discussion["questions"] = discussion["questions"][:2]
    conversation.append({"role": "assistant", "content": discussion["summary"], **discussion})
    session.update({"messages": conversation, "status": "discussing"})
    _save_directing_session(db, pid, session)
    db.commit()
    return {"session": session}


@router.post("/projects/{pid}/ai/generate-director-statements")
async def generate_director_statements(pid: str, db: Session = Depends(get_db)):
    """用户明确确认讨论方向后，后台写入简洁的分段导演阐述。"""
    project = db.query(Project).filter_by(id=pid).first()
    episode_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    session_doc = db.query(Document).filter_by(project_id=pid, kind="directing_session").first()
    if not project or not episode_doc or not session_doc:
        raise HTTPException(400, "请先完成导演讨论")
    episode_data = json.loads(episode_doc.data)
    _require_confirmed_director_overview(episode_data)
    errors = _directing_asset_errors(episode_data)
    session = json.loads(session_doc.data)
    if errors and not session.get("allow_missing_assets"):
        raise HTTPException(400, {"message": "资产尚未齐备，不能生成导演阐述", "missing_assets": errors})
    if not session.get("messages"):
        raise HTTPException(400, "请先完成导演讨论并确认方向")
    fingerprint = request_fingerprint({"kind": "generate_director_statements", "episode_version": episode_doc.version, "session_version": session_doc.version})
    existing = find_active_duplicate(db, pid, "generate_director_statements", fingerprint)
    if existing:
        return {"job_id": existing.id, "reused": True}
    job = Job(id=_pid(), project_id=pid, kind="generate_director_statements", status="running")
    stamp_submission(job, fingerprint=fingerprint, provider="llm", resume_data={"workflow": "generate_director_statements"})
    db.add(job)
    session["status"] = "generating"
    _save_directing_session(db, pid, session)
    add_operation_log(db, project_id=pid, action="ai.directing.generate.submit", status="running", message="确认导演方向，开始生成分段导演阐述", detail={"job_id": job.id, "skill_id": session.get("style_skill_id", "")})
    db.commit()
    asyncio.create_task(_run_director_statement_generation(pid, job.id))
    return {"job_id": job.id}


async def _run_director_statement_generation(pid: str, job_id: str) -> None:
    """只写导演字段；绝不改写剧本、分段、时长或资产。"""
    from ..database import SessionLocal

    db = SessionLocal()
    try:
        project = db.query(Project).filter_by(id=pid).first()
        episode_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        session_doc = db.query(Document).filter_by(project_id=pid, kind="directing_session").first()
        if not project or not episode_doc or not session_doc:
            raise RuntimeError("项目或导演讨论不存在")
        episode_data = json.loads(episode_doc.data)
        session = json.loads(session_doc.data)
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({"stage": "reading", "progress": 0, "total": len(episode_data.get("segments", [])), "message": "正在阅读剧本、资产和确认的导演方向…"}, ensure_ascii=False)
            db.commit()

        messages = _build_directing_reference_message(
            pid=pid, project=project, episode_data=episode_data, conversation=session.get("messages", []),
            selected_skill_id=str(session.get("style_skill_id", "")),
            task="为每一个已拆分段落生成简洁、结构化的导演阐述。只输出 JSON：{\"statements\":[{\"segment_id\":\"S01\",\"director_fields\":{\"emotion_intent\":\"不超过 40 字，明确情绪重点\",\"spatial_relationship\":\"不超过 40 字，说明人物/道具/空间调度\",\"camera_must_show\":\"不超过 40 字，必须包含景别或运镜\",\"performance_scale\":\"必须含克制或夸张，不超过 40 字\"}}]}。必须覆盖全部段落；不得改写原文、时长、资产或戏剧目标。",
        )
        try:
            raw = await llm_client.chat(messages, max_tokens=12000, reasoning_effort="low")
        except Exception:
            raw = await llm_client.chat(_messages_without_images(messages), max_tokens=12000, reasoning_effort="low")
        result = _parse_json_response(raw)
        statements = result.get("statements", [])
        if not isinstance(statements, list):
            raise ValueError("导演阐述返回缺少 statements")
        by_id = {str(item.get("segment_id", "")): item for item in statements if isinstance(item, dict)}
        required_ids = [
            str(segment.get("segment_id", ""))
            for segment in episode_data.get("segments", [])
            if not segment.get("director_text_edited")
        ]
        missing_ids = [sid for sid in required_ids if sid not in by_id]
        if missing_ids:
            raise ValueError("导演阐述未覆盖全部段落：" + "、".join(missing_ids))
        updated = 0
        skipped: list[str] = []
        for segment in episode_data.get("segments", []):
            sid = str(segment.get("segment_id", ""))
            incoming = by_id.get(sid)
            if not incoming:
                skipped.append(sid)
                continue
            if segment.get("director_text_edited"):
                skipped.append(sid)
                continue
            fields = incoming.get("director_fields") if isinstance(incoming.get("director_fields"), dict) else {}
            clean_fields = _normalize_generated_director_fields(fields)
            segment["director_fields"] = clean_fields
            # 页面与下游提示词都读取同一套四行结构，避免一段一大坨文字难以审阅。
            segment["director_description"] = compose_director_description(clean_fields)
            segment["director_generated_by_skill"] = str(session.get("style_skill_id", ""))
            segment["director_text_edited"] = False
            updated += 1
        if not updated:
            raise ValueError("没有可写入的分段导演阐述；手动编辑的段落会被保留")
        episode_doc.data = json.dumps(episode_data, ensure_ascii=False)
        episode_doc.version += 1
        episode_doc.updated_at = datetime.now().isoformat(timespec="seconds")
        session["status"] = "completed"
        _save_directing_session(db, pid, session)
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({"stage": "done", "progress": updated, "total": len(episode_data.get("segments", [])), "count": updated, "skipped": skipped, "message": "分段导演阐述已生成"}, ensure_ascii=False)
        add_operation_log(db, project_id=pid, action="ai.directing.generate.complete", message="分段导演阐述生成完成", detail={"job_id": job_id, "count": updated, "skipped": skipped})
        db.commit()
    except Exception as exc:
        logger.exception("分段导演阐述生成失败")
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "failed"
            job.error = str(exc)
        session_doc = db.query(Document).filter_by(project_id=pid, kind="directing_session").first()
        if session_doc:
            session = json.loads(session_doc.data)
            session["status"] = "discussing"
            _save_directing_session(db, pid, session)
        add_operation_log(db, project_id=pid, action="ai.directing.generate.failed", status="failed", message="分段导演阐述生成失败", detail={"job_id": job_id, "error": str(exc)[:300]})
        db.commit()
    finally:
        db.close()


@router.post("/projects/{pid}/ai/analyze")
async def analyze_script(pid: str, db: Session = Depends(get_db)):
    """启动剧本分析 Job。"""
    project = db.query(Project).filter_by(id=pid).first()
    if not project:
        raise HTTPException(404, "项目不存在")
    if not project.script_text.strip():
        raise HTTPException(400, "剧本内容为空，请先输入剧本")

    fingerprint = request_fingerprint({"kind": "analyze", "script_text": project.script_text})
    existing = find_active_duplicate(db, pid, "analyze", fingerprint)
    if existing:
        return {"job_id": existing.id, "reused": True}
    job = Job(id=_pid(), project_id=pid, kind="analyze", status="running")
    stamp_submission(job, fingerprint=fingerprint, provider="llm", resume_data={"workflow": "analyze", "script_text": project.script_text})
    db.add(job)
    doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if doc:
        doc.version = doc.version + 1
    add_operation_log(
        db,
        project_id=pid,
        action="ai.analyze.submit",
        status="running",
        message="提交剧本分析任务",
        detail={"job_id": job.id},
    )
    db.commit()

    # 后台执行分析
    asyncio.create_task(_run_analysis(pid, job.id, project.script_text))
    return {"job_id": job.id}


def _prompt_generation_blockers(episode_data: dict | None, *, target_segment_id: str | None = None) -> list[dict]:
    if not episode_data:
        return [{"code": "analysis_missing", "message": "请先完成剧本分析", "path": "analyze"}]

    blockers: list[dict] = []
    overview_error = _director_overview_confirmation_error(episode_data)
    if overview_error:
        blockers.append({"code": "director_overview_unconfirmed", "message": overview_error, "path": "director"})

    segments = episode_data.get("segments") or []
    if not segments:
        blockers.append({"code": "segments_missing", "message": "剧本分析没有可生成的分段，请重新检查分析结果", "path": "analyze"})
    else:
        missing_ids = [
            str(segment.get("segment_id") or f"第 {index + 1} 段")
            for index, segment in enumerate(segments)
            if (target_segment_id is None or str(segment.get("segment_id") or "") == target_segment_id)
            and not str(segment.get("director_description") or "").strip()
        ]
        if missing_ids:
            preview = "、".join(missing_ids[:5])
            suffix = f" 等 {len(missing_ids)} 段" if len(missing_ids) > 5 else ""
            blockers.append({
                "code": "director_segments_missing",
                "message": f"分段导演阐述未完成：{preview}{suffix}",
                "path": "director",
                "segment_ids": missing_ids,
            })
    return blockers


@router.get("/projects/{pid}/ai/generate-prompts/preflight")
def get_prompt_generation_preflight(pid: str, db: Session = Depends(get_db)):
    doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    episode_data = json.loads(doc.data) if doc else None
    blockers = _prompt_generation_blockers(episode_data)
    return {"ready": not blockers, "blockers": blockers}


@router.post("/projects/{pid}/ai/generate-prompts")
async def generate_prompts(pid: str, db: Session = Depends(get_db)):
    """启动提示词生成 Job。"""
    doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    episode_data = json.loads(doc.data) if doc else None
    blockers = _prompt_generation_blockers(episode_data)
    if blockers:
        raise HTTPException(400, "；".join(item["message"] for item in blockers))

    selected_skill_id, _ = _require_video_prompt_skill(db, pid)
    project_visual_style = get_project_visual_style(db, pid)
    fingerprint = request_fingerprint({"kind": "generate_prompts", "episode_version": doc.version, "skill": selected_skill_id, "style": project_visual_style})
    existing = find_active_duplicate(db, pid, "generate_prompts", fingerprint)
    if existing:
        return {"job_id": existing.id, "reused": True}
    job = Job(id=_pid(), project_id=pid, kind="generate_prompts", status="running")
    stamp_submission(job, fingerprint=fingerprint, provider="llm", resume_data={"workflow": "generate_prompts"})
    db.add(job)
    add_operation_log(
        db,
        project_id=pid,
        action="ai.prompts.submit",
        status="running",
        message="提交视频提示词生成任务",
        detail={
            "job_id": job.id,
            "video_prompt_skill": selected_skill_id,
            "project_visual_style": project_visual_style,
        },
    )
    db.commit()

    asyncio.create_task(_run_prompt_generation(pid, job.id, episode_data))
    return {"job_id": job.id}


@router.post("/projects/{pid}/ai/regenerate-prompt")
@durable_sync_receipt("regenerate_prompt")
async def regenerate_single_prompt(pid: str, body: dict, db: Session = Depends(get_db)):
    """重新生成单条视频提示词。"""
    segment_id = (body.get("segment_id") or "").strip()
    if not segment_id:
        raise HTTPException(400, "请提供 segment_id")

    # 读取 episode 数据
    ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not ep_doc:
        raise HTTPException(400, "请先完成剧本分析")

    episode_data = json.loads(ep_doc.data)
    blockers = _prompt_generation_blockers(episode_data, target_segment_id=segment_id)
    if blockers:
        raise HTTPException(400, "；".join(item["message"] for item in blockers))
    segments = episode_data.get("segments", [])
    overview = episode_data.get("episode", {}).get("director_overview", "")
    visual_style = get_project_visual_style(db, pid)
    assets = episode_data.get("assets", [])
    total = len(segments)

    # 找到目标分段
    idx = next((i for i, s in enumerate(segments) if s.get("segment_id") == segment_id), None)
    if idx is None:
        raise HTTPException(404, f"分段 {segment_id} 不存在")

    seg = segments[idx]
    # 导演 Skill 已在前一步转化为导演阐述；这里按项目选择动画或实拍写法。
    selected_skill_id, skill_text = _require_video_prompt_skill(db, pid)

    # ── 读取完整剧本原文 ──
    project = db.query(Project).filter_by(id=pid).first()
    full_script = project.script_text if project else ""

    # ── 构建多模态消息（文本 + 资产图片）──
    anchors = _load_art_direction_anchors(db, pid)
    global_visual_text = _published_global_visual_prompt_text(db, pid)
    messages = _build_single_multimodal_prompt(
        skill_text=skill_text,
        full_script=full_script,
        overview=overview,
        visual_style=visual_style,
        segments=segments,
        current_idx=idx,
        total=total,
        asset_map={a.get("id", ""): a for a in assets},
        seg_asset_ids=seg.get("asset_ids", []),
        pid=pid,
        art_anchors=anchors,
        global_visual_text=global_visual_text,
    )

    fallback_text_only = False
    try:
        msg = await llm_client.chat(messages, max_tokens=16384, reasoning_effort="low")
    except Exception as e:
        logger.warning("单段多模态提示词生成失败，降级为纯文本资产说明生成: %s", e)
        fallback_text_only = True
        msg = await llm_client.chat(_messages_without_images(messages), max_tokens=16384, reasoning_effort="low")

    cleaned = _clean_prompt_output(msg)

    # 检测思考泄漏 → 用严格 prompt + 原 user content 重试
    if _looks_like_thinking(cleaned) or not cleaned:
        # 复用原多模态消息中的 user content（含分段上下文和资产图片）
        user_content = messages[1]["content"] if len(messages) > 1 else "请为以上分段生成视频提示词。"
        retry_messages = [
            {"role": "system", "content": "你是视频提示词生成器。只输出最终提示词文本，禁止输出思考过程、分析、自我对话或任何解释。不要引用 Skill 规则、不要讨论格式、不要写「用户要求」或「我需要」。直接输出提示词。"},
            {"role": "user", "content": user_content},
        ]
        try:
            msg2 = await llm_client.chat(retry_messages, max_tokens=16384, reasoning_effort="low")
        except Exception as e:
            logger.warning("单段严格多模态重试失败，降级为纯文本资产说明生成: %s", e)
            fallback_text_only = True
            msg2 = await llm_client.chat(_messages_without_images(retry_messages), max_tokens=16384, reasoning_effort="low")
        cleaned = _clean_prompt_output(msg2)

    # 模型偶尔会把已拆好的片段长度改短（例如 13 秒改成 8 秒）。
    # 这是成片节奏错误，必须用原始分段数据再约束一次，不能让错误提示词直接落库。
    expected_duration = seg.get("duration")
    if _prompt_declares_wrong_duration(cleaned, expected_duration):
        duration_fix_content = messages[1]["content"] if len(messages) > 1 else ""
        if isinstance(duration_fix_content, list):
            duration_fix_content = [
                *duration_fix_content,
                {"type": "text", "text": f"上一版违反了时长硬约束。请完整重写当前分段提示词：总时长和最后时间轴落点必须严格为 {expected_duration} 秒；不要解释。"},
            ]
        else:
            duration_fix_content = f"{duration_fix_content}\n\n上一版违反了时长硬约束。请完整重写：总时长和最后时间轴落点必须严格为 {expected_duration} 秒；不要解释。"
        duration_fix_messages = [
            {"role": "system", "content": "你是视频提示词生成器。只输出最终提示词。既定片段时长是硬约束，禁止自行缩短或延长。"},
            {"role": "user", "content": duration_fix_content},
        ]
        cleaned = _clean_prompt_output(await llm_client.chat(duration_fix_messages, max_tokens=16384, reasoning_effort="low"))

    # 单条重新生成走独立入口；不能让模型只交 GEO 示意图，再由后端用空泛模板
    # 伪装成镜头规划。缺少可执行镜头条目时，带原上下文严格重试一次。
    if not _has_usable_shot_plan(cleaned):
        retry_content = messages[1]["content"] if len(messages) > 1 else ""
        if isinstance(retry_content, list):
            retry_content = [
                *retry_content,
                {"type": "text", "text": "上一版无效：它只有空间/GEO 示意，缺少可拍摄的镜头规划。请完整重写。必须含生成规格（镜头数）和镜头规划；每个镜头写景别/机位、主体动作、关键帧状态。不要只输出站位图或 ASCII 图。"},
            ]
        else:
            retry_content = f"{retry_content}\n\n上一版无效：不得只输出空间/GEO 示意。请完整重写，并严格给出镜头数与逐镜头规划。"
        cleaned = _clean_prompt_output(await llm_client.chat([
            {"role": "system", "content": "你是视频提示词生成器。只输出可直接生成的视频提示词，不输出分析、解释、ASCII 图或仅空间示意。"},
            {"role": "user", "content": retry_content},
        ], max_tokens=16384, reasoning_effort="low"))

    if cleaned and not _has_usable_shot_plan(cleaned):
        raise HTTPException(502, "模型未返回可执行的镜头规划，请重新生成")

    if not cleaned:
        raise HTTPException(500, "LLM 返回空结果，请重试或切换模型")

    new_prompt = _ensure_shot_plan_contract(cleaned, segment_id, expected_duration)
    prompt_provenance = _video_prompt_provenance(
        skill_id=selected_skill_id,
        skill_text=skill_text,
        visual_style=visual_style,
        segment=seg,
        asset_map={a.get("id", ""): a for a in assets},
        art_anchors=anchors,
        director_overview=overview,
        global_visual_text=global_visual_text,
        full_script=full_script,
    )
    prompt_provenance["prompt_hash"] = stable_fingerprint(new_prompt)

    # ── 更新 prompts 文档 ──
    prompt_doc = db.query(Document).filter_by(project_id=pid, kind="prompts").first()
    prompt_updated_at = int(time.time() * 1000)
    if prompt_doc:
        prompts_data = json.loads(prompt_doc.data)
        prompts_list = prompts_data.get("prompts", [])
        for p in prompts_list:
            if p.get("segment_id") == segment_id:
                p["prompt"] = new_prompt
                p["provenance"] = prompt_provenance
                p.pop("_skipped", None)
                p.pop("_reason", None)
                break
        prompt_doc.data = json.dumps(prompts_data, ensure_ascii=False)
        prompt_doc.version = prompt_doc.version + 1
        prompt_doc.updated_at = datetime.now().isoformat(timespec="seconds")

        # 画布节点此前保存的是提示词快照。单条重生成若只更新 prompts 文档，
        # 画布永远不知道内容已变，所以这里同时写入同一 segment 的画布节点，
        # 由前端的轻量同步把新文本推到已打开的画布。
        storyboard_doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
        if storyboard_doc:
            storyboard_data = json.loads(storyboard_doc.data)
            storyboard_changed = False
            for node in storyboard_data.get("nodes", []):
                data = node.get("data") if isinstance(node.get("data"), dict) else None
                node_segment_id = str((data or {}).get("segmentId") or node.get("id") or "")
                if data is not None and node_segment_id == segment_id:
                    data["prompt"] = new_prompt
                    data["preview"] = new_prompt
                    data["promptUpdatedAt"] = prompt_updated_at
                    storyboard_changed = True
            if storyboard_changed:
                storyboard_doc.data = json.dumps(storyboard_data, ensure_ascii=False)
                storyboard_doc.version = storyboard_doc.version + 1
                storyboard_doc.updated_at = datetime.now().isoformat(timespec="seconds")
        add_operation_log(
            db,
            project_id=pid,
            action="ai.prompt.regenerate",
            message=f"重新生成提示词：{segment_id}",
            detail={
                "segment_id": segment_id,
                "fallback_text_only": fallback_text_only,
                "project_visual_style": visual_style,
            },
        )
        db.commit()

    return {
        "ok": True,
        "segment_id": segment_id,
        "prompt": new_prompt,
        # 单条重生成已在上方直接写入 prompts 文档；把新版本交给前端，避免它
        # 带着旧 version 再自动保存而无限收到 409。
        "version": prompt_doc.version if prompt_doc else 0,
        "fallback_text_only": fallback_text_only,
        "project_visual_style": visual_style,
        "provenance": prompt_provenance,
    }


@router.post("/projects/{pid}/ai/rewrite-prompt-by-feedback")
@durable_sync_receipt("rewrite_prompt_by_feedback")
async def rewrite_single_prompt_by_feedback(pid: str, body: dict, db: Session = Depends(get_db)):
    """按客户意见最小化修改一条视频提示词，并保护该段的事实与资产绑定。"""
    segment_id = str(body.get("segment_id") or "").strip()
    feedback = str(body.get("feedback") or "").strip()
    requested_prompt = str(body.get("prompt") or "").strip()
    if not segment_id:
        raise HTTPException(400, "请提供 segment_id")
    if not feedback:
        raise HTTPException(400, "请填写客户修改意见")
    if len(feedback) > 1200:
        raise HTTPException(400, "客户修改意见不能超过 1200 字")

    ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    prompt_doc = db.query(Document).filter_by(project_id=pid, kind="prompts").first()
    if not ep_doc:
        raise HTTPException(400, "请先完成剧本分析")
    if not prompt_doc:
        raise HTTPException(400, "请先生成视频提示词")

    episode_data = json.loads(ep_doc.data)
    segments = episode_data.get("segments", [])
    idx = next((i for i, item in enumerate(segments) if item.get("segment_id") == segment_id), None)
    if idx is None:
        raise HTTPException(404, f"分段 {segment_id} 不存在")
    segment = segments[idx]
    prompts_data = json.loads(prompt_doc.data)
    prompt_item = next(
        (item for item in prompts_data.get("prompts", []) if item.get("segment_id") == segment_id),
        None,
    )
    if not prompt_item:
        raise HTTPException(404, f"分段 {segment_id} 尚未生成提示词")
    current_prompt = requested_prompt or str(prompt_item.get("prompt") or "").strip()
    if not current_prompt:
        raise HTTPException(400, "当前分段没有可修改的视频提示词")

    selected_skill_id, skill_text = _require_video_prompt_skill(db, pid)
    project = db.query(Project).filter_by(id=pid).first()
    assets = episode_data.get("assets", [])
    asset_map = {item.get("id", ""): item for item in assets}
    visual_style = get_project_visual_style(db, pid)
    anchors = _load_art_direction_anchors(db, pid)
    global_visual_text = _published_global_visual_prompt_text(db, pid)
    base_messages = _build_single_multimodal_prompt(
        skill_text=skill_text,
        full_script=project.script_text if project else "",
        overview=episode_data.get("episode", {}).get("director_overview", ""),
        visual_style=visual_style,
        segments=segments,
        current_idx=idx,
        total=len(segments),
        asset_map=asset_map,
        seg_asset_ids=segment.get("asset_ids", []),
        pid=pid,
        art_anchors=anchors,
        global_visual_text=global_visual_text,
    )
    messages = _build_video_prompt_feedback_messages(
        base_messages,
        segment_id=segment_id,
        current_prompt=current_prompt,
        feedback=feedback,
    )

    fallback_text_only = False
    try:
        response = await llm_client.chat(messages, max_tokens=16384, reasoning_effort="low")
    except Exception as error:
        logger.warning("视频提示词意见修改的多模态请求失败，降级为纯文本: %s", error)
        fallback_text_only = True
        response = await llm_client.chat(
            _messages_without_images(messages),
            max_tokens=16384,
            reasoning_effort="low",
        )
    revised = _clean_prompt_output(response)
    expected_duration = segment.get("duration")
    violations = _video_prompt_feedback_violations(current_prompt, revised, expected_duration)
    if violations:
        correction = (
            "上一版不能保存，因为违反以下硬约束：\n- "
            + "\n- ".join(violations)
            + f"\n\n上一版结果：\n{revised}\n\n请以原提示词为底稿再次完整输出，只修复客户点名内容和上述违规项，不要解释。"
        )
        correction_content = messages[1].get("content", "") if len(messages) > 1 else ""
        if isinstance(correction_content, list):
            correction_content = [*correction_content, {"type": "text", "text": correction}]
        else:
            correction_content = f"{correction_content}\n\n{correction}"
        retry_messages = [messages[0], {"role": "user", "content": correction_content}]
        try:
            response = await llm_client.chat(retry_messages, max_tokens=16384, reasoning_effort="low")
        except Exception as error:
            logger.warning("视频提示词意见修改严格重试失败，降级为纯文本: %s", error)
            fallback_text_only = True
            response = await llm_client.chat(
                _messages_without_images(retry_messages),
                max_tokens=16384,
                reasoning_effort="low",
            )
        revised = _clean_prompt_output(response)
        violations = _video_prompt_feedback_violations(current_prompt, revised, expected_duration)
    if violations:
        raise HTTPException(502, "AI 修改结果未通过保护校验：" + "；".join(violations))

    revised = _ensure_shot_plan_contract(revised, segment_id, expected_duration)
    # The LLM call can take a while. Refresh before replacing only this segment
    # so edits to other cards made during the request are never overwritten.
    db.refresh(prompt_doc)
    prompts_data = json.loads(prompt_doc.data)
    latest_item = next(
        (item for item in prompts_data.get("prompts", []) if item.get("segment_id") == segment_id),
        None,
    )
    if not latest_item:
        raise HTTPException(409, "该提示词在修改期间已被删除，请刷新后重试")
    previous_saved_prompt = str(latest_item.get("prompt") or "")
    latest_item["prompt"] = revised
    latest_item["provenance"] = _video_prompt_provenance(
        skill_id=selected_skill_id, skill_text=skill_text, visual_style=visual_style,
        segment=segment, asset_map=asset_map, art_anchors=anchors,
        director_overview=str((episode_data.get("episode") or {}).get("director_overview") or ""),
        global_visual_text=global_visual_text,
        full_script=project.script_text if project else "",
    )
    latest_item["provenance"]["prompt_hash"] = stable_fingerprint(revised)
    history = latest_item.get("feedback_history") if isinstance(latest_item.get("feedback_history"), list) else []
    latest_item["feedback_history"] = [
        *history[-19:],
        {
            "feedback": feedback,
            "before_hash": stable_fingerprint(current_prompt),
            "after_hash": stable_fingerprint(revised),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        },
    ]
    prompt_doc.data = json.dumps(prompts_data, ensure_ascii=False)
    prompt_doc.version += 1
    prompt_doc.updated_at = datetime.now().isoformat(timespec="seconds")

    storyboard_doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
    if storyboard_doc:
        storyboard_data = json.loads(storyboard_doc.data)
        changed = _sync_storyboard_prompt_nodes(
            storyboard_data,
            [{"segment_id": segment_id, "prompt": revised}],
            {segment_id: previous_saved_prompt},
        )
        if changed:
            storyboard_doc.data = json.dumps(storyboard_data, ensure_ascii=False)
            storyboard_doc.version += 1
            storyboard_doc.updated_at = datetime.now().isoformat(timespec="seconds")

    add_operation_log(
        db,
        project_id=pid,
        action="ai.prompt.rewrite_by_feedback",
        message=f"按客户意见修改视频提示词：{segment_id}",
        detail={
            "segment_id": segment_id,
            "feedback": feedback,
            "video_prompt_skill": selected_skill_id,
            "fallback_text_only": fallback_text_only,
        },
    )
    db.commit()
    return {
        "ok": True,
        "segment_id": segment_id,
        "prompt": revised,
        "feedback": feedback,
        "version": prompt_doc.version,
        "fallback_text_only": fallback_text_only,
    }


def _extract_progress(result: dict | None) -> str | None:
    """从 job.result 里提取一行可读的进度摘要，避免把完整 result 塞进列表。"""
    if not result:
        return None
    progress, total = result.get("progress"), result.get("total")
    if isinstance(progress, (int, float)) and isinstance(total, (int, float)) and total > 0:
        message = str(result.get("message") or "").strip()
        return message or f"已完成 {progress:g}/{total:g}"
    message = result.get("message")
    if message:
        return str(message)
    stage = result.get("stage")
    if stage and str(stage) not in {"", "done", "success", "complete"}:
        return str(stage)
    return None


def _provider_task_id(job: Job, result: dict | None) -> str:
    payload = result if isinstance(result, dict) else {}
    return str(
        job.runninghub_task_id
        or payload.get("provider_task_id")
        or payload.get("runninghub_task_id")
        or payload.get("ark_task_id")
        or payload.get("task_id")
        or ""
    )


@router.get("/jobs")
def list_jobs(
    project_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    active_only: bool = False,
    kinds: str = "",
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> list[JobListItem]:
    query = db.query(Job)
    if user.role != "admin":
        query = query.filter(Job.project_id.in_(db.query(Project.id).filter(Project.owner_id == user.id)))
    if project_id:
        query = query.filter(Job.project_id == project_id)
    if active_only:
        # unknown 是人工核对挂起：仍参与计费防重，但不应显示为正在运行。
        query = query.filter(Job.status.in_(sorted(ACTIVE_STATUSES - {"unknown"})))
    kind_values = [value.strip() for value in kinds.split(",") if value.strip()][:30]
    if kind_values:
        query = query.filter(Job.kind.in_(kind_values))
    # 待对账和运行中任务不能被大量历史成功记录挤出任务中心。
    operational_priority = case(
        (Job.status == "unknown", 0),
        (Job.status.in_(["created", "submitting", "accepted", "polling", "provider_succeeded", "downloading", "persisting", "pending", "running", "reconciling", "cancel_requested", "recovering"]), 1),
        else_=2,
    )
    rows = query.order_by(operational_priority.asc(), Job.created_at.desc(), Job.id.desc()).limit(limit).all()
    items: list[JobListItem] = []
    for job in rows:
        try:
            result = json.loads(job.result) if job.result else None
        except (json.JSONDecodeError, TypeError):
            result = None
        items.append(JobListItem(
            id=job.id,
            project_id=job.project_id or "",
            kind=job.kind,
            status=job.status or "pending",
            error=job.error or None,
            progress=_extract_progress(result),
            result=result,
            created_at=job.created_at or "",
            provider=job.provider or "",
            provider_task_id=_provider_task_id(job, result),
            client_request_id=job.client_request_id or "",
            reconcile_attempts=int(job.reconcile_attempts or 0),
        ))
    return items


@router.get("/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)) -> JobResponse:
    job = db.query(Job).filter_by(id=job_id).first()
    if not job:
        raise HTTPException(404, "任务不存在")
    if not can_access_project(db, job.project_id, user):
        raise HTTPException(404, "任务不存在")
    try:
        result = json.loads(job.result) if job.result else None
    except (json.JSONDecodeError, TypeError):
        result = None
    return JobResponse(
        id=job.id,
        kind=job.kind,
        status=job.status,
        result=result,
        error=job.error or None,
        created_at=job.created_at or "",
        provider=job.provider or "",
        provider_task_id=_provider_task_id(job, result),
        client_request_id=job.client_request_id or "",
        reconcile_attempts=int(job.reconcile_attempts or 0),
    )


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """取消长任务。

    中文说明：外部大模型请求一旦发出，通常不能被本地立即强杀；
    尚未获得供应商任务号时可本地取消；供应商已经接单后只能标记为
    cancel_requested 并继续对账，不能向用户承诺未计费。
    """
    job = db.query(Job).filter_by(id=job_id).first()
    if not job:
        raise HTTPException(404, "任务不存在")
    if not can_access_project(db, job.project_id, user):
        raise HTTPException(404, "任务不存在")
    # `unknown` is an operator-review hold for a possibly accepted paid task.
    # Turning it into `canceled` would remove duplicate-submission protection
    # without the explicit fee-risk confirmation required by allow-resubmit.
    if job.status in {"success", "failed", "canceled", "unknown", "resubmit_allowed"}:
        return {"ok": True, "job_id": job.id, "status": job.status}
    try:
        result = json.loads(job.result) if job.result else {}
    except (json.JSONDecodeError, TypeError):
        result = {}
    provider_task_id = str(
        job.runninghub_task_id
        or result.get("provider_task_id")
        or result.get("runninghub_task_id")
        or result.get("ark_task_id")
        or result.get("task_id")
        or ""
    )
    provider_accepted = bool(provider_task_id)
    if provider_accepted:
        job.status = "cancel_requested"
        job.error = "供应商已接单，无法保证取消或退款；系统将继续对账"
        result.update({
            "stage": "cancel_requested",
            "message": "供应商已接单，已记录停止意图并继续等待结果",
            "provider_task_id": provider_task_id,
        })
    else:
        job.status = "canceled"
        job.error = "用户取消任务"
        result.update({"stage": "canceled", "message": "用户已取消任务"})
    job.result = json.dumps(result, ensure_ascii=False)
    # Persistent button/card feedback is stored on the episode document. Clear
    # only fields owned by this job, otherwise a canceled task leaves cards in
    # "generating" forever and a later batch will appear stuck after navigation.
    if not provider_accepted and job.kind in {"asset_batch_generate", "asset_image_generate", "asset_voice_generate"}:
        document = db.query(Document).filter_by(project_id=job.project_id, kind="episode").first()
        if document:
            try:
                episode_data = json.loads(document.data or "{}")
            except (TypeError, json.JSONDecodeError):
                episode_data = {}
            changed = False
            for asset in episode_data.get("assets", []):
                if asset.get("renderJobId") != job.id:
                    continue
                asset.update({
                    "generation_status": "ready" if asset.get("path") else "idle",
                    "generation_error": "",
                    "renderJobId": "",
                })
                changed = True
            if changed:
                document.data = json.dumps(episode_data, ensure_ascii=False)
                document.version = int(document.version or 0) + 1
                document.updated_at = datetime.now().isoformat(timespec="seconds")
    add_operation_log(
        db,
        project_id=job.project_id,
        action="job.cancel",
        status="warning",
        message=f"取消任务：{job.kind}",
        detail={"job_id": job.id, "kind": job.kind, "provider_accepted": provider_accepted},
    )
    db.commit()
    return {"ok": True, "job_id": job.id, "status": job.status}


@router.post("/jobs/{job_id}/reconcile")
async def reconcile_job(job_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Manually query an ambiguous paid task without submitting a new one."""
    job = db.query(Job).filter_by(id=job_id).first()
    if not job or not can_access_project(db, job.project_id, user):
        raise HTTPException(404, "任务不存在")
    if job.status in {"success", "canceled"}:
        return {"ok": True, "job_id": job.id, "status": job.status, "reused": True}
    try:
        result = json.loads(job.result or "{}")
    except (TypeError, json.JSONDecodeError):
        result = {}
    # Video jobs may run on Ark or RunningHub CN.  Never overwrite a persisted
    # RunningHub receipt merely because the Ark-specific key is absent.
    provider_id = _provider_task_id(job, result)
    if job.status == "failed" and not provider_id:
        return {"ok": True, "job_id": job.id, "status": job.status, "reused": True}
    if not provider_id and job.kind not in {"continuous_storyboard_batch", "music_generate_all"}:
        raise HTTPException(409, "缺少供应商任务 ID，无法安全自动对账；重新提交可能产生费用")
    job.status = "reconciling"
    job.error = ""
    db.commit()
    from ..services.media_recovery import reconcile_media_job
    asyncio.create_task(reconcile_media_job(job.id))
    return {"ok": True, "job_id": job.id, "status": "reconciling", "submitted_provider_task": False}


@router.post("/jobs/{job_id}/allow-resubmit")
def allow_job_resubmit(job_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Record explicit user authorization to stop blocking a new paid submission.

    This endpoint never contacts a provider. It only closes an unresolvable
    ``unknown`` receipt after the UI has shown a fee warning and the user has
    confirmed it; the user must then submit the generation action again.
    """
    job = db.query(Job).filter_by(id=job_id).first()
    if not job or not can_access_project(db, job.project_id, user):
        raise HTTPException(404, "任务不存在")
    if job.status != "unknown":
        raise HTTPException(409, "只有状态未知且无法对账的任务可以授权重新提交")
    try:
        result = json.loads(job.result or "{}")
    except (TypeError, json.JSONDecodeError):
        result = {}
    result.update({
        "stage": "resubmit_allowed",
        "message": "用户已确认潜在重复计费风险；本操作未向供应商提交新任务",
        "submitted_provider_task": False,
    })
    job.status = "resubmit_allowed"
    job.result = json.dumps(result, ensure_ascii=False)
    job.error = ""
    add_operation_log(
        db,
        project_id=job.project_id,
        action="job.resubmit.authorized",
        status="warning",
        message=f"已授权重新提交：{job.kind}",
        detail={"job_id": job.id, "kind": job.kind, "submitted_provider_task": False},
    )
    db.commit()
    return {"ok": True, "job_id": job.id, "status": job.status, "submitted_provider_task": False}


def _is_job_canceled(db: Session, job_id: str) -> bool:
    job = db.query(Job).filter_by(id=job_id).first()
    return bool(job and job.status == "canceled")


async def resume_persisted_job(job_id: str) -> bool:
    """服务重启后恢复文本类任务；重新调用模型不会重复写入未完成结果。"""
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(id=job_id).first()
        if not job or job.status in {"success", "failed", "canceled"}:
            return False
        pid, kind, payload = job.project_id, job.kind, get_resume_data(job)
        if kind == "analyze":
            project = db.query(Project).filter_by(id=pid).first()
            script = str(payload.get("script_text") or (project.script_text if project else "")).strip()
            if not script:
                return False
            db.close()
            await _run_analysis(pid, job_id, script)
            return True
        if kind == "generate_prompts":
            doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
            if not doc:
                return False
            episode_data = json.loads(doc.data or "{}")
            db.close()
            await _run_prompt_generation(pid, job_id, episode_data)
            return True
        if kind == "generate_director_statements":
            db.close()
            await _run_director_statement_generation(pid, job_id)
            return True
        return False
    finally:
        if db.is_active:
            db.close()


async def _run_analysis(pid: str, job_id: str, script_text: str):
    """后台执行剧本分析。"""
    from ..database import SessionLocal
    db = SessionLocal()
    try:
        # 更新 job — 开始分析
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({"stage": "analyzing", "message": "正在调用 AI 分析剧本..."}, ensure_ascii=False)
        db.commit()

        # 单段时长上限：与校验器保持一致（Seedance 2.5 → 30s，其余 → 15s）
        if _is_job_canceled(db, job_id):
            return
        project = db.query(Project).filter_by(id=pid).first()
        target_model = (project.target_model or "") if project else ""
        hard_max = 30 if "2.5" in target_model else 15

        doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        current = json.loads(doc.data) if doc else {
            "project": {},
            "episode": {},
            "workflow": {},
            "analysis": {},
            "assets": [],
            "segments": [],
        }
        series_id = project_series_id(project, current)
        reusable_assets = collect_reusable_assets(db, pid, current)
        reusable_summary = reusable_assets_summary(reusable_assets)
        reuse_instruction = ""
        if reusable_summary:
            reuse_instruction = f"""

已有系列资产库（优先复用，不要重复新建同一角色/场景/道具）：
{reusable_summary}

复用规则：
- 剧本中再次出现同一角色、场景、道具或载具时，优先使用已有资产 id。
- 只有资产库中确实没有对应对象时，才创建新资产。
- 角色出现新状态（湿身、受伤、换装、病号服、泳衣、校服、睡衣、制服、战斗服、礼服、防护服、职业装、妆容/发型变化、战损等）时，基于已有主资产创建 state_variant 状态资产。
- 只有剧本明确出现变身、变形、巨大化、缩小、合体、兽形、迷你形态等可见形态变化时，才建立 transformation 状态；普通角色不要预设变身状态。
- 不要因为集数变化、镜头变化或情绪变化，把同一个角色改成新基础资产。"""

        # 精简版导演规则（完整版见 legacy/references/directing-rules.md）
        compact_rules = f"""导演核心规则：
- 原文由系统本地保存与回填：禁止在 JSON 中输出 original_script_text、剧本长句、完整对白或完整原文。每个 segment 只输出 source_anchor：该段开头连续 8-20 个原文字符（不含引号、不要换行）；系统会据此还原完整原文
- 拆分从简：同一场景内只要能在 {hard_max} 秒内一次完成，就合成一段，不强行拆成多段；只有确实超过 {hard_max} 秒或一个连续段里出现多个不可合并的戏剧变化才拆分
- 拆分点只落在自然位置：对白说完、动作完成、反应读完、情绪转折或镜头切换落点；禁止在一句对白说到一半、一个连续动作尚未产生结果处拆分
- 每段只承载一个可读变化：信息揭示、关系改变、行动受阻、决定形成、情绪转折、空间关系改变之一；beat_goal 必须写成一句状态变化，禁止"本段主要表现"套话
- starting_state 写本段开始时人物/空间/情绪的可见状态；ending_beat 写本段结束时已经发生的结果，必须能衔接下一段
- 每个分段的导演阐述（director_description / director_fields）一律留空，不生成
- 时长估算必须按表演节拍相加：duration = dialogue_sec + pause_reaction_sec + action_sec + camera_transition_sec + safety_buffer_sec；五项合计必须等于 duration，允许 0.25 秒以内误差
- dialogue_sec 按实际台词、语速、打断、拖音、哭笑估算；pause_reaction_sec 给眼神、理解、犹豫、震惊、笑点和情绪落点；action_sec 给准备、起势、接触、结果、余势；camera_transition_sec 给空间建立、读图、运镜、转场；safety_buffer_sec 只保留少量呼吸和口型余量
- timing_method 必须说明本段为什么是这个秒数，写出对白/反应/动作/镜头中的至少两项依据；不要写“按字数估算”“简单估算”“根据文本长度”
- forced_split 仅用于超过 {hard_max} 秒上限、模型难以稳定完成、或自然强落点无法合并；为 true 时 split_reason 必须写具体原因；自然分段则 forced_split=false
- 资产类型仅限 character/location/prop/vehicle/sound；基础视觉资产先列普通/干净/默认状态
- 角色资产的 notes 必须从剧本提炼「身份 / 职业 / 性格 / 爱好 / 习惯」，并给出 1 个故事驱动的可见记忆点锚点（如房东→腰间一串钥匙、游戏宅→随身耳机/掌机、急性子粗心→两只袜子颜色不一样）；禁止写「默认状态描述」式的大众脸概括
- 场景资产的 notes 必须写明「谁住在这里 / 谁在这里活动」，并给出至少 1 处符合其身份与爱好的生活痕迹（如游戏宅房间→主机手柄/手办/游戏海报、房东→玄关挂满钥匙）；禁止通用漂亮场景
- 人物、会说话的载具或具备角色性的道具，只要有对白、哭笑、喊叫、呼吸声或其他可听表演，就必须新增实体音色资产：type=sound、sound_kind=voice、voice_scope=entity、character_asset_id=对应发声主体ID（允许 character、vehicle、prop）、voice_profile=年龄感/音色质地/语速/情绪尺度/口音或语言特征、sample_text=可用于试音的一句短对白；同一主体的所有形态共用同一个音色资产；id 建议 V01、V02
- 赛事解说、旁白、画外音、系统倒计时、系统提示、广播、路人群杂、伙伴群声、多人齐声/合声等不对应单一主体的声音，新增全局音色资产：type=sound、sound_kind=voice、voice_scope=global、character_asset_id=""；禁止把它绑定到 location、sound 或其他非发声主体资产
- 含对白的分段 asset_ids 必须同时引用可见角色资产和对应角色音色资产，例如 C01 与 V01；没有对白但有明显呼吸/哭笑/喊叫时也引用音色资产
- 同一角色、地点、道具或载具出现任何会影响画面的可见状态变化时，必须新增状态资产，而不是把多个状态混在同一个资产 notes 里；角色状态包括湿身、服装破损、轻微擦痕、换装、病号服、泳衣、校服、睡衣、制服、战斗服、礼服、防护服、职业装、囚服、妆容/发型变化、年龄阶段变化、表面磨损；场景/道具状态包括修复、破损、发光、雨夜场景、火灾场景、被破坏道具。涉及受伤/划伤时，资产 notes 和 state_changes 必须写成“服装破损、轻微擦痕、疲惫姿态”，禁止写血迹、伤口、流血或暴力过程细节
- 状态识别必须根据剧本文字里的可见结果推导：如果剧本写住院/手术/病房且角色会入镜，需拆“病号服/住院状态”；写游泳/泳池/泳馆/海边下水/潜水，需拆“泳衣/湿身状态”；“地下水、积水、水位、水雾、雨水、洪水”只能作为环境状态，不得误判为角色游泳/下水状态；写上学/训练/比赛/婚礼/执行任务等，需判断校服、训练服、比赛服、礼服、制服或防护服是否成为当前可见状态
- 状态资产仍使用原资产 type，并填写 state_variant=true、base_asset_id=主资产ID、state_name=状态名、state_changes=只变化的服装/发型/妆容/部位/材质/污损/天气/损伤；notes 必须说明“同一身份/脸型/体型比例/基础结构/场地几何，只改变指定状态”
- 每个角色状态必须分类：普通换装/湿身/受伤/战损写 state_kind=appearance、scale_mode=inherit；变身/变形/巨大化/缩小/合体/迷你形态/兽形/机甲形态写 state_kind=transformation。没有这些剧本证据的普通角色禁止创建 transformation 状态
- transformation 必须给出 scale_mode：剧本明确“尺寸/身高不变”时为 inherit；明确给出身高或可换算楼层高度时为 override，并填写 canonical_height_m、scale_evidence、scale_confidence；只写了变身但未证明尺寸时必须为 unknown、canonical_height_m=null，禁止猜测
- 同一分段实际表现变身过程时，asset_ids 必须同时保留变身前和变身后资产，并填写 state_transitions=[{{"from_asset_id":"变身前ID","to_asset_id":"变身后ID","trigger":"剧本证据","timing":"按动作落点"}}]；变身完成后的普通分段只引用当前形态
- 状态资产默认从角色/场景/道具的主资产母图派生；互不依赖的平行状态分别引用同一主资产，例如 C01 -> C01_hospital、C01 -> C01_swimsuit
- 如果新状态必须继承上一状态已经形成的服装、装备或外观变化，必须引用直接父状态，不得退回最初母体；例如 C01 -> C01_race（赛车服和头盔）-> C01_race_dirty（保留赛车服和头盔，只新增赛后污损与疲惫）
- 累积状态的 state_changes 只描述相对直接父状态新增的变化，不重复改写父状态，不得丢失父状态已确定的服装、头盔、装备和结构；禁止循环引用，状态链最多 3 层
- 分段 asset_ids 只引用当前画面实际状态：普通状态引用主资产，湿身/受伤/战损画面引用对应状态资产，不要同时引用主资产和状态资产造成状态污染
- source_anchor 必须是当前段开头的原文短锚点；禁止复制完整剧本或完整对白"""
        system_prompt = f"""你是专业动画剧本分析师与前期拆分规划师。分析剧本，输出JSON（不要代码块）。
{compact_rules}
{reuse_instruction}
格式: {{"overview":"本批剧情摘要150-300字，只总结本批剧情事实、人物变化和悬而未决的信息；不是总导演阐述","assets":[{{"id":"C01","type":"character","name":"名","notes":"默认状态描述","state_variant":false,"base_asset_id":"","state_name":"","state_changes":""}},{{"id":"V01","type":"sound","name":"名 音色","notes":"角色音色资产，用于该角色所有对白和可听表演","status":"","path":"","sound_kind":"voice","character_asset_id":"C01","voice_profile":"清亮但克制的少女声线，中速，情绪爆发时略带气声","sample_text":"你把杯子推过来。"}},{{"id":"C01_wet","type":"character","name":"名 湿身状态","notes":"同一身份、脸型、体型比例和服装基础结构，只增加湿发、湿衣和水痕","state_variant":true,"base_asset_id":"C01","state_name":"湿身","state_changes":"头发湿贴、衣服吸水变深、皮肤有水珠","state_kind":"appearance","scale_mode":"inherit","canonical_height_m":null,"scale_evidence":"","scale_confidence":"high"}},{{"id":"C01_mecha","type":"character","name":"名 完全变身形态","notes":"同一身份的变身后机械形态","state_variant":true,"base_asset_id":"C01","state_name":"完全变身形态","state_changes":"按剧本重组为完整机甲轮廓","state_kind":"transformation","scale_mode":"unknown","canonical_height_m":null,"scale_evidence":"剧本只说明完成变身，未说明尺寸","scale_confidence":"low"}}],"segments":[{{"segment_id":"S01","order":1,"duration":10,"scene":"场景 内/外 日/夜","source_anchor":"本段开头原文短锚点","beat_goal":"状态变化","starting_state":"起始","ending_beat":"落点","timing_breakdown":{{"dialogue_sec":3,"pause_reaction_sec":2,"action_sec":3,"camera_transition_sec":1,"safety_buffer_sec":1}},"timing_method":"3秒完整对白、2秒人物反应、3秒动作完成、1秒镜头调整和1秒口型余量","timing_confidence":"medium","director_description":"","director_fields":{{}},"asset_ids":["C01","C01_mecha","V01"],"state_transitions":[{{"from_asset_id":"C01","to_asset_id":"C01_mecha","trigger":"角色完成变身","timing":"按动作落点"}}],"forced_split":false,"split_reason":""}}]}}"""

        script_batches = _split_script_for_analysis(script_text)
        batch_results: list[dict] = []
        for batch_index, batch_text in enumerate(script_batches, start=1):
            if _is_job_canceled(db, job_id):
                return
            job = db.query(Job).filter_by(id=job_id).first()
            if job and len(script_batches) > 1:
                job.result = json.dumps({
                    "stage": "analyzing",
                    "message": f"长剧本分批分析中：{batch_index}/{len(script_batches)}",
                    "batch": batch_index,
                    "batch_count": len(script_batches),
                }, ensure_ascii=False)
                db.commit()

            prior_registry = _prior_analysis_asset_registry(batch_results)
            cross_batch_rules = ""
            if prior_registry:
                cross_batch_rules = f"""

## 前序批次已登记资产（跨批唯一注册表）
{prior_registry}

跨批硬规则：
- 当前批再次出现同一人物、地点、道具、载具或音色时，直接在 segment.asset_ids 使用注册表中的原 ID；不要再输出一张同义新资产卡。
- 同一角色的迷你形态、兽形、超人形态、机甲/神将形态、换装、战后或损坏形态必须输出为 state_variant，并用 base_asset_id 指向注册表中的对应身份或明确直接父状态；不得建立第二个母体。
- 迷你/兽形/机甲/神将等形态还必须按 transformation 规则输出 scale_mode 和尺寸证据；没有明确尺寸时标 unknown，禁止沿用母体身高冒充已确认值。
- 同一角色跨形态共用同一个角色音色 ID；只有剧本明确说明声线发生本质变化时才新增状态音色。
- 同一地点仅因时间、天气、破坏或战斗阶段变化时建立地点状态资产；名称轻微变化不得另建新地点母体。
"""
            batch_system_prompt = system_prompt + cross_batch_rules
            messages = [
                {"role": "system", "content": batch_system_prompt},
                {"role": "user", "content": batch_text},
            ]
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    if attempt:
                        messages = [
                            {"role": "system", "content": batch_system_prompt + "\n这是纠错重试：只返回完整合法 JSON，绝不复制完整原文或完整对白；每段只给 source_anchor 短锚点。"},
                            {"role": "user", "content": batch_text},
                        ]
                    result_text = await llm_client.chat(messages, max_tokens=16384, reasoning_effort="low")
                    batch_parsed = _clean_analysis_json(result_text)
                    _repair_analysis_asset_schema(batch_parsed)
                    _repair_analysis_voice_scopes(batch_parsed.get("assets", []))
                    _repair_analysis_timing_methods(batch_parsed)
                    # 无论模型是否使用新协议，完整原文都由本地输入回填，永不信任
                    # 模型“转抄”的长文本。这既避免 JSON 转义失败，也确保原文零丢失。
                    _restore_batch_original_text(batch_parsed, batch_text)
                    batch_results.append(batch_parsed)
                    last_error = None
                    break
                except (json.JSONDecodeError, ValueError) as exc:
                    last_error = exc
                    logger.warning("长剧本第 %s/%s 批第 %s 次解析失败: %s", batch_index, len(script_batches), attempt + 1, exc)
            if last_error is not None:
                raise last_error

        parsed = _merge_analysis_batches(batch_results, script_text)
        if _is_job_canceled(db, job_id):
            return

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({"stage": "directing_overview", "message": "正在综合全剧，起草专业总导演阐述…"}, ensure_ascii=False)
            db.commit()
        parsed["overview"] = await _generate_director_overview_draft(project, parsed, script_text)
        if _is_job_canceled(db, job_id):
            return

        # 更新 job — 正在解析
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({"stage": "parsing", "message": "正在解析分析结果..."}, ensure_ascii=False)
        db.commit()

        _ensure_context_state_assets(parsed)
        _normalize_state_asset_bases(parsed.get("assets", []))
        parsed["segments"] = _enforce_segment_duration_limit(parsed.get("segments", []), hard_max)

        # 分段导演阐述留空：强制清空 director_description 与 director_fields
        for seg in parsed.get("segments", []):
            seg["director_description"] = ""
            seg["director_fields"] = {}

        merged_assets, reuse_meta = merge_assets_with_reuse(
            parsed.get("assets", []),
            parsed.get("segments", []),
            reusable_assets,
            series_id,
        )
        _repair_analysis_voice_scopes(merged_assets)
        _repair_analysis_variant_lineage(merged_assets)
        _repair_analysis_variant_types(merged_assets)
        _classify_analysis_state_scales({"assets": merged_assets, "segments": parsed.get("segments", [])})
        _repair_segment_character_and_voice_refs(merged_assets, parsed.get("segments", []))
        _normalize_segment_state_asset_refs(merged_assets, parsed.get("segments", []))
        relation_meta = reconcile_asset_relations(
            merged_assets,
            parsed.get("segments", []),
            reusable_assets,
            series_id,
        )
        reuse_meta["reused_asset_count"] = int(reuse_meta.get("reused_asset_count") or 0) + int(
            relation_meta.get("reused_asset_count") or 0
        )
        reuse_meta["repaired_relation_count"] = int(relation_meta.get("repaired_relation_count") or 0)
        _repair_segment_character_and_voice_refs(merged_assets, parsed.get("segments", []))
        _normalize_segment_state_asset_refs(merged_assets, parsed.get("segments", []))
        total_duration = sum(s.get("duration", 0) for s in parsed.get("segments", []))
        validation_payload = {
            **current,
            "project": {
                **current.get("project", {}),
                "series_id": series_id,
            },
            "episode": {
                **current.get("episode", {}),
                "series_id": series_id,
                "director_overview": parsed.get("overview", ""),
                "director_overview_status": (
                    "needs_reconfirm"
                    if current.get("episode", {}).get("director_overview_confirmed_hash")
                    else "draft"
                ),
                "director_overview_source": "ai",
                "director_overview_version": int(current.get("episode", {}).get("director_overview_version") or 0) + 1,
                "director_overview_draft_hash": stable_fingerprint({"text": parsed.get("overview", "")}),
                "target_model": target_model or current.get("episode", {}).get("target_model", "Seedance 2.0"),
            },
            "analysis": {
                **current.get("analysis", {}),
                "estimated_total_duration_sec": total_duration,
                "duration_method": "按各分段 timing_breakdown 五项合计",
            },
            "asset_reuse": reuse_meta,
            "assets": merged_assets,
            "segments": parsed.get("segments", []),
        }

        # 用完整 episode 结构校验，避免扁平 AI 返回导致模型版本/总阐述读取错误。
        from ..validators import partition_analysis_validation_errors, preproduction_errors
        from ..services.analysis_validation import repair_analysis_validation

        def normalize_candidate(payload):
            _repair_analysis_asset_schema(payload)
            candidate_assets = payload.get("assets", [])
            candidate_segments = payload.get("segments", [])
            _repair_analysis_voice_scopes(candidate_assets)
            relation_meta = reconcile_asset_relations(
                candidate_assets,
                candidate_segments,
                reusable_assets,
                series_id,
            )
            _repair_analysis_variant_lineage(candidate_assets)
            _repair_analysis_variant_types(candidate_assets)
            _classify_analysis_state_scales(payload)
            _repair_segment_character_and_voice_refs(candidate_assets, candidate_segments)
            _normalize_segment_state_asset_refs(candidate_assets, candidate_segments)
            _repair_analysis_timing_methods(payload)
            asset_reuse = payload.setdefault("asset_reuse", {"series_id": series_id})
            asset_reuse["repaired_relation_count"] = int(asset_reuse.get("repaired_relation_count") or 0) + int(
                relation_meta.get("repaired_relation_count") or 0
            )
            asset_reuse["reused_asset_count"] = int(asset_reuse.get("reused_asset_count") or 0) + int(
                relation_meta.get("reused_asset_count") or 0
            )

        def repair_progress(payload, history, attempt, errors):
            pending_job = db.query(Job).filter_by(id=job_id).first()
            if pending_job and pending_job.status != "canceled":
                pending_job.result = json.dumps({
                    "stage": "repairing", "message": f"正在修正资产关系并复核（第 {attempt}/2 轮）",
                    "candidate": payload, "repair_history": history, "blocking_errors": errors,
                }, ensure_ascii=False)
                db.commit()

        validation_payload, repair_history = await repair_analysis_validation(
            validation_payload, script_text, llm_client, normalize_candidate,
            repair_progress, lambda: _is_job_canceled(db, job_id),
        )
        merged_assets = validation_payload["assets"]
        validation_payload.setdefault("analysis", {})["validation_repair_history"] = repair_history
        errors = preproduction_errors(validation_payload, script_text)
        blocking_errors, validation_warnings = partition_analysis_validation_errors(errors)
        if _is_job_canceled(db, job_id):
            return

        # 结构、原文、时长或资产引用错误会污染全部下游。失败候选不得覆盖上一次
        # 已保存的有效 Episode，也不得写入系列资产库；用户修正后可重新分析。
        if blocking_errors:
            summary = f"剧本分析结果未通过制作校验（{len(blocking_errors)} 项）"
            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                job.status = "failed"
                job.error = summary + "：" + "；".join(blocking_errors[:8])
                job.result = json.dumps({
                    "stage": "validation_failed",
                    "message": summary,
                    "blocking_errors": blocking_errors,
                    "warnings": validation_warnings,
                    "candidate_segment_count": len(parsed.get("segments", [])),
                    "candidate_asset_count": len(merged_assets),
                    "candidate": validation_payload,
                    "repair_history": repair_history,
                    "preserved_previous_result": True,
                }, ensure_ascii=False)
            add_operation_log(
                db,
                project_id=pid,
                action="ai.analyze.validation_failed",
                status="failed",
                message=summary,
                detail={
                    "job_id": job_id,
                    "blocking_errors": blocking_errors,
                    "warnings": validation_warnings,
                    "preserved_previous_result": True,
                },
            )
            db.commit()
            return

        # 保存结果
        if doc:
            doc.data = json.dumps(validation_payload, ensure_ascii=False)
            doc.version = doc.version + 1
            doc.updated_at = datetime.now().isoformat(timespec="seconds")
        save_assets_to_series_library(series_id, merged_assets)

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({"stage": "done",
                                      "overview": parsed.get("overview", ""),
                                      "asset_count": len(merged_assets),
                                      "reused_asset_count": reuse_meta.get("reused_asset_count", 0),
                                      "segment_count": len(parsed.get("segments", [])),
                                      "errors": validation_warnings,
                                      "warnings": validation_warnings,
                                      "blocking_errors": [],
                                      "repair_history": repair_history}, ensure_ascii=False)
        add_operation_log(
            db,
            project_id=pid,
            action="ai.analyze.complete",
            status="warning" if validation_warnings else "success",
            message=(
                f"剧本完整性校验通过（{len(validation_warnings)} 项后续制作提醒）：{len(parsed.get('segments', []))} 段、{len(merged_assets)} 项资产"
                if validation_warnings else
                f"剧本分析完成：{len(parsed.get('segments', []))} 段、{len(merged_assets)} 项资产"
            ),
            detail={"job_id": job_id, "segment_count": len(parsed.get("segments", [])), "asset_count": len(merged_assets), "validation_warnings": validation_warnings},
        )
        db.commit()
    except Exception as e:
        try:
            job2 = db.query(Job).filter_by(id=job_id).first()
            if job2 and job2.status != "canceled":
                job2.status = "failed"
                job2.error = str(e)
                job2.result = json.dumps({"stage": "error", "error": str(e)}, ensure_ascii=False)
                add_operation_log(
                    db,
                    project_id=pid,
                    action="ai.analyze.failed",
                    status="failed",
                    message="剧本分析失败",
                    detail={"job_id": job_id, "error": str(e)[:500]},
                )
            db.commit()
        except Exception:
            pass
    finally:
        db.close()


def _clean_prompt_output(raw: str) -> str:
    """清理 LLM 输出的提示词：去掉代码块标记、提取代码块内实际内容。"""
    import re
    text = raw.strip()

    # ── 如果输出包含分段分隔标记，保留分隔结构，只去掉 ``` 标记 ──
    if re.search(r"=+\s*\S+\s*=+", text):
        # 去掉所有 ``` 代码块标记，保留分隔符和内容
        text = re.sub(r"```(?:text|json|python|markdown)?\s*", "", text)
        return text.strip()

    # ── 否则按原有逻辑：提取代码块内实际内容 ──
    code_block_patterns = [
        re.compile(r"```(?:text)?\s*\n(.*?)```", re.DOTALL),
        re.compile(r"```(?:text)?\s*(.*?)```", re.DOTALL),
    ]
    for pat in code_block_patterns:
        matches = pat.findall(text)
        if matches:
            candidates = [m.strip() for m in matches if m.strip()]
            if candidates:
                real_candidates = [
                    c for c in candidates
                    if not c.startswith("生成规格") or "生成规格" not in c[:20]
                ]
                if real_candidates:
                    text = real_candidates[-1]
                else:
                    text = candidates[-1]
                break

    # 去掉开头/结尾的代码块标记
    for prefix in ("```text", "```"):
        if text.startswith(prefix):
            lines = text.split("\n")
            text = "\n".join(lines[1:]) if len(lines) > 1 else text[len(prefix):]
    for suffix in ("```",):
        if text.rstrip().endswith(suffix):
            text = text.rstrip()[:-(len(suffix))].rstrip()

    return text.strip()


def _prompt_declares_wrong_duration(prompt: str, expected_duration: int | float | None) -> bool:
    """检查模型是否把既定分段时长擅自写错。"""
    if not expected_duration:
        return False
    # 只检查“总时长”声明；时间轴应由模型完整重写，不能用字符串替换数字。
    match = re.search(r"总时长\s*[：:]\s*(\d+(?:\.\d+)?)\s*(?:秒|s\b)", prompt or "", flags=re.IGNORECASE)
    if not match:
        return False
    return abs(float(match.group(1)) - float(expected_duration)) > 0.25


def _looks_like_thinking(text: str) -> bool:
    """检测 LLM 输出是否看起来像思考过程而非最终提示词。"""
    # 中英文思考标记
    thinking_markers = [
        # 中文
        "用户要求为", "先分析", "我需要", "等等，用户",
        "让我", "我认为", "考虑到", "现在来分析",
        "根据 Skill", "按照规则", "我应该",
        # 英文 (DeepSeek reasoning models often output thinking in English)
        "Let me", "First,", "I need to", "Wait,",
        "I think", "Looking at", "The user",
        "Based on the", "According to",
        "I'll", "I should", "I will",
        "Okay,", "Alright,", "Now I",
        "This segment", "The segment",
        "To generate", "For this",
    ]
    stripped = text.strip()
    # 如果开头就是思考标记，判定为思考泄漏
    for marker in thinking_markers:
        if stripped.startswith(marker):
            return True

    # 如果文本极长（>3000 字）且包含元讨论关键词，也可能混入了思考
    meta_keywords = [
        "规则层级", "硬约束：", "Skill 输出契约",
        "rule hierarchy", "hard constraint", "skill output",
        "reasoning", "analysis:", "let me break",
        "step by step", "first, let's",
    ]
    if len(text) > 3000 and any(kw.lower() in text.lower() for kw in meta_keywords):
        return True

    # 如果开头几行像是英文元分析（以名词短语+冒号开头，如 "Analysis:"）
    first_lines = stripped.split("\n")[:5]
    english_meta_patterns = [
        "analysis:", "reasoning:", "approach:", "strategy:",
        "breakdown:", "plan:", "step 1", "step 2",
    ]
    for line in first_lines:
        line_lower = line.strip().lower()
        for pat in english_meta_patterns:
            if line_lower.startswith(pat):
                return True

    return False


async def _run_prompt_generation(pid: str, job_id: str, episode_data: dict):
    """后台生成视频提示词 — 分批调用多模态，输出全部段落的提示词。

    流程：
    1. 读取完整剧本原文
    2. 收集全部资产图片（去重）
    3. 每批最多 8 段，逐批构建多模态消息（Skill + 全文 + 该批段落 + 关联资产图片）
    4. 每批解析分隔标记，合并为全部段落的提示词

    分批原因：一次请求输出过多段落会显著拉长首次可见进度的时间，并放大失败后的
    重试成本。固定小批次可更早反馈进度，并缩短失败恢复边界。
    """
    from ..database import SessionLocal
    db = SessionLocal()
    try:
        segments = episode_data.get("segments", [])
        overview = episode_data.get("episode", {}).get("director_overview", "")
        visual_style = get_project_visual_style(db, pid)
        total = len(segments)

        assets = episode_data.get("assets", [])
        asset_map: dict[str, dict] = {a.get("id", ""): a for a in assets}

        # 导演方法只参与“导演讨论 → 导演阐述”阶段；这里选择视频生成写法。
        selected_skill_id, skill_text = _require_video_prompt_skill(db, pid)

        project = db.query(Project).filter_by(id=pid).first()
        full_script = project.script_text if project else ""

        # 美术定调锚点图（可选）：无文档/无 ready 锚点时为空 dict，本函数行为与改造前一致。
        anchors = _load_art_direction_anchors(db, pid)
        global_visual_text = _published_global_visual_prompt_text(db, pid)

        # ── 更新进度 ──
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({
                "progress": 0, "total": total,
                "stage": "generating",
                "message": f"正在生成 {total} 段提示词…",
                "project_visual_style": visual_style,
            }, ensure_ascii=False)
        db.commit()

        # ── 分批调用：输出预算随提示词模式变化 ──
        # 即使模型理论输出上限很高，也不能让长剧本长期停在 0/N。
        CHUNK_SIZE = min(total, PROMPT_GENERATION_CHUNK_MAX_SEGMENTS)
        _mode = (settings.prompt_detail_mode or "auto").strip()
        if _mode in ("电影", "movie", "full", "详细"):
            CHUNK_MAX_TOKENS = 60000
        elif _mode in ("标准", "standard"):
            CHUNK_MAX_TOKENS = 40000
        else:
            CHUNK_MAX_TOKENS = 20000
        fallback_text_only = False
        parsed: dict[str, str] = {}

        for chunk_start in range(0, total, CHUNK_SIZE):
            if _is_job_canceled(db, job_id):
                return
            chunk = segments[chunk_start:chunk_start + CHUNK_SIZE]
            chunk_end = min(chunk_start + CHUNK_SIZE, total)

            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                job.result = json.dumps({
                    "progress": chunk_start, "total": total,
                    "stage": "generating",
                    "message": f"正在生成第 {chunk_start + 1}–{chunk_end} 段提示词（共 {total} 段）…",
                    "project_visual_style": visual_style,
                }, ensure_ascii=False)
            db.commit()

            messages = _build_batch_multimodal_prompt(
                skill_text=skill_text,
                full_script=full_script,
                overview=overview,
                visual_style=visual_style,
                segments=chunk,
                asset_map=asset_map,
                pid=pid,
                art_anchors=anchors,
                global_visual_text=global_visual_text,
            )

            try:
                raw = await llm_client.chat(messages, max_tokens=CHUNK_MAX_TOKENS, reasoning_effort="low")
            except Exception as e:
                logger.warning("第 %d–%d 段多模态生成失败，降级纯文本: %s", chunk_start + 1, chunk_end, e)
                fallback_text_only = True
                raw = await llm_client.chat(_messages_without_images(messages), max_tokens=CHUNK_MAX_TOKENS, reasoning_effort="low")
            if _is_job_canceled(db, job_id):
                return
            cleaned = _clean_prompt_output(raw)

            # 检测思考泄漏 → 重试
            if _looks_like_thinking(cleaned) or not cleaned:
                logger.warning("第 %d–%d 段疑似思考泄漏，重试…", chunk_start + 1, chunk_end)
                strict_messages = [
                    {"role": "system", "content": "你是视频提示词生成器。只输出最终提示词文本，禁止输出思考过程、分析或解释。严格使用 ========== segment_id ========== 作为段落分隔标记。"},
                    {"role": "user", "content": cleaned if cleaned else "请重新生成所有段落的提示词。"},
                ]
                raw2 = await llm_client.chat(strict_messages, max_tokens=CHUNK_MAX_TOKENS, reasoning_effort="low")
                cleaned = _clean_prompt_output(raw2)
                if _is_job_canceled(db, job_id):
                    return

            chunk_parsed = _parse_batch_output(cleaned, chunk)
            chunk_voice_tags = _voice_tag_map_for_segments(chunk, asset_map)
            for segment in chunk:
                sid = segment.get("segment_id", "")
                if sid and chunk_parsed.get(sid):
                    allowed_audio_tags = {
                        chunk_voice_tags[asset_id]
                        for asset_id in segment.get("asset_ids", [])
                        if asset_id in chunk_voice_tags
                    }
                    normalized_prompt = _ensure_shot_plan_contract(
                        chunk_parsed[sid], sid, segment.get("duration"),
                    )
                    chunk_parsed[sid] = _strip_unavailable_audio_refs(
                        normalized_prompt, allowed_audio_tags,
                    )
            parsed.update(chunk_parsed)
            logger.info("分批生成进度：已解析 %d/%d 段", len(parsed), total)

        # ── 汇总为 results ──
        results: list[dict] = []
        for seg in segments:
            sid = seg.get("segment_id", "")
            prompt = parsed.get(sid, "")
            if prompt:
                provenance = _video_prompt_provenance(
                    skill_id=selected_skill_id,
                    skill_text=skill_text,
                    visual_style=visual_style,
                    segment=seg,
                    asset_map=asset_map,
                    art_anchors=anchors,
                    director_overview=overview,
                    global_visual_text=global_visual_text,
                    full_script=full_script,
                )
                provenance["prompt_hash"] = stable_fingerprint(prompt)
                results.append({
                    "segment_id": sid,
                    "order": seg.get("order"),
                    "prompt": prompt,
                    "scene": seg.get("scene", ""),
                    "duration": seg.get("duration"),
                    "provenance": provenance,
                })
            else:
                results.append({
                    "segment_id": sid,
                    "order": seg.get("order"),
                    "prompt": "",
                    "scene": seg.get("scene", ""),
                    "duration": seg.get("duration"),
                    "_skipped": True,
                    "_reason": "批量输出中未找到该段提示词",
                })

        # ── 一次性保存 ──
        doc = db.query(Document).filter_by(project_id=pid, kind="prompts").first()
        previous_prompts: dict[str, str] = {}
        if doc:
            try:
                previous_prompts = {
                    str(item.get("segment_id") or ""): str(item.get("prompt") or "")
                    for item in json.loads(doc.data).get("prompts", [])
                    if isinstance(item, dict) and item.get("segment_id")
                }
            except (TypeError, json.JSONDecodeError):
                previous_prompts = {}
        if doc:
            doc.data = json.dumps({"prompts": results}, ensure_ascii=False)
            doc.version = doc.version + 1
        else:
            db.add(Document(project_id=pid, kind="prompts",
                           data=json.dumps({"prompts": results}, ensure_ascii=False), version=1))

        storyboard_doc = db.query(Document).filter_by(project_id=pid, kind="storyboard").first()
        if storyboard_doc:
            try:
                storyboard_data = json.loads(storyboard_doc.data)
            except (TypeError, json.JSONDecodeError):
                storyboard_data = {}
            if _sync_storyboard_prompt_nodes(storyboard_data, results, previous_prompts):
                storyboard_doc.data = json.dumps(storyboard_data, ensure_ascii=False)
                storyboard_doc.version = storyboard_doc.version + 1

        skipped = [p for p in results if p.get("_skipped")]
        ok_count = len(results) - len(skipped)
        if _is_job_canceled(db, job_id):
            return
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({
                "count": ok_count, "total": total, "progress": total,
                "stage": "done",
                "fallback_text_only": fallback_text_only,
                "project_visual_style": visual_style,
                "skipped": [{"segment_id": p["segment_id"], "reason": p.get("_reason", "")} for p in skipped],
            }, ensure_ascii=False)
        add_operation_log(
            db,
            project_id=pid,
            action="ai.prompts.complete",
            message=f"视频提示词生成完成：{ok_count}/{total} 段",
            detail={
                "job_id": job_id,
                "success_count": ok_count,
                "total": total,
                "skipped": len(skipped),
                "fallback_text_only": fallback_text_only,
                "project_visual_style": visual_style,
            },
        )
        db.commit()
    except Exception as e:
        try:
            job2 = db.query(Job).filter_by(id=job_id).first()
            if job2 and job2.status != "canceled":
                job2.status = "failed"
                job2.error = str(e)
                job2.result = json.dumps({"stage": "error", "error": str(e)}, ensure_ascii=False)
                add_operation_log(
                    db,
                    project_id=pid,
                    action="ai.prompts.failed",
                    status="failed",
                    message="视频提示词生成失败",
                    detail={"job_id": job_id, "error": str(e)[:500]},
                )
            db.commit()
        except Exception:
            pass
    finally:
        db.close()


def _infer_prompt_shot_count(prompt: str) -> int:
    """补齐历史/模型漏写的镜头数，规则与构图端保持一致。"""
    for pattern in (r"镜头数\s*[：:]\s*(\d+)", r"镜头数量\s*[：:]\s*(\d+)", r"(\d+)\s*个镜头"):
        match = re.search(pattern, prompt)
        if match:
            return max(1, min(int(match.group(1)), 6))
    if re.search(r"单一无内部剪辑|单一连续镜头|单镜头|只有\s*1\s*个镜头", prompt):
        return 1
    numbered = {int(value) for value in re.findall(r"(?:^|\n)\s*镜头\s*(\d+)\s*[：:]", prompt)}
    if len(numbered) > 1:
        return min(len(numbered), 6)
    transitions = re.findall(r"(?:硬切|切至|切换至|转至|→)", prompt)
    return min(len(transitions) + 1, 6) if transitions else 1


def _has_usable_shot_plan(prompt: str) -> bool:
    """拒绝只有 GEO/站位图、没有可拍摄镜头的单条重生成结果。"""
    text = prompt or ""
    explicit_plan = bool(
        # 模型常用 Markdown 标题与列表：`## 镜头规划`、`- **镜头 1**：…`。
        # 两者都是有效交付，不能因格式而触发无意义的第二次 API 请求。
        re.search(r"(?:^|\n)\s*(?:#{1,6}\s*)?(?:\*\*)?镜头规划(?:\*\*)?\s*(?:\n|$)", text)
        and re.search(r"(?:^|\n)\s*(?:[-*+]\s*)?(?:\*\*)?镜头\s*1(?:\*\*)?\s*[：:]\s*.+", text)
    )
    # 兼容模型的“首帧 + 时间轴”写法：它是可执行视频提示词，不能为了标题格式
    # 再次调用模型并最终把无关 Kimi 鉴权错误显示给用户。
    timeline_plan = bool(
        re.search(r"镜头数\s*[：:]\s*\d+", text)
        and re.search(r"(?:首帧|关键帧)", text)
        and re.search(r"(?:时间轴|\d+(?:\.\d+)?s\s*[—–-]\s*\d+(?:\.\d+)?s)", text)
    )
    return explicit_plan or timeline_plan


def _ensure_shot_plan_contract(prompt: str, segment_id: str, duration: int | float | None) -> str:
    """保存前兜底结构化镜头规格，避免构图端再从整段文案猜测。"""
    text = (prompt or "").strip()
    if not text:
        return text
    count = _infer_prompt_shot_count(text)
    duration_text = f"{duration}s" if duration else "使用片段时长"
    spec = f"片段：{segment_id}；镜头数：{count}；总时长：{duration_text}；画幅：16:9。"

    # 旧逻辑会在“已有生成规格”时先追加、随后再次插入，最终让同一规格
    # 重复两到三遍。生成规格是机器可读头，只保留唯一的一份，正文不动。
    lines = text.splitlines()
    normalized_lines: list[str] = []
    for line in lines:
        compact = re.sub(r"\s+", "", line)
        if compact == "生成规格":
            continue
        if all(token in compact for token in ("片段：", "镜头数：", "总时长：", "画幅：")):
            continue
        normalized_lines.append(line)
    body = "\n".join(normalized_lines).strip()
    text = f"生成规格\n{spec}\n\n{body}".strip()

    # 新生成会有详细镜头规划；这是对旧提示词/偶发漏项的最小兼容补齐，避免
    # 伪造新的剧情动作，同时让构图检查图仍能根据确定数量稳定排版。
    if not re.search(r"(?:^|\n)\s*镜头规划\s*$", text, re.MULTILINE):
        text += f"\n\n镜头规划\n镜头 1：按上述场面调度的起始关键帧构图。"
        for index in range(2, count + 1):
            text += f"\n镜头 {index}：按上述镜头变化后的关键帧构图。"
    return text.strip()


def _parse_batch_output(raw: str, segments: list[dict]) -> dict[str, str]:
    """解析批量输出，按 ========== segment_id ========== 分隔。

    返回 {segment_id: prompt_text} 映射。
    """
    import re
    result: dict[str, str] = {}

    # 收集所有已知的 segment_id
    known_ids = {s.get("segment_id", "") for s in segments if s.get("segment_id")}

    logger.info("_parse_batch_output: text长度=%d known_ids=%s", len(raw), known_ids)

    # 用正则匹配 ========== EP001-Sxxx ========== 分隔符
    pattern = re.compile(r"=+\s*(\S+)\s*=+\s*\n?")
    parts = pattern.split(raw)

    # parts[0] = 分隔符前的内容（忽略）
    # parts[1] = segment_id, parts[2] = prompt, parts[3] = segment_id, ...
    for i in range(1, len(parts), 2):
        sid = parts[i].strip()
        prompt = parts[i + 1].strip() if i + 1 < len(parts) else ""
        if sid in known_ids and prompt:
            result[sid] = prompt

    # 如果正则匹配失败，尝试用 markdown 标题匹配
    if not result:
        logger.warning("正则解析失败，尝试 markdown 标题匹配")
        for sid in known_ids:
            m = re.search(rf"#+\s*{re.escape(sid)}[\s\S]*?(?=#+\s*(?:{ '|'.join(map(re.escape, known_ids)) }|$))", raw)
            if m:
                result[sid] = m.group(0).split("\n", 1)[1].strip() if "\n" in m.group(0) else m.group(0).strip()

    logger.info("_parse_batch_output: 解析到 %d 段提示词", len(result))
    return result
