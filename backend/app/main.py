"""FastAPI 应用入口，挂载前端并注册所有路由。"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import settings
from .database import engine, ensure_schema_migrations, SessionLocal
from .models import Base, Job
from .routers import ai, art_direction, assets, chat, documents, logs, music, projects, settings, storyboard
from .services.document_backups import register_document_backup_events

# 创建数据库表
Base.metadata.create_all(bind=engine)
ensure_schema_migrations()
register_document_backup_events()

app = FastAPI(title="动画制作准备 Agent", version="0.1.0")


@app.on_event("startup")
def _cleanup_orphaned_jobs():
    """启动时清理因服务器重启而中断的后台任务。"""
    db = SessionLocal()
    try:
        # queued/pending 同样依赖本进程的 asyncio task；重启后不会自行恢复，不能
        # 永久显示“排队中”。统一标为可见失败，用户可明确重试。
        orphaned = db.query(Job).filter(Job.status.in_(["pending", "running"])).all()
        for job in orphaned:
            job.status = "failed"
            job.error = "服务器重启导致任务中断"
            try:
                prev = json.loads(job.result) if job.result else {}
            except (json.JSONDecodeError, TypeError):
                prev = {}
            prev["stage"] = "error"
            prev["error"] = "服务器重启导致任务中断"
            job.result = json.dumps(prev, ensure_ascii=False)
        if orphaned:
            db.commit()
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
app.include_router(projects.router)
app.include_router(settings.router)
app.include_router(documents.router)
app.include_router(assets.router)
app.include_router(ai.router)
app.include_router(art_direction.router)
app.include_router(storyboard.router)
app.include_router(music.router)
app.include_router(chat.router)
app.include_router(logs.router)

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
            return FileResponse(index)
        return {"error": "frontend not built"}
