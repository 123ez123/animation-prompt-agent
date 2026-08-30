"""AI 剧集音乐策划与 RunningHub Suno 生成。"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..database import SessionLocal, get_db
from ..models import Document, Job, Project
from ..services.ai_clients import image_gen_client, llm_client
from ..services.operation_logs import add_operation_log
from ..services.storage import project_data_dir
from ..services.job_submission import ACTIVE_STATUSES, find_active_duplicate, find_active_target, find_recent_success, request_fingerprint, stamp_submission
from ..services.storage_backend import validate_downloaded_media

router = APIRouter(prefix="/api/projects/{pid}/music", tags=["music"])

SUNO_CUSTOM_ENDPOINT = "rhart-audio/suno-v5/custom"
SUNO_PRICE_PER_GROUP_CNY = 0.72
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(pid: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(pid, threading.Lock())


def _default_music_data() -> dict:
    return {
        "analysis": {},
        "draft": {"title": "", "styles": "", "lyrics": "", "vocal_mode": "instrumental"},
        "user_requirements": {"genre": "", "instruments": "", "must_include": "", "exclude": "", "notes": ""},
        "prompt_versions": [],
        "groups": [],
        "cues": [],
        "active_cue_id": "",
        "prompt_ready": False,
        "active_prompt_version_id": "",
        "analysis_source": {},
        "updated_at": "",
    }


def _music_doc(db: Session, pid: str, create: bool = False) -> tuple[Document | None, dict]:
    doc = db.query(Document).filter_by(project_id=pid, kind="music").first()
    if not doc:
        if not create:
            return None, _default_music_data()
        data = _default_music_data()
        doc = Document(project_id=pid, kind="music", data=json.dumps(data, ensure_ascii=False), version=1)
        db.add(doc)
        db.flush()
        return doc, data
    try:
        data = json.loads(doc.data)
    except (json.JSONDecodeError, TypeError):
        data = _default_music_data()
    base = _default_music_data()
    base.update(data if isinstance(data, dict) else {})
    return doc, base


def _write_music(db: Session, doc: Document, data: dict) -> None:
    data["updated_at"] = datetime.now().isoformat(timespec="seconds")
    doc.data = json.dumps(data, ensure_ascii=False)
    doc.version = int(doc.version or 0) + 1


def _parse_json_reply(text: str) -> dict:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start >= 0 and end > start:
        cleaned = cleaned[start:end + 1]
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("AI未返回对象")
    return data


def _preserve_explicit_bpm(source_styles: str, generated_styles: str) -> str:
    """Keep a cue's explicitly approved tempo when the LLM rewrites its Styles."""
    source_matches = re.findall(r"\b(\d{2,3})\s*BPM\b", source_styles or "", flags=re.I)
    if len(set(source_matches)) != 1:
        return generated_styles
    locked = f"{source_matches[0]} BPM"
    if re.search(r"\b\d{2,3}\s*BPM\b", generated_styles or "", flags=re.I):
        return re.sub(r"\b\d{2,3}\s*BPM\b", locked, generated_styles, flags=re.I)
    return f"{generated_styles.rstrip(' ,')}, {locked}"


def _director_overview_text(episode: dict) -> str:
    """Read both legacy object and current plain-text director statements."""
    value = episode.get("episode")
    if isinstance(value, dict):
        return str(value.get("director_overview") or value.get("overview") or "").strip()
    if isinstance(value, str) and value.strip():
        return value.strip()
    return str(episode.get("director_overview") or episode.get("overview") or "").strip()


def _analysis_prompt(project: Project, episode: dict) -> str:
    script = str(project.script_text or "").strip()
    if not script:
        script = "\n".join(str(s.get("original_script_text", "")) for s in episode.get("segments", []))
    overview = _director_overview_text(episode)
    segment_direction = "\n".join(
        f"{s.get('segment_id', '')} {s.get('scene', '')}: {s.get('director_description', '')}"
        for s in episode.get("segments", []) if s.get("director_description")
    )
    segment_list = "\n".join(
        f"- {s.get('segment_id', '')}｜{s.get('scene', '')}｜{s.get('original_script_text', '')[:700]}｜导演：{s.get('director_description', '')[:500]}"
        for s in episode.get("segments", [])
    )
    return f"""项目：{project.name}
视觉风格：{project.visual_style}

完整剧本（只用于剧情、对白、场景和剧情内原声事件；不要从这里提取或推断 BPM、曲风和配器）：
{script}

整集导演总阐述（配乐的 BPM、曲风、配器和节奏设计以此处为最高依据）：
{overview or '（未填写）'}

分段导演阐述：
{segment_direction or '（未填写）'}

必须按以下剧本段落规划配乐（不能把整集只做成一首覆盖所有情绪的音乐）：
{segment_list or '（未找到段落）'}
"""


async def _run_analysis(pid: str, job_id: str) -> None:
    db = SessionLocal()
    try:
        project = db.query(Project).filter_by(id=pid).first()
        ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
        if not project or not ep_doc:
            raise RuntimeError("请先完成剧本分析")
        episode = json.loads(ep_doc.data)
        system = """你是动画电影配乐导演。先分析剧本和导演阐述，再按 Suno Custom Mode 设计配乐。只输出 JSON，不要代码块。
1. analysis 内的 audience、genre、theme、core_emotion、supporting_emotions、emotion_arc、highlight_moments、avoid_elements 必须来自剧本事实；highlight_moments 每项有 moment、emotion、music_action。
2. styles 必须是适合 Suno Style of Music 的短标签串：优先英文音乐关键词、逗号分隔、最多500字符，顺序为 Genre, Mood, Tempo, Instruments, Arrangement, Production；不能写剧情复述、长句或艺术家姓名。
3. lyrics 使用 [Intro]、[Verse]、[Chorus] 等结构标签，写原创歌词，不能照抄剧本。
4. instrumental_styles 是纯音乐版 styles，必须有 instrumental / no vocals / no lyrics，并用乐器和编曲说明情绪。
5. cues 必须按传入 segment_id 做逐段配乐；可合并连续且情绪相同的段落，但要覆盖全部段落。不要把有文戏、动作戏、危机戏的一集做成一首全程通用音乐。每个 cue 有 id、segment_ids、title、summary、dramatic_function、styles、instrumental_styles、lyrics、recommended_vocal_mode。
6. BPM、曲风、配器和剪辑节奏属于导演阐述/音乐方案，不属于剧本正文；导演阐述已有明确值时必须原样保留。剧本正文只提供剧情、对白、场景和剧情内原声事件，不得用其中的附注覆盖导演阐述。
JSON结构：{"analysis":{"audience":"","genre":"","theme":"","core_emotion":"","supporting_emotions":[],"emotion_arc":[],"highlight_moments":[{"moment":"","emotion":"","music_action":""}],"avoid_elements":[]},"title":"","styles":"","instrumental_styles":"","lyrics":"","recommended_vocal_mode":"instrumental|vocal|vocalise","cues":[{"id":"cue_01","segment_ids":["seg_001"],"title":"","summary":"","dramatic_function":"","styles":"","instrumental_styles":"","lyrics":"","recommended_vocal_mode":"instrumental"}]}"""
        raw = await llm_client.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": _analysis_prompt(project, episode)}],
            max_tokens=5000,
            reasoning_effort="low",
        )
        result = _parse_json_reply(raw)
        analysis = result.get("analysis") if isinstance(result.get("analysis"), dict) else {}
        mode = str(result.get("recommended_vocal_mode") or "instrumental")
        draft = {
            "title": str(result.get("title") or f"{project.name} 主题音乐"),
            "styles": str(result.get("instrumental_styles") if mode == "instrumental" else result.get("styles") or ""),
            "lyrics": "" if mode == "instrumental" else str(result.get("lyrics") or ""),
            "vocal_mode": mode if mode in {"instrumental", "vocal", "vocalise"} else "instrumental",
        }
        raw_cues = result.get("cues") if isinstance(result.get("cues"), list) else []
        cues = []
        for index, item in enumerate(raw_cues):
            if not isinstance(item, dict):
                continue
            cue_mode = str(item.get("recommended_vocal_mode") or "instrumental")
            cue_mode = cue_mode if cue_mode in {"instrumental", "vocal", "vocalise"} else "instrumental"
            cue_styles = str(item.get("instrumental_styles") if cue_mode == "instrumental" else item.get("styles") or "").strip()
            if not cue_styles:
                continue
            cues.append({
                "id": str(item.get("id") or f"cue_{index + 1:02d}"),
                "segment_ids": [str(v) for v in (item.get("segment_ids") or []) if str(v)],
                "title": str(item.get("title") or f"片段 {index + 1}"),
                "summary": str(item.get("summary") or ""),
                "dramatic_function": str(item.get("dramatic_function") or ""),
                "styles": cue_styles,
                "lyrics": "" if cue_mode == "instrumental" else str(item.get("lyrics") or ""),
                "vocal_mode": cue_mode,
            })
        if not cues:
            cues = [{"id": "cue_01", "segment_ids": [], "title": draft["title"], "summary": "整集主题音乐（请重新分析以生成逐段方案）", "dramatic_function": "整集主线", **draft}]
        with _lock(pid):
            doc, data = _music_doc(db, pid, create=True)
            version_id = f"mpv_{secrets.token_hex(5)}"
            version = {"id": version_id, **draft, "source": "ai", "created_at": datetime.now().isoformat(timespec="seconds")}
            data.update({
                "analysis": analysis,
                "draft": draft,
                "cues": cues,
                "active_cue_id": cues[0]["id"],
                "prompt_ready": False,
                "active_prompt_version_id": version_id,
                "prompt_versions": [version, *list(data.get("prompt_versions") or [])][:50],
                "analysis_source": {"episode_version": ep_doc.version, "analyzed_at": datetime.now().isoformat(timespec="seconds")},
            })
            _write_music(db, doc, data)
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({"stage": "complete", "music": data}, ensure_ascii=False)
        add_operation_log(db, project_id=pid, action="music.analyze", message="AI音乐分析完成", detail={"job_id": job_id})
        db.commit()
    except Exception as exc:
        db.rollback()
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "failed"
            job.error = str(exc)
            job.result = json.dumps({"stage": "error", "error": str(exc)}, ensure_ascii=False)
            db.commit()
    finally:
        db.close()


def _collect_audio_urls(value: object) -> list[str]:
    urls: list[str] = []
    if isinstance(value, str):
        if value.startswith(("http://", "https://")) and any(ext in value.lower() for ext in (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".mov")):
            urls.append(value)
    elif isinstance(value, list):
        for item in value:
            urls.extend(_collect_audio_urls(item))
    elif isinstance(value, dict):
        for item in value.values():
            urls.extend(_collect_audio_urls(item))
    return list(dict.fromkeys(urls))


async def _save_audio(pid: str, group_id: str, index: int, url: str) -> str:
    suffix = Path(urlparse(url).path).suffix.lower()
    # RunningHub Suno currently returns audio-only QuickTime containers as
    # `.mov`.  The bytes are ISO-BMFF/AAC and are more reliably served to an
    # HTML <audio> element with the audio-oriented `.m4a` extension.
    if suffix == ".mov":
        suffix = ".m4a"
    if suffix not in {".mp3", ".wav", ".m4a", ".aac", ".ogg"}:
        suffix = ".mp3"
    relative = f"music/{group_id}-{index + 1}{suffix}"
    target = project_data_dir(pid) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, read=180, write=30, pool=20), follow_redirects=True) as client:
        response = await client.get(url)
        response.raise_for_status()
        validate_downloaded_media(relative, response.content)
        temporary = target.with_name(f".{target.name}.{secrets.token_hex(6)}.part")
        try:
            temporary.write_bytes(response.content)
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()
    return f"/files/{pid}/{relative}"


async def _run_generate(pid: str, job_id: str, body: dict) -> None:
    db = SessionLocal()
    try:
        groups_count = max(1, min(5, int(body.get("groups") or 1)))
        title = str(body.get("title") or "剧集主题音乐").strip()[:100]
        styles = str(body.get("styles") or "").strip()
        lyrics = str(body.get("lyrics") or "").strip()
        mode = str(body.get("vocal_mode") or "instrumental")
        version_id = str(body.get("prompt_version_id") or "")
        batch_mode = str(body.get("batch_mode") or "same")
        requirements = body.get("user_requirements") if isinstance(body.get("user_requirements"), dict) else {}
        requirement_lines = []
        for key, label in (("genre", "指定曲风"), ("instruments", "指定乐器"), ("must_include", "必须包含"), ("exclude", "禁止出现"), ("notes", "补充要求")):
            value = str(requirements.get(key) or "").strip()
            if value:
                requirement_lines.append(f"{label}：{value}")
        if requirement_lines:
            styles = f"{styles}\n" + "；".join(requirement_lines)
        if not styles:
            raise RuntimeError("Suno Styles不能为空")
        if mode == "vocal" and not lyrics:
            raise RuntimeError("有人声模式必须填写结构化歌词")

        resume_variants = body.get("_resume_variants") if isinstance(body.get("_resume_variants"), list) else []
        variants = resume_variants or [{"title": title, "styles": styles, "lyrics": lyrics}]
        if not resume_variants and batch_mode == "explore" and groups_count > 1:
            raw = await llm_client.chat([
                {"role": "system", "content": "你是Suno音乐方案策划。只输出JSON：{\"variants\":[{\"title\":\"\",\"styles\":\"\",\"lyrics\":\"\"}]}。基于同一剧情主题，给出指定数量差异明显但都适用的音乐方案；styles遵循Suno Style of Music字段规则。纯音乐时lyrics为空；不得使用艺术家姓名。"},
                {"role": "user", "content": json.dumps({"count": groups_count, "vocal_mode": mode, "title": title, "styles": styles, "lyrics": lyrics}, ensure_ascii=False)},
            ], max_tokens=4000, reasoning_effort="low")
            drafted = _parse_json_reply(raw).get("variants")
            if isinstance(drafted, list):
                variants = [
                    {"title": str(item.get("title") or title)[:100], "styles": str(item.get("styles") or styles), "lyrics": "" if mode == "instrumental" else str(item.get("lyrics") or lyrics)}
                    for item in drafted if isinstance(item, dict)
                ] or variants

        generated: list[dict] = []
        resume_index = max(0, int(body.get("_resume_group_index") or 0))
        for group_index in range(resume_index, groups_count):
            variant = variants[group_index % len(variants)]
            group_title = variant["title"]
            group_styles = variant["styles"]
            group_lyrics = variant["lyrics"]
            group_id = str(body.get("_resume_group_id") or "") if group_index == resume_index else ""
            group_id = group_id or f"music_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}"
            if mode == "instrumental":
                submit_prompt = "[Instrumental]"
                submit_tags = f"instrumental, background score, no vocals, no singing, no lyrics, {group_styles}"
            elif mode == "vocalise":
                submit_prompt = group_lyrics or "[Intro]\n[Wordless Vocalise]\n啊—— 呜——\n[Outro]"
                submit_tags = f"wordless vocalise, 无语义哼唱, {group_styles}"
            else:
                submit_prompt = group_lyrics
                submit_tags = group_styles
            existing_task_id = str(body.get("existing_task_id") or "") if group_index == resume_index else ""
            if existing_task_id:
                # Restart reconciliation is query-only.  The immutable group
                # snapshot below is the authority; never buy a replacement.
                task_id = existing_task_id
            else:
                task_id = await image_gen_client.submit_task(SUNO_CUSTOM_ENDPOINT, {
                    "title": group_title,
                    "prompt": submit_prompt,
                    "tags": submit_tags,
                })
            job = db.query(Job).filter_by(id=job_id).first()
            if job:
                job.runninghub_task_id = task_id
                job.result = json.dumps({"stage": "generating", "group": group_index + 1, "groups": groups_count, "task_id": task_id}, ensure_ascii=False)
                clean_body = {key: value for key, value in body.items() if not str(key).startswith("_resume") and key != "existing_task_id"}
                job.resume_data = json.dumps({"body": clean_body, "cue_target": str(clean_body.get("cue_id") or "project"), "variants": variants, "inflight": {"task_id": task_id, "group_id": group_id, "group_index": group_index, "title": group_title, "styles": group_styles, "lyrics": group_lyrics, "vocal_mode": mode, "submitted_prompt": submit_prompt, "submitted_tags": submit_tags}}, ensure_ascii=False)
                db.commit()
            raw = await image_gen_client.poll_task(task_id, max_wait=900, interval=5)
            if str(raw.get("status", "")).upper() != "SUCCESS":
                raise RuntimeError(raw.get("errorMessage") or f"Suno任务失败：{task_id}")
            remote_urls = _collect_audio_urls(raw.get("results") or raw)
            if not remote_urls:
                raise RuntimeError(f"Suno任务完成但没有找到音频地址：{task_id}")
            tracks = []
            for index, remote_url in enumerate(remote_urls[:2]):
                local_path = await _save_audio(pid, group_id, index, remote_url)
                tracks.append({
                    "id": f"track_{secrets.token_hex(5)}", "path": local_path, "source_url": remote_url,
                    "status": "candidate", "created_at": datetime.now().isoformat(timespec="seconds"),
                })
            completed_group = {
                "id": group_id, "task_id": task_id, "prompt_version_id": version_id,
                "cue_id": str(body.get("cue_id") or ""),
                "title": group_title, "styles": group_styles, "lyrics": group_lyrics, "vocal_mode": mode,
                "submitted_prompt": submit_prompt, "submitted_tags": submit_tags,
                "tracks": tracks, "status": "ready", "price_cny": SUNO_PRICE_PER_GROUP_CNY,
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
            generated.append(completed_group)
            # Persist every provider task independently. A later variant may
            # fail or the service may restart without discarding earlier audio.
            with _lock(pid):
                doc, data = _music_doc(db, pid, create=True)
                current_groups = list(data.get("groups") or [])
                if not any(str(item.get("task_id") or "") == task_id for item in current_groups if isinstance(item, dict)):
                    data["groups"] = [completed_group] + current_groups
                    _write_music(db, doc, data)
                    db.commit()

        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({"stage": "complete", "groups": generated}, ensure_ascii=False)
        add_operation_log(db, project_id=pid, action="music.generate", message=f"生成音乐 {len(generated)} 组", detail={"job_id": job_id, "groups": len(generated)})
        db.commit()
    except Exception as exc:
        db.rollback()
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            reconciling = bool(body.get("existing_task_id"))
            job.status = "reconciling" if reconciling else "failed"
            job.error = "" if reconciling else str(exc)
            job.result = json.dumps({"stage": "reconcile_retry" if reconciling else "error", "error": str(exc)}, ensure_ascii=False)
            db.commit()
    finally:
        db.close()


@router.get("")
def get_music(pid: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=pid).first()
    if not project:
        raise HTTPException(404, "项目不存在")
    doc, data = _music_doc(db, pid)
    ep_doc = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    source_version = int((data.get("analysis_source") or {}).get("episode_version") or 0)
    return {"data": data, "version": doc.version if doc else 0, "source_outdated": bool(ep_doc and source_version and source_version != ep_doc.version)}


@router.put("")
def save_music(pid: str, body: dict, db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    payload = body.get("data") if isinstance(body.get("data"), dict) else body
    with _lock(pid):
        doc, _ = _music_doc(db, pid, create=True)
        _write_music(db, doc, payload)
        db.commit()
        db.refresh(doc)
    return {"data": payload, "version": doc.version}


@router.post("/analyze")
async def analyze_music(pid: str, db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    episode = db.query(Document).filter_by(project_id=pid, kind="episode").first()
    if not episode:
        raise HTTPException(400, "请先完成剧本分析")
    fingerprint = request_fingerprint({"kind": "music_analyze", "episode_version": episode.version})
    existing = find_active_duplicate(db, pid, "music_analyze", fingerprint)
    if existing:
        return {"job_id": existing.id, "reused": True}
    job = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="music_analyze", status="running")
    stamp_submission(job, fingerprint=fingerprint, provider="llm", resume_data={"episode_version": episode.version})
    db.add(job)
    db.commit()
    asyncio.create_task(_run_analysis(pid, job.id))
    return {"job_id": job.id}


@router.post("/compose")
async def compose_music_prompt(pid: str, body: dict, db: Session = Depends(get_db)):
    """把AI分析与用户强约束整理为可编辑的Suno官方字段。"""
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    analysis = body.get("analysis") if isinstance(body.get("analysis"), dict) else {}
    requirements = body.get("user_requirements") if isinstance(body.get("user_requirements"), dict) else {}
    current = body.get("draft") if isinstance(body.get("draft"), dict) else {}
    fingerprint = request_fingerprint({"kind": "music_compose", "analysis": analysis, "requirements": requirements, "draft": current})
    recent = find_recent_success(db, pid, "music_compose", fingerprint)
    if recent:
        try:
            cached = json.loads(recent.result or "{}").get("response")
            if isinstance(cached, dict):
                return cached
        except (TypeError, json.JSONDecodeError):
            pass
    existing = find_active_duplicate(db, pid, "music_compose", fingerprint, str(body.get("client_request_id") or ""))
    if existing:
        if existing.status == "success":
            try:
                cached = json.loads(existing.result or "{}").get("response")
            except (TypeError, json.JSONDecodeError):
                cached = None
            if isinstance(cached, dict):
                return cached
        if existing.status not in ACTIVE_STATUSES:
            raise HTTPException(409, f"该请求编号已有{existing.status}任务记录；如需重新执行，请重新点击生成")
        raise HTTPException(409, "相同音乐提示词请求正在处理中，请勿重复提交")
    receipt = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="music_compose", status="running")
    stamp_submission(receipt, fingerprint=fingerprint, client_request_id=str(body.get("client_request_id") or ""), provider="llm", resume_data={"body": body})
    db.add(receipt); db.commit()
    mode = str(current.get("vocal_mode") or "instrumental")
    system = """你是Suno音乐提示词编辑。只输出JSON，不要代码块。严格使用Suno Custom Mode字段：title、styles、lyrics。
用户要求优先级最高，必须融入最终字段。styles 必须是最多500字符的短标签串，优先英文音乐关键词、逗号分隔，顺序：Genre, Mood, Tempo, Instruments, Arrangement, Production；不写剧情复述、完整句子或艺术家姓名，也不混入歌词。
lyrics只写带[Intro][Verse 1][Pre-Chorus][Chorus][Instrumental Break][Bridge][Final Chorus][Outro]等合理段落标签的原创中文歌词。
vocal_mode=instrumental时lyrics必须为空，styles明确instrumental、无人声、无歌词；vocal_mode=vocalise时lyrics只允许无语义哼唱和段落标签。"""
    try:
        raw = await llm_client.chat([
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps({"analysis": analysis, "user_requirements": requirements, "current": current}, ensure_ascii=False)},
        ], max_tokens=4000, reasoning_effort="low")
        result = _parse_json_reply(raw)
    except Exception as exc:
        receipt = db.query(Job).filter_by(id=receipt.id).first()
        if receipt:
            receipt.status = "failed"
            receipt.error = str(exc)[:500]
            db.commit()
        raise
    response = {"draft": {
        "title": str(result.get("title") or current.get("title") or "剧集主题音乐")[:100],
        "styles": str(result.get("styles") or current.get("styles") or ""),
        "lyrics": "" if mode == "instrumental" else str(result.get("lyrics") or current.get("lyrics") or ""),
        "vocal_mode": mode,
    }}
    receipt = db.query(Job).filter_by(id=receipt.id).first()
    if receipt:
        receipt.status = "success"
        receipt.result = json.dumps({"response": response, "completed_at": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False)
        db.commit()
    return response


async def _run_compose_all(pid: str, job_id: str) -> None:
    """在用户确认分析结果后，再为全剧每个段落写可直接提交的 Suno Styles。"""
    db = SessionLocal()
    try:
        doc, data = _music_doc(db, pid)
        cues = data.get("cues") if isinstance(data.get("cues"), list) else []
        if not doc or not cues:
            raise RuntimeError("请先完成并确认分段配乐分析")
        system = """你是专业影视配乐提示词设计师。只输出 JSON，不要代码块。
用户已经确认了每个剧情段落。请把每段的音乐意图改写为可直接填入 Suno Custom Mode 的 Styles 字段。
硬规则：
1. 每段都必须保留 id，并返回 title、styles、lyrics、vocal_mode。
2. styles 不是一句简短标签，而是 220-500 个英文字符的结构化音乐描述，使用英文逗号分隔；必须依次完整包含：Genre、Mood / dramatic arc、Tempo (BPM)、key or harmonic color、specific Instruments、Arrangement timeline（开场/推进/收束）、Production / mix、negative constraints。
3. 内容必须贴合该段剧情和情绪功能；不同段的乐器和编曲推进必须明显不同。若输入段落已有明确 BPM，必须原样保留，不得为了制造差异而修改速度。不得出现艺术家姓名、品牌名、剧情台词或泛泛的“cinematic”。
4. 纯音乐必须明确 instrumental, no vocals, no lyrics；不要写 lyrics。有人声才写有 [Verse] [Chorus] 结构的原创歌词。
JSON：{"cues":[{"id":"","title":"","styles":"","lyrics":"","vocal_mode":"instrumental"}]}"""
        raw = await llm_client.chat([
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps({"analysis": data.get("analysis") or {}, "cues": cues}, ensure_ascii=False)},
        ], max_tokens=7000, reasoning_effort="low")
        result = _parse_json_reply(raw)
        drafts = result.get("cues") if isinstance(result.get("cues"), list) else []
        by_id = {str(item.get("id")): item for item in drafts if isinstance(item, dict) and str(item.get("id") or "")}
        completed = []
        for cue in cues:
            item = by_id.get(str(cue.get("id") or ""), {})
            mode = str(item.get("vocal_mode") or cue.get("vocal_mode") or "instrumental")
            mode = mode if mode in {"instrumental", "vocal", "vocalise"} else "instrumental"
            source_styles = str(cue.get("styles") or "").strip()
            styles = str(item.get("styles") or source_styles or "").strip()
            styles = _preserve_explicit_bpm(source_styles, styles)[:650]
            if not styles:
                raise RuntimeError(f"段落「{cue.get('title', '')}」没有生成有效提示词")
            completed.append({**cue, "title": str(item.get("title") or cue.get("title") or "未命名段落")[:100], "styles": styles, "lyrics": "" if mode == "instrumental" else str(item.get("lyrics") or cue.get("lyrics") or ""), "vocal_mode": mode})
        data["cues"] = completed
        data["active_cue_id"] = str(completed[0].get("id") or "")
        data["prompt_ready"] = True
        _write_music(db, doc, data)
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "success"
            job.result = json.dumps({"stage": "complete", "cues": len(completed)}, ensure_ascii=False)
        add_operation_log(db, project_id=pid, action="music.compose_all", message=f"生成全剧 {len(completed)} 段音乐提示词", detail={"job_id": job_id})
        db.commit()
    except Exception as exc:
        db.rollback()
        job = db.query(Job).filter_by(id=job_id).first()
        if job:
            job.status = "failed"
            job.error = str(exc)
            db.commit()
    finally:
        db.close()


@router.post("/compose-all")
async def compose_all_music_prompts(pid: str, db: Session = Depends(get_db)):
    if not db.query(Project).filter_by(id=pid).first():
        raise HTTPException(404, "项目不存在")
    doc, data = _music_doc(db, pid)
    fingerprint = request_fingerprint({"kind": "music_compose_all", "version": doc.version if doc else 0, "cues": data.get("cues") or []})
    existing = find_active_duplicate(db, pid, "music_compose_all", fingerprint)
    if existing:
        return {"job_id": existing.id, "reused": True}
    job = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="music_compose_all", status="running")
    stamp_submission(job, fingerprint=fingerprint, provider="llm", resume_data={"music_version": doc.version if doc else 0})
    db.add(job)
    db.commit()
    asyncio.create_task(_run_compose_all(pid, job.id))
    return {"job_id": job.id}


@router.post("/generate")
async def generate_music(pid: str, body: dict, db: Session = Depends(get_db)):
    if not image_gen_client.is_configured:
        raise HTTPException(400, "请先配置 RunningHub 企业级 API Key")
    groups = max(1, min(5, int(body.get("groups") or 1)))
    fingerprint = request_fingerprint({"target": str(body.get("cue_id") or "project"), "kind": "music_generate", "body": body})
    existing = find_active_duplicate(db, pid, "music_generate", fingerprint, str(body.get("client_request_id") or ""))
    if existing:
        return {"job_id": existing.id, "groups": groups, "reused": True}
    cue_target = str(body.get("cue_id") or "project")
    if find_active_target(db, pid, "music_generate", "cue_target", cue_target):
        raise HTTPException(409, "该音乐段已有不同参数任务进行中")
    job = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="music_generate", status="running")
    stamp_submission(job, fingerprint=fingerprint, client_request_id=str(body.get("client_request_id") or ""), provider="runninghub_suno", resume_data={"body": dict(body), "cue_target": cue_target})
    db.add(job)
    add_operation_log(db, project_id=pid, action="music.submit", status="running", message=f"提交音乐生成 {groups} 组", detail={"job_id": job.id, "groups": groups})
    db.commit()
    asyncio.create_task(_run_generate(pid, job.id, dict(body)))
    return {"job_id": job.id, "groups": groups, "expected_tracks": groups * 2, "estimated_price_cny": groups * SUNO_PRICE_PER_GROUP_CNY}


async def _run_generate_all(pid: str, job_id: str, body: dict) -> None:
    """逐段串行提交，避免一次压入过多 Suno 任务。"""
    cues = body.get("cues") if isinstance(body.get("cues"), list) else []
    db = SessionLocal()
    try:
        completed = 0
        for index, cue in enumerate(cues):
            if not isinstance(cue, dict) or not str(cue.get("styles") or "").strip():
                continue
            child = None
            for candidate in db.query(Job).filter_by(project_id=pid, kind="music_generate").order_by(Job.created_at.desc()).all():
                try:
                    snapshot = json.loads(candidate.resume_data or "{}")
                except (TypeError, json.JSONDecodeError):
                    snapshot = {}
                candidate_body = snapshot.get("body") if isinstance(snapshot.get("body"), dict) else {}
                if candidate_body.get("_parent_job_id") == job_id and int(candidate_body.get("_cue_index", -1)) == index:
                    child = candidate
                    break
            if child and child.status == "success":
                completed += 1
                continue
            if child and child.runninghub_task_id:
                from ..services.media_recovery import reconcile_media_job
                await reconcile_media_job(child.id)
                db.expire_all()
                child = db.query(Job).filter_by(id=child.id).first()
                if not child or child.status != "success":
                    raise RuntimeError((child.error if child else "") or f"第 {index + 1} 段恢复失败")
                completed += 1
                continue
            if child:
                raise RuntimeError(f"第 {index + 1} 段缺少供应商 taskId，已停止以避免重复提交")
            child_body = {**cue, "groups": body.get("groups") or 1, "user_requirements": {}, "_parent_job_id": job_id, "_cue_index": index}
            child = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="music_generate", status="running")
            stamp_submission(child, fingerprint=request_fingerprint({"target": str(cue.get("cue_id") or index), "kind": "music_generate", "body": child_body}), provider="runninghub_suno", resume_data={"body": child_body, "cue_target": str(cue.get("cue_id") or index)})
            db.add(child)
            parent = db.query(Job).filter_by(id=job_id).first()
            if parent:
                parent.result = json.dumps({"stage": "generating", "current": index + 1, "total": len(cues), "title": cue.get("title", "")}, ensure_ascii=False)
            db.commit()
            await _run_generate(pid, child.id, child_body)
            db.expire_all()
            child_done = db.query(Job).filter_by(id=child.id).first()
            if not child_done or child_done.status != "success":
                raise RuntimeError((child_done.error if child_done else "") or f"第 {index + 1} 段生成失败")
            completed += 1
        parent = db.query(Job).filter_by(id=job_id).first()
        if parent:
            parent.status = "success"
            parent.result = json.dumps({"stage": "complete", "completed": completed}, ensure_ascii=False)
        db.commit()
    except Exception as exc:
        db.rollback()
        parent = db.query(Job).filter_by(id=job_id).first()
        if parent:
            parent.status = "failed"
            parent.error = str(exc)
            db.commit()
    finally:
        db.close()


@router.post("/generate-all")
async def generate_all_music(pid: str, body: dict, db: Session = Depends(get_db)):
    if not image_gen_client.is_configured:
        raise HTTPException(400, "请先配置 RunningHub 企业级 API Key")
    cues = [cue for cue in (body.get("cues") or []) if isinstance(cue, dict) and str(cue.get("styles") or "").strip()]
    if not cues:
        raise HTTPException(400, "没有可生成的分段提示词")
    groups = max(1, min(5, int(body.get("groups") or 1)))
    fingerprint = request_fingerprint({"target": "all-cues", "kind": "music_generate_all", "body": body})
    existing = find_active_duplicate(db, pid, "music_generate_all", fingerprint, str(body.get("client_request_id") or ""))
    if existing:
        return {"job_id": existing.id, "segments": len(cues), "reused": True}
    job = Job(id=f"job_{secrets.token_hex(6)}", project_id=pid, kind="music_generate_all", status="running")
    stamp_submission(job, fingerprint=fingerprint, client_request_id=str(body.get("client_request_id") or ""), provider="runninghub_suno", resume_data={"body": {"cues": cues, "groups": groups}})
    db.add(job)
    db.commit()
    asyncio.create_task(_run_generate_all(pid, job.id, {"cues": cues, "groups": groups}))
    return {"job_id": job.id, "segments": len(cues), "groups": groups, "expected_tracks": len(cues) * groups * 2, "estimated_price_cny": len(cues) * groups * SUNO_PRICE_PER_GROUP_CNY}
