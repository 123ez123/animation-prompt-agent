#!/usr/bin/env python3
"""Export a portable, read-only preproduction review ZIP."""
from __future__ import annotations

import argparse
import base64
import html
import io
import json
import zipfile
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

from preproduction_common import load_episode, project_root, safe_name


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def embedded_preview(source: Path, max_edge: int = 1600) -> str:
    """生成适合离线 HTML 的轻量 WebP data URI，避免相对路径断链。"""
    with Image.open(source) as opened:
        image = ImageOps.exif_transpose(opened)
        image.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        buffer = io.BytesIO()
        image.save(buffer, "WEBP", quality=82, method=6)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/webp;base64,{encoded}"


def readonly_html(data: dict, image_sources: dict[str, str]) -> str:
    episode, project = data.get("episode", {}), data.get("project", {})
    cards = []
    type_labels = {"character": "角色", "location": "场景", "prop": "道具"}
    for asset in data.get("assets", []):
        aid = str(asset.get("id", ""))
        path = image_sources.get(aid)
        media = f'<img class="zoomable" src="{esc(path)}" alt="{esc(asset.get("name"))}" data-caption="{esc(aid)} · {esc(asset.get("name"))}">' if path else '<div class="empty">无参考资产</div>'
        cards.append(f'''<article class="asset"><div class="asset-top"><b>{esc(aid)}</b><span>{esc(type_labels.get(asset.get("type"), asset.get("type")))}</span></div><h3>{esc(asset.get("name"))}</h3>{media}</article>''')
    rows = []
    for segment in data.get("segments", []):
        chips = "".join(f"<span>{esc(x)}</span>" for x in segment.get("asset_ids", [])) or "<span>未绑定</span>"
        rows.append(f'''<tr><td><div class="segment-head"><b>{esc(segment.get("segment_id"))}</b><span>{esc(segment.get("duration"))}s · {esc(segment.get("scene"))}</span></div><h3>{esc(segment.get("title") or segment.get("beat_goal"))}</h3><div class="script">{esc(segment.get("script_text"))}</div><dl><dt>起始</dt><dd>{esc(segment.get("starting_state"))}</dd><dt>结束</dt><dd>{esc(segment.get("ending_beat"))}</dd></dl><div class="chips">{chips}</div></td><td><div class="director">{esc(segment.get("director_description"))}</div></td></tr>''')
    css = r''':root{--bg:#0e1116;--panel:#171c24;--line:#303947;--text:#ecf0f5;--muted:#93a0b2;--blue:#70a7ff}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif}.shell{max-width:1460px;margin:auto;padding:28px}.top{display:flex;justify-content:space-between;align-items:end;gap:20px;margin-bottom:24px}.eyebrow{font-size:11px;color:var(--blue);font-weight:800;letter-spacing:.12em}.top h1{font-size:26px;margin:3px 0}.muted,.meta{color:var(--muted)}.meta{text-align:right}.section{margin-bottom:28px}.section h2{font-size:18px;margin:0 0 12px}.assets{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:11px}.asset{background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:12px}.asset-top{display:flex;justify-content:space-between}.asset-top b{color:var(--blue)}.asset-top span{font-size:11px;color:var(--muted)}.asset h3{font-size:14px;margin:4px 0 9px}.asset img,.empty{display:block;width:100%;height:150px;object-fit:contain;background:#11161d;border-radius:6px}.empty{display:flex;align-items:center;justify-content:center;color:var(--muted)}.table{overflow:auto;border:1px solid var(--line);border-radius:9px}table{width:100%;border-collapse:collapse;table-layout:fixed;background:var(--panel)}th{background:#202733;color:var(--muted);text-align:left;padding:11px 14px}th:first-child{width:50%}td{vertical-align:top;padding:15px;border-top:1px solid var(--line)}td+td{border-left:1px solid var(--line)}.segment-head{display:flex;justify-content:space-between;color:var(--muted)}.segment-head b{color:var(--blue)}td h3{font-size:15px;margin:7px 0}.script,.director{white-space:pre-wrap}.director{font-size:15px}.script+dl{display:grid;grid-template-columns:48px 1fr;gap:3px 8px;margin:12px 0;color:var(--muted)}dt{font-weight:700}dd{margin:0;color:#cbd3de}.chips{display:flex;gap:5px;flex-wrap:wrap}.chips span{font-size:11px;padding:2px 7px;border-radius:999px;color:var(--blue);background:#1d3455}.footer{color:var(--muted);text-align:center;padding:10px}@media(max-width:760px){.shell{padding:15px}.top{display:block}.meta{text-align:left;margin-top:8px}th:first-child{width:48%}td{padding:10px}}'''
    css += r'''.page-nav{display:flex;gap:7px;margin:18px 0 22px}.page-nav button{padding:8px 13px;border:1px solid var(--line);border-radius:7px;color:var(--muted);background:var(--panel);cursor:pointer}.page-nav button.active{color:#fff;border-color:#3e6fab;background:#1b3150}.zoomable{cursor:zoom-in}.lightbox{position:fixed;inset:0;z-index:50;display:flex;align-items:center;justify-content:center;padding:34px;background:rgba(3,6,10,.92);backdrop-filter:blur(5px)}.lightbox[hidden],[data-view-panel][hidden]{display:none}.lightbox img{max-width:min(94vw,1800px);max-height:86vh;object-fit:contain;border-radius:7px;box-shadow:0 24px 80px rgba(0,0,0,.55)}.lightbox-close{position:absolute;right:24px;top:18px;width:42px;height:42px;border:1px solid #556174;border-radius:50%;background:#171c24;color:#fff;font-size:27px;line-height:1;cursor:pointer}.lightbox-caption{position:absolute;bottom:15px;left:20px;right:20px;text-align:center;color:#cbd3de}'''
    viewer_js = '''function switchView(name){document.querySelectorAll('[data-view-panel]').forEach(x=>x.hidden=x.dataset.viewPanel!==name);document.querySelectorAll('[data-view]').forEach(x=>x.classList.toggle('active',x.dataset.view===name));location.hash=name==='assets'?'assets':''}document.querySelectorAll('[data-view]').forEach(x=>x.onclick=()=>switchView(x.dataset.view));switchView(location.hash==='#assets'?'assets':'review');const lightbox=document.querySelector('#asset-lightbox'),image=lightbox.querySelector('img'),caption=lightbox.querySelector('.lightbox-caption');function closeLightbox(){lightbox.hidden=true;image.removeAttribute('src')}document.querySelectorAll('.zoomable').forEach(x=>x.onclick=()=>{image.src=x.src;caption.textContent=x.dataset.caption||x.alt;lightbox.hidden=false});lightbox.querySelector('.lightbox-close').onclick=closeLightbox;lightbox.onclick=e=>{if(e.target===lightbox)closeLightbox()};document.addEventListener('keydown',e=>{if(e.key==='Escape')closeLightbox()});'''
    asset_section = f'''<section class="section" data-view-panel="assets" hidden><h2>资产总览 · {len(data.get("assets", []))}项</h2><div class="assets">{''.join(cards) or '<div class="empty">无资产清单</div>'}</div></section>'''
    review_section = f'''<section class="section" data-view-panel="review"><h2>剧本拆分与导演阐述</h2><div class="table"><table><thead><tr><th>拆分后的剧本</th><th>导演阐述</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>'''
    nav = f'''<nav class="page-nav"><button type="button" data-view="review" class="active">制作准备</button><button type="button" data-view="assets">资产总览 · {len(data.get('assets', []))}</button></nav>'''
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(project.get("name"))} · {esc(episode.get("episode_id"))} 制作准备审核</title><style>{css}</style></head><body><main class="shell"><header class="top"><div><span class="eyebrow">READ-ONLY PREPRODUCTION REVIEW</span><h1>{esc(project.get("name"))} · {esc(episode.get("episode_id"))}</h1><div class="muted">资产、剧本拆分与导演阐述只读审核包</div></div><div class="meta">{len(data.get("segments", []))} 个段落 · {sum(float(x.get("duration",0)) for x in data.get("segments", [])):g} 秒<br>{esc(episode.get("target_model"))}</div></header>{nav}{review_section}{asset_section}<div class="footer">离线只读审核包 · 生成于 {datetime.now().strftime('%Y-%m-%d %H:%M')}</div></main><div id="asset-lightbox" class="lightbox" hidden><button class="lightbox-close" aria-label="关闭大图">×</button><img alt="资产大图"><div class="lightbox-caption"></div></div><script>{viewer_js}</script></body></html>'''


def export_package(episode_path: Path, output: Path | None = None) -> Path:
    episode_path = episode_path.resolve()
    data = load_episode(episode_path)
    root = project_root(episode_path)
    episode_id = data.get("episode", {}).get("episode_id", "EP001")
    project_name = data.get("project", {}).get("name") or data.get("episode", {}).get("project_name") or "project"
    if output is None:
        output = episode_path.parent / "preproduction" / "exports" / f"{safe_name(project_name)}-{safe_name(episode_id)}-preproduction-review.zip"
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    packaged_paths: dict[str, str] = {}
    embedded_sources: dict[str, str] = {}
    files: list[tuple[Path, str]] = []
    for asset in data.get("assets", []):
        relative = asset.get("path", "")
        if asset.get("status") != "ready" or not relative:
            continue
        source = (root / relative).resolve()
        try:
            source.relative_to(root.resolve())
        except ValueError:
            continue
        if not source.is_file():
            continue
        folder = {"character": "characters", "location": "locations", "prop": "props"}.get(asset.get("type"), "other")
        archive_path = f"assets/{folder}/{source.name}"
        packaged_paths[str(asset.get("id"))] = archive_path
        embedded_sources[str(asset.get("id"))] = embedded_preview(source)
        files.append((source, archive_path))
    viewer = readonly_html(data, embedded_sources)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("index.html", viewer.encode("utf-8"))
        archive.writestr("episode.json", json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
        archive.writestr("manifest.json", json.dumps({"project": project_name, "episode": episode_id, "assets": packaged_paths, "generated_at": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False, indent=2).encode("utf-8"))
        for source, archive_path in files:
            archive.write(source, archive_path)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episode", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    print(export_package(args.episode, args.output))


if __name__ == "__main__":
    main()
