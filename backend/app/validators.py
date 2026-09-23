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
VAGUE_TIMING_METHOD_RE = re.compile(
    r"按字数|根据字数|文本长度|简单估算|粗略估算|大概估算|模型估算|系统估算|依据$|按节奏$"
)
TEMPLATE_SPLIT_REASON_RE = re.compile(
    r"剧情需要|节奏需要|方便生成|自然分段|模型限制$|时长限制$|超过上限$|需要拆分$"
)
CHARACTER_STATE_REQUIREMENTS: tuple[tuple[re.Pattern[str], re.Pattern[str], str], ...] = (
    (re.compile(r"住院|病房|手术|病床|医院"), re.compile(r"病号服|住院服|手术服|住院状态"), "病号服/住院状态"),
    (re.compile(r"游泳|泳池|泳馆|海边下水|潜水"), re.compile(r"泳衣|泳装|潜水服|湿身"), "泳衣/湿身状态"),
    # “上学/战斗/卧室”等情境并不必然意味着换装；只有剧本明确写出服装时才强制拆状态。
    (re.compile(r"校服|学生装"), re.compile(r"校服|学生装"), "校服状态"),
    (re.compile(r"睡衣|居家服"), re.compile(r"睡衣|居家服"), "睡衣状态"),
    (re.compile(r"礼服|正装"), re.compile(r"礼服|正装"), "礼服/正装状态"),
    (re.compile(r"战斗服|制服|训练服|比赛服|防护服"), re.compile(r"战斗服|制服|训练服|比赛服|防护服"), "任务/战斗/训练服状态"),
)
ASSET_FOLDERS = {
    "character": "characters",
    "location": "locations",
    "prop": "props",
    "vehicle": "vehicles",
    "sound": "sounds",
}
ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}

# 剧本分析刚完成时，资产尚未进入用户制图/上传阶段，因此“未提供参考图”
# 属于后续制作提醒，不能让分析任务失败。未使用资产和总阐述偏短也允许用户
# 进入页面复核；其余结构、原文、时长和引用问题会污染下游，必须阻断保存。
ANALYSIS_WARNING_MARKERS = (
    "尚未提供参考图或明确标记为「无资产」",
    "未被任何分段引用；若仅为整集资料请设置 episode_level=true",
    "整集导演总阐述过短",
)


def normalize_text(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def as_number(value: object) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def partition_analysis_validation_errors(errors: list[str]) -> tuple[list[str], list[str]]:
    """将分析结果校验分为阻断错误和允许用户复核的制作提醒。"""
    blocking: list[str] = []
    warnings: list[str] = []
    for error in errors:
        target = warnings if any(marker in error for marker in ANALYSIS_WARNING_MARKERS) else blocking
        target.append(error)
    return blocking, warnings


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


def validate_assets(data: dict, errors: list[str], script_text: str = "") -> None:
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
        if asset.get("type") not in {"character", "location", "prop", "vehicle", "sound"}:
            errors.append(f"{aid} 资产类型无效：{asset.get('type')}")
        if asset.get("type") == "sound":
            if asset.get("sound_kind") != "voice":
                errors.append(f"{aid} 声音资产当前仅支持角色音色 sound_kind=voice")
            voice_scope = str(asset.get("voice_scope", "") or "").strip().lower()
            if voice_scope and voice_scope not in {"entity", "global"}:
                errors.append(f"{aid} 音色资产 voice_scope 必须为 entity 或 global")
            if voice_scope != "global" and not str(asset.get("character_asset_id", "")).strip():
                errors.append(f"{aid} 角色音色资产缺少 character_asset_id")
        status = asset.get("status")
        if status not in {"ready", "none"}:
            errors.append(f"{aid} {asset.get('name', '')} 尚未提供参考图或明确标记为「无资产」")
        if asset.get("state_variant") or asset.get("base_asset_id"):
            base_id = str(asset.get("base_asset_id", "")).strip()
            if not base_id:
                errors.append(f"{aid} 状态资产缺少 base_asset_id")
            elif base_id == aid:
                errors.append(f"{aid} 状态资产不能把自己作为 base_asset_id")
            if not str(asset.get("state_name", "")).strip():
                errors.append(f"{aid} 状态资产缺少 state_name")
            if not str(asset.get("state_changes", "")).strip():
                errors.append(f"{aid} 状态资产缺少 state_changes")
    for aid, asset in known.items():
        if asset.get("type") == "sound":
            voice_scope = str(asset.get("voice_scope", "") or "").strip().lower()
            character_id = str(asset.get("character_asset_id", "")).strip()
            if voice_scope == "global" and character_id:
                errors.append(f"{aid} 全局音色资产不得设置 character_asset_id")
            elif character_id and character_id not in known:
                errors.append(f"{aid} 角色音色绑定了不存在的角色资产：{character_id}")
            elif character_id and known.get(character_id, {}).get("type") not in {"character", "vehicle", "prop"}:
                errors.append(
                    f"{aid} character_asset_id 必须指向可发声主体（character、vehicle 或 prop 资产）"
                )
        base_id = str(asset.get("base_asset_id", "")).strip()
        if not base_id:
            continue
        base = known.get(base_id)
        if not base:
            errors.append(f"{aid} 状态资产引用了不存在的主资产：{base_id}")
            continue
        if base.get("type") != asset.get("type"):
            errors.append(f"{aid} 状态资产 type 必须与主资产 {base_id} 一致")
        if False and base.get("base_asset_id"):
            errors.append(f"{aid} 的主资产 {base_id} 也是状态资产；状态资产必须直接派生自主资产")
    # Cumulative variants are allowed, but cycles and overly deep image-to-image
    # chains are rejected to prevent invalid dependencies and quality drift.
    for aid, asset in known.items():
        cursor = str(asset.get("base_asset_id", "")).strip()
        visited = {aid}
        depth = 0
        while cursor:
            if cursor in visited:
                errors.append(f"{aid} 状态资产引用形成循环")
                break
            visited.add(cursor)
            depth += 1
            parent = known.get(cursor)
            if not parent:
                break
            cursor = str(parent.get("base_asset_id", "")).strip()
        if depth > 3:
            errors.append(f"{aid} 状态资产链超过 3 层，容易产生画质漂移")

    for segment in data.get("segments", []):
        sid = str(segment.get("segment_id", ""))
        ids = set(map(str, segment.get("asset_ids", [])))
        transition_pairs = {
            (
                str(item.get("from_asset_id", "")).strip(),
                str(item.get("to_asset_id", "")).strip(),
            )
            for item in segment.get("state_transitions", [])
            if isinstance(item, dict)
        }
        used.update(ids)
        unknown = sorted(ids - set(known))
        if unknown:
            errors.append(f"{sid} 引用了未知资产：{', '.join(unknown)}")
        for aid in ids:
            asset = known.get(aid)
            if not asset or not asset.get("base_asset_id"):
                continue
            base_id = str(asset.get("base_asset_id"))
            if base_id in ids and (base_id, aid) not in transition_pairs:
                errors.append(f"{sid} 同时引用主资产 {base_id} 和状态资产 {aid}，容易状态污染；只保留当前画面状态资产")
    unused = sorted(set(known) - used)
    for aid in unused:
        asset = known[aid]
        if not asset.get("episode_level"):
            errors.append(f"{aid} {asset.get('name', '')} 未被任何分段引用；若仅为整集资料请设置 episode_level=true")

    if script_text:
        state_text = "\n".join(
            f"{a.get('name', '')} {a.get('state_name', '')} {a.get('state_changes', '')} {a.get('notes', '')}"
            for a in assets
            if a.get("type") == "character" and (a.get("state_variant") or a.get("base_asset_id"))
        )
        for trigger_re, state_re, label in CHARACTER_STATE_REQUIREMENTS:
            if trigger_re.search(script_text) and not state_re.search(state_text):
                errors.append(f"剧本出现{label}相关场合，但角色资产缺少对应状态资产；请从主资产母图派生该状态")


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
    method = str(segment.get("timing_method", "")).strip()
    if not method:
        errors.append(f"{sid} 缺少 timing_method")
    elif len(method) < 12 or VAGUE_TIMING_METHOD_RE.search(method):
        errors.append(f"{sid} timing_method 过于笼统；必须说明对白、反应、动作、镜头中至少两项估时依据")
    elif len(re.findall(r"对白|台词|反应|停顿|动作|镜头|转场|口型|眼神|运镜|读图", method)) < 2:
        errors.append(f"{sid} timing_method 必须至少覆盖对白/反应/动作/镜头中的两类依据")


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
    start = normalize_text(segment.get("starting_state", ""))
    end = normalize_text(segment.get("ending_beat", ""))
    if start and end and start == end:
        errors.append(f"{sid} starting_state 与 ending_beat 不能相同；结束落点必须体现状态变化")
    # 分段导演阐述允许留空：仅当导演已填写时才做长度与内容校验
    description = str(segment.get("director_description", "")).strip()
    if description:
        limit = 500 if segment.get("director_text_edited") else 320
        if len(description) > limit:
            errors.append(f"{sid} 导演阐述超过 {limit} 字")
    fields = segment.get("director_fields")
    if fields:
        if not isinstance(fields, dict):
            errors.append(f"{sid} director_fields 必须是对象")
            return
        for key in DIRECTOR_FIELDS:
            value = str(fields.get(key, "")).strip()
            if value and len(value) > 100:
                errors.append(f"{sid} director_fields.{key} 必须控制在 100 字以内")
        if str(fields.get("performance_scale", "")).strip() and not re.search(r"夸张|克制", str(fields["performance_scale"])):
            errors.append(f"{sid} performance_scale 必须明确写「夸张」或「克制」")
        if str(fields.get("camera_must_show", "")).strip() and not re.search(r"镜头|特写|近景|中景|全景|远景|俯拍|仰拍|跟拍|推镜|拉镜|固定|手持|机位|对切|横移|平移|摇摄|升降|环绕|航拍|广角", str(fields["camera_must_show"])):
            errors.append(f"{sid} camera_must_show 必须明确至少一个必拍镜头或景别")


def validate_split_metadata(segment: dict, sid: str, errors: list[str]) -> None:
    """校验精准拆分需要的元数据，避免“看似分段、实际没说明依据”。

    这里不判断创意好坏，只检查会直接影响后续提示词连续性的硬信息。
    """
    original = str(segment.get("original_script_text", ""))
    if not original:
        errors.append(f"{sid} original_script_text 为空")
    forced = segment.get("forced_split", False)
    if not isinstance(forced, bool):
        errors.append(f"{sid} forced_split 必须是 true 或 false")
        return
    reason = str(segment.get("split_reason", "")).strip()
    if forced:
        if len(reason) < 8:
            errors.append(f"{sid} forced_split=true 时必须写具体 split_reason")
        elif TEMPLATE_SPLIT_REASON_RE.search(reason):
            errors.append(f"{sid} split_reason 过于模板化，必须写明超过上限、模型稳定性或强落点的具体原因")
    elif re.search(r"超过|上限|模型限制|时长限制|无法合并", reason):
        errors.append(f"{sid} split_reason 暗示强制拆分，但 forced_split=false")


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
    validate_assets(data, errors, script_text)

    episode_id = str(data.get("episode", {}).get("episode_id", ""))
    model = str(data.get("episode", {}).get("target_model", "Seedance 2.0"))
    hard_max = 30 if "2.5" in model else 15
    ordered = sorted(segments, key=lambda item: item.get("order", 0))
    seen_ids: set[str] = set()

    for index, segment in enumerate(ordered, start=1):
        sid = str(segment.get("segment_id", ""))
        if not sid:
            errors.append(f"第 {index} 段缺少 segment_id")
        elif sid in seen_ids:
            errors.append(f"segment_id 重复：{sid}")
        seen_ids.add(sid)
        order = as_number(segment.get("order"))
        if order is None or int(order) != index:
            errors.append(f"{sid or f'第 {index} 段'} order 应为连续序号 {index}")
        duration = as_number(segment.get("duration"))
        if duration is None:
            errors.append(f"{sid} 时长无效")
        elif not 4 <= duration <= hard_max:
            errors.append(f"{sid} 时长 {duration:g}s 超出 {model} 的 4–{hard_max}s")
        if not str(segment.get("scene", "")).strip() or "???" in str(segment.get("scene", "")):
            errors.append(f"{sid} 场景字段为空或存在乱码")
        validate_split_metadata(segment, sid, errors)
        validate_timing(segment, sid, duration, errors)
        validate_directing(segment, sid, errors)

    total = sum(as_number(seg.get("duration")) or 0 for seg in ordered)
    declared = as_number(data.get("analysis", {}).get("estimated_total_duration_sec"))
    if declared is not None and abs(total - declared) > 0.25:
        errors.append(f"整集预估 {declared:g}s 与分段合计 {total:g}s 不一致")

    return errors
