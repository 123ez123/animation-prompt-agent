"""Agent 对话路由。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import ChatMessage, Document, Project
from ..schemas import ChatRequest, ChatResponse, TextReviewRequest, TextReviewResponse
from ..services.ai_clients import llm_client
from ..services.job_submission import durable_sync_receipt

router = APIRouter(prefix="/api/projects/{pid}/chat", tags=["chat"])


def build_text_review_system_prompt(text_type: str) -> str:
    """构建只读文本检查规则，避免润色时误改生产参数或项目数据。"""
    if text_type == "video_prompt":
        return """你是 AI 动画视频提示词校对助手。只校对用户粘贴的中文视频提示词，不读取、不修改项目数据。

任务：修正错别字、病句、指代不清和重复表达；让镜头、人物动作和表演节拍更易读。
硬规则：不得改变任何剧情事实、时长、镜头编号、画幅、模型参数、资产 ID、@image/@voice/@资产引用、角色名称、空间位置、动作结果或音频要求；不得凭空添加镜头、资产或技术参数。
输入可能包含多个“【段落 ID】”区块。请按原段落顺序逐段输出，不要输出 JSON、数组、字段名或代码块。
请只按以下格式输出：
修订版：
【段落 S001】
（可直接复制使用的该段完整提示词）

检查说明：
- （列出实际改动；若没有问题写“未发现明显错别字或语病”）"""
    return """你是动画导演阐述校对助手。只校对用户粘贴的导演阐述，不读取、不修改项目数据。

任务：修正错别字、病句、指代不清和重复表达，让镜头、构图、调度、表演和情绪要求更清楚。不得凭空添加剧情事实、角色、资产、动作或镜头要求；原文存在矛盾时应在检查说明中指出，不能擅自决定。
请只按以下格式输出：
修订版：
（可直接复制使用的完整导演阐述）

检查说明：
- （列出实际改动、表达不通顺处或潜在矛盾；若没有问题写“未发现明显错别字或语病”）"""


@router.post("/review-text")
@durable_sync_receipt("chat_review_text")
async def review_text(pid: str, body: TextReviewRequest, db: Session = Depends(get_db)) -> TextReviewResponse:
    """校对粘贴文本，只返回建议，不写回项目、提示词或聊天记录。"""
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "请先粘贴需要检查的文本")
    if len(text) > 30000:
        raise HTTPException(413, "单次检查最多支持 30000 个字符")
    text_type = body.text_type if body.text_type in {"director_statement", "video_prompt"} else "director_statement"
    reply = await llm_client.chat([
        {"role": "system", "content": build_text_review_system_prompt(text_type)},
        {"role": "user", "content": text},
    ], max_tokens=6000)
    return TextReviewResponse(reply=(reply or "未得到检查结果，请重试。").strip())


@router.post("/review-project-text")
@durable_sync_receipt("chat_review_project_text")
async def review_project_text(pid: str, body: TextReviewRequest, db: Session = Depends(get_db)) -> TextReviewResponse:
    """直接读取当前项目的导演阐述或视频提示词检查，不要求用户复制粘贴。"""
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    text_type = body.text_type if body.text_type in {"director_statement", "video_prompt"} else "director_statement"
    if text_type == "director_statement":
        doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if not doc:
            raise HTTPException(400, "请先完成剧本分析")
        episode = json.loads(doc.data)
        blocks = [f"【总导演阐述】\n{episode.get('episode', {}).get('director_overview', '')}"]
        for segment in episode.get("segments", []):
            blocks.append(
                f"【段落 {segment.get('segment_id', '')}】\n"
                f"导演阐述：{segment.get('director_description', '')}\n"
                f"导演字段：{json.dumps(segment.get('director_fields', {}), ensure_ascii=False)}"
            )
        source_text = "\n\n".join(blocks)
    else:
        doc = db.query(Document).filter_by(project_id=pid, kind="prompts").first()
        if not doc:
            raise HTTPException(400, "当前项目还没有视频提示词")
        prompt_data = json.loads(doc.data)
        prompt_items = prompt_data.get("prompts", [])
        if not prompt_items:
            raise HTTPException(400, "当前项目还没有视频提示词")
        source_text = "\n\n".join(
            f"【段落 {item.get('segment_id', '')}】\n{item.get('prompt', '')}"
            for item in prompt_items
        )

    # 只把当前项目可检查的文本送给模型；此接口不写回任何文档或聊天记录。
    if len(source_text) > 60000:
        raise HTTPException(413, "当前项目文本过长，请先减少分段后再检查")
    reply = await llm_client.chat([
        {"role": "system", "content": build_text_review_system_prompt(text_type)},
        {"role": "user", "content": source_text},
    ], max_tokens=6000)
    return TextReviewResponse(reply=(reply or "未得到检查结果，请重试。").strip())


@router.post("")
@durable_sync_receipt("agent_chat")
async def agent_chat(pid: str, body: ChatRequest, db: Session = Depends(get_db)) -> ChatResponse:
    """Agent 对话：自然语言修改项目数据。"""
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")

    # 获取当前 episode 数据
    doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not doc:
        raise HTTPException(400, "请先完成剧本分析")

    episode = json.loads(doc.data)
    segments = episode.get("segments", [])
    assets = episode.get("assets", [])

    # 构建序号 → segment_id 映射
    ordinal_map = {}
    for i, seg in enumerate(sorted(segments, key=lambda s: s.get("order", 0))):
        n = i + 1
        ordinal_map[f"第{n}段"] = seg.get("segment_id")
        ordinal_map[f"第{n}镜"] = seg.get("segment_id")
        ordinal_map[f"S{n:03d}"] = seg.get("segment_id")

    # 构建项目快照
    snapshot = {
        "overview": episode.get("episode", {}).get("director_overview", ""),
        "segments": [
            {"segment_id": s.get("segment_id"), "order": s.get("order"),
             "scene": s.get("scene"), "beat_goal": s.get("beat_goal"),
             "director_description": s.get("director_description", ""),
             "director_fields": s.get("director_fields", {})}
            for s in segments
        ],
        "assets": [{"id": a.get("id"), "type": a.get("type"), "name": a.get("name")} for a in assets],
        "ordinal_map": ordinal_map,
    }

    system_prompt = f"""你是动画制作助手的 Agent。用户用自然语言指示你修改当前集数（{episode.get('episode', {}).get('episode_id', 'EP001')}）的数据。

当前项目状态：
{json.dumps(snapshot, ensure_ascii=False, indent=2)}

请回复 JSON，格式为：
{{
  "reply": "给用户的中文回复",
  "actions": [
    {{
      "type": "update_segment_field",
      "segment_id": "EP001-S001",
      "field": "camera_must_show | emotion_intent | spatial_relationship | performance_scale | director_description | beat_goal",
      "op": "append | replace",
      "value": "修改后的值"
    }}
  ]
}}

允许的 action type：
- update_segment_field: 修改分段导演字段
- update_overview: 修改总阐述，value 为新文本
- rename_asset: 重命名资产，需要 asset_id + value（新名称）

请直接输出 JSON，不要代码块包裹。"""

    # 调用 LLM
    raw = await llm_client.chat([
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": body.message},
    ], max_tokens=4096)

    # 解析 LLM 响应
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.split("\n")
        raw = "\n".join(lines[1:]) if len(lines) > 1 else raw
    if raw.endswith("```"):
        raw = raw.rsplit("```", 1)[0]

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        # 如果 LLM 返回的不是 JSON，就用纯文本回复
        db.add(ChatMessage(project_id=pid, role="user", content=body.message))
        db.add(ChatMessage(project_id=pid, role="assistant", content=raw))
        db.commit()
        return ChatResponse(reply=raw, applied=[])

    applied = []
    for action in result.get("actions", []):
        atype = action.get("type")
        if atype == "update_segment_field":
            sid = action.get("segment_id")
            field = action.get("field")
            op = action.get("op", "replace")
            value = action.get("value", "")
            for seg in segments:
                if seg.get("segment_id") == sid:
                    if field in ("emotion_intent", "spatial_relationship", "camera_must_show", "performance_scale"):
                        seg.setdefault("director_fields", {})[field] = value if op == "replace" else (
                            str(seg["director_fields"].get(field, "")) + "；" + str(value)
                        ).strip("；")
                    elif field == "director_description":
                        seg[field] = value if op == "replace" else (
                            str(seg.get(field, "")) + "\n" + str(value)
                        ).strip()
                    else:
                        seg[field] = value
                    applied.append({"type": atype, "segment_id": sid, "field": field})
                    break
        elif atype == "update_overview":
            episode["episode"]["director_overview"] = action.get("value", "")
            applied.append({"type": atype})
        elif atype == "rename_asset":
            aid = action.get("asset_id")
            new_name = action.get("value")
            for a in assets:
                if a.get("id") == aid:
                    a["name"] = new_name
                    a["name_edited"] = True
                    applied.append({"type": atype, "asset_id": aid})
                    break

    if applied:
        doc.data = json.dumps(episode, ensure_ascii=False)
        doc.version = doc.version + 1

    db.add(ChatMessage(project_id=pid, role="user", content=body.message))
    db.add(ChatMessage(project_id=pid, role="assistant", content=result.get("reply", "")))
    db.commit()

    return ChatResponse(reply=result.get("reply", "已处理"), applied=applied)


@router.get("/history")
def chat_history(pid: str, db: Session = Depends(get_db)):
    messages = (
        db.query(ChatMessage)
        .filter_by(project_id=pid)
        .order_by(ChatMessage.created_at.asc())
        .all()
    )
    return [{"role": m.role, "content": m.content, "created_at": m.created_at} for m in messages]
