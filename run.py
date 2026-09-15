#!/usr/bin/env python3
"""一键启动脚本 — FastAPI + 前端。

    默认不上线热重载（reload 会杀死后台异步任务）。
    开发调试时可加 --reload 启用。
"""
from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "backend"))

import uvicorn
from app.config import settings


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def effective_bind_host(configured_host: str, auth_dev_bypass: bool, allow_lan_dev_bypass: bool = False) -> str:
    """Keep bypass local unless a trusted-LAN deployment opts in explicitly."""
    if auth_dev_bypass and not allow_lan_dev_bypass and configured_host.strip().lower() not in {"127.0.0.1", "localhost", "::1"}:
        return "127.0.0.1"
    return configured_host


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="启动动画制作准备 Agent Web 版")
    parser.add_argument("--reload", action="store_true", help="开发模式：监听文件改动自动重启（会中断运行中的后台任务）")
    args = parser.parse_args()

    ip = _lan_ip()
    bind_host = effective_bind_host(settings.host, settings.auth_dev_bypass, settings.allow_lan_dev_bypass)
    reload_note = "⚠️ reload=ON（开发模式，后台任务可能被中断）" if args.reload else "reload=OFF（生产模式）"
    if settings.auth_dev_bypass and settings.allow_lan_dev_bypass:
        security_note = "免登录开发模式已对可信局域网开放"
    else:
        security_note = "免登录模式已限制为仅本机访问" if bind_host != settings.host else "访问边界按当前配置启用"
    print(f"""
╔══════════════════════════════════════════════╗
║     动画制作准备 Agent Web 版                ║
║                                              ║
║  本地访问: http://localhost:{settings.port}          ║
║  LAN  访问: http://{ip}:{settings.port}          ║
║  API  文档: http://localhost:{settings.port}/docs     ║
║                                              ║
║  {reload_note:<44}║
║  {security_note:<44}║
║  按 Ctrl+C 停止服务                          ║
╚══════════════════════════════════════════════╝
    """)

    uvicorn.run(
        "app.main:app",
        host=bind_host,
        port=settings.port,
        reload=args.reload,
        reload_dirs=[str(Path(__file__).parent / "backend" / "app")] if args.reload else None,
    )
