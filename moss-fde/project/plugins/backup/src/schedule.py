"""Backup calendar and retry policy; no host or plugin private dependencies."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import re

ZONE = ZoneInfo('Asia/Shanghai')


def number(data, key, default, low, high):
    value = data.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise ValueError('invalid_' + key)
    return value


def flag(data, key, default):
    value = data.get(key, default)
    if type(value) is not bool:
        raise ValueError('invalid_' + key)
    return value


def clock(data, key):
    value = data.get(key, '02:00')
    if not isinstance(value, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value):
        raise ValueError('invalid_' + key)
    return value


def normalize_schedule(data, now):
    allowed = {'enabled','full_enabled','full_weeks','full_weekday','full_time','incremental_enabled','incremental_every','incremental_unit','incremental_time','next_full','next_incremental'}
    if not isinstance(data, dict) or set(data) - allowed:
        raise ValueError('invalid_schedule')
    result = {k: flag(data,k,d) for k,d in [('enabled',False),('full_enabled',True),('incremental_enabled',True)]}
    result.update(full_weeks=number(data,'full_weeks',1,1,52),full_weekday=number(data,'full_weekday',6,0,6),full_time=clock(data,'full_time'),incremental_time=clock(data,'incremental_time'))
    unit = data.get('incremental_unit','days')
    if unit not in ('days','hours'):
        raise ValueError('invalid_incremental_unit')
    result.update(incremental_unit=unit,incremental_every=number(data,'incremental_every',1,1,30 if unit=='days' else 720))
    if result['enabled'] and not (result['full_enabled'] or result['incremental_enabled']):
        raise ValueError('schedule_type_required')
    day = datetime.fromtimestamp(now, ZONE)
    def first(at):
        h,m = map(int,at.split(':'))
        return day.replace(hour=h,minute=m,second=0,microsecond=0)
    full=first(result['full_time']) + timedelta(days=(result['full_weekday']-day.weekday())%7)
    if full.timestamp() < now: full += timedelta(weeks=result['full_weeks'])
    inc=first(result['incremental_time'])
    step=timedelta(**{unit:result['incremental_every']})
    while inc.timestamp()<now: inc+=step
    result.update(next_full=full.timestamp(),next_incremental=inc.timestamp())
    return result


def due_plan(schedule, now):
    if not schedule['enabled']: return None
    if schedule['full_enabled'] and schedule['next_full'] <= now: return 'full'
    if schedule['incremental_enabled'] and schedule['next_incremental'] <= now: return 'incremental'
    return None


def advance_plan(schedule, now):
    result=dict(schedule)
    for key,enabled,seconds in [('next_full','full_enabled',schedule['full_weeks']*7*86400),('next_incremental','incremental_enabled',schedule['incremental_every']*(86400 if schedule['incremental_unit']=='days' else 3600))]:
        if result[enabled] and result[key]<=now:
            result[key] += (int((now-result[key])//seconds)+1)*seconds
    return result


def normalize_retry(data):
    allowed={'enabled','max_retries','delay_minutes','backoff','connection','timeout'}
    if not isinstance(data,dict) or set(data)-allowed: raise ValueError('invalid_retry')
    result={k:flag(data,k,d) for k,d in [('enabled',False),('backoff',True),('connection',True),('timeout',True)]}
    result.update(max_retries=number(data,'max_retries',3,1,10),delay_minutes=number(data,'delay_minutes',5,1,60))
    return result


def retry_delay(retry, exc, rounds):
    if not retry: # Backward-compatible old policy, not the new UI default.
        return (60 if rounds==1 else 300) if isinstance(exc,(ConnectionError,TimeoutError)) and rounds<3 else None
    allowed=isinstance(exc,TimeoutError) and retry['timeout'] or isinstance(exc,ConnectionError) and retry['connection']
    if not retry['enabled'] or not allowed or rounds>retry['max_retries']: return None
    return min(60,retry['delay_minutes']*(2**(rounds-1) if retry['backoff'] else 1))*60
