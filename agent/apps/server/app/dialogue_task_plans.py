"""对话内创建定时任务（maintenance 范围追加，南路 2026-10-28 定）。

设计要点：
- 先问后建：第一次调用只落提案并返回确认问句，用户明确同意后带 confirm 与 token 再调一次才真正建。
- 复用平台 task 表与调度器；建出的任务不绑能力（capability_id 空），执行时按任务描述直接完成。
- 提案按「租户 + 账号 + 会话」唯一，30 分钟过期；确认内容与提案不一致即拒绝，避免张冠李戴。
"""
import json
import re
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone

from .store import compute_next_run

_WEEKDAY_NAMES = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']


def _describe(schedule: dict) -> str:
    """把调度结构翻成一句人话，供确认问句与成功回执使用。"""
    kind = schedule.get('type')
    at = str(schedule.get('at') or '')
    if kind == 'daily':
        return '每天 ' + at
    if kind == 'weekdays':
        return '每个工作日 ' + at
    if kind == 'weekly':
        weekday = schedule.get('weekday')
        label = _WEEKDAY_NAMES[weekday] if isinstance(weekday, int) and 0 <= weekday <= 6 else '周'
        return '每' + label + ' ' + at
    if kind == 'monthly':
        return '每月 ' + str(schedule.get('day')) + ' 号 ' + at
    if kind == 'once':
        return str(schedule.get('date') or '') + ' ' + at
    return at


def _clean_text(value, label: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError('请提供' + label)
    text = value.strip()
    if len(text) > limit:
        raise ValueError(label + '过长（上限 ' + str(limit) + ' 字）')
    return text


def _schedule(value):
    if not isinstance(value, dict) or value.get('type') not in {'daily', 'weekdays', 'weekly', 'monthly', 'once'}:
        raise ValueError('请明确执行频率')
    at = value.get('at')
    if not isinstance(at, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', at):
        raise ValueError('请明确执行时间，格式为HH:MM（北京时间）')
    kind = value['type']
    if kind == 'weekly' and (type(value.get('weekday')) is not int or not 0 <= value['weekday'] <= 6):
        raise ValueError('请明确每周哪一天执行')
    if kind == 'monthly' and (type(value.get('day')) is not int or not 1 <= value['day'] <= 31):
        raise ValueError('请明确每月几号执行')
    if kind == 'once' and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(value.get('date', ''))):
        raise ValueError('请明确一次性任务的日期')
    filtered = {k: value[k] for k in ('type', 'at', 'weekday', 'day', 'date') if k in value}
    next_run = compute_next_run(filtered)
    if next_run is None:
        raise ValueError('任务执行时间无效')
    return filtered, next_run


def create_task(db_path: str, tenant: str, owner: str, conversation_id: str | None, args, *, user_message: dict) -> dict:
    """args: prompt / name / schedule / confirm / token。返回结构化结果给对话工具。"""
    if not isinstance(args, dict):
        raise ValueError('参数格式无效')
    if not tenant or not owner or not conversation_id or not user_message.get('id'):
        raise ValueError('需要可信账号、会话与用户消息')
    prompt = _clean_text(args.get('prompt'), '任务要做什么', 12000)
    name = _clean_text(args.get('name'), '任务名称', 100)
    schedule, next_run = _schedule(args.get('schedule'))
    schedule_text = _describe(schedule)
    confirm = args.get('confirm') is True
    token = args.get('token')
    conv_key = str(conversation_id or '')

    db = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute(
            'CREATE TABLE IF NOT EXISTS dialogue_task_proposal ('
            'tenant TEXT, account TEXT, conversation TEXT, token TEXT, body TEXT, task_id TEXT, '
            'PRIMARY KEY (tenant, account, conversation))'
        )
        if not confirm:
            if datetime.fromisoformat(next_run) <= datetime.now(timezone.utc):
                raise ValueError('任务执行时间必须在未来')
            new_token = uuid.uuid4().hex
            body = {
                'prompt': prompt,
                'name': name,
                'schedule': schedule,
                'expires_at': time.time() + 1800,
                'user_message_id': user_message['id'],
            }
            db.execute('BEGIN IMMEDIATE')
            db.execute(
                'INSERT OR REPLACE INTO dialogue_task_proposal VALUES (?,?,?,?,?,NULL)',
                (tenant, owner, conv_key, new_token, json.dumps(body, ensure_ascii=False)),
            )
            db.execute('COMMIT')
            return {
                'requires_confirmation': True,
                'state': 'preparing', 'stage': '等待用户确认', 'progress': {'proposals': 1},
                'token': new_token,
                'summary': '将创建定时任务「' + name + '」，' + schedule_text + ' 执行（北京时间）。',
                'instruction': (
                    '把 summary 作为一句确认问句告诉用户并等用户明确同意。'
                    '用户同意后再调用本工具一次，confirm=true 且带上同一 token；'
                    '用户不同意、或改成别的任务，就不要创建。'
                ),
            }

        if not isinstance(token, str) or not token.strip():
            raise ValueError('确认创建需要带第一次调用返回的 token')
        db.execute('BEGIN IMMEDIATE')
        row = db.execute(
            'SELECT * FROM dialogue_task_proposal WHERE tenant=? AND account=? AND conversation=?',
            (tenant, owner, conv_key),
        ).fetchone()
        if row is None or row['token'] != token.strip():
            raise ValueError('确认信息已失效，请重新说明要创建的任务')
        body = json.loads(row['body'])
        if float(body.get('expires_at') or 0) < time.time():
            raise ValueError('确认已超过 30 分钟，请重新说明要创建的任务')
        if body.get('prompt') != prompt or body.get('name') != name or body.get('schedule') != schedule:
            raise ValueError('确认内容与之前说明的不一致，请重新说明要创建的任务')

        if body.get('user_message_id') == user_message['id']:
            raise ValueError('请等待用户在下一条消息明确确认')
        confirmation = str(user_message.get('content') or '').strip()
        named_confirmation = any(re.fullmatch(
            r'(?:确认|同意)创建(?:任务)?\s*' + re.escape(left + name + right) + r'[。！!\s]*',
            confirmation) for left, right in (('“', '”'), ('「', '」'), ('‘', '’'), ('"', '"')))
        if not named_confirmation and not re.fullmatch(r'(?:好(?:的)?|可以|确认|同意|是的|没问题)(?:[，,。！!\s]*(?:就按这个(?:时间)?|按这个安排|创建(?:任务)?|创建吧|帮我创建|请创建|执行|安排|吧|的))*[。！!\s]*', confirmation):
            raise ValueError('用户尚未明确同意创建，请重新确认')
        if row['task_id']:
            task_id = row['task_id']
            task = db.execute('SELECT next_run_at FROM task WHERE id=? AND tenant=? AND owner_account_id=?', (task_id, tenant, owner)).fetchone()
            if task is None:
                raise ValueError('已创建任务不存在，不会自动重建')
            next_run = task['next_run_at']
        else:
            if datetime.fromisoformat(next_run) <= datetime.now(timezone.utc):
                raise ValueError('任务执行时间必须在未来')
            task_id = str(uuid.uuid4())
            created_at = datetime.now(timezone.utc).isoformat()
            db.execute(
                'INSERT INTO task (id,name,capability_id,schedule,input,enabled,last_run_at,next_run_at,'
                'created_at,tenant,owner_account_id,status,key_requirement,prompt,refined_prompt,'
                'capability_ids,project_id) VALUES (?,?,?,?,?,?,NULL,?,?,?,?,?,?,?,?,?,?)',
                (
                    task_id, name, '', json.dumps(schedule), '{}', 1, next_run, created_at,
                    tenant, owner, 'enabled', '', prompt, prompt, '[]', '',
                ),
            )
            db.execute(
                'UPDATE dialogue_task_proposal SET task_id=? WHERE tenant=? AND account=? AND conversation=?',
                (task_id, tenant, owner, conv_key),
            )
        db.execute('COMMIT')

        try:
            next_run_beijing = (
                datetime.fromisoformat(next_run)
                .astimezone(timezone(timedelta(hours=8)))
                .strftime('%Y-%m-%d %H:%M')
            )
        except Exception:
            next_run_beijing = next_run
        return {
            'created': True,
            'task_id': task_id,
            'name': name,
            'schedule_text': schedule_text,
            'next_run_at': next_run,
            'next_run_beijing': next_run_beijing,
            'message': (
                '已创建定时任务「' + name + '」，' + schedule_text + ' 执行，下次执行 '
                + next_run_beijing + '（北京时间）。可到定时任务页面调整或停用。'
            ),
        }
    except Exception:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise
    finally:
        db.close()
