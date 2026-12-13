"""Standalone FDE Bot draft and future executor contract."""
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Protocol

from fastapi import Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

EXECUTOR_INTERFACE = 'fde.bot.executor.v1'


class BotExecutor(Protocol):
    def submit(self, *, tenant_id: str, account_id: str,
               approved_draft_revision: int, approved_draft: dict) -> str:
        """Accept an approved draft and return the execution receipt ID."""
        ...


class Draft(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    expected_revision: int = Field(ge=0, strict=True)
    goal: str = Field(min_length=1, max_length=4000)
    read_scope: str = Field(default='', max_length=2000)
    write_scope: str = Field(default='', max_length=2000)
    sources: str = Field(default='', max_length=2000)
    stop_condition: str = Field(default='', max_length=2000)


def mount_bot(app, *, runtime_dir, get_current_account, get_draft_account, headers, executor: BotExecutor | None = None):
    folder = Path(runtime_dir) / 'fde-bot'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / 'drafts.sqlite3'
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS draft (
            tenant TEXT NOT NULL, account TEXT NOT NULL, revision INTEGER NOT NULL,
            body TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(tenant, account))''')

    def subject(account):
        return account['tenant_id'], account['account_id']

    def result(row):
        revision, raw, updated_at = row if row else (0, None, None)
        return JSONResponse(dict(revision=revision, draft=json.loads(raw) if raw else None,
            updated_at=updated_at, state='draft' if row else 'empty',
            executor=dict(interface=EXECUTOR_INTERFACE,
                          state='unconfigured' if executor is None else 'adapter_present')),
            headers={'Cache-Control': 'no-store'})

    @app.get('/api/v1/bot/draft')
    def get_draft(account=Depends(get_draft_account)):
        with closing(sqlite3.connect(path)) as db:
            row = db.execute('SELECT revision,body,updated_at FROM draft WHERE tenant=? AND account=?',
                             subject(account)).fetchone()
        return result(row)

    @app.put('/api/v1/bot/draft')
    def save_draft(body: Draft, account=Depends(get_current_account)):
        tenant, account_id = subject(account)
        raw = json.dumps(body.model_dump(exclude={'expected_revision'}), ensure_ascii=False)
        now = datetime.now(timezone.utc).isoformat()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT revision FROM draft WHERE tenant=? AND account=?',
                             (tenant, account_id)).fetchone()
            revision = old[0] if old else 0
            if revision != body.expected_revision:
                raise HTTPException(409, '草稿已在其他页面更新，请先读取最新版本。')
            db.execute('INSERT INTO draft VALUES (?,?,?,?,?) ON CONFLICT(tenant,account) DO UPDATE SET '
                       'revision=excluded.revision,body=excluded.body,updated_at=excluded.updated_at',
                       (tenant, account_id, revision + 1, raw, now))
        return result((revision + 1, raw, now))

    @app.get('/workspace-content/bot')
    def bot_content():
        return HTMLResponse(PAGE, headers=headers)

    @app.get('/bot-framework.js')
    def script():
        return Response(SCRIPT, media_type='application/javascript', headers=headers)

    @app.get('/bot-framework.css')
    def style():
        return Response(STYLE, media_type='text/css', headers=headers)


PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>自开发 Bot</title>
<link rel="stylesheet" href="/bot-framework.css"></head><body>
<main><section aria-labelledby="title"><p class="eyebrow">自开发 Bot</p><h1 id="title">持续委托</h1>
<p>写下希望持续维护的目标。保存草稿不会启动执行。</p>
<form id="draft"><label>持续目标<textarea name="goal" required maxlength="4000" rows="4"></textarea></label>
<div class="scope"><label>可读范围<textarea name="read_scope" maxlength="2000" rows="2"></textarea></label>
<label>可修改范围<textarea name="write_scope" maxlength="2000" rows="2"></textarea></label>
<label>输入来源<textarea name="sources" maxlength="2000" rows="2"></textarea></label>
<label>停止条件<textarea name="stop_condition" maxlength="2000" rows="2"></textarea></label></div>
<div class="actions"><button id="save" type="submit" disabled>保存草稿</button>
<a id="reload" hidden href="/workspace-content/bot">读取最新版本</a></div>
<p id="feedback" role="status"></p></form></section>
<aside aria-labelledby="oversight"><h2 id="oversight">委托监管</h2><dl>
<dt>委托状态</dt><dd id="state">正在读取</dd><dt>执行器</dt><dd id="executor">正在读取</dd>
<dt>草稿版本</dt><dd id="version">—</dd></dl><p>首期只保存本人的委托草稿，不会调度任务或发起模型调用。</p></aside>
</main><script type="module" src="/bot-framework.js"></script></body></html>"""

STYLE = """
:root{color-scheme:light dark;--text:#18223a;--muted:#515e72;--line:#dbe1ec;--panel:#fff;--bg:#f4f6fb;--accent:#254dab}
@media(prefers-color-scheme:dark){:root{--text:#e4ebfa;--muted:#b3bdd2;--line:#404c62;--panel:#202838;--bg:#171d29;--accent:#c6d6ff}}
*{box-sizing:border-box}body{margin:0;font:15px/1.55 system-ui,sans-serif;color:var(--text);background:var(--bg)}
main{display:grid;grid-template-columns:minmax(0,1fr) minmax(200px,270px);gap:18px;padding:20px;margin:auto;max-width:1320px}
section,aside{border:1px solid var(--line);border-radius:10px;padding:20px;background:var(--panel);min-width:0}
aside{align-self:start}h1,h2,p{margin:0 0 10px}h1{font-size:23px}h2{font-size:17px}.eyebrow,dt,p{color:var(--muted)}
label{display:grid;gap:5px;font-weight:600;margin-top:12px}.scope{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 12px}
textarea{border:1px solid var(--line);border-radius:6px;padding:8px;background:var(--panel);color:var(--text);font:inherit;resize:vertical;width:100%}
.actions{margin:16px 0 8px;display:flex;gap:12px;align-items:center}
button{font:inherit;color:#fff;background:#254dab;border:0;border-radius:6px;padding:6px 12px}
button:disabled{opacity:.6}a{color:var(--accent)}dd{margin:0 0 12px;overflow-wrap:anywhere}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
@media(max-width:720px){main{grid-template-columns:minmax(0,1fr);padding:12px}.scope{grid-template-columns:1fr}}
"""

SCRIPT = """
const form=document.querySelector('#draft'), save=document.querySelector('#save');
const status=document.querySelector('#feedback'), reload=document.querySelector('#reload');
const token=localStorage.getItem('dsh_token');
let revision=0;
async function call(method, data){
 const response=await fetch('/api/v1/bot/draft',{method,headers:{Authorization:'Bearer '+(token||''),
 'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});
 if(response.status===401){ window.top.location.replace('/login?return_to=/workspace/bot'); throw Error('请先登录'); }
 const value=await response.json();
 if(!response.ok){if(response.status===409) reload.hidden=false;throw Error(typeof value.detail==='string'?value.detail:'请求未完成，请检查输入。');}
 return value;
}
function show(value,fill=false){
 revision=value.revision;
 document.querySelector('#version').textContent=revision?String(revision):'—';
 document.querySelector('#state').textContent=value.state==='draft'?'已保存草稿':'尚未保存';
 document.querySelector('#executor').textContent=value.executor.state==='unconfigured'?'未接通':'适配器已登记，尚未开放执行';
 if(fill&&value.draft) for(const [key,entry] of Object.entries(value.draft)) form.elements.namedItem(key).value=entry;
}
call('GET').then(value=>{show(value,true);save.disabled=false;}).catch(error=>status.textContent=error.message);
form.addEventListener('submit',async event=>{
 event.preventDefault();save.disabled=true;
 try{show(await call('PUT',{...Object.fromEntries(new FormData(form)),expected_revision:revision}));
     status.textContent='草稿已保存。';reload.hidden=true;}
 catch(error){status.textContent=error.message;}
 finally{save.disabled=false;}
});
"""
