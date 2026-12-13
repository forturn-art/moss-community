"""Prompt-to-schedule proposals; uses the existing platform task table and scheduler."""
import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone, timedelta


def _json(text):
    value = str(text).strip()
    if value.startswith('```json\n') and value.endswith('```'):
        value = value[8:-3].strip()
    elif value.startswith('```\n') and value.endswith('```'):
        value = value[4:-3].strip()
    result = json.loads(value)
    if not isinstance(result, dict):
        raise ValueError('模型必须返回JSON对象')
    return result


def create_task(service, principal, plugin_id, prompt, target_conversation, idempotency_key,
                confirmation_token=None, *, action, cancel_event=None, deadline=None):
    service._request_budget(cancel_event,deadline,60)
    ctx = service._resolve_account(principal, 'task:run')
    service._resolve_account(principal, 'resource:query')
    for name, val, limit in [('plugin_id', plugin_id, 100), ('action', action, 100), ('prompt', prompt, 12000), ('idempotency_key', idempotency_key, 100)]:
        if not isinstance(val, str) or not val.strip() or len(val) > limit:
            raise ValueError('请求参数无效：' + name)
    service._validate_binding(plugin_id, action)
    tenant, account = ctx['tenant_id'], ctx['account_id']
    app = service._load_app()
    def check_target():
        service._request_budget(cancel_event,deadline,60)
        if target_conversation:
            conv = app.conv_store.get(target_conversation)
            if not conv or conv.get('tenant') != tenant or conv.get('owner_account_id') != account or conv.get('archived'):
                raise PermissionError('只能写入自己的未归档对话')
    check_target()
    params = {'plugin_id': plugin_id, 'action': action, 'prompt': prompt, 'target_conversation': target_conversation}
    db = sqlite3.connect(app.task_store.db_path, timeout=30, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute('CREATE TABLE IF NOT EXISTS platform_plugin_task_proposal (tenant TEXT,account TEXT,key TEXT,body TEXT,token TEXT,task_id TEXT,PRIMARY KEY(tenant,account,key))')
        existing = db.execute('SELECT * FROM platform_plugin_task_proposal WHERE tenant=? AND account=? AND key=?', (tenant, account, idempotency_key)).fetchone()
        if existing and any(_json(existing['body']).get(k) != v for k, v in params.items()):
            raise ValueError('同一创建请求不能改内容；请重新确认新请求')
        if confirmation_token is None:
            if existing:
                body = _json(existing['body'])
                if body['expires_at'] < time.time():
                    raise ValueError('提案已过期，请重新创建')
                return {'requires_confirmation': True, 'confirmation_token': existing['token'], 'parsed': body['parsed']}
            if service.rules is None:raise RuntimeError('task_rules_unavailable')
            policy=service.rules.policy(principal)
            request=policy['task_prompt'].format(now=datetime.now(timezone(timedelta(hours=8))).isoformat(),plugin_id=plugin_id,action=action,prompt=prompt)
            result = app.runtime.run_llm(request, timeout=service._request_budget(cancel_event,deadline,60), tenant=tenant, account=account, **({'cancel_event':cancel_event} if cancel_event is not None else {}))
            service._request_budget(cancel_event,deadline,60)
            if not result.ok:
                raise RuntimeError('任务提示词解析失败')
            try:
                decision=service.rules.decide('proposal_result',{'output':result.output},principal,
                    facts={'now':datetime.now(timezone.utc).isoformat()},cancel_event=cancel_event)
            except ValueError as error:
                if str(error)=='task_out_of_scope':raise ValueError('该任务与当前插件用途不符，请到定时任务入口新建通用任务') from None
                raise
            if decision.get('needs_time_confirmation') is True:return decision
            parsed=decision['parsed']
            body = dict(params, parsed=parsed, expires_at=time.time()+1800)
            token = uuid.uuid4().hex
            service._resolve_account(principal, 'task:run')
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT OR IGNORE INTO platform_plugin_task_proposal VALUES (?,?,?,?,?,NULL)', (tenant, account, idempotency_key, json.dumps(body, ensure_ascii=False), token))
            row = db.execute('SELECT * FROM platform_plugin_task_proposal WHERE tenant=? AND account=? AND key=?', (tenant, account, idempotency_key)).fetchone()
            saved = _json(row['body'])
            if any(saved.get(k) != v for k, v in params.items()):
                raise ValueError('创建请求冲突')
            service._request_budget(cancel_event,deadline,60)
            db.execute('COMMIT')
            return {'requires_confirmation': True, 'confirmation_token': row['token'], 'parsed': saved['parsed']}
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM platform_plugin_task_proposal WHERE tenant=? AND account=? AND key=?', (tenant, account, idempotency_key)).fetchone()
        if not row or row['token'] != confirmation_token:
            raise PermissionError('任务提案确认无效')
        body = _json(row['body'])
        if any(body.get(k) != v for k, v in params.items()):
            raise ValueError('确认内容与提案不一致')
        if row['task_id']:
            task_id = row['task_id']
            task = app.task_store.get(task_id)
            if not task or task.tenant != tenant or task.owner_account_id != account:
                raise ValueError('已创建任务不存在')
        else:
            if body['expires_at'] < time.time():
                raise ValueError('提案已过期，请重新创建')
            service._resolve_account(principal, 'task:run')
            service._resolve_account(principal, 'resource:query')
            service._validate_binding(plugin_id, action)
            check_target()
            if service.rules is None:raise RuntimeError('task_rules_unavailable')
            decision=service.rules.decide('schedule',{'schedule':body['parsed']['schedule']},principal,
                facts={'now':datetime.now(timezone.utc).isoformat()},cancel_event=cancel_event)
            if decision.get('needs_time_confirmation') is True:raise ValueError(decision['message'])
            schedule,next_run=decision['parsed']['schedule'],decision['next_run']
            task_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc).isoformat()
            db.execute('INSERT INTO task (id,name,capability_id,schedule,input,enabled,last_run_at,next_run_at,created_at,tenant,owner_account_id,status,key_requirement,prompt,refined_prompt,capability_ids,project_id) VALUES (?,?,?,?,?,?,NULL,?,?,?,?,?,?,?,?,?,?)',
                       (task_id, body['parsed']['name'], '', json.dumps(schedule), json.dumps({'_platform_plugin_call': params}, ensure_ascii=False), 1, next_run, now, tenant, account, 'enabled', prompt, prompt, '', '[]', ''))
            db.execute('UPDATE platform_plugin_task_proposal SET task_id=? WHERE tenant=? AND account=? AND key=?', (task_id, tenant, account, idempotency_key))
        service._request_budget(cancel_event,deadline,60)
        db.execute('COMMIT')
        return {'task_id': task_id, 'task_url': '/?dsh_view=board&task_id='+task_id}
    except Exception:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise
    finally:
        db.close()
