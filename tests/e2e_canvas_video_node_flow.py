#!/usr/bin/env python3
"""无限画布视频节点端到端验收。

真实调用本地后端：
- 创建新项目并分析剧本
- 生成全部分段需要的视觉资产和角色音色资产
- 生成视频提示词
- 生成全部分镜构图图（不生成视频）
- 保存整齐画布：资产网格 / 分镜横排 / 视频横排
- 检查视频节点是否继承片段真实时长、是否能收集视觉/声音上游素材
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BASE = "http://localhost:8866/api"
REPORT_DIR = ROOT / "data" / "test_reports"
REPORT_DIR.mkdir(parents=True, exist_ok=True)

TEST_SCRIPT = """凌晨的观察室里，左侧靠窗放着一把蓝色椅子，右侧靠门放着一把黄色椅子，中间桌上有一只白色水杯。

二十六岁的设备维护员小野穿着浅灰工作外套，坐在左侧蓝色椅子上。他神情疲惫，双手抱着水杯，声音很轻。
小野：姐姐，我不想再听见机器响。

三十岁的工程师林澄穿白色工作服，坐在右侧黄色椅子上。她没有靠近小野，只把自己的椅子向左挪了半步，保持稳定距离。
林澄：那我们先数到三，机器响的时候，你就看着窗外的月光。

窗外忽然闪过旧泵房的蓝光回忆。小野穿深蓝防水外套站在浅水地面，头发被雨水打湿，水滴沿着脸颊滑下。他抬头吸气，终于敢踩进检修通道。

画面回到观察室。小野仍坐在左侧蓝色椅子上，林澄仍坐在右侧黄色椅子上。监护仪短促响了一声，小野抬眼看向窗外，慢慢点头。
小野：一、二、三。
"""


def api(method: str, path: str, body: dict[str, Any] | None = None, timeout: int = 180) -> dict[str, Any]:
    url = f"{BASE}{path}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} {url}: {detail}") from exc


def poll_job(job_id: str, label: str, timeout: int = 720) -> dict[str, Any]:
    print(f"  等待 {label}: {job_id}")
    start = time.time()
    last_stage = ""
    while time.time() - start < timeout:
        result = api("GET", f"/jobs/{job_id}", timeout=30)
        status = result.get("status")
        payload = result.get("result") or {}
        if isinstance(payload, dict):
            stage = str(payload.get("stage") or payload.get("message") or "")
            if stage and stage != last_stage:
                print(f"    {status}: {stage}")
                last_stage = stage
        if status in {"success", "failed"}:
            return result
        time.sleep(3)
    return {"status": "timeout", "error": f"{label} 超时"}


def load_doc(pid: str, kind: str) -> tuple[dict[str, Any], int]:
    doc = api("GET", f"/projects/{pid}/documents?kind={kind}")
    data = doc.get("data") or {}
    if isinstance(data, str):
        data = json.loads(data)
    return data, int(doc.get("version", 0))


def local_file_for_url(url: str) -> Path | None:
    if not url.startswith("/files/"):
        return None
    rest = url[len("/files/"):]
    parts = rest.split("/", 1)
    if len(parts) != 2:
        return None
    return ROOT / "data" / "projects" / parts[0] / parts[1]


def timing_sum(seg: dict[str, Any]) -> float:
    tb = seg.get("timing_breakdown") or {}
    return sum(float(tb.get(k) or 0) for k in (
        "dialogue_sec",
        "pause_reaction_sec",
        "action_sec",
        "camera_transition_sec",
        "safety_buffer_sec",
    ))


def state_assets(assets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [a for a in assets if a.get("state_variant") or a.get("base_asset_id")]


def pick_segment(segments: list[dict[str, Any]]) -> dict[str, Any]:
    # 优先选“观察室双人坐位”片段，方便验证左右位置和声音资产。
    for seg in segments:
        text = str(seg.get("original_script_text", ""))
        if "左侧" in text and "右侧" in text and "小野" in text and "林澄" in text:
            return seg
    return segments[0]


def ensure_all_segment_assets_ready(pid: str, segments: list[dict[str, Any]], assets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    asset_map = {str(a.get("id")): a for a in assets}
    needed_ids: list[str] = []
    for segment in segments:
        for aid in segment.get("asset_ids", []):
            aid = str(aid)
            if aid in asset_map and aid not in needed_ids:
                needed_ids.append(aid)

    # 视觉资产：生成所有分段需要的资产；状态资产先补主资产。
    visual_targets: list[dict[str, Any]] = []
    for aid in needed_ids:
        asset = asset_map[aid]
        if asset.get("type") == "sound":
            continue
        base_id = str(asset.get("base_asset_id") or "")
        if base_id and base_id in asset_map:
            visual_targets.append(asset_map[base_id])
        visual_targets.append(asset)

    seen: set[str] = set()
    unique_visual: list[dict[str, Any]] = []
    for asset in visual_targets:
        aid = str(asset.get("id"))
        if aid and aid not in seen:
            seen.add(aid)
            unique_visual.append(asset)

    for asset in unique_visual:
        if asset.get("status") == "ready" and asset.get("path"):
            continue
        print(f"  生成视觉资产 {asset.get('id')} | {asset.get('name')}")
        api("POST", f"/projects/{pid}/assets/{asset['id']}/generate", timeout=900)

    # 声音资产：设计所有分段直接用到的角色音色。
    for aid in needed_ids:
        asset = asset_map[aid]
        if asset.get("type") != "sound":
            continue
        if asset.get("status") == "ready" and asset.get("path"):
            continue
        print(f"  生成音色资产 {asset.get('id')} | {asset.get('name')}")
        try:
            api("POST", f"/projects/{pid}/assets/{asset['id']}/voice-design", {
                "preview_text": "我会慢慢数到三，你听我的声音就好。",
            }, timeout=240)
        except Exception as exc:
            print(f"    音色生成失败，继续用文字检查代替: {exc}")

    fresh, _ = load_doc(pid, "episode")
    return fresh.get("assets", [])


def render_all_storyboards(pid: str, segments: list[dict[str, Any]], prompts: list[dict[str, Any]]) -> dict[str, str]:
    prompt_map = {str(p.get("segment_id")): str(p.get("prompt") or "") for p in prompts}
    storyboard, _ = load_storyboard(pid)
    image_by_sid: dict[str, str] = {}
    for node in storyboard.get("nodes", []):
        data = node.get("data") or {}
        sid = str(data.get("segmentId") or node.get("id") or "")
        if data.get("imageUrl"):
            image_by_sid[sid] = str(data.get("imageUrl"))

    for seg in segments:
        sid = str(seg.get("segment_id"))
        if image_by_sid.get(sid):
            print(f"  已有构图 {sid}: {image_by_sid[sid]}")
            continue
        prompt = prompt_map.get(sid, "")
        if not prompt:
            raise RuntimeError(f"{sid} 缺少视频提示词，无法生成构图")
        render = api("POST", f"/projects/{pid}/storyboard/render", {
            "segment_id": sid,
            "prompt": prompt,
            "mode": "inline",
        })
        job = poll_job(str(render["job_id"]), f"构图图 {sid}", timeout=900)
        if job.get("status") != "success":
            raise RuntimeError(f"{sid} 构图图生成失败: {job.get('error')}")
        result = job.get("result") or {}
        if isinstance(result, dict) and result.get("image_url"):
            image_by_sid[sid] = str(result["image_url"])

    storyboard, _ = load_storyboard(pid)
    for node in storyboard.get("nodes", []):
        data = node.get("data") or {}
        sid = str(data.get("segmentId") or node.get("id") or "")
        if data.get("imageUrl"):
            image_by_sid[sid] = str(data.get("imageUrl"))
    return image_by_sid


def collect_direct_media(target_id: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    node_map = {n["id"]: n for n in nodes}
    media: list[dict[str, Any]] = []
    for edge in edges:
        if edge.get("target") != target_id:
            continue
        src = node_map.get(str(edge.get("source")))
        if not src:
            continue
        data = src.get("data") or {}
        if src.get("type") == "assetNode" and data.get("kind") == "sound" and data.get("imageUrl"):
            media.append({"media_type": "audio", "url": data["imageUrl"], "name": data.get("name"), "role": "角色音色参考"})
        elif data.get("imageUrl"):
            role = "构图参考" if src.get("type") == "storyboardNode" else "视觉参考"
            media.append({"media_type": "image", "url": data["imageUrl"], "name": data.get("name") or data.get("segmentId"), "role": role})
    return media


def build_video_prompt(prompt: str, media: list[dict[str, Any]]) -> str:
    cleaned = re.sub(r"^@(image|voice)\d+[：:].*(?:\n|$)", "", prompt or "", flags=re.MULTILINE).strip()
    image_i = 0
    voice_i = 0
    lines: list[str] = []
    for item in media:
        if item.get("media_type") == "audio":
            voice_i += 1
            lines.append(f"@voice{voice_i}：{item.get('role') or '角色音色参考'} — {item.get('name') or '声音资产'}")
        else:
            image_i += 1
            lines.append(f"@image{image_i}：{item.get('role') or '视觉参考'} — {item.get('name') or '视觉素材'}")
    return cleaned + ("\n\n当前参考素材\n" + "\n".join(lines) if lines else "")


def main() -> int:
    started = datetime.now().strftime("%Y%m%d_%H%M%S")
    report: dict[str, Any] = {"started_at": started, "checks": []}
    failures: list[str] = []

    print("== 0. 服务状态 ==")
    status = api("GET", "/settings/status")
    report["service_status"] = status
    print(json.dumps(status, ensure_ascii=False))
    if not status.get("llm_ready") or not status.get("image_ready"):
        print("LLM 或图片服务未配置，终止。")
        return 2

    print("\n== 1. 创建新测试项目 ==")
    project = api("POST", "/projects", {
        "name": f"【验收】无限画布视频节点_{started}",
        "visual_style": "高端 3D 动画电影质感，PBR 材质，真实三维体积，电影级布光，禁止二维插画、赛璐璐和扁平卡通",
        "target_model": "Seedance 2.0",
        "script": TEST_SCRIPT,
    })
    pid = str(project["id"])
    report["project_id"] = pid
    print(f"项目 ID: {pid}")

    print("\n== 2. 剧本分析 ==")
    analyze = api("POST", f"/projects/{pid}/ai/analyze")
    analyze_job = poll_job(str(analyze["job_id"]), "剧本分析", timeout=420)
    report["analyze_job"] = analyze_job
    if analyze_job.get("status") != "success":
        failures.append(f"剧本分析失败: {analyze_job.get('error')}")
        report["failures"] = failures
        write_report(started, report)
        return 1

    episode, _ = load_doc(pid, "episode")
    segments = episode.get("segments", [])
    assets = episode.get("assets", [])
    report["segment_count"] = len(segments)
    report["asset_count"] = len(assets)
    if not segments:
        failures.append("没有生成任何剧本分段")
    if any(float(s.get("duration") or 0) > 15 for s in segments):
        failures.append("Seedance 2.0 项目出现超过 15 秒的分段")
    for seg in segments:
        if abs(float(seg.get("duration") or 0) - timing_sum(seg)) > 0.25:
            failures.append(f"{seg.get('segment_id')} 时长不等于 timing_breakdown 五项合计")
        text = str(seg.get("original_script_text") or "")
        if text.endswith("：") or text.endswith("，"):
            failures.append(f"{seg.get('segment_id')} 疑似在半句或对白冒号处截断")

    states = state_assets(assets)
    report["state_assets"] = [{"id": a.get("id"), "base": a.get("base_asset_id"), "state": a.get("state_name")} for a in states]
    if not any("病" in str(a.get("state_name") or a.get("name")) for a in states):
        failures.append("没有识别到病号服/住院状态资产")
    if not any("泳" in str(a.get("state_name") or a.get("name")) or "湿" in str(a.get("state_name") or a.get("name")) for a in states):
        failures.append("没有识别到泳衣/湿身状态资产")
    if any(a.get("base_asset_id") and next((b for b in assets if b.get("id") == a.get("base_asset_id")), {}).get("base_asset_id") for a in states):
        failures.append("存在状态资产继续派生状态资产的问题")

    sound_assets = [a for a in assets if a.get("type") == "sound"]
    report["sound_assets"] = [{"id": a.get("id"), "character": a.get("character_asset_id"), "sample_text": a.get("sample_text")} for a in sound_assets]
    if not sound_assets:
        failures.append("没有生成角色音色声音资产")

    target_seg = pick_segment(segments)
    report["target_segment"] = target_seg
    print(f"目标片段: {target_seg.get('segment_id')} / {target_seg.get('duration')}s")

    print("\n== 3. 生成全部分段需要的资产 ==")
    assets = ensure_all_segment_assets_ready(pid, segments, assets)
    ready_assets = {a.get("id"): a for a in assets if a.get("status") == "ready" and a.get("path")}
    target_visual_ready = [
        aid for aid in target_seg.get("asset_ids", [])
        if (next((a for a in assets if a.get("id") == aid), {}) or {}).get("type") != "sound" and aid in ready_assets
    ]
    if not target_visual_ready:
        failures.append("目标片段没有任何已生成的视觉资产")

    print("\n== 4. 生成视频提示词 ==")
    prompts_job_res = api("POST", f"/projects/{pid}/ai/generate-prompts")
    prompts_job = poll_job(str(prompts_job_res["job_id"]), "视频提示词", timeout=420)
    report["prompts_job"] = prompts_job
    if prompts_job.get("status") != "success":
        failures.append(f"视频提示词生成失败: {prompts_job.get('error')}")

    prompts_doc, _ = load_doc(pid, "prompts")
    prompts = prompts_doc.get("prompts", [])
    prompt_item = next((p for p in prompts if p.get("segment_id") == target_seg.get("segment_id")), {})
    prompt_text = str(prompt_item.get("prompt") or "")
    report["prompt_excerpt"] = prompt_text[:1200]
    if not prompt_text:
        failures.append("目标片段没有视频提示词")
    if "左侧" in str(target_seg.get("original_script_text")) and "右侧" in str(target_seg.get("original_script_text")):
        if "左侧" not in prompt_text or "右侧" not in prompt_text:
            failures.append("视频提示词没有保留房间内左右位置关系")
    if sound_assets and not any(a.get("id") in target_seg.get("asset_ids", []) for a in sound_assets):
        failures.append("目标含对白片段没有引用声音资产")

    print("\n== 5. 生成全部分镜构图图 ==")
    try:
        image_by_sid = render_all_storyboards(pid, segments, prompts)
    except Exception as exc:
        image_by_sid = {}
        failures.append(str(exc))
    report["composition_images"] = image_by_sid
    for seg in segments:
        sid = str(seg.get("segment_id"))
        image_url = image_by_sid.get(sid, "")
        image_path = local_file_for_url(image_url)
        if not image_url or not image_path or not image_path.exists():
            failures.append(f"{sid} 构图图没有成功保存到本地文件")

    print("\n== 6. 保存整齐画布并检查上游素材 ==")
    nodes, edges = build_canvas_nodes(segments, prompts, image_by_sid, assets)
    api("PUT", f"/projects/{pid}/storyboard", {"nodes": nodes, "edges": edges})
    video_node = next(n for n in nodes if n["id"] == f"video-{target_seg.get('segment_id')}")
    media = collect_direct_media(video_node["id"], nodes, edges)
    final_video_prompt = build_video_prompt(video_node["data"]["prompt"], media)
    report["video_node_check"] = {
        "video_node_duration": video_node["data"]["duration"],
        "segment_duration": target_seg.get("duration"),
        "media": media,
        "all_storyboards_ready": all(bool(image_by_sid.get(str(s.get("segment_id")))) for s in segments),
        "layout_rows": {
            "asset_y": sorted({n["position"]["y"] for n in nodes if n["type"] == "assetNode"}),
            "storyboard_y": sorted({n["position"]["y"] for n in nodes if n["type"] == "storyboardNode"}),
            "video_y": sorted({n["position"]["y"] for n in nodes if n["type"] == "videoNode"}),
        },
        "final_prompt_excerpt": final_video_prompt[:1200],
    }
    if float(video_node["data"]["duration"] or 0) != float(target_seg.get("duration") or 0):
        failures.append("视频节点没有继承片段真实时长")
    if not media:
        failures.append("视频节点没有收集到任何上游素材")
    if not any(m.get("media_type") == "image" for m in media):
        failures.append("视频节点缺少视觉上游素材，前端应弹窗拦截")
    if sound_assets and any(a.get("id") in target_seg.get("asset_ids", []) for a in sound_assets):
        if not any(m.get("media_type") == "audio" for m in media):
            failures.append("视频节点没有把声音资产作为上游素材")
        if "@voice1" not in final_video_prompt:
            failures.append("视频最终提示词没有自动 @voice 声音资产")
    if "@image1" not in final_video_prompt:
        failures.append("视频最终提示词没有自动 @image 视觉资产")

    report["failures"] = failures
    report["finished_at"] = datetime.now().isoformat(timespec="seconds")
    report_path = write_report(started, report)
    print(f"\n报告: {report_path}")
    if failures:
        print("验收发现问题：")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("全流程验收通过。")
    return 0


def load_storyboard(pid: str) -> tuple[dict[str, Any], int]:
    data = api("GET", f"/projects/{pid}/storyboard")
    return data, 0


def build_canvas_nodes(
    segments: list[dict[str, Any]],
    prompts: list[dict[str, Any]],
    composition_urls: dict[str, str],
    assets: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    asset_map = {str(a.get("id")): a for a in assets}
    prompt_map = {str(p.get("segment_id")): str(p.get("prompt") or "") for p in prompts}

    used_asset_ids: list[str] = []
    for seg in segments:
        for aid in seg.get("asset_ids", []):
            aid = str(aid)
            asset = asset_map.get(aid)
            if asset and asset.get("path") and aid not in used_asset_ids:
                used_asset_ids.append(aid)

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    # 中文说明：按生产看板列式排版。
    # 左侧资产按类型分列：声音、场景、人物、道具/载具；右侧是构图列和视频列。
    column_x = {
        "sound": 0,
        "location": 230,
        "character": 460,
        "prop": 690,
        "vehicle": 690,
        "other": 690,
    }
    column_y = {key: 0 for key in column_x}
    for idx, aid in enumerate(used_asset_ids):
        asset = asset_map[aid]
        kind = str(asset.get("type") or "other")
        col = kind if kind in column_x else "other"
        y = column_y[col]
        column_y[col] += 180
        node_id = f"asset-{aid}"
        nodes.append({
            "id": node_id,
            "type": "assetNode",
            "position": {"x": column_x[col], "y": y},
            "draggable": True,
            "data": {
                "assetId": aid,
                "name": asset.get("name", aid),
                "kind": asset.get("type", "other"),
                "imageUrl": asset.get("path"),
            },
        })

    storyboard_x = 1040
    video_x = 1400
    row_gap = 340
    for idx, segment in enumerate(segments):
        seg_id = str(segment.get("segment_id"))
        prompt = prompt_map.get(seg_id, "")
        image_url = composition_urls.get(seg_id, "")
        y = idx * row_gap
        chips = []
        for aid in segment.get("asset_ids", []):
            asset = asset_map.get(str(aid))
            if asset:
                chips.append({"id": aid, "name": asset.get("name", aid), "kind": asset.get("type", "other")})
        nodes.append({
            "id": seg_id,
            "type": "storyboardNode",
            "position": {"x": storyboard_x, "y": y},
            "draggable": True,
            "data": {
                "segmentId": seg_id,
                "scene": segment.get("scene", ""),
                "duration": segment.get("duration"),
                "preview": prompt,
                "prompt": prompt,
                "imageUrl": image_url,
                "status": "ready" if image_url else "none",
                "assetChips": chips,
                "imagePool": [],
            },
        })
        video_id = f"video-{seg_id}"
        nodes.append({
            "id": video_id,
            "type": "videoNode",
            "position": {"x": video_x, "y": y},
            "draggable": True,
            "data": {
                "segmentId": seg_id,
                "scene": segment.get("scene", ""),
                "duration": segment.get("duration"),
                "prompt": prompt,
                "videoUrl": "",
                "status": "none",
            },
        })
        edges.append({
            "id": f"edge-{seg_id}-{video_id}",
            "source": seg_id,
            "target": video_id,
            "type": "smoothstep",
        })
        for aid in segment.get("asset_ids", []):
            aid = str(aid)
            if aid not in used_asset_ids:
                continue
            edges.append({
                "id": f"edge-asset-{aid}-{seg_id}",
                "source": f"asset-{aid}",
                "target": seg_id,
                "type": "assetEdge",
            })
            edges.append({
                "id": f"edge-asset-{aid}-{video_id}",
                "source": f"asset-{aid}",
                "target": video_id,
                "type": "assetEdge",
            })
    for idx in range(len(segments) - 1):
        source = str(segments[idx].get("segment_id"))
        target = str(segments[idx + 1].get("segment_id"))
        edges.append({
            "id": f"flow-{source}-{target}",
            "source": source,
            "target": target,
            "type": "gradient",
            "animated": False,
        })
    return nodes, edges


def write_report(started: str, report: dict[str, Any]) -> Path:
    report_path = REPORT_DIR / f"{started}_canvas_video_node_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    return report_path


if __name__ == "__main__":
    sys.exit(main())
