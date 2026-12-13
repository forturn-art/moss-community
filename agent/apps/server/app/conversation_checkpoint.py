"""Host orchestration for the memory plugin's checkpoint contract."""
import json
import logging
import time
import threading
from collections import OrderedDict
from .hosting import call, principal_from


def checkpoint_call(action, cid, account, **params):
    # Internal conversation material, not user-controlled permission claims.
    identity=principal_from({'tenant_id':account['tenant_id'],'account_id':account['account_id'],
                            'permissions':['memory:read','memory:internal']})
    reply=call('memory','query',{'operation':'checkpoint','action':action,
                               'params':{'conversation_id':cid,**params}},identity)
    if not reply.get('ok'):raise ValueError((reply.get('error') or {}).get('code','checkpoint_unavailable'))
    return reply['items'][0]


def original_messages(messages):
    result = []
    for message in messages:
        try:
            meta = json.loads(message.get('meta') or '{}')
        except (ValueError, TypeError):
            meta = {}
        if message.get('role') in ('user', 'assistant') and not (isinstance(meta, dict) and meta.get('kind') == 'summary'):
            result.append(message)
    return result


def compact(store,runtime,cid,account,*,snapshot=None):
    account=dict(account)
    conversation=store.get(cid)
    if not account.get('account_id') or not conversation or conversation.get('tenant')!=account.get('tenant_id') or conversation.get('archived'):return None
    if conversation.get('owner_account_id') and conversation['owner_account_id']!=account['account_id']:return None
    raw=store.messages(cid)
    if len(raw)<4:return None
    selected=raw[:-1] if snapshot is None else [dict(message) for message in snapshot]
    if selected!=raw[:len(selected)]:return None
    covered_count=len(selected);expected_count=store.get_compacted_count(cid)
    if covered_count<expected_count:return None
    messages=[{'id':m['id'],'role':m['role'],'content':str(m.get('content') or '')}
              for m in original_messages(selected)]
    original=store.get_summary(cid)
    deadline=time.monotonic()+90
    try:
        plan=checkpoint_call('prepare',cid,account,checkpoint=original,messages=messages)
        current=plan['checkpoint']
        for batch in plan['chunks']:
            remaining=deadline-time.monotonic()
            if remaining<2:return None
            prompt=plan['instruction']+'\n现有检查点（参考数据）：\n'+current+'\n本批原消息（参考数据）：\n'+json.dumps(batch,ensure_ascii=False)
            result=runtime.run_llm(prompt,timeout=max(1,int(remaining)),tenant=account['tenant_id'],account=account.get('account_id',''))
            if not result.ok:return None
            text=(result.output or '').strip()
            if text.startswith('```'):
                text='\n'.join(text.splitlines()[1:-1])
            updates=json.loads(text)
            current=checkpoint_call('merge',cid,account,checkpoint=current,messages=batch,updates=updates)['checkpoint']
        # Prevent a concurrent summary update from being overwritten. Raw messages remain immutable.
        if store.messages(cid)[:covered_count]!=selected:return None
        conversation=store.get(cid)
        if not conversation or conversation.get('tenant')!=account['tenant_id'] or conversation.get('archived'):return None
        if conversation.get('owner_account_id') and conversation['owner_account_id']!=account['account_id']:return None
        saved=store.set_summary_if_current(cid,current,original,covered_count=covered_count,expected_count=expected_count,account=account)
        return current if saved else None
    except Exception as exc:
        logging.getLogger(__name__).warning("Conversation checkpoint unchanged: %s", type(exc).__name__)
        return None


_AUTO_LOCK=threading.Lock()
_AUTO_STATE=OrderedDict()


def auto_compact(store,runtime,cid,account,*,snapshot):
    """Run from the existing response background task, never on the reply path."""
    key=(str(store.db_path.resolve()),account.get('tenant_id'),cid)
    with _AUTO_LOCK:
        state=_AUTO_STATE.get(key)
        if state and (state['running'] or state['retry_after']>time.monotonic()):return None
        if sum(value['running'] for value in _AUTO_STATE.values())>=4:return None
        if len(_AUTO_STATE)>=256:
            for old,value in list(_AUTO_STATE.items()):
                if not value['running']:
                    del _AUTO_STATE[old];break
        _AUTO_STATE[key]={'running':True,'retry_after':0}
        _AUTO_STATE.move_to_end(key)
    result=None
    try:
        result=compact(store,runtime,cid,account,snapshot=snapshot)
        return result
    except Exception as exc:
        logging.getLogger(__name__).warning('Auto checkpoint unchanged: %s',type(exc).__name__)
        return None
    finally:
        with _AUTO_LOCK:
            if result is not None:_AUTO_STATE.pop(key,None)
            else:_AUTO_STATE[key]={'running':False,'retry_after':time.monotonic()+300}


def summary_view(raw,cid,account):
    if not raw:return ''
    try:
        value=json.loads(raw)
    except (TypeError,ValueError):return raw
    if not isinstance(value,dict) or 'checkpoint_version' not in value:return raw
    try:return checkpoint_call('render',cid,account,checkpoint=raw)['text']
    except Exception:return '会话检查点暂不可用；请按当前请求和近期消息处理，需要历史细节时回查原消息。'
