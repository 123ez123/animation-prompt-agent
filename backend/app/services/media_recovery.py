"""Safe restart reconciliation for media jobs.

Only resume work when the provider identifier and immutable request snapshot
are both present.  Otherwise keep the job explicitly unknown; never submit a
second paid request during recovery.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime

from ..database import SessionLocal
from ..models import Document, Job
from .job_recovery import get_resume_data
from .job_submission import mark_unknown


async def reconcile_media_jobs(job_ids: list[str], max_concurrency: int = 5) -> list[object]:
    """Reconcile every persisted job without flooding upstream providers."""
    semaphore = asyncio.Semaphore(max(1, max_concurrency))

    async def run(job_id: str):
        async with semaphore:
            return await reconcile_media_job(job_id)

    return await asyncio.gather(*(run(job_id) for job_id in job_ids), return_exceptions=True)


def _mark_batch_assets_interrupted(db, job: Job, message: str) -> int:
    """Release asset cards still owned by an unrecoverable batch job."""
    doc = db.query(Document).filter_by(project_id=job.project_id, kind="episode").first()
    if not doc:
        return 0
    try:
        episode = json.loads(doc.data or "{}")
    except (TypeError, json.JSONDecodeError):
        return 0
    changed = 0
    for asset in episode.get("assets", []):
        if str(asset.get("renderJobId") or "").replace("batch:", "") != job.id:
            continue
        asset.update({
            "generation_status": "failed",
            "generation_error": message,
            "renderJobId": "",
        })
        changed += 1
    if changed:
        doc.data = json.dumps(episode, ensure_ascii=False)
        doc.version = int(doc.version or 0) + 1
        doc.updated_at = datetime.now().isoformat(timespec="seconds")
    return changed


async def reconcile_media_job(job_id: str) -> bool:
    db = SessionLocal()
    try:
        job = db.query(Job).filter_by(id=job_id).first()
        if not job or job.status in {"success", "failed", "canceled"}:
            return False
        job.status = "reconciling"
        job.reconcile_attempts = int(job.reconcile_attempts or 0) + 1
        job.reconciled_at = datetime.now().isoformat(timespec="seconds")
        db.commit()
        payload = get_resume_data(job)
        if job.kind == "runninghub_workflow":
            task_id = str(job.runninghub_task_id or "")
            required = ("node_id", "mode", "resource_id", "parameters", "reference_media")
            if not task_id or any(key not in payload for key in required):
                mark_unknown(job, "服务重启时缺少 RunningHub 工作流 taskId 或请求快照；未重新提交")
                db.commit()
                return False
            from ..routers.storyboard import _render_runninghub_workflow
            db.close()
            await _render_runninghub_workflow(
                pid=job.project_id,
                job_id=job.id,
                node_id=str(payload["node_id"]),
                mode=str(payload["mode"]),
                resource_id=str(payload["resource_id"]),
                prompt=str(payload.get("prompt") or ""),
                parameters=list(payload["parameters"]),
                reference_media=list(payload["reference_media"]),
                access_password=str(payload.get("access_password") or ""),
                existing_task_id=task_id,
            )
            return True
        if job.kind == "render_video":
            try:
                result = json.loads(job.result or "{}")
            except (TypeError, json.JSONDecodeError):
                result = {}
            provider = str(payload.get("provider") or job.provider or "ark")
            task_id = str(
                result.get("provider_task_id")
                or result.get("runninghub_task_id")
                or result.get("ark_task_id")
                or (job.runninghub_task_id if provider == "runninghub_cn" else "")
                or ""
            )
            if not task_id or not payload.get("content"):
                mark_unknown(job, "服务重启时缺少视频供应商任务 ID 或不可变请求快照；未重新提交")
                db.commit()
                return False
            from ..routers.storyboard import _render_video
            db.close()
            await _render_video(
                pid=job.project_id, job_id=job.id, node_id=str(payload["node_id"]),
                prompt=str(payload["prompt"]), content=list(payload["content"]), model=payload.get("model"),
                duration=int(payload["duration"]), resolution=str(payload["resolution"]), ratio=str(payload["ratio"]),
                reference_stats=dict(payload.get("reference_stats") or {}),
                reference_manifest=dict(payload.get("reference_manifest") or {}),
                fallback_content=payload.get("fallback_content"), fallback_reference_stats=payload.get("fallback_reference_stats"),
                existing_task_id=task_id,
                provider=provider,
                generate_audio=payload.get("generate_audio") is not False,
            )
            return True
        if job.kind == "asset_image_generate":
            task_id = str(job.runninghub_task_id or "")
            if not task_id:
                mark_unknown(job, "服务重启时缺少 RunningHub taskId；未重新提交")
                db.commit()
                return False
            body = dict(payload.get("body") or {})
            aid = str(payload.get("asset_id") or "")
            if not aid:
                mark_unknown(job, "服务重启时缺少资产请求快照；未重新提交")
                db.commit()
                return False
            body["existing_task_id"] = task_id
            from ..routers.assets import _run_asset_image_generation_job
            db.close()
            await _run_asset_image_generation_job(job.project_id, aid, body, job.id)
            return True
        if job.kind == "asset_batch_generate":
            if not isinstance(payload.get("todo"), list):
                message = "批量生成已中断，未完成资产没有生成；系统未自动重新提交"
                mark_unknown(job, message)
                _mark_batch_assets_interrupted(db, job, message)
                db.commit()
                return False
            from ..routers.assets import _run_batch_generate
            db.close()
            await _run_batch_generate(job.project_id, job.id)
            return True
        if job.kind == "render_storyboard":
            task_id = str(job.runninghub_task_id or "")
            required = ("segment_id", "prompt", "asset_path_map")
            if not task_id or any(key not in payload for key in required):
                mark_unknown(job, "服务重启时缺少画布构图 taskId 或请求快照；未重新提交")
                db.commit()
                return False
            from ..routers.storyboard import _render_image
            db.close()
            await _render_image(job.project_id, job.id, str(payload["segment_id"]), str(payload["prompt"]), dict(payload["asset_path_map"]), str(payload.get("model") or ""), list(payload.get("reference_images") or []), str(payload.get("mode") or "inline"), bool(payload.get("freeform")), str(payload.get("aspect_ratio") or "16:9"), existing_task_id=task_id)
            return True
        if job.kind == "global_visual_direction_image":
            task_id = str(job.runninghub_task_id or "")
            card_id, prompt = str(payload.get("card_id") or ""), str(payload.get("prompt") or "")
            if not task_id or not card_id or not prompt:
                mark_unknown(job, "服务重启时缺少全局视觉 taskId 或请求快照；未重新提交")
                db.commit()
                return False
            from ..routers.global_visual_direction import _run_generate
            db.close()
            await _run_generate(job.project_id, job.id, card_id, prompt, existing_task_id=task_id)
            return True
        if job.kind == "art_direction_image":
            task_id = str(job.runninghub_task_id or "")
            scene, prompt = str(payload.get("scene") or ""), str(payload.get("prompt") or "")
            if not task_id or not scene or not prompt:
                mark_unknown(job, "服务重启时缺少美术定调 taskId 或请求快照；未重新提交")
                db.commit()
                return False
            from ..routers.art_direction import _run_art_direction_generate
            db.close()
            await _run_art_direction_generate(job.project_id, job.id, scene, prompt, existing_task_id=task_id)
            return True
        if job.kind == "music_generate":
            task_id = str(job.runninghub_task_id or "")
            inflight = payload.get("inflight") if isinstance(payload.get("inflight"), dict) else {}
            original = payload.get("body") if isinstance(payload.get("body"), dict) else {}
            if not task_id or not inflight:
                mark_unknown(job, "服务重启时缺少 Suno taskId 或当前音乐变体快照；未重新提交")
                db.commit()
                return False
            variants = payload.get("variants") if isinstance(payload.get("variants"), list) else []
            resume_body = {
                **original, "existing_task_id": task_id,
                "title": inflight.get("title"), "styles": inflight.get("styles"),
                "lyrics": inflight.get("lyrics"), "vocal_mode": inflight.get("vocal_mode"),
                "_resume_group_index": int(inflight.get("group_index") or 0),
                "_resume_group_id": str(inflight.get("group_id") or ""),
                "_resume_variants": variants,
            }
            from ..routers.music import _run_generate
            db.close()
            await _run_generate(job.project_id, job.id, resume_body)
            return True
        if job.kind == "music_generate_all":
            body = payload.get("body") if isinstance(payload.get("body"), dict) else {}
            if not isinstance(body.get("cues"), list):
                mark_unknown(job, "服务重启时缺少批量音乐请求快照；未重新提交")
                db.commit()
                return False
            from ..routers.music import _run_generate_all
            db.close()
            await _run_generate_all(job.project_id, job.id, body)
            return True
        if job.kind == "continuous_storyboard_batch":
            group_ids = payload.get("group_ids") if isinstance(payload.get("group_ids"), list) else []
            mode, provider = str(payload.get("mode") or "bw"), str(payload.get("provider") or "default")
            if not group_ids:
                mark_unknown(job, "服务重启时缺少连续分镜批量请求快照；未重新提交")
                db.commit()
                return False
            from ..routers.continuous_storyboard import _batch_worker
            db.close()
            await _batch_worker(job.project_id, job.id, [str(item) for item in group_ids], mode, provider)
            return True
        if job.kind in {"continuous_storyboard_render_group", "continuous_storyboard_render_panel"}:
            task_id = str(job.runninghub_task_id or "")
            mode, provider = str(payload.get("mode") or "bw"), str(payload.get("provider") or "default")
            if not task_id:
                mark_unknown(job, "服务重启时缺少连续分镜 RunningHub taskId；未重新提交")
                db.commit()
                return False
            from ..routers.continuous_storyboard import _render_group_worker, _render_panel_worker
            target_id = str(payload.get("group_id" if job.kind == "continuous_storyboard_render_group" else "panel_id") or "")
            if not target_id:
                mark_unknown(job, "服务重启时缺少连续分镜目标快照；未重新提交")
                db.commit()
                return False
            db.close()
            if job.kind == "continuous_storyboard_render_group":
                await _render_group_worker(job.project_id, job.id, target_id, mode, provider, existing_task_id=task_id)
            else:
                await _render_panel_worker(job.project_id, job.id, target_id, mode, provider, existing_task_id=task_id)
            return True
        # RunningHub task IDs can be queried, but legacy image workers do not
        # yet have a result-only persistence seam. Keeping them unknown is the
        # safe state until that adapter is supplied, rather than re-submitting.
        mark_unknown(job, "服务重启后待供应商对账；系统未重新提交该付费任务")
        db.commit()
        return False
    except Exception:
        if db.is_active:
            db.rollback()
        raise
    finally:
        if db.is_active:
            db.close()
