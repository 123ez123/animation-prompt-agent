"""Agent 对话路由。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import ChatMessage, Document, Project
from ..schemas import ChatRequest, ChatResponse
from ..services.ai_clients import llm_client

router = APIRouter(prefix="/api/projects/{pid}/chat", tags=["chat"])


@router.post("")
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
