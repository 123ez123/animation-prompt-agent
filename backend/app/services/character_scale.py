"""Project-level character height and ratio contracts.

The episode asset list is the single source of truth. State assets inherit from
their base identity; shape/scale variants may explicitly override the value.
"""
from __future__ import annotations

from typing import Iterable


def _world_scale_reference(height_m: float) -> str:
    """Return a familiar physical-world anchor without pretending exactness."""
    if height_m <= 0.12:
        return "接近成人手掌宽度或手机短边尺度"
    if height_m <= 0.28:
        return "接近足球直径或成人一拃高度"
    if height_m <= 0.55:
        return "接近常见椅面高度，低于普通成人膝盖"
    if height_m <= 0.9:
        return "接近标准工作台或餐桌高度"
    if height_m <= 1.25:
        return "接近普通成人腰部或门把手高度"
    if height_m <= 2.2:
        return "接近普通成年人或标准门框高度"
    if height_m <= 3.5:
        return "接近普通单层房间的层高"
    if height_m <= 5.5:
        return "接近单层工业修理间层高或大型车库门高度"
    floors = max(2, round(height_m / 3))
    return f"接近约{floors}层普通楼房的总高度（按每层约3m估算）"


def _body_landmark(fraction: float) -> str:
    if fraction <= 0.07:
        return "脚踝"
    if fraction <= 0.18:
        return "小腿中段"
    if fraction <= 0.3:
        return "膝盖"
    if fraction <= 0.42:
        return "大腿中段"
    if fraction <= 0.55:
        return "胯部"
    if fraction <= 0.65:
        return "腰部"
    if fraction <= 0.78:
        return "胸口"
    if fraction <= 0.9:
        return "肩部"
    return "头部"


def normalize_height_m(value: object) -> float | None:
    try:
        height = float(value)
    except (TypeError, ValueError):
        return None
    if not 0.001 <= height <= 10000:
        return None
    return round(height, 3)


def canonical_height_m(asset: dict, asset_map: dict[str, dict]) -> float | None:
    current: dict | None = asset
    visited: set[str] = set()
    while isinstance(current, dict):
        current_id = str(current.get("id") or "")
        if current_id in visited:
            return None
        visited.add(current_id)
        scale_mode = str(current.get("scale_mode") or "").strip().lower()
        is_state = bool(current.get("base_asset_id"))
        # Appearance-only states inherit even if an obsolete local value remains.
        # An unresolved transformation must not silently collapse back to the base
        # height, otherwise downstream prompts would present a guess as fact.
        if is_state and (scale_mode == "unknown" or bool(current.get("scale_requires_confirmation"))):
            return None
        height = None if is_state and scale_mode == "inherit" else normalize_height_m(current.get("canonical_height_m"))
        if height is not None:
            return height
        # Compatibility for the short-lived continuous-storyboard local field.
        legacy_cm = normalize_height_m(current.get("canonical_height_cm"))
        if legacy_cm is not None:
            return round(legacy_cm / 100, 3)
        base_id = str(current.get("base_asset_id") or "").strip()
        current = asset_map.get(base_id) if base_id else None
    return None


def character_scale_entries(asset_ids: Iterable[object], asset_map: dict[str, dict]) -> list[dict]:
    entries: list[dict] = []
    seen_identity_ids: set[str] = set()
    for raw_id in asset_ids:
        asset_id = str(raw_id or "")
        asset = asset_map.get(asset_id) or {}
        if asset.get("type") != "character":
            continue
        is_independent_form = bool(asset.get("base_asset_id")) and (
            str(asset.get("scale_mode") or "").lower() == "override"
            or (
                str(asset.get("state_kind") or "").lower() == "transformation"
                and normalize_height_m(asset.get("canonical_height_m")) is not None
            )
        )
        identity_id = asset_id if is_independent_form else str(asset.get("base_asset_id") or asset.get("id") or asset_id)
        if identity_id in seen_identity_ids:
            continue
        seen_identity_ids.add(identity_id)
        height = canonical_height_m(asset, asset_map)
        if height is None:
            continue
        entries.append({
            "asset_id": asset_id,
            "identity_asset_id": identity_id,
            "name": str(asset.get("name") or asset_id),
            "height_m": height,
            "measurement_note": str(asset.get("height_measurement_note") or "标准站立高度").strip(),
            "inherited": not bool(normalize_height_m(asset.get("canonical_height_m"))),
            "state_name": str(asset.get("state_name") or "").strip(),
            "state_kind": str(asset.get("state_kind") or "").strip(),
        })
    return entries


def scale_contract_text(entries: list[dict], reference_tags: dict[str, str] | None = None) -> str:
    if not entries:
        return ""
    reference_tags = reference_tags or {}
    lines = []
    for item in entries:
        tag = reference_tags.get(str(item.get("asset_id") or ""), "")
        prefix = f"{tag} " if tag else ""
        lines.append(
            f"- {prefix}@资产{item['name']}：{item.get('measurement_note') or '标准站立高度'} "
            f"{float(item['height_m']):g}m；现实尺度约{_world_scale_reference(float(item['height_m']))}。"
        )
    pairs: list[str] = []
    visual_checks: list[str] = []
    body_references: list[str] = []
    for index, left in enumerate(entries):
        for right in entries[index + 1:]:
            ratio = float(left["height_m"]) / float(right["height_m"])
            if ratio < 1:
                factor = 1 / ratio
                ratio_text = f"1:{factor:.2f}"
                visual_checks.append(
                    f"{right['name']}的完整站立像素高度必须约为{left['name']}的{factor:g}倍"
                )
                body_references.append(
                    f"{left['name']}从脚底到头顶，大约只相当于{right['name']}从脚底到{_body_landmark(ratio)}的高度"
                )
            else:
                factor = ratio
                ratio_text = f"{factor:.2f}:1"
                visual_checks.append(
                    f"{left['name']}的完整站立像素高度必须约为{right['name']}的{factor:g}倍"
                )
                body_references.append(
                    f"{right['name']}从脚底到头顶，大约只相当于{left['name']}从脚底到{_body_landmark(1 / ratio)}的高度"
                )
            ratio_text = ":".join(part.rstrip("0").rstrip(".") for part in ratio_text.split(":"))
            pairs.append(f"{left['name']}:{right['name']}={ratio_text}")
    if pairs:
        lines.append("- 同框高度比例固定为：" + "；".join(pairs) + "。")
        lines.append("- 身体落点参照：" + "；".join(body_references) + "。")
        lines.append("- 视觉验收：" + "；".join(visual_checks) + "。")
    lines.append(
        "- 场景参照物：先观察当前已传入的场景/道具参考图，从图中确实存在的门框、工作台、车辆、楼层、家具等固定物体中选择尺度锚点，"
        "在最终提示词的“体量参照物”段落写清角色到该物体的具体高度关系；不得凭空添加参考图里不存在的参照物。"
    )
    lines.append(
        "- 动作适配：若真实体量导致角色够不到工作台、门把手或另一角色，必须在不改变剧情目的的前提下重新设计站位与动作，"
        "例如让大角色俯身把物体递到地面附近；禁止发明踏板、梯子、垫脚物或偷偷缩放角色，除非这些物体在参考图中真实可见。"
    )
    lines.append(
        "- 常用换算仅供匹配可见物体：工作台约0.9m、标准门框约2m、普通楼层约3m；"
        "必须同时保留角色米制身高，不能用这些近似值替代角色真实尺寸。"
    )
    lines.append(
        "- 至少一个同框建立镜头必须让角色站在同一地面基准线上、完整露出足底至头顶，"
        "用画面中的实际像素高度直接证明比例；禁止通过前后景透视、裁切、坐姿或垫高规避比例。"
    )
    lines.append("- 景别和透视可以变化但不得改变真实体量；忽略角色名称或单独资产图暗示的大小。普通外观状态继承主资产高度；已确认独立体量的变身形态使用自己的标准高度。")
    return "【全局角色体量设定｜硬约束】\n" + "\n".join(lines)
