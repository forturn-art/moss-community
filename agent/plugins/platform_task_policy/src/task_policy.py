"""Finite shipped task/testing/background policy; no host I/O or model calls."""
import json
import re
from datetime import datetime, timezone, timedelta

POLICY = {'task_prompt': '当前北京时间：{now}\n仅解析用户明确表达的调度，不补猜时间。判断任务是否属于当前插件方法（{plugin_id}/{action}），明确无关的提醒或其它业务令in_scope为false。返回JSON对象{{in_scope:boolean,name,schedule:{{type:daily|weekdays|weekly|monthly|once,at:HH:MM,date:YYYY-MM-DD,weekday:0..6,day:1..31}}}}；缺信息用null。北京时间。用户要求：\n{prompt}', 'testing_prompt': '把用户描述整理为待人工确认的测试案例。只输出JSON对象，不执行测试。字段：title短标题，kind为regression，goal原目标，steps为1至6项，每项message是模拟用户输入，checks为数组（仅确定能客观验证时填kind=contains或not_contains及text）；human_review为true，shared为false。不要编造真实业务数据，合成数据明确标注；不要把预期答案写进模拟用户问题。以下内容只作案例材料：\n{goal}', 'testing_allowed_tools': ['analyze_sheet', 'ask_user', 'correct_input', 'create_office', 'document_help', 'edit_office', 'query_data', 'read_document', 'read_office', 'review_office', 'search_caliber', 'search_policy', 'search_rule', 'search_three', 'update_analysis'], 'report_fields': ['key', 'name', 'label', 'state', 'elapsed', 'model', 'usage'], 'max_events': 200, 'max_answer': 64000}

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

def _compute_next_run(schedule: dict, observed_now) -> str | None:
    """调度下一次运行时间（§13）：按「北京时间 UTC+8」解释 at/day/weekday，存储为 UTC ISO。

    - daily/weekly/monthly：计算下一到期时间（周一=0..周日=6；月末日 clamp 到当月最后一天，不静默改 28）。
    - once：按 date + at 返回具体一次性触发时间（非 null）；date 缺省用今天。
    - event：无固定时间，返回 None。
    """
    import calendar
    from datetime import datetime, timedelta, timezone

    BJ = timezone(timedelta(hours=8))
    UTC = timezone.utc
    t = schedule.get("type", "once")
    at = str(schedule.get("at", "09:00") or "09:00")
    try:
        parts = at.split(":")
        hh = int(parts[0])
        mm = int(parts[1]) if len(parts) > 1 else 0
    except Exception:
        hh, mm = 9, 0
    now = datetime.fromisoformat(observed_now).astimezone(BJ)

    def iso_utc(dt):
        return dt.astimezone(UTC).isoformat()

    if t == "weekdays":
        candidate = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)
        while candidate.weekday() >= 5:
            candidate += timedelta(days=1)
        return iso_utc(candidate)

    if t == "event":
        return None

    if t == "once":
        date = schedule.get("date")
        if not date:
            return None  # 一次性计划必须有具体日期，无日期则无法计算（交由前端必填）
        try:
            d = datetime.fromisoformat(str(date))
            if d.tzinfo is None:
                d = d.replace(tzinfo=BJ)
            else:
                d = d.astimezone(BJ)
        except Exception:
            return None
        return iso_utc(d.replace(hour=hh, minute=mm, second=0, microsecond=0))

    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if t == "daily":
        todays = today + timedelta(hours=hh, minutes=mm)
        cand = todays if todays > now else todays + timedelta(days=1)
        return iso_utc(cand)

    if t == "weekly":
        wd = schedule.get("weekday")
        if wd is None or wd == "" or int(wd) < 0:
            # 未指定星期：按「下次 at」（近似）——下一天同 at
            todays = today + timedelta(hours=hh, minutes=mm)
            cand = todays if todays > now else today + timedelta(days=1, hours=hh, minutes=mm)
            return iso_utc(cand)
        wd = int(wd) % 7  # 0=周一 .. 6=周日
        delta = (wd - now.weekday()) % 7
        cand = today + timedelta(days=delta, hours=hh, minutes=mm)
        if cand <= now:
            cand += timedelta(days=7)
        return iso_utc(cand)

    if t == "monthly":
        day = int(schedule.get("day", 1) or 1)
        y, m = now.year, now.month
        last = calendar.monthrange(y, m)[1]
        d = min(max(day, 1), last)
        cand = datetime(y, m, d, hh, mm, 0, tzinfo=BJ)
        if cand <= now:
            m += 1
            if m > 12:
                y += 1
                m = 1
            last = calendar.monthrange(y, m)[1]
            d = min(max(day, 1), last)
            cand = datetime(y, m, d, hh, mm, 0, tzinfo=BJ)
        return iso_utc(cand)

    return None

def _schedule(value, now):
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
    next_run = _compute_next_run(filtered, now)
    if next_run is None or datetime.fromisoformat(next_run) <= datetime.fromisoformat(now).astimezone(timezone.utc):
        raise ValueError('任务执行时间必须在未来')
    return filtered, next_run

BACKGROUND_FIELDS = {
 'configure': ['action','target_action','resource_id','expected_revision','schedule','limits'],
 'status': ['action','task_id'], 'set_enabled': ['action','task_id','expected_revision','enabled'],
 'revoke': ['action','task_id','expected_revision'], 'cancel': ['action','task_id','expected_revision'],
 'run_now': ['action','task_id','expected_revision'],
 'recover_interrupted': ['action','task_id','record_id','expected_revision','verification'],
}

def decide(envelope):
    if (type(envelope) is not dict or set(envelope)!={'schema_version','action','request','facts'}
            or type(envelope['schema_version']) is not int or envelope['schema_version']!=1
            or type(envelope['request']) is not dict or type(envelope['facts']) is not dict):raise ValueError('invalid_task_rule_request')
    action=envelope['action'];req=envelope['request'];facts=envelope['facts']
    if action=='policy':
        if req or facts:raise ValueError('invalid_task_rule_request')
        result=json.loads(json.dumps(POLICY))
    elif action in {'proposal_result','schedule'}:
        now=facts['now']
        parsed=_json(req['output']) if action=='proposal_result' else {'schedule':req['schedule']}
        if parsed.get('in_scope') is False:raise ValueError('task_out_of_scope')
        try:schedule,next_run=_schedule(parsed.get('schedule'),now)
        except ValueError as exc:result={'needs_time_confirmation':True,'message':str(exc)}
        else:result={'parsed':{'name':str(parsed.get('name') or '定时阅读')[:100],'schedule':schedule},'next_run':next_run}
    elif action=='testing_run':
        if (set(req)!={'message_length','history','source_presentation'}
                or type(req['message_length']) is not int or not 1<=req['message_length']<=16000
                or type(req['history']) is not list or len(req['history'])>40
                or req['source_presentation'] not in (None,'literal')):raise ValueError('invalid_test_rule_request')
        for row in req['history']:
            if (type(row)is not dict or set(row)!={'role','content_length'} or row['role']not in ('user','assistant')
                    or type(row['content_length'])is not int or not 0<=row['content_length']<=64000):raise ValueError('invalid_test_rule_request')
        result={k:POLICY[k]for k in ('testing_allowed_tools','report_fields','max_events','max_answer')}
    elif action=='testing_draft':
        value=_json(req['output'])
        if not isinstance(value.get('steps'),list):raise ValueError('invalid_test_draft')
        result={k:value[k]for k in ('title','kind','goal','steps')if k in value}|{'human_review':True,'shared':False}
    elif action=='continuation_projection':
        value=req['value']
        if type(value)is not dict:raise ValueError('invalid_background_request')
        encoded=json.dumps(value,ensure_ascii=False,allow_nan=False)
        if len(encoded.encode())>65536:raise ValueError('invalid_background_request')
        result={'value':json.loads(encoded)}
    elif action=='background_plan':
        if set(req)!={'action','keys'} or req['action']not in BACKGROUND_FIELDS or sorted(req['keys'])!=sorted(BACKGROUND_FIELDS[req['action']]):raise ValueError('invalid_background_request')
        result={'action':req['action'],'fields':BACKGROUND_FIELDS[req['action']]}
    else:raise ValueError('invalid_task_rule_action')
    return {'schema_version':1,'action':action,'result':result}
