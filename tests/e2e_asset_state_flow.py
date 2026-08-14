#!/usr/bin/env python3
"""资产状态与固定版式端到端验收。

这个脚本是真实跑本地后端和外部生图服务的测试，不 mock。
重点验证：状态资产、固定角色版式、场景故事绑定、图生图派生。
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from PIL import Image, ImageDraw
except Exception:  # pragma: no cover - 只影响 contact sheet
    Image = None
    ImageDraw = None


ROOT = Path(__file__).resolve().parents[1]
BASE = "http://localhost:8866/api"
FILES_BASE = "http://localhost:8866"
REPORT_DIR = ROOT / "data" / "test_reports"
REPORT_DIR.mkdir(parents=True, exist_ok=True)

TEST_SCRIPT = """# 《雨锁泵站》测试短片

**类型**：3D 动画 / 悬疑救援 / 暴雨夜
**测试意图**：验证角色状态资产、场景状态资产、道具状态资产、固定资产板和故事场景绑定。

### 1. 废弃潮汐泵站 · 黄昏 · 内

废弃潮汐泵站的主厅空旷潮湿，巨大的圆形排水井位于中央，左侧是锈蚀铁楼梯，右侧是控制台，远处有一扇通往地下水道的半开铁门。天窗漏下最后一束灰蓝色天光，地面散着旧电缆和浅浅水痕。

十七岁的少女**林夏**站在控制台前。她短黑发，浅褐色眼睛，穿深青色防水夹克、黑色工装裤和旧运动鞋，腰间挂着红色工具包。此时她是干净默认状态，衣服没有水迹，也没有伤口。

一台拳头大小的履带维修机器人**煤球**停在她脚边，圆形蓝色传感器像眼睛一样转动。

林夏：如果潮汐核心还在，这座泵站就能重新启动。

煤球发出短促的电子音，投影出控制台内部结构。

林夏从工具包里取出完整的**潮汐核心**，那是一个透明六棱柱，内部有稳定的蓝白色光线。

### 2. 地下水道入口 · 暴雨突至 · 内

屋顶忽然传来密集雨声。半开铁门被风吹开，黑色雨水从地下水道倒灌进来，红色警报灯在主厅里一闪一闪。

林夏冲下铁楼梯，鞋底踩进水里，水花溅到裤脚。她的头发被雨水打湿，几缕贴在额头上，深青色夹克吸水变深，袖口和肩膀出现明显水痕。她进入**湿身状态**，但脸型、身高比例、夹克基础款和工具包都不变。

煤球跟着她滑下坡道，外壳被水打湿，蓝色传感器短暂闪成黄色。

林夏：煤球，锁住闸门，我去核心井。

煤球：水位上升速度超过安全线。

### 3. 中央排水井边 · 红色警报 · 内

排水井边的金属护栏突然断裂。林夏扑过去抓住潮汐核心，左臂被断裂铁片划伤，袖子破开一条口子，有少量血迹混着雨水沿手臂流下。她进入**左臂受伤状态**，其他身份特征和服装结构仍保持湿身状态。

潮汐核心撞在井沿，外壳出现一道裂纹，内部蓝白光变得不稳定，裂缝里透出忽明忽暗的金色光。

林夏忍痛把潮汐核心按进控制槽。她喘着气，左手发抖，右手仍然按住核心。

林夏：现在启动！

### 4. 泵站主厅 · 洪水回落 · 内

泵站主厅仍是同一空间，但现在地面积水退去一半，红色警报灯逐渐熄灭，天窗外的暴雨变小。排水井重新运转，蓝白色水流沿圆形井壁旋转。

林夏靠在控制台边，仍是湿身并左臂受伤状态。煤球停在她脚边，传感器恢复蓝色。

煤球：你违反了七条安全规则。

林夏低头看着裂纹发光的潮汐核心，笑了一下。

林夏：但泵站活了。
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


def poll_job(job_id: str, label: str, timeout: int = 600) -> dict[str, Any]:
    print(f"  等待 {label}: {job_id}")
    start = time.time()
    while time.time() - start < timeout:
        result = api("GET", f"/jobs/{job_id}", timeout=30)
        status = result.get("status")
        payload = result.get("result") or {}
        if isinstance(payload, dict):
            stage = payload.get("stage") or payload.get("message") or ""
            if stage:
                print(f"    {status}: {stage}")
        if status in {"success", "failed"}:
            return result
        time.sleep(3)
    return {"status": "timeout", "error": f"{label} 超时"}


def load_episode(pid: str) -> tuple[dict[str, Any], int]:
    doc = api("GET", f"/projects/{pid}/documents?kind=episode")
    data = doc.get("data") or {}
    if isinstance(data, str):
        data = json.loads(data)
    return data, int(doc.get("version", 0))


def save_episode(pid: str, data: dict[str, Any], version: int) -> int:
    saved = api("PUT", f"/projects/{pid}/documents", {
        "kind": "episode",
        "data": data,
        "version": version,
    })
    return int(saved.get("version", version))


def local_file_for_path(pid: str, path: str) -> Path | None:
    if not path:
        return None
    if path.startswith("/files/"):
        rest = path[len("/files/"):]
        parts = rest.split("/", 1)
        if len(parts) != 2 or parts[0] != pid:
            return None
        return ROOT / "data" / "projects" / pid / parts[1]
    return None


def state_assets(assets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [a for a in assets if a.get("state_variant") or a.get("base_asset_id")]


def choose_assets_to_generate(assets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    chosen: list[dict[str, Any]] = []
    bases = [a for a in assets if not a.get("base_asset_id")]
    states = state_assets(assets)
    for wanted_type in ("character", "location", "prop", "vehicle"):
        item = next((a for a in bases if a.get("type") == wanted_type), None)
        if item:
            chosen.append(item)
    chosen.extend(states[:6])
    asset_map = {str(a.get("id", "")): a for a in assets}
    with_dependencies: list[dict[str, Any]] = []
    for asset in chosen:
        base_id = str(asset.get("base_asset_id", "")).strip()
        if base_id and asset_map.get(base_id):
            with_dependencies.append(asset_map[base_id])
        with_dependencies.append(asset)
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for asset in with_dependencies:
        aid = str(asset.get("id", ""))
        if aid and aid not in seen:
            seen.add(aid)
            unique.append(asset)
    return unique


def ensure_manual_state_assets(pid: str, assets: list[dict[str, Any]]) -> list[str]:
    """如果自动分析漏掉关键状态，用新增状态接口补建，记录为问题。"""
    created: list[str] = []
    names = " ".join(str(a.get("state_name", "")) + " " + str(a.get("name", "")) for a in state_assets(assets))
    base_char = next((a for a in assets if a.get("type") == "character" and not a.get("base_asset_id")), None)
    base_loc = next((a for a in assets if a.get("type") == "location" and not a.get("base_asset_id")), None)
    base_prop = next((a for a in assets if a.get("type") == "prop" and not a.get("base_asset_id")), None)
    requests: list[tuple[dict[str, Any] | None, str, str]] = []
    if "湿" not in names:
        requests.append((base_char, "湿身", "头发湿贴额头，夹克吸水变深，肩膀和袖口有雨水痕迹；脸型、身高比例、夹克基础款和红色工具包不变。"))
    if "伤" not in names:
        requests.append((base_char, "左臂受伤", "左袖被铁片划破，左前臂有少量血迹混着雨水；保持湿身后的同一脸型、身高比例和服装基础结构。"))
    if "洪" not in names and "警报" not in names and "雨" not in names:
        requests.append((base_loc, "暴雨进水警报", "同一废弃潮汐泵站几何不变，地面积水上涨，红色警报灯闪烁，地下水道门涌入黑色雨水。"))
    if "裂" not in names:
        requests.append((base_prop, "裂纹发光", "透明六棱柱外壳出现一道裂纹，裂缝透出不稳定金色光，主体形状和尺寸不变。"))
    for base, state_name, state_changes in requests:
        if not base:
            continue
        res = api("POST", f"/projects/{pid}/assets/{base['id']}/state", {
            "state_name": state_name,
            "state_changes": state_changes,
        })
        created.append(str(res.get("asset", {}).get("id", "")))
        assets[:] = res.get("assets", assets)
    return created


def make_contact_sheet(pid: str, assets: list[dict[str, Any]], out_path: Path) -> Path | None:
    if Image is None or ImageDraw is None:
        return None
    ready = []
    for asset in assets:
        path = local_file_for_path(pid, str(asset.get("path", "")))
        if path and path.exists():
            ready.append((asset, path))
    if not ready:
        return None
    thumb_w, thumb_h = 360, 210
    label_h = 54
    cols = 2
    rows = (len(ready) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * thumb_w, rows * (thumb_h + label_h)), "white")
    draw = ImageDraw.Draw(sheet)
    for idx, (asset, path) in enumerate(ready):
        x = (idx % cols) * thumb_w
        y = (idx // cols) * (thumb_h + label_h)
        img = Image.open(path).convert("RGB")
        img.thumbnail((thumb_w, thumb_h))
        ox = x + (thumb_w - img.width) // 2
        oy = y + (thumb_h - img.height) // 2
        sheet.paste(img, (ox, oy))
        label = f"{asset.get('id')} | {asset.get('type')}"
        if asset.get("base_asset_id"):
            label += f"\nSTATE <- {asset.get('base_asset_id')}"
        draw.text((x + 8, y + thumb_h + 6), label[:120], fill=(0, 0, 0))
    sheet.save(out_path)
    return out_path


def main() -> int:
    started = datetime.now().strftime("%Y%m%d_%H%M%S")
    report: dict[str, Any] = {"started_at": started, "checks": []}

    print("== 0. 服务状态 ==")
    status = api("GET", "/settings/status")
    settings = api("GET", "/settings")
    report["service_status"] = status
    report["asset_prompt_system_v2"] = "ASSET_PROMPT_SYSTEM_V2" in settings.get("asset_gen_system_prompt", "")
    print(json.dumps(status, ensure_ascii=False))
    if not status.get("llm_ready") or not status.get("image_ready"):
        print("LLM 或图片服务未配置，终止。")
        return 2

    print("\n== 1. 创建测试项目 ==")
    project = api("POST", "/projects", {
        "name": f"【验收】资产状态固定版式_{started}",
        "visual_style": "高端 3D 动画电影资产参考图，PBR 材质，电影级布光，真实三维体积，干净生产设计板，禁止二维插画、手绘、赛璐璐和扁平卡通",
        "target_model": "Seedance 2.5",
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
        report_path = REPORT_DIR / f"{started}_asset_state_report_failed_analyze.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
        print(f"分析失败，报告: {report_path}")
        return 3

    episode, version = load_episode(pid)
    assets = episode.get("assets", [])
    segments = episode.get("segments", [])
    report["analysis_summary"] = {
        "asset_count": len(assets),
        "segment_count": len(segments),
        "analysis_errors": (analyze_job.get("result") or {}).get("errors", []),
    }
    print(f"资产 {len(assets)} 个，分段 {len(segments)} 个")
    for asset in assets:
        marker = "STATE" if asset.get("base_asset_id") else "BASE "
        print(f"  {marker} {asset.get('id')} {asset.get('type')} {asset.get('name')} base={asset.get('base_asset_id', '')} state={asset.get('state_name', '')}")

    print("\n== 3. 状态资产结构检查 ==")
    auto_states_before = [a.get("id") for a in state_assets(assets)]
    created_states = ensure_manual_state_assets(pid, assets)
    if created_states:
        print(f"自动分析漏掉部分状态，已补建: {', '.join(created_states)}")
        episode, version = load_episode(pid)
        assets = episode.get("assets", [])
    checks: list[str] = []
    state_list = state_assets(assets)
    if not state_list:
        checks.append("失败：没有状态资产")
    for asset in state_list:
        if not asset.get("base_asset_id"):
            checks.append(f"失败：{asset.get('id')} 缺少 base_asset_id")
        if not asset.get("state_name"):
            checks.append(f"失败：{asset.get('id')} 缺少 state_name")
        if not asset.get("state_changes"):
            checks.append(f"失败：{asset.get('id')} 缺少 state_changes")
        base = next((a for a in assets if a.get("id") == asset.get("base_asset_id")), None)
        if base and base.get("base_asset_id"):
            checks.append(f"失败：{asset.get('id')} 的 base_asset_id 指向状态资产 {base.get('id')}")
    report["state_asset_check"] = {
        "auto_states_before_manual_fix": auto_states_before,
        "manual_created_states": created_states,
        "state_count_final": len(state_list),
        "issues": checks,
    }
    print(json.dumps(report["state_asset_check"], ensure_ascii=False, indent=2))

    print("\n== 4. 批量生成资产图片 ==")
    targets = choose_assets_to_generate(assets)
    # 确保主资产排在状态资产前面，状态图生图才有可用参考。
    base_first = sorted(targets, key=lambda a: 1 if a.get("base_asset_id") else 0)
    generated: list[dict[str, Any]] = []
    for asset in base_first:
        aid = str(asset.get("id"))
        print(f"  生成 {aid} | {asset.get('type')} | {asset.get('name')}")
        try:
            res = api("POST", f"/projects/{pid}/assets/{aid}/generate", timeout=900)
            updated = res.get("asset") or {}
            prompt = str(res.get("prompt_used", ""))
            local_path = local_file_for_path(pid, str(updated.get("path", "")))
            generated.append({
                "id": aid,
                "name": updated.get("name"),
                "type": updated.get("type"),
                "base_asset_id": updated.get("base_asset_id", ""),
                "state_name": updated.get("state_name", ""),
                "path": updated.get("path"),
                "local_path": str(local_path) if local_path else "",
                "exists": bool(local_path and local_path.exists()),
                "prompt_has_no_text_rule": ("无文字" in prompt or "无标签" in prompt) and "固定硬约束" in prompt,
                "prompt_has_3d_style_rule": (
                    ("3D" in prompt or "三维" in prompt)
                    and ("PBR" in prompt or "电影级" in prompt or "动画电影" in prompt)
                    and ("二维" in prompt or "插画" in prompt or "赛璐璐" in prompt)
                ),
                "prompt_excerpt": prompt[:700],
            })
            print(f"    OK {updated.get('path')}")
        except Exception as exc:
            generated.append({"id": aid, "error": str(exc)})
            print(f"    失败: {exc}")
    episode, version = load_episode(pid)
    assets = episode.get("assets", [])
    report["generated_assets"] = generated

    print("\n== 5. 生成 contact sheet ==")
    contact_path = REPORT_DIR / f"{started}_asset_contact_sheet.jpg"
    made = make_contact_sheet(pid, assets, contact_path)
    report["contact_sheet"] = str(made) if made else ""
    if made:
        print(f"contact sheet: {made}")
    else:
        print("未生成 contact sheet")

    print("\n== 6. 写入报告 ==")
    report["finished_at"] = datetime.now().isoformat(timespec="seconds")
    report_path = REPORT_DIR / f"{started}_asset_state_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print(f"报告: {report_path}")

    hard_failures = []
    if checks:
        hard_failures.extend(checks)
    if not generated:
        hard_failures.append("没有生成任何资产图")
    if any(not item.get("exists") for item in generated if not item.get("error")):
        hard_failures.append("存在生成成功但本地文件不存在的资产图")
    if any(item.get("error") for item in generated):
        hard_failures.append("存在资产图生成失败")
    if any(not item.get("prompt_has_no_text_rule") for item in generated if not item.get("error")):
        hard_failures.append("存在生成 prompt 缺少无文字固定硬约束")
    if any(not item.get("prompt_has_3d_style_rule") for item in generated if not item.get("error")):
        hard_failures.append("存在生成 prompt 缺少 3D 动画电影质感约束")

    report["hard_failures"] = hard_failures
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    if hard_failures:
        print("硬性失败：")
        for item in hard_failures:
            print(f"  - {item}")
        return 1
    print("端到端脚本检查通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
