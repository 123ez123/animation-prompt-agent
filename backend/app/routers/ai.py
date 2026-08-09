"""AI 分析和提示词生成路由。"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import secrets
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..models import Document, Job, Project
from ..schemas import JobResponse
from ..services.ai_clients import llm_client

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["ai"])


def _pid() -> str:
    return f"job_{secrets.token_hex(6)}"


# ═══════════════════════════════════════════════════════
# 资产图片 → base64 data URI（直接发给 Kimi 多模态）
# ═══════════════════════════════════════════════════════

ASSET_TYPE_CN: dict[str, str] = {
    "character": "角色", "location": "场景", "prop": "道具", "vehicle": "载具",
}


def _asset_to_data_uri(pid: str, asset: dict) -> str | None:
    """将资产参考图转为 base64 data URI。失败返回 None。"""
    asset_path = asset.get("path", "")
    if not asset_path:
        return None
    prefix = f"/files/{pid}/"
    if not asset_path.startswith(prefix):
        return None
    local_path = settings.data_dir / "projects" / pid / asset_path[len(prefix):]
    if not local_path.exists():
        return None
    try:
        img_bytes = local_path.read_bytes()
        b64 = base64.b64encode(img_bytes).decode()
        ext = local_path.suffix.lstrip(".") or "jpeg"
        return f"data:image/{ext};base64,{b64}"
    except Exception:
        return None


def _build_batch_multimodal_prompt(
    *,
    skill_text: str,
    full_script: str,
    overview: str,
    visual_style: str,
    segments: list[dict],
    asset_map: dict[str, dict],
    pid: str,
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

    # ── 资产文字清单 ──
    asset_text_lines: list[str] = []
    for aid in all_asset_ids:
        a = asset_map.get(aid)
        if not a:
            continue
        atype = a.get("type", "other")
        type_cn = ASSET_TYPE_CN.get(atype, "资产")
        name = a.get("name", aid)
        line = f"@资产 {name} [{type_cn}] id={aid}"
        if a.get("notes"):
            line += f" — {a['notes']}"
        line += " 📎有参考图" if a.get("path") else " (文字描述，无参考图)"
        asset_text_lines.append(line)

    asset_text_block = "\n".join(f"- {l}" for l in asset_text_lines) if asset_text_lines else "（无）"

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
                seg_asset_names.append(f"@资产 {a.get('name', aid)}")
        asset_refs = "、".join(seg_asset_names) if seg_asset_names else "（无）"

        block = f"""### 分段 {i+1}/{total}：{seg_id}
原文：{seg.get('original_script_text', '')}
导演阐述：{seg.get('director_description', '')}
戏剧目标：{seg.get('beat_goal', '')}
时长：{seg.get('duration', '?')}s
关联资产：{asset_refs}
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

## 全部资产清单
{asset_text_block}

## 所有分段（共 {total} 段）
{segments_text}
"""

    # ── 构建 user message 的 content 数组 ──
    user_content: list[dict[str, Any]] = [
        {"type": "text", "text": text_context},
    ]

    # ── 嵌入全部资产图片（每张图只传一次）──
    for aid in all_asset_ids:
        a = asset_map.get(aid)
        if not a or not a.get("path"):
            continue
        data_uri = _asset_to_data_uri(pid, a)
        if not data_uri:
            continue
        name = a.get("name", aid)
        atype = a.get("type", "other")
        type_cn = ASSET_TYPE_CN.get(atype, "资产")
        user_content.append({
            "type": "text",
            "text": f"📷 @资产「{name}」({type_cn}) 参考图：",
        })
        user_content.append({
            "type": "image_url",
            "image_url": {"url": data_uri},
        })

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
- 结合参考图的视觉特征，用 @资产名 标注各资产的关键视觉描述
- 不要输出思考过程、分析或解释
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

    asset_text_lines: list[str] = []
    for aid in seg_asset_ids:
        a = asset_map.get(aid)
        if not a:
            continue
        atype = a.get("type", "other")
        type_cn = ASSET_TYPE_CN.get(atype, "资产")
        name = a.get("name", aid)
        line = f"@资产 {name} [{type_cn}] id={aid}"
        if a.get("notes"):
            line += f" — {a['notes']}"
        line += " 📎有参考图" if a.get("path") else " (文字描述，无参考图)"
        asset_text_lines.append(line)

    asset_text_block = "\n".join(f"- {l}" for l in asset_text_lines) if asset_text_lines else "（无）"

    text_context = f"""## 完整剧本（全局上下文）
{full_script[:8000]}{"…(剧本过长已截断)" if len(full_script) > 8000 else ""}

## 整集导演总阐述
{overview}

## 当前分段 ({seg_id}) ← 生成目标 ({current_idx + 1}/{total})
原文：{seg.get('original_script_text', '')}
导演阐述：{seg.get('director_description', '')}
戏剧目标：{seg.get('beat_goal', '')}
{prev_text}
{next_text}

## 视觉风格
{visual_style}

## 关联资产清单
{asset_text_block}
"""

    user_content: list[dict[str, Any]] = [
        {"type": "text", "text": text_context},
    ]

    for aid in seg_asset_ids:
        a = asset_map.get(aid)
        if not a or not a.get("path"):
            continue
        data_uri = _asset_to_data_uri(pid, a)
        if not data_uri:
            continue
        name = a.get("name", aid)
        atype = a.get("type", "other")
        type_cn = ASSET_TYPE_CN.get(atype, "资产")
        user_content.append({
            "type": "text",
            "text": f"📷 @资产「{name}」({type_cn}) 参考图：",
        })
        user_content.append({
            "type": "image_url",
            "image_url": {"url": data_uri},
        })

    instruction = """
请根据以上 Skill 规则、完整剧本、分段信息，以及资产参考图，为当前分段生成视频生成提示词。

要求：
- 结合参考图的视觉特征，在提示词中用 @资产名 标注各资产的关键视觉描述
- 不要输出思考过程、分析或解释——只输出最终提示词文本。"""
    user_content.append({"type": "text", "text": instruction})

    return [
        {"role": "system", "content": skill_text},
        {"role": "user", "content": user_content},
    ]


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
    skill_text = load_skill_text()

    # ── 读取完整剧本原文 ──
    project = db.query(Project).filter_by(id=pid).first()
    full_script = project.script_text if project else ""

    # ── 构建多模态消息（文本 + 资产图片）──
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
    )

    msg = await llm_client.chat(messages, max_tokens=16384)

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
    """清理 LLM 输出的提示词：去掉代码块标记、提取代码块内实际内容。"""
    text = raw.strip()

    # ── 如果文本内部有完整的代码块，优先提取代码块内容 ──
    # 这处理模型在思考文字中夹杂代码块的情况
    import re
    # 匹配 ````text` ... ```` 或 ```` ` ... ```` 代码块（跨行）
    code_block_patterns = [
        re.compile(r"```(?:text)?\s*\n(.*?)```", re.DOTALL),
        re.compile(r"```(?:text)?\s*(.*?)```", re.DOTALL),
    ]
    for pat in code_block_patterns:
        matches = pat.findall(text)
        if matches:
            # 取最后一个（通常是最完整的）代码块内容
            # 但如果第一个代码块看起来像模板示例（以"生成规格"开头且后续有更多内容），
            # 取最后一个不以"片段 "开头模板块的内容
            candidates = [m.strip() for m in matches if m.strip()]
            if candidates:
                # 优先取不以 Skill 示例格式开头的内容（排除模板示例泄漏）
                real_candidates = [
                    c for c in candidates
                    if not c.startswith("生成规格") or "生成规格" not in c[:20]
                ]
                if real_candidates:
                    text = real_candidates[-1]
                else:
                    # 所有都是示例格式？取最后一个非空的
                    text = candidates[-1]
                break

    # 去掉开头/结尾的代码块标记（如果还有）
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
    """后台生成视频提示词 — 一次性调用 Kimi 多模态，输出全部段落的提示词。

    流程：
    1. 读取完整剧本原文
    2. 收集全部资产图片（去重）
    3. 构建多模态消息：Skill + 全文 + 全部段落 + 全部资产图片 → 一次发给 Kimi
    4. 解析分隔标记，拆分为每段的提示词
    """
    from ..database import SessionLocal
    from ..routers.settings import load_skill_text

    db = SessionLocal()
    try:
        segments = episode_data.get("segments", [])
        overview = episode_data.get("episode", {}).get("director_overview", "")
        visual_style = episode_data.get("episode", {}).get("visual_style", "")
        total = len(segments)

        assets = episode_data.get("assets", [])
        asset_map: dict[str, dict] = {a.get("id", ""): a for a in assets}

        skill_text = load_skill_text()

        project = db.query(Project).filter_by(id=pid).first()
        full_script = project.script_text if project else ""

        # ── 更新进度 ──
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.result = json.dumps({
                "progress": 0, "total": total,
                "stage": "generating",
                "message": f"正在调用 Kimi 多模态，一次生成 {total} 段提示词…",
            }, ensure_ascii=False)
        db.commit()

        # ── 一次调用 Kimi，输出全部段落 ──
        messages = _build_batch_multimodal_prompt(
            skill_text=skill_text,
            full_script=full_script,
            overview=overview,
            visual_style=visual_style,
            segments=segments,
            asset_map=asset_map,
            pid=pid,
        )

        raw = await llm_client.chat(messages, max_tokens=32768)
        logger.info("Kimi 批量输出长度: %d 字符", len(raw))
        logger.debug("Kimi 批量输出前 500 字符: %s", raw[:500])

        cleaned = _clean_prompt_output(raw)

        # 检测思考泄漏 → 重试
        if _looks_like_thinking(cleaned) or not cleaned:
            logger.warning("批量生成疑似思考泄漏，重试…")
            strict_messages = [
                {"role": "system", "content": "你是视频提示词生成器。只输出最终提示词文本，禁止输出思考过程、分析或解释。严格使用 ========== segment_id ========== 作为段落分隔标记。"},
                {"role": "user", "content": cleaned if cleaned else "请重新生成所有段落的提示词。"},
            ]
            raw2 = await llm_client.chat(strict_messages, max_tokens=32768)
            cleaned = _clean_prompt_output(raw2)

        # ── 解析分隔标记，拆分为各段 ──
        parsed = _parse_batch_output(cleaned, segments)
        results: list[dict] = []
        for seg in segments:
            sid = seg.get("segment_id", "")
            prompt = parsed.get(sid, "")
            if prompt:
                results.append({
                    "segment_id": sid,
                    "order": seg.get("order"),
                    "prompt": prompt,
                    "scene": seg.get("scene", ""),
                    "duration": seg.get("duration"),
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
        if doc:
            doc.data = json.dumps({"prompts": results}, ensure_ascii=False)
            doc.version = doc.version + 1
        else:
            db.add(Document(project_id=pid, kind="prompts",
                           data=json.dumps({"prompts": results}, ensure_ascii=False), version=1))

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


def _parse_batch_output(raw: str, segments: list[dict]) -> dict[str, str]:
    """解析批量输出，按 ========== segment_id ========== 分隔。

    返回 {segment_id: prompt_text} 映射。
    """
    import re
    result: dict[str, str] = {}

    # 收集所有已知的 segment_id
    known_ids = {s.get("segment_id", "") for s in segments if s.get("segment_id")}

    logger.info("_parse_batch_output: text长度=%d known_ids=%s", len(raw), known_ids)
    logger.debug("raw前500: %s", raw[:500])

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
