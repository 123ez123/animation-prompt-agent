"""FastAPI 应用入口，挂载前端并注册所有路由。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError

from .config import settings as app_settings
from .database import engine, ensure_schema_migrations, SessionLocal
from .models import Base, Document, Job, Project, ProjectFolder, User, UserSession
from .services.auth import can_access_project, migrate_legacy_users
from .routers import admin_system, ai, art_direction, assets, auth, chat, continuous_storyboard, documents, global_visual_direction, logs, music, projects, settings, storyboard, video_blueprint
from .services.document_backups import register_document_backup_events
from .services.operation_logs import reset_operation_actor, set_operation_actor

# 创建数据库表
Base.metadata.create_all(bind=engine)
ensure_schema_migrations()
register_document_backup_events()

with SessionLocal() as _bootstrap_db:
    migrate_legacy_users(_bootstrap_db)
    _admin = _bootstrap_db.query(User).filter(User.role == "admin").order_by(User.created_at.asc()).first()
    if _admin:
        _bootstrap_db.query(Project).filter((Project.owner_id == "") | (Project.owner_id.is_(None))).update({"owner_id": _admin.id})
        _bootstrap_db.query(ProjectFolder).filter((ProjectFolder.owner_id == "") | (ProjectFolder.owner_id.is_(None))).update({"owner_id": _admin.id})
        _bootstrap_db.commit()

app = FastAPI(title="动画制作准备 Agent", version="0.1.0")


@app.middleware("http")
async def cache_hashed_frontend_assets(request: Request, call_next):
    """Vite 文件名带内容哈希，可跨页面和发布长期复用。"""
    response = await call_next(request)
    if request.url.path.startswith("/assets/") and response.status_code == 200:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


def _tenant_project_id(path: str) -> str:
    """Extract a project id from every project-scoped API or file route.

    Imported and legacy projects are not guaranteed to use the current ``p_``
    prefix, so authorization must be based on route shape rather than an ID
    naming convention.
    """
    parts = path.strip("/").split("/")
    if len(parts) >= 3 and parts[:2] == ["api", "projects"]:
        return "" if parts[2] in {"folders", "trash"} else parts[2]
    if len(parts) >= 2 and parts[0] == "files":
        return parts[1]
    return ""


@app.exception_handler(IntegrityError)
async def database_integrity_conflict(_request: Request, exc: IntegrityError):
    """Return a safe conflict instead of a 500 when concurrent writes collide."""
    detail = str(getattr(exc, "orig", exc) or "")
    if "jobs.project_id, jobs.kind, jobs.client_request_id" in detail:
        message = "该请求编号已经提交，系统已阻止重复付费"
    elif "jobs.project_id, jobs.kind, jobs.request_fingerprint" in detail:
        message = "相同付费任务已在处理中，系统已阻止重复提交"
    elif "documents.project_id, documents.kind" in detail:
        message = "画布已被其他页面建立或更新，本次保存已停止，请刷新后继续"
    else:
        message = "数据已被其他操作更新，请刷新后重试"
    return JSONResponse(status_code=409, content={"detail": message})


@app.middleware("http")
async def enforce_tenant_boundary(request: Request, call_next):
    """所有 API 都需要登录；项目与文件链接由后端统一做归属校验。"""
    path = request.url.path
    if path in {"/api/health", "/api/auth/login"} or not (path.startswith("/api/") or path.startswith("/files/")):
        return await call_next(request)
    with SessionLocal() as db:
        if app_settings.auth_dev_bypass:
            user = db.query(User).filter(User.role == "admin", User.active == 1).order_by(User.created_at.asc()).first()
        else:
            header = request.headers.get("Authorization", "")
            session_token = header[7:].strip() if header.startswith("Bearer ") else request.cookies.get("animation_session", "")
            session = db.query(UserSession).filter(UserSession.token == session_token).first() if session_token else None
            user = db.query(User).filter(User.id == session.user_id, User.active == 1).first() if session and session.expires_at > __import__("datetime").datetime.now().isoformat() else None
        if not user:
            return JSONResponse(status_code=401, content={"detail": "请先登录"})
        if user.role == "viewer" and request.method not in {"GET", "HEAD", "OPTIONS"} and path != "/api/auth/logout":
            return JSONResponse(status_code=403, content={"detail": "只读角色不能修改项目内容"})
        project_id = _tenant_project_id(path)
        if project_id and not can_access_project(db, project_id, user):
            return JSONResponse(status_code=404, content={"detail": "项目不存在或无权访问"})
        actor_id, actor_name = user.id, user.name
    actor_token = set_operation_actor(actor_id, actor_name)
    try:
        return await call_next(request)
    finally:
        reset_operation_actor(actor_token)


@app.on_event("startup")
async def _cleanup_orphaned_jobs():
    """启动后恢复可重放任务；尚未接入恢复器的旧任务才显式失败。"""
    db = SessionLocal()
    try:
        # queued/pending 同样依赖本进程的 asyncio task；重启后不会自行恢复，不能
        # 永久显示“排队中”。统一标为可见失败，用户可明确重试。
        restart_error = "服务器重启导致任务中断"
        restart_inflight_statuses = [
            "created", "submitting", "accepted", "polling", "provider_succeeded",
            "downloading", "persisting", "pending", "running", "reconciling",
            "cancel_requested", "recovering",
        ]
        orphaned = db.query(Job).filter(or_(
            # `unknown` is an explicit operator-visible terminal hold.  It is
            # never retried automatically on each restart because doing so can
            # conceal an ambiguous paid-provider outcome.
            Job.status.in_(restart_inflight_statuses),
            and_(Job.status == "failed", Job.error == restart_error),
        )).all()
        recoverable_ai_kinds = {"analyze", "generate_prompts", "generate_director_statements"}
        ai_jobs_to_resume: list[str] = []
        media_jobs_to_reconcile: list[str] = []
        for job in orphaned:
            if job.kind in recoverable_ai_kinds and job.status in {"pending", "running"}:
                try:
                    previous = json.loads(job.result or "{}")
                except (json.JSONDecodeError, TypeError):
                    previous = {}
                previous.update({"stage": "recovering", "message": "服务恢复后正在继续任务…"})
                job.status = "running"
                job.error = ""
                job.result = json.dumps(previous, ensure_ascii=False)
                ai_jobs_to_resume.append(job.id)
                continue
            if job.kind in {"render_video", "render_storyboard", "asset_image_generate", "asset_voice_generate", "asset_batch_generate", "art_direction_image", "global_visual_direction_image", "music_generate", "music_generate_all", "continuous_storyboard_render_group", "continuous_storyboard_render_panel", "continuous_storyboard_batch"}:
                # A process restart cannot prove that a paid provider request
                # failed.  Reconciliation is deliberately bounded and never
                # resubmits from this startup path.
                try:
                    previous = json.loads(job.result or "{}") if job.result else {}
                except (TypeError, json.JSONDecodeError):
                    previous = {}
                if int(job.reconcile_attempts or 0) >= 3:
                    previous.update({"stage": "unknown", "message": "已达到自动对账上限；请在供应商后台核对后人工处理，系统未重新提交。"})
                    job.status = "unknown"
                    job.result = json.dumps(previous, ensure_ascii=False)
                    continue
                previous.update({"stage": "reconciling", "message": "服务重启后正在核对供应商任务…"})
                job.status = "reconciling"
                job.error = ""
                job.result = json.dumps(previous, ensure_ascii=False)
                media_jobs_to_reconcile.append(job.id)
                continue
            job.status = "failed"
            job.error = restart_error
            try:
                prev = json.loads(job.result) if job.result else {}
            except (json.JSONDecodeError, TypeError):
                prev = {}
            prev["stage"] = "error"
            prev["error"] = restart_error
            job.result = json.dumps(prev, ensure_ascii=False)
            if job.kind == "video_blueprint_analyze":
                video_blueprint.fail_interrupted_analysis(db, job, restart_error)
                continue
            # Job 已中断时，资产卡也必须退出“生成中”。否则页面每次进入都会
            # 重新轮询这个历史失败 Job，并反复弹出同一条错误。
            if job.kind != "asset_image_generate":
                continue
            asset_id = str(prev.get("asset_id") or "")
            if not asset_id:
                continue
            doc = db.query(Document).filter_by(project_id=job.project_id, kind="episode").first()
            if not doc:
                continue
            try:
                episode = json.loads(doc.data or "{}")
            except (TypeError, json.JSONDecodeError):
                continue
            for asset in episode.get("assets", []):
                if str(asset.get("id")) != asset_id or str(asset.get("renderJobId") or "") != job.id:
                    continue
                asset.update({
                    "generation_status": "failed",
                    "generation_error": restart_error,
                    "renderJobId": "",
                })
                if prev.get("provider_task_id"):
                    asset["provider_task_id"] = prev["provider_task_id"]
                doc.data = json.dumps(episode, ensure_ascii=False)
                doc.version = (doc.version or 0) + 1
                break
        if orphaned:
            db.commit()
        if ai_jobs_to_resume:
            from .routers.ai import resume_persisted_job
            for job_id in ai_jobs_to_resume:
                asyncio.create_task(resume_persisted_job(job_id))
        if media_jobs_to_reconcile:
            from .services.media_recovery import reconcile_media_jobs
            # 用一个有界协调器处理全部任务，避免旧的 [:50] 截断让后续任务
            # 永久停在“正在对账”，同时限制对供应商的并发查询压力。
            asyncio.create_task(reconcile_media_jobs(media_jobs_to_reconcile))
        # 外部启动器在旧进程退出后才会完成重启/恢复，因此最终结果由新进程
        # 启动时补写到审计日志，管理员能看到完整的“请求 -> 完成”链路。
        from .services.operation_logs import add_operation_log
        from .services.system_control import control_request, mark_control_audited
        control = control_request()
        if control.get("status") in {"done", "failed"} and not control.get("audit_recorded"):
            actor = db.query(User).filter(User.id == control.get("requested_by")).first()
            succeeded = control.get("status") == "done"
            action_name = "恢复备份" if control.get("action") == "restore" else "重启平台"
            add_operation_log(
                db,
                action=f"system.{control.get('action', 'control')}.{'complete' if succeeded else 'failed'}",
                status="success" if succeeded else "failed",
                message=f"{action_name}{'完成' if succeeded else '失败'}",
                detail={"request_id": control.get("request_id"), "error": control.get("error", "")},
                actor_id=actor.id if actor else None,
                actor_name=actor.name if actor else "系统",
            )
            db.commit()
            mark_control_audited(control)
    finally:
        db.close()

# CORS（局域网用；前端通过代理或同源访问，不需要 credentials）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(auth.router)
app.include_router(projects.router)
app.include_router(settings.router)
app.include_router(documents.router)
app.include_router(assets.router)
app.include_router(ai.router)
app.include_router(art_direction.router)
app.include_router(global_visual_direction.router)
app.include_router(continuous_storyboard.router)
app.include_router(storyboard.router)
app.include_router(music.router)
app.include_router(chat.router)
app.include_router(logs.router)
app.include_router(admin_system.router)
app.include_router(video_blueprint.router)

@app.get("/api/health")
def health():
    return {"status": "ok"}


# 生产模式：serve 前端 SPA（必须在所有 API 路由之后注册）
frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
_frontend_ready = frontend_dist.exists()

if _frontend_ready:
    # 挂载静态资源（JS/CSS/图片等）
    app.mount("/assets", StaticFiles(directory=str(frontend_dist / "assets")), name="spa-assets")

    # SPA fallback：非 API 路径全部返回 index.html
    from fastapi.responses import FileResponse

    @app.get("/{full_path:path}")
    async def spa_fallback(full_path: str):
        index = frontend_dist / "index.html"
        if index.exists():
            return FileResponse(index, headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Expires": "0",
            })
        return {"error": "frontend not built"}
