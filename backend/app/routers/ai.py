"""AI 分析和提示词生成路由。"""
from __future__ import annotations

import asyncio
import json
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Document, Job, Project
from ..schemas import JobResponse
from ..services.ai_clients import llm_client

router = APIRouter(prefix="/api", tags=["ai"])


def _pid() -> str:
    return f"job_{secrets.token_hex(6)}"


@router.post("/projects/{pid}/ai/analyze")
async def analyze_script(pid: str, db: Session = Depends(get_db)):
    """启动剧本分析 Job。"""
    project = db.query(Project).filter_by(id=pid).first()
    if not project:
        raise HTTPException(404, "项目不存在")
    if not project.script_text.strip():
        raise HTTPException(400, "剧本内容为空，请先输入剧本")

    job = Job(id=_pid(), project_id=pid, kind="analyze", status="running")
    db.add(job)
    doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if doc:
        doc.version = doc.version + 1
    db.commit()

    # 后台执行分析
    asyncio.create_task(_run_analysis(pid, job.id, project.script_text))
    return {"job_id": job.id}


@router.post("/projects/{pid}/ai/generate-prompts")
async def generate_prompts(pid: str, db: Session = Depends(get_db)):
    """启动提示词生成 Job。"""
    doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not doc:
        raise HTTPException(400, "请先完成剧本分析")

    job = Job(id=_pid(), project_id=pid, kind="generate_prompts", status="running")
    db.add(job)
    db.commit()

    episode_data = json.loads(doc.data)
    asyncio.create_task(_run_prompt_generation(pid, job.id, episode_data))
    return {"job_id": job.id}


@router.post("/projects/{pid}/ai/regenerate-prompt")
async def regenerate_single_prompt(pid: str, body: dict, db: Session = Depends(get_db)):
    """重新生成单条视频提示词。"""
    from ..routers.settings import load_skill_text

    segment_id = (body.get("segment_id") or "").strip()
    if not segment_id:
        raise HTTPException(400, "请提供 segment_id")

    # 读取 episode 数据
    ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not ep_doc:
        raise HTTPException(400, "请先完成剧本分析")

    episode_data = json.loads(ep_doc.data)
    segments = episode_data.get("segments", [])
    overview = episode_data.get("episode", {}).get("director_overview", "")
    visual_style = episode_data.get("episode", {}).get("visual_style", "")
    assets = episode_data.get("assets", [])
    total = len(segments)

    # 找到目标分段
    idx = next((i for i, s in enumerate(segments) if s.get("segment_id") == segment_id), None)
    if idx is None:
        raise HTTPException(404, f"分段 {segment_id} 不存在")

    seg = segments[idx]
    asset_map: dict[str, dict] = {a.get("id", ""): a for a in assets}
    skill_text = load_skill_text()

    # ── 构建 prompt（与批量生成逻辑一致）──
    prev_text = ""
    if idx > 0:
        prev = segments[idx - 1]
        prev_text = f"""### 前段 ({prev.get('segment_id', '')})
原文：{prev.get('original_script_text', '')}
导演阐述：{prev.get('director_description', '')}
"""

    next_text = ""
    if idx < total - 1:
        nxt = segments[idx + 1]
        next_text = f"""### 后段 ({nxt.get('segment_id', '')})
原文：{nxt.get('original_script_text', '')}
"""

    seg_asset_ids = seg.get("asset_ids", [])
    asset_block = ""
    if seg_asset_ids:
        asset_lines = []
        for aid in seg_asset_ids:
            a = asset_map.get(aid)
            if a:
                type_cn = {"character": "角色", "location": "场景", "prop": "道具", "vehicle": "载具"}.get(a.get("type", ""), "资产")
                line = f"- {aid} [{type_cn}] {a.get('name', '')}"
                if a.get("notes"):
                    line += f"：{a['notes']}"
                if a.get("path"):
                    line += f"\n  参考图: {a['path']}"
                asset_lines.append(line)
        if asset_lines:
            asset_block = "## 关联资产\n" + "\n".join(asset_lines)

    prompt_input = f"""请根据你的 Skill 规则，为以下动画分段生成视频生成提示词。

## 整集总阐述
{overview}

## 完整剧本上下文
{prev_text}### 当前分段 ({segment_id}) ← 生成目标 ({idx+1}/{total})
原文：{seg.get('original_script_text', '')}
导演阐述：{seg.get('director_description', '')}
戏剧目标：{seg.get('beat_goal', '')}
{next_text}
## 视觉风格
{visual_style}

{asset_block}

请根据 Skill 规则输出该段的提示词。不要输出思考过程、分析或解释——只输出最终提示词文本。"""

    msg = await llm_client.chat([
        {"role": "system", "content": skill_text},
        {"role": "user", "content": prompt_input},
    ], max_tokens=16384)

    cleaned = _clean_prompt_output(msg)

    # 检测思考泄漏 → 用严格 prompt 重试
    if _looks_like_thinking(cleaned) or not cleaned:
        msg2 = await llm_client.chat([
            {"role": "system", "content": "你是视频提示词生成器。只输出最终提示词文本，禁止输出思考过程、分析、自我对话或任何解释。不要引用 Skill 规则、不要讨论格式、不要写「用户要求」或「我需要」。直接输出提示词。"},
            {"role": "user", "content": prompt_input},
        ], max_tokens=16384)
        cleaned = _clean_prompt_output(msg2)

    if not cleaned:
        raise HTTPException(500, "LLM 返回空结果，请重试或切换模型")

    new_prompt = cleaned

    # ── 更新 prompts 文档 ──
    prompt_doc = db.query(Document).filter_by(project_id=pid, kind="prompts").first()
    if prompt_doc:
        prompts_data = json.loads(prompt_doc.data)
        prompts_list = prompts_data.get("prompts", [])
        for p in prompts_list:
            if p.get("segment_id") == segment_id:
                p["prompt"] = new_prompt
                p.pop("_skipped", None)
                p.pop("_reason", None)
                break
        prompt_doc.data = json.dumps(prompts_data, ensure_ascii=False)
        prompt_doc.version = prompt_doc.version + 1
        prompt_doc.updated_at = datetime.now().isoformat(timespec="seconds")
        db.commit()

    return {
        "ok": True,
        "segment_id": segment_id,
        "prompt": new_prompt,
    }


@router.get("/jobs/{job_id}")
def get_job(job_id: str, db: Session = Depends(get_db)) -> JobResponse:
    job = db.query(Job).filter_by(id=job_id).first()
    if not job:
        raise HTTPException(404, "任务不存在")
    return JobResponse(
        id=job.id,
        kind=job.kind,
        status=job.status,
        result=json.loads(job.result) if job.result else None,
        error=job.error or None,
        created_at=job.created_at or "",
    )


async def _run_analysis(pid: str, job_id: str, script_text: str):
    """后台执行剧本分析。"""
    from ..database import SessionLocal
    db = SessionLocal()
    try:
        # 读取 directing-rules 作为 system prompt
        import os
        from pathlib import Path
        rules_path = Path(__file__).resolve().parents[3] / "legacy" / "references" / "directing-rules.md"
        system_prompt = ""
        if rules_path.exists():
            system_prompt = rules_path.read_text(encoding="utf-8")

        # 更新 job — 开始分析
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({"stage": "analyzing", "message": "正在调用 AI 分析剧本..."}, ensure_ascii=False)
        db.commit()

        messages = [
            {"role": "system", "content": f"""你是一位专业的 3D 动画导演。请根据以下导演规则，分析给定剧本并输出严格的 JSON。

{system_prompt}

输出 JSON 格式要求：
{{
  "overview": "300-700字的整集导演总阐述",
  "assets": [{{"id": "C01", "type": "character", "name": "角色名", "notes": ""}}],
  "segments": [{{
    "segment_id": "EP001-S001",
    "order": 1,
    "duration": 12,
    "original_script_text": "原文片段（必须逐字来自输入，不得修改任何字符）",
    "scene": "01 场景名 内/外 日/夜",
    "beat_goal": "一句话状态变化总结",
    "starting_state": "起始状态",
    "ending_beat": "结束落点",
    "timing_breakdown": {{"dialogue_sec": 2.0, "pause_reaction_sec": 1.5, "action_sec": 3.0, "camera_transition_sec": 2.0, "safety_buffer_sec": 1.0}},
    "timing_method": "估时依据说明",
    "timing_confidence": "medium",
    "director_fields": {{"emotion_intent": "", "spatial_relationship": "", "camera_must_show": "", "performance_scale": ""}},
    "asset_ids": ["C01"],
    "forced_split": false,
    "split_reason": ""
  }}]
}}

重要：
- 请直接输出 JSON，不要用代码块包裹（不要 ```json）
- original_script_text 必须跟输入原文逐字符完全一致
- beat_goal 只写一句话状态变化，禁止使用"本段主要表现"等套话
- director_fields 每项不超过 100 字
- performance_scale 必须明确写"夸张"或"克制"
- camera_must_show 必须包含至少一个具体景别或镜头类型（特写/近景/中景/全景等）
- assets 的类型只能是 character/location/prop/vehicle
"""},
            {"role": "user", "content": f"请分析以下剧本：\n\n{script_text}"},
        ]

        result_text = await llm_client.chat(messages, max_tokens=32768)

        # 更新 job — 正在解析
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({"stage": "parsing", "message": "正在解析分析结果..."}, ensure_ascii=False)
        db.commit()

        # 清理可能的 markdown 代码块
        result_text = result_text.strip()
        if result_text.startswith("```"):
            lines = result_text.split("\n")
            result_text = "\n".join(lines[1:]) if len(lines) > 1 else result_text
        if result_text.endswith("```"):
            result_text = result_text.rsplit("```", 1)[0]

        parsed = json.loads(result_text)

        # 用现有校验器检查
        from ..validators import compose_director_description, preproduction_errors
        errors = preproduction_errors(parsed, script_text)
        # 自动合成 director_description
        for seg in parsed.get("segments", []):
            if not seg.get("director_description") and seg.get("director_fields"):
                seg["director_description"] = compose_director_description(seg["director_fields"])

        # 保存结果
        doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if doc:
            current = json.loads(doc.data)
            current["episode"]["director_overview"] = parsed.get("overview", "")
            current["assets"] = parsed.get("assets", [])
            current["segments"] = parsed.get("segments", [])
            current["analysis"]["estimated_total_duration_sec"] = sum(
                s.get("duration", 0) for s in parsed.get("segments", [])
            )
            doc.data = json.dumps(current, ensure_ascii=False)
            doc.version = doc.version + 1
            doc.updated_at = datetime.now().isoformat(timespec="seconds")

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({"stage": "done",
                                      "overview": parsed.get("overview", ""),
                                      "asset_count": len(parsed.get("assets", [])),
                                      "segment_count": len(parsed.get("segments", [])),
                                      "errors": errors}, ensure_ascii=False)
        db.commit()
    except Exception as e:
        try:
            job2 = db.query(Job).filter_by(id=job_id).first()
            if job2:
                job2.status = "failed"
                job2.error = str(e)
                job2.result = json.dumps({"stage": "error", "error": str(e)}, ensure_ascii=False)
            db.commit()
        except Exception:
            pass
    finally:
        db.close()


def _clean_prompt_output(raw: str) -> str:
    """清理 LLM 输出的提示词：去掉代码块标记、检测思考过程泄漏。"""
    text = raw.strip()

    # 去掉代码块包裹
    for prefix in ("```text", "```"):
        if text.startswith(prefix):
            lines = text.split("\n")
            text = "\n".join(lines[1:]) if len(lines) > 1 else text[len(prefix):]
    for suffix in ("```",):
        if text.rstrip().endswith(suffix):
            text = text.rstrip()[:-(len(suffix))].rstrip()

    return text.strip()


def _looks_like_thinking(text: str) -> bool:
    """检测 LLM 输出是否看起来像思考过程而非最终提示词。"""
    thinking_markers = [
        "用户要求为", "先分析", "我需要", "等等，用户",
        "让我", "我认为", "考虑到", "现在来分析",
        "根据 Skill", "按照规则", "我应该",
    ]
    # 如果开头就是思考标记，判定为思考泄漏
    for marker in thinking_markers:
        if text.strip().startswith(marker):
            return True
    # 如果文本极长（>3000 字）且包含了"规则层级""硬约束"等元讨论，也可能混入了思考
    if len(text) > 3000 and any(kw in text for kw in ["规则层级", "硬约束：", "Skill 输出契约"]):
        return True
    return False


async def _run_prompt_generation(pid: str, job_id: str, episode_data: dict):
    """后台生成视频提示词 — 并发生成所有分段，而非逐段串行。"""
    from ..database import SessionLocal
    from ..routers.settings import load_skill_text

    db = SessionLocal()
    try:
        segments = episode_data.get("segments", [])
        overview = episode_data.get("episode", {}).get("director_overview", "")
        visual_style = episode_data.get("episode", {}).get("visual_style", "")
        total = len(segments)

        # 构建资产查找表
        assets = episode_data.get("assets", [])
        asset_map: dict[str, dict] = {a.get("id", ""): a for a in assets}

        skill_text = load_skill_text()

        # ── 单段 LLM 调用 ──
        async def _gen_one(i: int, seg: dict) -> dict:
            seg_id = seg.get("segment_id", f"seg{i}")

            # ── 完整剧本上下文 ──
            # 前段
            prev_text = ""
            if i > 0:
                prev = segments[i - 1]
                prev_text = f"""### 前段 ({prev.get('segment_id', '')})
原文：{prev.get('original_script_text', '')}
导演阐述：{prev.get('director_description', '')}
"""

            # 后段
            next_text = ""
            if i < total - 1:
                nxt = segments[i + 1]
                next_text = f"""### 后段 ({nxt.get('segment_id', '')})
原文：{nxt.get('original_script_text', '')}
"""

            # ── 关联资产 ──
            seg_asset_ids = seg.get("asset_ids", [])
            asset_block = ""
            if seg_asset_ids:
                asset_lines = []
                for aid in seg_asset_ids:
                    a = asset_map.get(aid)
                    if a:
                        type_cn = {"character": "角色", "location": "场景", "prop": "道具", "vehicle": "载具"}.get(a.get("type", ""), "资产")
                        line = f"- {aid} [{type_cn}] {a.get('name', '')}"
                        if a.get("notes"):
                            line += f"：{a['notes']}"
                        if a.get("path"):
                            line += f"\n  参考图: {a['path']}"
                        asset_lines.append(line)
                if asset_lines:
                    asset_block = "## 关联资产\n" + "\n".join(asset_lines)

            prompt_input = f"""请根据你的 Skill 规则，为以下动画分段生成视频生成提示词。

## 整集总阐述
{overview}

## 完整剧本上下文
{prev_text}### 当前分段 ({seg_id}) ← 生成目标 ({i+1}/{total})
原文：{seg.get('original_script_text', '')}
导演阐述：{seg.get('director_description', '')}
戏剧目标：{seg.get('beat_goal', '')}
{next_text}
## 视觉风格
{visual_style}

{asset_block}

请根据 Skill 规则输出该段的提示词。不要输出思考过程、分析或解释——只输出最终提示词文本。"""

            msg = await llm_client.chat([
                {"role": "system", "content": skill_text},
                {"role": "user", "content": prompt_input},
            ], max_tokens=16384)

            # 清理代码块标记
            cleaned = _clean_prompt_output(msg)

            # 检测思考泄漏 → 用严格 prompt 重试
            if _looks_like_thinking(cleaned) or not cleaned:
                msg2 = await llm_client.chat([
                    {"role": "system", "content": "你是视频提示词生成器。只输出最终提示词文本，禁止输出思考过程、分析、自我对话或任何解释。不要引用 Skill 规则、不要讨论格式、不要写「用户要求」或「我需要」。直接输出提示词。"},
                    {"role": "user", "content": prompt_input},
                ], max_tokens=16384)
                cleaned = _clean_prompt_output(msg2)

            if not cleaned:
                return {
                    "segment_id": seg_id, "order": seg.get("order"),
                    "prompt": "", "scene": seg.get("scene", ""),
                    "duration": seg.get("duration"),
                    "_skipped": True,
                    "_reason": f"LLM 返回空结果。模型 {settings.llm_model} 可能是推理模型，建议切换为 deepseek-chat。",
                }

            return {
                "segment_id": seg_id, "order": seg.get("order"),
                "prompt": cleaned, "scene": seg.get("scene", ""),
                "duration": seg.get("duration"),
            }

        # ── 限量并发生成（最多 3 个并发，避免触发 API 限流）──
        sem = asyncio.Semaphore(3)

        async def _gen_with_limit(i: int, seg: dict) -> dict:
            async with sem:
                # 更新进度
                job = db.query(Job).filter_by(id=job_id).first()
                if job:
                    job.result = json.dumps({
                        "progress": 0, "total": total,
                        "current_segment": seg.get("segment_id", f"seg{i}"),
                        "stage": "generating",
                    }, ensure_ascii=False)
                db.commit()
                return await _gen_one(i, seg)

        # 并发执行所有分段（gather 保持 order 顺序）
        results = await asyncio.gather(
            *[_gen_with_limit(i, seg) for i, seg in enumerate(segments)],
        )

        # ── 一次性保存 ──
        doc = db.query(Document).filter_by(project_id=pid, kind="prompts").first()
        if doc:
            doc.data = json.dumps({"prompts": list(results)}, ensure_ascii=False)
            doc.version = doc.version + 1
        else:
            db.add(Document(project_id=pid, kind="prompts",
                           data=json.dumps({"prompts": list(results)}, ensure_ascii=False), version=1))

        skipped = [p for p in results if p.get("_skipped")]
        ok_count = len(results) - len(skipped)
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({
                "count": ok_count, "total": total, "progress": total,
                "stage": "done",
                "skipped": [{"segment_id": p["segment_id"], "reason": p.get("_reason", "")} for p in skipped],
            }, ensure_ascii=False)
        db.commit()
    except Exception as e:
        # 尝试更新 job 为失败状态
        try:
            job2 = db.query(Job).filter_by(id=job_id).first()
            if job2:
                job2.status = "failed"
                job2.error = str(e)
                job2.result = json.dumps({"stage": "error", "error": str(e)}, ensure_ascii=False)
            db.commit()
        except Exception:
            pass
    finally:
        db.close()
