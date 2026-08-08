"""从 legacy 迁移的校验和工具函数。"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

TIMING_KEYS = (
    "dialogue_sec",
    "pause_reaction_sec",
    "action_sec",
    "camera_transition_sec",
    "safety_buffer_sec",
)
DIRECTOR_FIELDS = (
    "emotion_intent",
    "spatial_relationship",
    "camera_must_show",
    "performance_scale",
)
DIRECTOR_FIELD_LABELS = {
    "emotion_intent": "情绪",
    "spatial_relationship": "空间",
    "camera_must_show": "镜头",
    "performance_scale": "表演",
}
ASSET_FOLDERS = {
    "character": "characters",
    "location": "locations",
    "prop": "props",
    "vehicle": "vehicles",
}
ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


def normalize_text(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def as_number(value: object) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def compose_director_description(fields: dict) -> str:
    return "\n".join(
        f"{label}：{str(fields.get(key, '')).strip()}"
        for key, label in DIRECTOR_FIELD_LABELS.items()
    )


def safe_name(value: str, fallback: str = "asset") -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", value.strip()).strip(". ")
    return value or fallback


def preproduction_hash(data: dict) -> str:
    snapshot = {
        "episode": {"director_overview": data.get("episode", {}).get("director_overview", "")},
        "assets": [
            {key: item.get(key) for key in ("id", "type", "name", "path", "status", "notes")}
            for item in data.get("assets", [])
        ],
        "segments": [
            {
                key: item.get(key)
                for key in (
                    "segment_id", "order", "duration", "scene", "original_script_text",
                    "beat_goal", "starting_state", "ending_beat", "director_description",
                    "director_fields", "timing_breakdown", "timing_confidence",
                    "asset_ids", "forced_split", "split_reason",
                )
            }
            for item in data.get("segments", [])
        ],
    }
    encoded = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_original_text(segments: list[dict], script_text: str, errors: list[str]) -> None:
    joined = "".join(str(seg.get("original_script_text", "")) for seg in segments)
    if joined != script_text:
        errors.append("分段原文拼接后与原始剧本不完全一致；不得删字、改字或改换行")


def validate_assets(data: dict, errors: list[str]) -> None:
    assets = data.get("assets", [])
    known: dict[str, dict] = {}
    used: set[str] = set()
    for asset in assets:
        aid = str(asset.get("id", "")).strip()
        if not aid:
            errors.append("存在缺少 id 的资产")
            continue
        if aid in known:
            errors.append(f"资产编号重复：{aid}")
        known[aid] = asset
        if asset.get("type") not in {"character", "location", "prop", "vehicle"}:
            errors.append(f"{aid} 资产类型无效：{asset.get('type')}")
        status = asset.get("status")
        if status not in {"ready", "none"}:
            errors.append(f"{aid} {asset.get('name', '')} 尚未提供参考图或明确标记为「无资产」")
    for segment in data.get("segments", []):
        sid = str(segment.get("segment_id", ""))
        ids = set(map(str, segment.get("asset_ids", [])))
        used.update(ids)
        unknown = sorted(ids - set(known))
        if unknown:
            errors.append(f"{sid} 引用了未知资产：{', '.join(unknown)}")
    unused = sorted(set(known) - used)
    for aid in unused:
        asset = known[aid]
        if not asset.get("episode_level"):
            errors.append(f"{aid} {asset.get('name', '')} 未被任何分段引用；若仅为整集资料请设置 episode_level=true")


def validate_timing(segment: dict, sid: str, duration: float | None, errors: list[str]) -> None:
    timing = segment.get("timing_breakdown")
    if not isinstance(timing, dict):
        errors.append(f"{sid} 缺少 timing_breakdown 表演时长拆解")
        return
    values: list[float] = []
    for key in TIMING_KEYS:
        value = as_number(timing.get(key))
        if value is None or value < 0:
            errors.append(f"{sid} timing_breakdown.{key} 必须是非负数")
            return
        values.append(value)
    if duration is not None and abs(sum(values) - duration) > 0.25:
        errors.append(f"{sid} 时长拆解合计 {sum(values):g}s 与分段时长 {duration:g}s 不一致")
    if segment.get("timing_confidence") not in {"low", "medium", "high"}:
        errors.append(f"{sid} timing_confidence 必须为 low、medium 或 high")
    if not str(segment.get("timing_method", "")).strip():
        errors.append(f"{sid} 缺少 timing_method")


def validate_directing(segment: dict, sid: str, errors: list[str]) -> None:
    for key in ("beat_goal", "starting_state", "ending_beat"):
        if not str(segment.get(key, "")).strip():
            errors.append(f"{sid} 缺少 {key}")
    goal = str(segment.get("beat_goal", "")).strip()
    if goal:
        if len(goal) > 70:
            errors.append(f"{sid} 戏剧目标必须是一句 70 字以内的状态变化总结")
        if re.match(r"^(本段|这一段|该片段)(主要)?(表现|讲述|描述|呈现|内容是)", goal):
            errors.append(f"{sid} 戏剧目标含模板套话")
        if len(normalize_text(goal)) >= 8 and normalize_text(goal) in normalize_text(segment.get("original_script_text", "")):
            errors.append(f"{sid} 戏剧目标直接重复剧本原文")
    description = str(segment.get("director_description", "")).strip()
    if not description:
        errors.append(f"{sid} 导演阐述为空")
    else:
        limit = 500 if segment.get("director_text_edited") else 320
        if len(description) > limit:
            errors.append(f"{sid} 导演阐述超过 {limit} 字")
    fields = segment.get("director_fields")
    if not isinstance(fields, dict):
        errors.append(f"{sid} 缺少结构化 director_fields")
        return
    missing = [key for key in DIRECTOR_FIELDS if not str(fields.get(key, "")).strip()]
    if missing:
        errors.append(f"{sid} 导演阐述缺少执行项：{', '.join(missing)}")
        return
    for key in DIRECTOR_FIELDS:
        value = str(fields[key]).strip()
        if len(value) > 100:
            errors.append(f"{sid} director_fields.{key} 必须控制在 100 字以内")
    if not re.search(r"夸张|克制", str(fields["performance_scale"])):
        errors.append(f"{sid} performance_scale 必须明确写「夸张」或「克制」")
    if not re.search(r"镜头|特写|近景|中景|全景|远景|俯拍|仰拍|跟拍|推镜|拉镜|固定|手持", str(fields["camera_must_show"])):
        errors.append(f"{sid} camera_must_show 必须明确至少一个必拍镜头或景别")


def preproduction_errors(data: dict, script_text: str = "") -> list[str]:
    """完整的制作准备校验。script_text 可选传入原始剧本原文用于逐字符校验。"""
    errors: list[str] = []
    segments = data.get("segments", [])
    if not segments:
        return errors  # 空数据不校验

    overview = str(data.get("episode", {}).get("director_overview", "")).strip()
    if len(overview) < 180:
        errors.append("整集导演总阐述过短；必须覆盖主题、情绪弧、表演、空间、摄影、光色、声音和节奏策略")

    if script_text:
        validate_original_text(segments, script_text, errors)
    validate_assets(data, errors)

    episode_id = str(data.get("episode", {}).get("episode_id", ""))
    model = str(data.get("episode", {}).get("target_model", "Seedance 2.0"))
    hard_max = 30 if "2.5" in model else 15
    ordered = sorted(segments, key=lambda item: item.get("order", 0))

    for segment in ordered:
        sid = str(segment.get("segment_id", ""))
        duration = as_number(segment.get("duration"))
        if duration is None:
            errors.append(f"{sid} 时长无效")
        elif not 4 <= duration <= hard_max:
            errors.append(f"{sid} 时长 {duration:g}s 超出 {model} 的 4–{hard_max}s")
        if not str(segment.get("scene", "")).strip() or "???" in str(segment.get("scene", "")):
            errors.append(f"{sid} 场景字段为空或存在乱码")
        validate_timing(segment, sid, duration, errors)
        validate_directing(segment, sid, errors)

    total = sum(as_number(seg.get("duration")) or 0 for seg in ordered)
    declared = as_number(data.get("analysis", {}).get("estimated_total_duration_sec"))
    if declared is not None and abs(total - declared) > 0.25:
        errors.append(f"整集预估 {declared:g}s 与分段合计 {total:g}s 不一致")

    return errors
