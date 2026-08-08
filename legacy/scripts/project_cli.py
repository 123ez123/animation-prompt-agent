#!/usr/bin/env python3
"""创建、校验和批准动画第一阶段制作准备项目。"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path


PHASES = ["script_analysis", "clarification", "preproduction_edit", "preproduction_ai_review"]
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


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def safe_slug(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*]+', "-", value.strip()).strip(". ")
    return value or "untitled-project"


def project_root(episode_path: Path) -> Path:
    resolved = episode_path.resolve()
    if resolved.parent.parent.name != "episodes":
        raise ValueError("episode.json 必须位于 <project>/episodes/EP###/ 中")
    return resolved.parent.parent.parent


def script_path(episode_path: Path) -> Path:
    return episode_path.resolve().parent / "script" / "original.txt"


def normalize_text(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def as_number(value: object) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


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


def validate_original_text(data: dict, episode_path: Path, errors: list[str]) -> None:
    source_path = script_path(episode_path)
    if not source_path.is_file():
        errors.append(f"缺少原始剧本：{source_path}")
        return
    source = source_path.read_text(encoding="utf-8")
    joined = "".join(str(segment.get("original_script_text", "")) for segment in data.get("segments", []))
    if joined != source:
        errors.append("分段原文拼接后与 script/original.txt 不完全一致；不得删字、改字或改换行")


def validate_assets(data: dict, episode_path: Path, errors: list[str]) -> None:
    root = project_root(episode_path)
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
            errors.append(f"{aid} {asset.get('name', '')} 尚未提供参考图或明确标记为“无资产”")
        if status == "ready":
            relative = str(asset.get("path", "")).strip()
            if not relative or not (root / relative).is_file():
                errors.append(f"{aid} 资产文件不存在：{relative or '未填写路径'}")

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
        errors.append(f"{sid} 缺少 timing_method，必须说明对白表演、停顿、动作和镜头的估算依据")


def validate_directing(
    segment: dict,
    sid: str,
    errors: list[str],
    descriptions: dict[str, list[str]],
    goals: dict[str, list[str]],
) -> None:
    for key in ("beat_goal", "starting_state", "ending_beat"):
        if not str(segment.get(key, "")).strip():
            errors.append(f"{sid} 缺少 {key}")
    goal = str(segment.get("beat_goal", "")).strip()
    if goal:
        goals.setdefault(normalize_text(goal), []).append(sid)
        sentence_parts = [part for part in re.split(r"[。！？!?；;\n]+", goal) if part.strip()]
        if len(goal) > 70 or len(sentence_parts) > 1:
            errors.append(f"{sid} 戏剧目标必须是一句 70 字以内的状态变化总结")
        if re.match(r"^(本段|这一段|该片段)(主要)?(表现|讲述|描述|呈现|内容是)", goal):
            errors.append(f"{sid} 戏剧目标含模板套话；直接写局势、关系或观众认知发生的变化")
        normalized_goal = normalize_text(goal)
        normalized_script = normalize_text(segment.get("original_script_text", ""))
        if len(normalized_goal) >= 8 and normalized_goal in normalized_script:
            errors.append(f"{sid} 戏剧目标直接重复剧本原文；必须改写为一句状态变化总结")
    description = str(segment.get("director_description", "")).strip()
    if not description:
        errors.append(f"{sid} 导演阐述为空")
    else:
        descriptions.setdefault(normalize_text(description), []).append(sid)
        limit = 500 if segment.get("director_text_edited") else 320
        if len(description) > limit:
            errors.append(f"{sid} 导演阐述超过 {limit} 字；应保持简短可执行")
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
        if len(value) > 100 or len([part for part in re.split(r"[。！？!?；;\n]+", value) if part.strip()]) > 2:
            errors.append(f"{sid} director_fields.{key} 必须控制在两句、100 字以内")
    if not re.search(r"夸张|克制", str(fields["performance_scale"])):
        errors.append(f"{sid} performance_scale 必须明确写“夸张”或“克制”")
    if not re.search(r"镜头|特写|近景|中景|全景|远景|俯拍|仰拍|跟拍|推镜|拉镜|固定|手持", str(fields["camera_must_show"])):
        errors.append(f"{sid} camera_must_show 必须明确至少一个必拍镜头或景别")
    expected = "\n".join(
        f"{label}：{str(fields[key]).strip()}"
        for key, label in zip(DIRECTOR_FIELDS, ("情绪", "空间", "镜头", "表演"))
    )
    if description and not segment.get("director_text_edited") and description != expected:
        errors.append(f"{sid} director_description 必须由四项导演提示自动合成，避免字段与正文不一致")


def validate_split_logic(segments: list[dict], hard_max: int, errors: list[str]) -> None:
    reasons: dict[str, list[str]] = {}
    forced_count = 0
    for segment in segments:
        sid = str(segment.get("segment_id", ""))
        if segment.get("forced_split"):
            forced_count += 1
            reason = str(segment.get("split_reason", "")).strip()
            if not reason:
                errors.append(f"{sid} 标记为 forced_split，但缺少具体 split_reason")
            else:
                reasons.setdefault(normalize_text(reason), []).append(sid)
        elif str(segment.get("split_reason", "")).strip():
            errors.append(f"{sid} 未标记 forced_split，却填写了 split_reason")
    if len(segments) >= 4 and forced_count == len(segments):
        errors.append("所有分段都被标记为 forced_split；应区分自然戏剧节拍切分与模型时长强制切分")
    for reason, ids in reasons.items():
        if reason and len(ids) >= 3:
            errors.append(f"强制拆分原因重复且不具体：{', '.join(ids)}")
    for previous, current in zip(segments, segments[1:]):
        a, b = as_number(previous.get("duration")), as_number(current.get("duration"))
        if a is None or b is None:
            continue
        if previous.get("scene") == current.get("scene") and a + b <= hard_max and not previous.get("forced_split"):
            errors.append(
                f"{previous.get('segment_id')} 与 {current.get('segment_id')} 同场景合计 {a + b:g}s；"
                "若没有不可合并的戏剧落点，应合并为一个分段"
            )


def preproduction_errors(data: dict, episode_path: Path) -> list[str]:
    errors: list[str] = []
    workflow = data.get("workflow", {})
    if workflow.get("pending_question"):
        errors.append("仍有待回答的澄清问题")
    segments = data.get("segments", [])
    if not segments:
        errors.append("尚未生成剧本拆分")
        return errors

    overview = str(data.get("episode", {}).get("director_overview", "")).strip()
    if len(overview) < 180:
        errors.append("整集导演总阐述过短；必须覆盖主题、情绪弧、表演、空间、摄影、光色、声音和节奏策略")

    validate_original_text(data, episode_path, errors)
    validate_assets(data, episode_path, errors)

    episode_id = str(data.get("episode", {}).get("episode_id", ""))
    model = str(data.get("episode", {}).get("target_model", "Seedance 2.0"))
    hard_max = 30 if "2.5" in model else 15
    seen_ids: set[str] = set()
    seen_orders: set[object] = set()
    descriptions: dict[str, list[str]] = {}
    goals: dict[str, list[str]] = {}
    ordered = sorted(segments, key=lambda item: item.get("order", 0))

    for segment in ordered:
        sid = str(segment.get("segment_id", ""))
        if not re.fullmatch(rf"{re.escape(episode_id)}-S\d{{3}}", sid):
            errors.append(f"分段编号格式无效：{sid}")
        if sid in seen_ids:
            errors.append(f"分段编号重复：{sid}")
        seen_ids.add(sid)
        order = segment.get("order")
        if order in seen_orders:
            errors.append(f"显示顺序重复：{order}")
        seen_orders.add(order)

        duration = as_number(segment.get("duration"))
        if duration is None:
            errors.append(f"{sid} 时长无效")
        elif not 4 <= duration <= hard_max:
            errors.append(f"{sid} 时长 {duration:g}s 超出 {model} 的 4–{hard_max}s")
        if not str(segment.get("scene", "")).strip() or "???" in str(segment.get("scene", "")):
            errors.append(f"{sid} 场景字段为空或存在乱码")

        validate_timing(segment, sid, duration, errors)
        validate_directing(segment, sid, errors, descriptions, goals)

    for ids in descriptions.values():
        if len(ids) > 1:
            errors.append(f"分段导演阐述重复：{', '.join(ids)}；必须按各段戏剧任务分别撰写")
    for ids in goals.values():
        if len(ids) > 1:
            errors.append(f"分段戏剧目标重复：{', '.join(ids)}；每段必须总结自身发生的状态变化")
    validate_split_logic(ordered, hard_max, errors)

    total = sum(as_number(segment.get("duration")) or 0 for segment in ordered)
    declared = as_number(data.get("analysis", {}).get("estimated_total_duration_sec"))
    if declared is None:
        errors.append("analysis.estimated_total_duration_sec 缺失")
    elif abs(total - declared) > 0.25:
        errors.append(f"整集预估 {declared:g}s 与分段合计 {total:g}s 不一致")
    if not str(data.get("analysis", {}).get("duration_method", "")).strip():
        errors.append("analysis.duration_method 缺失；不能只按字数估算时长")
    if not data.get("analysis", {}).get("animatic_validation_items"):
        errors.append("analysis.animatic_validation_items 为空；需列出下一轮需要用配音或 animatic 验证的节拍")
    return errors


def init_project(args) -> None:
    project_dir = args.root.resolve() / safe_slug(args.slug or args.name)
    for folder in ("assets/characters", "assets/locations", "assets/props", "assets/vehicles", "episodes"):
        (project_dir / folder).mkdir(parents=True, exist_ok=True)
    project_file = project_dir / "project.json"
    if project_file.exists():
        raise SystemExit(f"项目已存在：{project_file}")
    write_json(project_file, {
        "name": args.name,
        "slug": project_dir.name,
        "audience": "",
        "worldview": "",
        "visual_style": "",
        "default_model": args.model,
        "assets": [],
        "created_at": datetime.now().isoformat(timespec="seconds"),
    })
    print(project_dir)


def init_episode(args) -> None:
    if not re.fullmatch(r"EP\d{3}", args.episode_id):
        raise SystemExit("集数编号必须是 EP001 格式")
    project_dir = args.project.resolve()
    if not (project_dir / "project.json").exists():
        raise SystemExit("未找到 project.json")
    episode_dir = project_dir / "episodes" / args.episode_id
    if (episode_dir / "episode.json").exists():
        raise SystemExit(f"集数已存在：{episode_dir}")
    for folder in ("script", "references", "preproduction/exports", "review"):
        (episode_dir / folder).mkdir(parents=True, exist_ok=True)
    original = args.script.read_text(encoding="utf-8") if args.script else ""
    (episode_dir / "script" / "original.txt").write_text(original, encoding="utf-8")
    project = read_json(project_dir / "project.json")
    data = {
        "project": {"name": project["name"], "visual_style": project.get("visual_style", "")},
        "episode": {
            "episode_id": args.episode_id,
            "project_name": project["name"],
            "theme": "",
            "summary": "",
            "director_overview": "",
            "visual_style": project.get("visual_style", ""),
            "target_model": project.get("default_model", "Seedance 2.0"),
            "review_status": "pending",
        },
        "workflow": {
            "phase": "script_analysis",
            "clarifications": [],
            "pending_question": None,
            "approvals": {"preproduction": False},
            "preproduction_hash": "",
            "preproduction_review_note": "",
        },
        "analysis": {
            "scenes": [], "characters": [], "props": [], "vehicles": [],
            "conflict": "", "emotional_arc": "", "duration_assessment": "",
            "estimated_total_duration_sec": 0, "duration_method": "",
            "animatic_validation_items": [], "confirmed_facts": [],
            "inferences": [], "unknowns": [],
        },
        "assets": [],
        "segments": [],
    }
    write_json(episode_dir / "episode.json", data)
    print(episode_dir)


def validate(args) -> None:
    data = read_json(args.episode)
    errors: list[str] = []
    phase = data.get("workflow", {}).get("phase")
    if phase not in PHASES:
        errors.append(f"无效工作流阶段：{phase}")
    else:
        errors.extend(preproduction_errors(data, args.episode))
    result = {"valid": not errors, "errors": errors, "segment_count": len(data.get("segments", []))}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if errors:
        raise SystemExit(1)


def approve_preproduction(args) -> None:
    data = read_json(args.episode)
    errors = preproduction_errors(data, args.episode)
    if errors:
        print(json.dumps({"approved": False, "errors": errors}, ensure_ascii=False, indent=2))
        raise SystemExit(1)
    workflow = data.setdefault("workflow", {})
    workflow["phase"] = "preproduction_ai_review"
    workflow.setdefault("approvals", {})["preproduction"] = True
    workflow["preproduction_hash"] = preproduction_hash(data)
    workflow["preproduction_review_note"] = args.review_note
    workflow["preproduction_approved_at"] = datetime.now().isoformat(timespec="seconds")
    write_json(args.episode, data)
    print(json.dumps({"approved": True, "preproduction_hash": workflow["preproduction_hash"]}, ensure_ascii=False, indent=2))


def resolve_question(args) -> None:
    data = read_json(args.episode)
    workflow = data.setdefault("workflow", {})
    question = workflow.get("pending_question")
    if not question:
        raise SystemExit("当前没有待回答问题")
    workflow.setdefault("clarifications", []).append({"question": question, "answer": args.answer})
    workflow["pending_question"] = None
    workflow.setdefault("approvals", {})["preproduction"] = False
    workflow["phase"] = "preproduction_edit"
    write_json(args.episode, data)
    print(json.dumps({"resolved": True, "question": question, "answer": args.answer}, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    project = sub.add_parser("init-project")
    project.add_argument("--root", type=Path, default=Path("projects"))
    project.add_argument("--name", required=True)
    project.add_argument("--slug")
    project.add_argument("--model", default="Seedance 2.0")
    project.set_defaults(func=init_project)
    episode = sub.add_parser("init-episode")
    episode.add_argument("--project", required=True, type=Path)
    episode.add_argument("--episode-id", required=True)
    episode.add_argument("--script", type=Path)
    episode.set_defaults(func=init_episode)
    check = sub.add_parser("validate")
    check.add_argument("--episode", required=True, type=Path)
    check.set_defaults(func=validate)
    approve = sub.add_parser("approve-preproduction")
    approve.add_argument("--episode", required=True, type=Path)
    approve.add_argument("--review-note", required=True)
    approve.set_defaults(func=approve_preproduction)
    question = sub.add_parser("resolve-question")
    question.add_argument("--episode", required=True, type=Path)
    question.add_argument("--answer", required=True)
    question.set_defaults(func=resolve_question)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
