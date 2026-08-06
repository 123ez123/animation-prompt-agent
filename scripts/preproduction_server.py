#!/usr/bin/env python3
"""运行单机制作准备编辑器，并持久化资产和导演修改。"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image

from export_preproduction_package import export_package
from preproduction_common import (
    asset_disk_path,
    compose_director_description,
    find_asset,
    load_episode,
    project_root,
    sync_project_asset,
    write_json_atomic,
)
from project_cli import preproduction_errors
from render_preproduction_editor import render


class EditorHandler(BaseHTTPRequestHandler):
    episode_path: Path
    max_upload = 30 * 1024 * 1024

    def log_message(self, format: str, *args) -> None:
        print(f"[{self.log_date_time_string()}] {format % args}")

    def send_bytes(self, body: bytes, content_type: str, status: int = 200, headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, payload: dict, status: int = 200) -> None:
        self.send_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 2 * 1024 * 1024:
            raise ValueError("请求内容过大")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def invalidate_approval(self, data: dict) -> None:
        workflow = data.setdefault("workflow", {})
        workflow.setdefault("approvals", {})["preproduction"] = False
        workflow["phase"] = "preproduction_edit"
        workflow["preproduction_hash"] = ""

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self.send_bytes(render(load_episode(self.episode_path)).encode("utf-8"), "text/html; charset=utf-8")
            return
        if parsed.path == "/api/validate":
            data = load_episode(self.episode_path)
            errors = preproduction_errors(data, self.episode_path)
            self.send_json({"valid": not errors, "errors": errors, "segment_count": len(data.get("segments", []))})
            return
        if parsed.path == "/assets":
            self.send_response(302)
            self.send_header("Location", "/#assets")
            self.end_headers()
            return
        if parsed.path.startswith("/files/"):
            relative = urllib.parse.unquote(parsed.path[len("/files/"):])
            root = project_root(self.episode_path).resolve()
            candidate = (root / relative).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                self.send_json({"error": "非法文件路径"}, 403)
                return
            if not candidate.is_file():
                self.send_json({"error": "文件不存在"}, 404)
                return
            self.send_bytes(candidate.read_bytes(), mimetypes.guess_type(candidate.name)[0] or "application/octet-stream")
            return
        self.send_json({"error": "未找到"}, 404)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin and origin not in {f"http://{host}", f"https://{host}"}:
            self.send_json({"error": "拒绝来自其他站点的写入请求"}, 403)
            return
        try:
            if parsed.path == "/api/save":
                payload = self.read_json()
                data = load_episode(self.episode_path)
                changed = False
                changed_assets: list[dict] = []
                if "overview" in payload:
                    overview = str(payload["overview"]).strip()
                    if overview != data.setdefault("episode", {}).get("director_overview", ""):
                        data["episode"]["director_overview"] = overview
                        data["episode"]["director_overview_edited"] = True
                        changed = True
                asset_names = payload.get("asset_names", {})
                for asset in data.get("assets", []):
                    aid = asset.get("id")
                    if aid not in asset_names:
                        continue
                    name = str(asset_names[aid]).strip()
                    if not name:
                        raise ValueError(f"资产 {aid} 的名称不能为空")
                    if name != asset.get("name", ""):
                        asset["name"] = name
                        asset["name_edited"] = True
                        changed_assets.append(asset)
                        changed = True
                director_fields = payload.get("director_fields", {})
                director_descriptions = payload.get("director_descriptions", {})
                for segment in data.get("segments", []):
                    sid = segment.get("segment_id")
                    if sid in director_descriptions:
                        description = str(director_descriptions[sid]).strip()
                        if not description:
                            raise ValueError(f"{sid} 导演阐述不能为空")
                        if description != str(segment.get("director_description", "")).strip():
                            segment["director_description"] = description
                            segment["director_text_edited"] = True
                            segment["needs_regeneration"] = True
                            segment["revision"] = int(segment.get("revision", 1)) + 1
                            changed = True
                        continue
                    elif sid in director_fields:
                        value = {
                            key: str(item).strip()
                            for key, item in dict(director_fields[sid]).items()
                        }
                    else:
                        continue
                    description = compose_director_description(value)
                    if value != segment.get("director_fields", {}) or description != segment.get("director_description", ""):
                        previous = segment.get("director_fields", {})
                        edited = set(segment.get("director_edited_fields", []))
                        edited.update(key for key, item in value.items() if item != previous.get(key, ""))
                        segment["director_fields"] = value
                        segment["director_description"] = description
                        segment["director_edited_fields"] = sorted(edited)
                        segment["needs_regeneration"] = True
                        segment["revision"] = int(segment.get("revision", 1)) + 1
                        changed = True
                if changed:
                    self.invalidate_approval(data)
                    write_json_atomic(self.episode_path, data)
                    for asset in changed_assets:
                        sync_project_asset(self.episode_path, asset)
                errors = preproduction_errors(data, self.episode_path)
                self.send_json({"ok": True, "changed": changed, "valid": not errors, "errors": errors})
                return

            if parsed.path == "/api/asset-none":
                payload = self.read_json()
                data = load_episode(self.episode_path)
                asset = find_asset(data, str(payload.get("asset_id", "")))
                if not asset:
                    self.send_json({"error": "资产编号不存在"}, 404)
                    return
                asset.update({"path": "", "status": "none"})
                sync_project_asset(self.episode_path, asset)
                self.invalidate_approval(data)
                write_json_atomic(self.episode_path, data)
                self.send_json({"ok": True, "asset": asset})
                return

            if parsed.path == "/api/upload":
                query = urllib.parse.parse_qs(parsed.query)
                asset_id = query.get("asset_id", [""])[0]
                data = load_episode(self.episode_path)
                asset = find_asset(data, asset_id)
                if not asset:
                    self.send_json({"error": "资产编号不存在"}, 404)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > self.max_upload:
                    self.send_json({"error": "图片为空或超过 30MB"}, 413)
                    return
                original = urllib.parse.unquote(self.headers.get("X-Filename", "asset.png"))
                target, relative = asset_disk_path(self.episode_path, asset, original)
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_suffix(target.suffix + ".upload")
                temporary.write_bytes(self.rfile.read(length))
                try:
                    with Image.open(temporary) as image:
                        image.verify()
                except Exception as exc:
                    temporary.unlink(missing_ok=True)
                    raise ValueError("上传内容不是有效图片") from exc
                os.replace(temporary, target)
                asset.update({"path": relative, "status": "ready", "original_filename": original})
                sync_project_asset(self.episode_path, asset)
                self.invalidate_approval(data)
                write_json_atomic(self.episode_path, data)
                self.send_json({"ok": True, "asset": asset})
                return

            if parsed.path == "/api/export":
                output = export_package(self.episode_path)
                episode_id = load_episode(self.episode_path).get("episode", {}).get("episode_id", "EP001")
                download_name = f"{episode_id}-preproduction-review.zip"
                self.send_bytes(
                    output.read_bytes(),
                    "application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{download_name}"', "X-Filename": download_name},
                )
                return
            self.send_json({"error": "未找到"}, 404)
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            self.send_json({"error": str(exc)}, 400)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episode", required=True, type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    EditorHandler.episode_path = args.episode.resolve()
    if not EditorHandler.episode_path.exists():
        raise SystemExit(f"未找到：{EditorHandler.episode_path}")
    server = ThreadingHTTPServer((args.host, args.port), EditorHandler)
    url = f"http://{args.host}:{server.server_port}/"
    print(f"制作准备编辑器：{url}")
    print("按 Ctrl+C 停止服务")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
