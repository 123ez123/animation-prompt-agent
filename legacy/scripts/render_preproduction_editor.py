"""渲染可编辑的第一阶段制作准备页面。"""
from __future__ import annotations

import html
import json
from pathlib import Path

from preproduction_common import compose_director_description


def esc(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def render(data: dict) -> str:
    project = data.get("project", {})
    episode = data.get("episode", {})
    segments = data.get("segments", [])
    assets = data.get("assets", [])
    total = sum(float(segment.get("duration", 0)) for segment in segments)
    state = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    type_labels = {"character": "角色", "prop": "道具", "location": "场景", "vehicle": "载具"}

    asset_cards: list[str] = []
    for asset in assets:
        aid = esc(asset.get("id"))
        name_class = "asset-name saved-edited" if asset.get("name_edited") else "asset-name"
        asset_cards.append(f'''<article class="asset-card" data-asset="{aid}">
          <div class="asset-head"><b>{aid}</b><span>{esc(type_labels.get(asset.get("type"), asset.get("type")))}</span></div>
          <input class="{name_class}" data-asset-name data-asset="{aid}" value="{esc(asset.get("name"))}" aria-label="{aid} 资产名称"><p>{esc(asset.get("notes"))}</p>
          <div class="dropzone"><div class="preview"></div><strong>拖入资产图片</strong><small>或点击选择 PNG / JPG / WEBP</small><input type="file" accept="image/png,image/jpeg,image/webp" hidden></div>
          <div class="asset-actions"><button class="choose" type="button">选择图片</button><button class="none" type="button">无资产</button></div>
          <div class="asset-state"></div>
        </article>''')

    rows: list[str] = []
    for segment in segments:
        sid = esc(segment.get("segment_id"))
        timing = segment.get("timing_breakdown") or {}
        timing_html = (
            '<div class="timing-note">表演时长：对白 {dialogue}s · 停顿/反应 {pause}s · 动作 {action}s · '
            '镜头/转场 {camera}s · 安全余量 {buffer}s · 置信度 {confidence}</div>'
        ).format(
            dialogue=esc(timing.get("dialogue_sec", "待评估")),
            pause=esc(timing.get("pause_reaction_sec", "待评估")),
            action=esc(timing.get("action_sec", "待评估")),
            camera=esc(timing.get("camera_transition_sec", "待评估")),
            buffer=esc(timing.get("safety_buffer_sec", "待评估")),
            confidence=esc(segment.get("timing_confidence", timing.get("confidence", "待评估"))),
        )
        chips = "".join(f"<span>{esc(aid)}</span>" for aid in segment.get("asset_ids", []))
        fields = segment.get("director_fields") or {}
        edited_fields = set(segment.get("director_edited_fields") or [])
        description = str(segment.get("director_description") or compose_director_description(fields)).strip()
        field_class = "director-combined saved-edited" if edited_fields or segment.get("director_text_edited") else "director-combined"
        field_html = f'<textarea class="{field_class}" data-director-description data-segment="{sid}">{esc(description)}</textarea>'
        split_badge = "强制拆分" if segment.get("forced_split") else "自然节拍"
        rows.append(f'''<tr><td class="script-cell">
          <div class="segment-head"><b>{sid}</b><span>{esc(segment.get("duration"))} 秒 · {esc(segment.get("scene"))} · {split_badge}</span></div>
          <h3>{esc(segment.get("title") or segment.get("beat_goal"))}</h3>
          <div class="script-text">{esc(segment.get("original_script_text") or segment.get("script_text"))}</div>
          {timing_html}<div class="method">估时依据：{esc(segment.get("timing_method") or '待补充')}</div>
          <dl class="beats"><dt>戏剧目标</dt><dd>{esc(segment.get("beat_goal"))}</dd><dt>起始状态</dt><dd>{esc(segment.get("starting_state"))}</dd><dt>结束节拍</dt><dd>{esc(segment.get("ending_beat"))}</dd></dl>
          <div class="chips">{chips}</div>
        </td><td class="director-cell"><div class="director-fields">{field_html}</div><div class="save-mark"></div></td></tr>''')

    css = r'''
:root{--bg:#0e1116;--panel:#171c24;--line:#303947;--text:#ecf0f5;--muted:#93a0b2;--blue:#70a7ff;--green:#69d49b;--amber:#ffc66d;--red:#ff8585}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif}button,textarea{font:inherit}.shell{max-width:1480px;margin:auto;padding:28px}.topbar{display:flex;justify-content:space-between;gap:24px;align-items:flex-end;margin-bottom:20px}.eyebrow{font-size:11px;color:var(--blue);font-weight:800;letter-spacing:.12em}.topbar h1{margin:3px 0 5px;font-size:26px}.subtle,.meta{color:var(--muted)}.meta{text-align:right}.notice,.validation{padding:12px 15px;margin-bottom:16px;border:1px solid #604d2a;background:#2a2216;color:#f4d59b;border-radius:8px}.validation.ok{border-color:#285a40;background:#14291f;color:var(--green)}.validation.bad{border-color:#653636;background:#2b1818;color:#ffb0b0}.validation ul{margin:6px 0 0;padding-left:20px}.section{margin-bottom:28px}.section-title{display:flex;justify-content:space-between;align-items:end;margin-bottom:12px}.section-title h2{margin:0;font-size:18px}.section-title p{margin:0;color:var(--muted)}.page-nav{display:flex;gap:8px;margin:18px 0 22px}.page-nav button,.asset-actions button,.toolbar button{padding:8px 13px;border:1px solid var(--line);border-radius:7px;color:var(--text);background:var(--panel);cursor:pointer}.page-nav button.active,.toolbar .primary{background:#3477dc;border-color:#3477dc}.asset-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px}.asset-card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px}.asset-head{display:flex;justify-content:space-between;color:var(--muted)}.asset-head b{color:var(--blue)}.asset-card h3{margin:4px 0}.asset-card p{min-height:44px;color:var(--muted);font-size:12px}.dropzone{min-height:145px;border:1px dashed #4b5a70;border-radius:8px;background:#11161d;display:flex;flex-direction:column;justify-content:center;align-items:center;text-align:center;padding:10px;cursor:pointer}.dropzone small{color:var(--muted)}.preview img{display:block;max-width:100%;height:90px;object-fit:contain;margin-bottom:6px}.asset-actions{display:flex;gap:7px;margin-top:9px}.asset-state{min-height:20px;margin-top:7px;color:var(--muted);font-size:12px}.asset-state.ok{color:var(--green)}.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:10px}table{width:100%;border-collapse:collapse;table-layout:fixed;background:var(--panel)}th{background:#202733;text-align:left;padding:11px 14px;color:var(--muted)}th:first-child{width:50%}td{vertical-align:top;padding:15px;border-top:1px solid var(--line)}td+td{border-left:1px solid var(--line)}.segment-head{display:flex;justify-content:space-between;gap:10px;color:var(--muted)}.segment-head b{color:var(--blue)}.script-cell h3{font-size:15px;margin:7px 0}.script-text{white-space:pre-wrap}.timing-note{margin:12px 0 2px;color:var(--amber);font-size:12px}.method{color:var(--muted);font-size:12px}.beats{display:grid;grid-template-columns:72px 1fr;gap:4px 9px;margin:12px 0;color:var(--muted)}dd{margin:0;color:#cbd3de}.chips{display:flex;gap:5px;flex-wrap:wrap}.chips span{font-size:11px;padding:2px 7px;border-radius:999px;color:var(--blue);background:#1d3455}.director-fields{display:grid;gap:10px}.director-combined,.overview{width:100%;min-height:64px;resize:vertical;padding:10px 11px;border:1px solid var(--line);border-radius:7px;background:#11161d;color:var(--text);field-sizing:content;overflow:hidden}.director-combined{min-height:170px}.director-combined.saved-edited,.overview.saved-edited{border-color:#337e58;color:var(--green)}.director-combined.pending-edit,.overview.pending-edit{border-color:#a8792c;color:var(--amber)}.overview{min-height:170px;margin:7px 0 16px}.save-mark{height:20px;color:var(--green);font-size:12px}.toolbar{position:sticky;bottom:0;display:flex;justify-content:flex-end;align-items:center;gap:10px;padding:13px 0;background:linear-gradient(transparent,var(--bg) 24%)}.global-state{margin-right:auto;color:var(--muted)}[hidden]{display:none!important}button:disabled{opacity:.45;cursor:not-allowed}@media(max-width:800px){.shell{padding:16px}.topbar{display:block}.meta{text-align:left;margin-top:8px}td{padding:10px}}
'''
    css += r'''.asset-name{display:block;width:100%;margin:5px 0 3px;padding:4px 6px;border:1px solid transparent;border-radius:5px;background:transparent;color:var(--text);font-weight:700}.asset-name:focus{border-color:var(--blue);background:#11161d;outline:none}.asset-name.saved-edited{border-color:#337e58;color:var(--green)}.asset-name.pending-edit{border-color:#a8792c;color:var(--amber)}'''
    js = f'''const state={state};const byId=id=>state.assets.find(a=>a.id===id);const enc=p=>p.split('/').map(encodeURIComponent).join('/');const live=location.protocol!=='file:';
function grow(x){{x.style.height='auto';x.style.height=Math.max(x.scrollHeight,x.classList.contains('overview')?170:64)+'px'}}
function status(card,text,kind=''){{const x=card.querySelector('.asset-state');x.textContent=text;x.className='asset-state '+kind}}
function draw(card,a){{const p=card.querySelector('.preview');p.innerHTML='';if(a.path&&a.status==='ready'){{const i=document.createElement('img');i.src=(live?'/files/':'../../../../')+enc(a.path)+(live?'?v='+Date.now():'');p.appendChild(i);status(card,a.path,'ok')}}else if(a.status==='none')status(card,'已确认无资产','ok');else status(card,'尚未提供')}}
function showValidation(result){{const box=document.querySelector('#validation');box.hidden=false;box.className='validation '+(result.valid?'ok':'bad');box.innerHTML=result.valid?'✓ 第一阶段严格校验通过':'<b>尚未通过严格校验</b><ul>'+result.errors.map(x=>'<li>'+String(x).replace(/[&<>]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;'}}[c]))+'</li>').join('')+'</ul>'}}
document.querySelectorAll('.asset-card').forEach(card=>{{const input=card.querySelector('input'),drop=card.querySelector('.dropzone');draw(card,byId(card.dataset.asset));card.querySelector('.choose').onclick=()=>input.click();drop.onclick=e=>{{if(e.target.tagName!=='INPUT')input.click()}};drop.ondragover=e=>e.preventDefault();drop.ondrop=e=>{{e.preventDefault();if(e.dataTransfer.files[0])upload(card,e.dataTransfer.files[0])}};input.onchange=()=>input.files[0]&&upload(card,input.files[0]);card.querySelector('.none').onclick=()=>markNone(card)}});
async function upload(card,file){{status(card,'正在保存…');const r=await fetch('/api/upload?asset_id='+encodeURIComponent(card.dataset.asset),{{method:'POST',headers:{{'X-Filename':encodeURIComponent(file.name),'Content-Type':file.type||'application/octet-stream'}},body:file}});const o=await r.json();if(!r.ok)return status(card,o.error||'保存失败');Object.assign(byId(card.dataset.asset),o.asset);draw(card,byId(card.dataset.asset))}}
async function markNone(card){{const r=await fetch('/api/asset-none',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{asset_id:card.dataset.asset}})}});const o=await r.json();if(!r.ok)return status(card,o.error||'保存失败');Object.assign(byId(card.dataset.asset),o.asset);draw(card,byId(card.dataset.asset))}}
async function saveAll(){{const director_descriptions={{}},asset_names={{}};document.querySelectorAll('[data-director-description]').forEach(x=>director_descriptions[x.dataset.segment]=x.value.trim());document.querySelectorAll('[data-asset-name]').forEach(x=>asset_names[x.dataset.asset]=x.value.trim());const r=await fetch('/api/save',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{overview:document.querySelector('[data-overview]').value.trim(),director_descriptions,asset_names}})}});const o=await r.json();document.querySelector('.global-state').textContent=r.ok?'已保存到 episode.json':(o.error||'保存失败');if(r.ok){{document.querySelectorAll('.pending-edit').forEach(x=>{{x.dataset.savedValue=x.value;x.classList.remove('pending-edit');x.classList.add('saved-edited')}});showValidation(o)}}return r.ok}}
async function validateAll(){{const r=await fetch('/api/validate');showValidation(await r.json())}}
async function exportPackage(){{const button=document.querySelector('#export');button.disabled=true;document.querySelector('.global-state').textContent='正在保存并打包最新资产…';try{{if(!await saveAll())throw new Error('保存失败，未执行导出');const r=await fetch('/api/export',{{method:'POST'}});if(!r.ok){{let message='导出失败';try{{message=(await r.json()).error||message}}catch{{}}throw new Error(message)}}const blob=await r.blob();const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download=r.headers.get('X-Filename')||'preproduction-review.zip';document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);document.querySelector('.global-state').textContent='已导出并下载最新版审核包（含 HTML 与图片）'}}catch(error){{document.querySelector('.global-state').textContent=error.message||'导出失败'}}finally{{button.disabled=false}}}}
document.querySelectorAll('textarea,[data-asset-name]').forEach(x=>{{if(x.tagName==='TEXTAREA')grow(x);x.dataset.savedValue=x.value;x.oninput=()=>{{if(x.tagName==='TEXTAREA')grow(x);x.classList.toggle('pending-edit',x.value!==x.dataset.savedValue)}}}});document.querySelector('#save').onclick=saveAll;document.querySelector('#validate').onclick=validateAll;document.querySelector('#export').onclick=exportPackage;document.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>{{document.querySelectorAll('[data-view-panel]').forEach(p=>p.hidden=p.dataset.viewPanel!==b.dataset.view);document.querySelectorAll('[data-view]').forEach(x=>x.classList.toggle('active',x===b))}});
if(!live){{document.querySelector('#notice').textContent='当前是静态只读模式。请运行 preproduction_server.py 并通过 http://127.0.0.1 打开，才能拖入资产、保存、校验和导出。';document.querySelectorAll('#save,#validate,#export,.asset-actions button,.dropzone,[data-asset-name]').forEach(x=>{{x.disabled=true;x.style.pointerEvents='none'}})}}
'''
    nav = f'<nav class="page-nav"><button type="button" data-view="review" class="active">制作准备</button><button type="button" data-view="assets">资产管理 · {len(assets)}</button></nav>'
    assets_html = f'<section class="section" data-view-panel="assets" hidden><div class="section-title"><div><h2>资产管理</h2><p>拖入人物、地点、道具和载具参考图，或明确标记为无资产。</p></div></div><div class="asset-grid">{"".join(asset_cards)}</div></section>'
    overview_class = "overview saved-edited" if episode.get("director_overview_edited") else "overview"
    review = f'''<section class="section" data-view-panel="review"><div class="section-title"><div><h2>导演阐述与分段审核</h2><p>左侧保留一字不删的剧本原文、表演级估时和一句话戏剧目标；右侧用一个大输入框集中审核情绪、空间、镜头和表演。</p></div></div><label>整集导演总阐述</label><textarea class="{overview_class}" data-overview>{esc(episode.get("director_overview"))}</textarea><div class="table-wrap"><table><thead><tr><th>剧本原文与时长评估</th><th>简明导演提示</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div></section>'''
    return f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(project.get("name"))} · {esc(episode.get("episode_id"))} 制作准备</title><style>{css}</style></head><body><main class="shell"><header class="topbar"><div><span class="eyebrow">PREPRODUCTION EDITOR</span><h1>{esc(project.get("name"))} · {esc(episode.get("episode_id"))}</h1><div class="subtle">第一阶段：原文拆分、表演级时长、导演阐述和资产输入。</div></div><div class="meta">{len(segments)} 个段落 · {total:g} 秒<br>{esc(episode.get("target_model"))}</div></header>{nav}<div class="notice" id="notice">这是第一阶段制作准备页面。修改会保存到项目目录，并自动撤销旧审批。</div><div id="validation" class="validation" hidden></div>{review}{assets_html}<div class="toolbar"><span class="global-state"></span><button id="validate" type="button">严格校验</button><button id="save" type="button">保存修改</button><button id="export" class="primary" type="button">导出审核包（HTML + 图片）</button></div></main><script>{js}</script></body></html>'''


def render_file(episode_path: str | Path, output_path: str | Path | None = None) -> Path:
    episode_path = Path(episode_path)
    output_path = Path(output_path or episode_path.parent / "review" / "preproduction-editor.html")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(episode_path.read_text(encoding="utf-8"))
    output_path.write_text(render(data), encoding="utf-8")
    return output_path
