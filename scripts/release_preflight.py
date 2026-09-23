#!/usr/bin/env python3
"""上线前发布门禁：回归、编译、构建、依赖审计与可选服务健康检查。"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
NPM = "npm.cmd" if sys.platform == "win32" else "npm"


def run(name: str, command: list[str], cwd: Path = ROOT) -> None:
    print(f"\n==> {name}")
    completed = subprocess.run(command, cwd=cwd, check=False)
    if completed.returncode:
        raise SystemExit(f"{name} 失败（退出码 {completed.returncode}）")


def check_service(url: str) -> None:
    print("\n==> 服务健康检查")
    try:
        with urlopen(url, timeout=10) as response:  # noqa: S310 - 用户指定的本地发布地址
            if response.status != 200:
                raise RuntimeError(f"HTTP {response.status}")
    except (OSError, URLError, RuntimeError) as exc:
        raise SystemExit(f"服务健康检查失败：{exc}") from exc
    print(f"健康：{url}")


def main() -> None:
    parser = argparse.ArgumentParser(description="运行动画制作平台的发布前门禁")
    parser.add_argument(
        "--service-url",
        metavar="URL",
        help="可选：检查已运行服务的健康地址，例如 http://127.0.0.1:8866/api/health",
    )
    args = parser.parse_args()

    run("后端回归测试", [sys.executable, "-m", "pytest", "-q"])
    run("Python 编译检查", [sys.executable, "-m", "compileall", "-q", "backend", "launcher.py", "run.py"])
    run("前端生产构建", [NPM, "run", "build"], FRONTEND)
    run("前端生产依赖审计", [NPM, "audit", "--omit=dev", "--audit-level=moderate"], FRONTEND)
    if args.service_url:
        check_service(args.service_url)
    print("\n发布前门禁通过。")


if __name__ == "__main__":
    main()
