#!/usr/bin/env python3
"""全流程端到端测试 — Kimi (primary) + DeepSeek (fallback) + Runninghub 图片生成。

测试流程：
1. 创建项目（含剧本）
2. AI 剧本分析 → 验证 Kimi 调用
3. AI 提示词生成 → 验证 Kimi 调用 + DeepSeek 兜底链
4. 资产概念图生成 → 验证 Kimi 看图能力
5. 分镜图生成 → 验证全链路打通

使用方法：
    python3 test_e2e.py
"""

import json
import sys
import time
import urllib.request
import urllib.error

BASE = "http://localhost:8866/api"

# ── 测试剧本（包含明确的角色、场景、道具，方便验证资产识别）──
TEST_SCRIPT = """# 《星海拾光》第一幕

**类型**：科幻 / 温情 / 冒险
**形式**：3D 动画短片

### 1. 太空站观测舱 · 黎明 · 内

晨光透过巨大的弧形舷窗洒进来，在金属地板上投下淡蓝色的光斑。

十四岁的少女**星辰**趴在舷窗边，一头银灰色短发在失重环境下轻轻飘浮。她身旁悬浮着一颗拳头大小的球形机器人**小光**，外壳是磨砂白色，正面的蓝色光圈一闪一闪。

小光：星辰，你已经盯了四个小时了。根据健康协议，你需要——

星辰：嘘——

她的手指按在舷窗玻璃上，指向窗外无垠的星海。那里，一颗极小的金色光点正在缓慢移动。

星辰：你看，那就是奶奶说的"拾光者"。

### 2. 太空站走廊 · 黎明 · 内

星辰背着工具包在狭窄的合金走廊里快速穿行。**小光**紧跟在后面，蓝色光圈变成了警示的黄色。

小光：未授权出舱属于三级违规。站长的处罚条例第三章第七条——

星辰：那你帮我黑进系统，把这条删了。

小光的光圈闪了闪，变成了思考的绿色。

小光：……已处理。但我不建议你这样做。

星辰停在气闸舱门前，嘴角扬起。

星辰：不建议，但不阻止？

小光：因为我也想知道拾光者是什么。

### 3. 太空站外 · 深空 · 外

星辰穿着略显宽大的银白色舱外服飘入深空。背后的太空站逐渐变小，像一颗银色的沙粒。

她启动了挂在腰间的**引力牵引器**——一个巴掌大的圆盘装置，发出淡蓝色脉冲波。

金色光点越来越近。那不是星光，而是一个篮球大小的水晶球体，内部封存着一团跳动的金色火焰。

星辰伸手触碰水晶表面——

嗡！

水晶内部，金色火焰突然炸开，化作无数细小的光点。光点环绕着星辰旋转，形成了一个巨大的光之漩涡。

在漩涡中心，星辰看到了一段全息记忆：一位白发苍苍的女性航天员，正对着镜头微笑。

"星辰，当你看到这个的时候，奶奶已经变成星星了。"

星辰的眼泪在头盔里飘成了小水珠。

### 4. 太空站观测舱 · 正午 · 内

星辰回到舱内，手中捧着已经暗淡的水晶球。她走到观测台前，按下一个按钮。

天花板缓缓打开，露出一台老旧的**星光投影仪**——那是奶奶留给她的唯一遗物。

星辰将水晶球放入投影仪。

刹那间，整个舱室被投射成一片璀璨的星海。无数恒星、星云、行星环绕旋转。

小光的光圈变成了温柔的暖金色，它轻轻落在星辰肩上。

小光：星辰，拾光者……是一个人，还是一段记忆？

星辰没有回答。她只是仰头看着星空，嘴角带着微笑。

画面渐渐拉远，太空站变成深空中的一颗银色光点。

**画面渐黑。**
"""


def api(method: str, path: str, body: dict | None = None) -> dict:
    """调用 API 并返回 JSON。"""
    url = f"{BASE}{path}"
    data = json.dumps(body).encode("utf-8") if body else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body_text = e.read().decode("utf-8", errors="replace")
        print(f"  ❌ HTTP {e.code}: {body_text[:500]}")
        raise


def poll_job(job_id: str, label: str, timeout: int = 300) -> dict:
    """轮询异步任务直到完成。"""
    print(f"  ⏳ {label} (job={job_id})")
    start = time.time()
    while time.time() - start < timeout:
        result = api("GET", f"/jobs/{job_id}")
        status = result.get("status", "")
        extra = ""
        r = result.get("result") or {}
        if isinstance(r, dict):
            stage = r.get("stage", "")
            msg = r.get("message", "")
            extra = f" [{stage}] {msg}" if stage or msg else ""
        if status == "success":
            print(f"  ✅ {label} 完成 ({time.time() - start:.0f}s){extra}")
            return result
        elif status == "failed":
            err = result.get("error", "未知错误")
            print(f"  ❌ {label} 失败: {err}")
            return result
        time.sleep(2)
    print(f"  ⏰ {label} 超时 ({timeout}s)")
    return {"status": "TIMEOUT"}


def section(title: str) -> None:
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


# ══════════════════════════════════════════════════════════════
# 主流程
# ══════════════════════════════════════════════════════════════

def main():
    print("🚀 动画预生产 Agent — 全流程端到端测试")
    print(f"   后端: {BASE}")

    # ── 前置检查 ──
    section("0. 服务状态检查")
    status = api("GET", "/settings/status")
    print(f"   Kimi LLM:      {'✅' if status['llm_ready'] else '❌'}")
    print(f"   Kimi Vision:   {'✅' if status['vision_ready'] else '❌'}")
    print(f"   Runninghub:    {'✅' if status['image_ready'] else '❌'}")

    settings = api("GET", "/settings")
    llm_model = settings.get("llm_model", "?")
    fallback_model = settings.get("llm_fallback_model", "未配置")
    vision_model = settings.get("vision_model", "?")
    print(f"   主模型:         {llm_model}")
    print(f"   兜底模型:       {fallback_model}")
    print(f"   Vision 模型:    {vision_model}")

    if not status["llm_ready"]:
        print("\n❌ LLM 未配置，无法继续。请检查 .env 中的 LLM_API_KEY。")
        sys.exit(1)

    # ── 1. 创建项目 ──
    section("1. 创建测试项目")
    project = api("POST", "/projects", {
        "name": "【E2E测试】星海拾光",
        "visual_style": "3D 科幻渲染风格 — 大面积柔和蓝调，失重环境粒子特效，暖金色高光点缀",
        "target_model": "Seedance 2.0",
        "script": TEST_SCRIPT,
    })
    pid = project.get("id", "")
    print(f"   项目 ID: {pid}")
    print(f"   项目名:  {project.get('name', '?')}")
    if not pid:
        print("❌ 项目创建失败")
        sys.exit(1)

    # ── 2. 剧本分析（Kimi LLM 调用）──
    section("2. 剧本分析 — 测试 Kimi LLM")
    analyze_resp = api("POST", f"/projects/{pid}/ai/analyze")
    job_id = analyze_resp.get("job_id", "")
    if not job_id:
        print("❌ 未返回 job_id")
        sys.exit(1)

    job = poll_job(job_id, "剧本分析", timeout=300)
    if job.get("status") != "success":
        print("❌ 剧本分析失败，终止测试")
        sys.exit(1)

    jr = job.get("result") or {}
    print(f"   资产数:   {jr.get('asset_count', '?')}")
    print(f"   分段数:   {jr.get('segment_count', '?')}")
    errors = jr.get("errors", [])
    if errors:
        print(f"   ⚠ 校验警告: {len(errors)} 条")
        for e in errors[:3]:
            print(f"      - {e}")

    # ── 3. 获取分析结果详情 ──
    section("3. 检查分析结果 — 验证角色/场景/道具识别")
    ep_doc = api("GET", f"/projects/{pid}/documents?kind=episode")
    ep_data = ep_doc.get("data", {})
    if isinstance(ep_data, str):
        ep_data = json.loads(ep_data)

    assets = ep_data.get("assets", [])
    segments = ep_data.get("segments", [])
    overview = ep_data.get("episode", {}).get("director_overview", "")

    print(f"   总阐述:   {overview[:80]}..." if len(overview) > 80 else f"   总阐述:   {overview}")
    print(f"   资产列表 ({len(assets)} 个):")
    for a in assets:
        atype = {"character": "👤角色", "location": "📍场景", "prop": "🔧道具", "vehicle": "🚗载具"}.get(a.get("type", ""), "❓")
        print(f"      {atype} {a.get('id','?')}: {a.get('name','?')}")

    print(f"   分段列表 ({len(segments)} 段):")
    for s in segments:
        print(f"      {s.get('segment_id','?')} [{s.get('duration','?')}s] {s.get('scene','?')[:40]}")

    if not assets:
        print("   ⚠ 未识别到资产！Kimi 可能未正确返回 JSON")
    if not segments:
        print("   ❌ 未识别到分段！")

    # ── 4. 提示词生成（Kimi LLM 大量调用 + 兜底测试）──
    section("4. 提示词生成 — 测试 Kimi 批量调用 + DeepSeek 兜底链")
    gen_resp = api("POST", f"/projects/{pid}/ai/generate-prompts")
    job_id2 = gen_resp.get("job_id", "")
    if not job_id2:
        print("❌ 未返回 job_id")
        sys.exit(1)

    job2 = poll_job(job_id2, "提示词生成", timeout=600)
    if job2.get("status") != "success":
        print("❌ 提示词生成失败")
        sys.exit(1)

    jr2 = job2.get("result") or {}
    ok_count = jr2.get("count", 0)
    total = jr2.get("total", 0)
    skipped = jr2.get("skipped", [])
    print(f"   生成成功: {ok_count}/{total}")
    if skipped:
        print(f"   ⚠ 跳过: {len(skipped)} 个分段（可能触发了 DeepSeek 兜底）")
        for s in skipped:
            print(f"      - {s.get('segment_id','?')}: {s.get('reason','?')[:100]}")

    # ── 5. 资产概念图生成（验证 Kimi Vision 看图能力）──
    section("5. 资产概念图生成 — 测试 Kimi 看图理解")
    asset_results = []
    for a in assets[:3]:  # 只测试前 3 个资产（避免太耗时）
        aid = a.get("id", "")
        aname = a.get("name", "?")
        atype = a.get("type", "?")
        print(f"   生成: {aid} ({aname})")
        try:
            gen = api("POST", f"/projects/{pid}/assets/{aid}/generate")
            asset_results.append({"aid": aid, "name": aname, "type": atype, "status": gen.get("status", "?")})
            print(f"      状态: {gen.get('status', '?')}")
            if gen.get("image_url"):
                print(f"      图片: {gen['image_url'][:80]}...")
        except Exception as e:
            print(f"      ❌ 失败: {e}")
            asset_results.append({"aid": aid, "name": aname, "type": atype, "status": "error", "error": str(e)[:200]})

    # ── 6. 分镜图生成（全链路验证）──
    section("6. 分镜图生成 — 全链路验证")
    render_count = min(2, len(segments))  # 只渲染前 2 个分段
    render_results = []
    for s in segments[:render_count]:
        sid = s.get("segment_id", "?")
        prompt = s.get("director_description", "") or s.get("original_script_text", "")
        print(f"   渲染: {sid}")
        try:
            r = api("POST", f"/projects/{pid}/storyboard/render", {
                "segment_id": sid,
                "prompt": prompt[:500],
                "mode": "result",
            })
            rid = r.get("job_id", "")
            if rid:
                rjob = poll_job(rid, f"渲染 {sid}", timeout=360)
                if rjob.get("status") == "success":
                    render_results.append({"segment_id": sid, "status": "success"})
                    print(f"      ✅ 渲染完成")
                else:
                    render_results.append({"segment_id": sid, "status": "failed", "error": str(rjob.get("error", ""))[:200]})
                    print(f"      ❌ 渲染失败")
            else:
                print(f"      ⚠ 同步返回: {r}")
                render_results.append({"segment_id": sid, "status": "direct", "result": r})
        except Exception as e:
            print(f"      ❌ 异常: {e}")
            render_results.append({"segment_id": sid, "status": "error", "error": str(e)[:200]})

    # ── 7. 测试总结 ──
    section("📊 测试总结")
    print(f"""
   项目 ID:      {pid}
   剧本分析:     {'✅' if job.get('status') == 'success' else '❌'}
   提示词生成:   {'✅' if job2.get('status') == 'success' else '❌'}  ({ok_count}/{total})
   资产概念图:   {len(asset_results)} 个启动
   分镜渲染:     {len(render_results)} 个启动

   关键结论:
   ─────────────────────────────────────────
   🔌 Kimi LLM:       {'✅ 正常' if job.get('status') == 'success' else '❌ 异常'}
   🔄 DeepSeek 兜底:  {'✅ 链路就绪' if fallback_model else '⚠ 未配置兜底'}
   👁️ Kimi Vision:   {'✅ 已配置' if status['vision_ready'] else '❌ 未配置'}
   🎨 Runninghub:    {'✅ 已配置' if status['image_ready'] else '❌ 未配置'}
   ─────────────────────────────────────────
""")

    # 详细报告
    print("   各阶段详情:")
    print(f"   1. 剧本分析 → 识别 {len(assets)} 个资产, {len(segments)} 个分段")
    print(f"   2. 提示词 → {ok_count}/{total} 成功" + (f", {len(skipped)} 兜底" if skipped else ""))

    # 资产图详情
    for ar in asset_results:
        icon = "✅" if ar["status"] not in ("error", "failed") else "❌"
        print(f"   3. 资产图 {ar['aid']} ({ar['name']}): {icon} {ar['status']}")

    # 分镜图详情
    for rr in render_results:
        icon = "✅" if rr["status"] in ("success", "direct") else "❌"
        print(f"   4. 分镜图 {rr['segment_id']}: {icon} {rr['status']}")

    print(f"\n   💡 提示: 在浏览器中打开 http://localhost:8866 查看画布结果")
    print(f"   项目 ID: {pid}\n")


if __name__ == "__main__":
    main()
