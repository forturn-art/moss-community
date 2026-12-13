"""Durable host-only subscriptions to declared, currently authorized status tools.

Register only after a real user-confirmed callback succeeds. This service never
invokes the preparation/confirmation/start operation and never runs a model.
"""
from __future__ import annotations
import copy
import hashlib
import json
import logging
import re
import threading
import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

_ID=re.compile(r'[A-Za-z0-9_.:-]{1,128}\Z')
_PATH=re.compile(r'[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*){0,5}\Z')
_SUMMARY_LIMIT = 4000
_LOG=logging.getLogger(__name__)
_LABELS={'rows':'已读取行数','hit':'命中','pending':'待核','findings':'疑点'}
_TEMPORARY_MOUNT_STATES = {'plugin_loading', 'plugin_stopping', 'plugin_failed',
    'worker_unavailable', 'provider_dependency_unavailable', 'plugin_not_ready', 'plugin_state_unknown'}
_PROGRESS_QUESTION=re.compile(r'(?:请|帮我|请帮我)?(?:看一?下|查一?下|查询|查看|查|问一下)?'
    r'(?:现在|目前|当前)?(?:运行|检查|扫描|任务)?(?:什么进度|进度(?:怎样|怎么样|如何|到哪(?:一步)?|是什么)?|到哪一步)(?:了|啦|呢|了吗)?[？?。！!]*')
_DELIVERY_QUESTION = re.compile(
    r'(?:(?:这次|刚才|本次)?(?:[A-Za-z]方案|方案[A-Za-z]?|任务|运行|扫描|检查)'
    r'(?:已经|都)?(?:走完|跑完|完成|结束)(?:了|后)?[，, ]*)?'
    r'(?:请问)?(?:我|你|系统|会话)?(?:为什么|为啥|怎么)?(?:你|我|系统|会话)?'
    r'(?:(?:没(?:有)?|不|是否|有没有)(?:主动|自动|及时)?(?:给我|向我)?'
    r'(?:显示|展示|发送|发|收到|看到|推送|汇报|告诉我)(?:过|了)?(?:运行|完成|检查)?(?:结果|回执|通知)'
    r'|(?:之前|此前|刚才)?(?:主动|自动)(?:给我|向我)?(?:发送|发|推送)(?:过|了)'
    r'(?:这次|本次)?(?:运行|任务)?的?(?:完成)?(?:通知|回执|结果)'
    r'|(?:完成通知|回执|结果通知)(?:发过|发送|发)(?:了)?吗)'
    r'(?:吗|呢)?[？?。！!，, ]*(?:还(?:得|要|需要)我追问(?:进度)?才(?:知道|看到)[？?。！!]*)?')
_DELIVERY_FIELDS = re.compile(
    r'(?:同时|另外|并)?(?:请)?(?:给我|帮我)?(?:核对|说明|列出|告诉我|给出)(?:一下)?'
    r'(?:回执(?:写入(?:本聊天|本对话)的)?)?'
    r'(?:(?:北京时间|发送时间|写入时间|运行编号|读取行数|命中数|待核数)[、和与，, ]*)+[？?。！!]*')


def progress_question(text):
    return isinstance(text,str) and len(text)<=40 and bool(_PROGRESS_QUESTION.fullmatch(text.strip()))


def delivery_question(text):
    """Answer delivery and its own recorded fields. Leave all other requests intact."""
    if not isinstance(text, str) or len(text) > 140:
        return False
    question = text.strip()
    match = _DELIVERY_QUESTION.match(question)
    if not match:
        return False
    remainder = question[match.end():].strip()
    return not remainder or bool(_DELIVERY_FIELDS.fullmatch(remainder))


def _count_text(counts):
    return ''.join(f'{_LABELS[key]} {count:,}。' for key, count in counts.items()
                   if key in _LABELS and type(count) is int)


def progress_text(receipt):
    parts=[f"截至 {receipt['observed_at']}，运行 {receipt['run_id']} 的回执为“{receipt['label']}”。",
           _count_text(receipt['counts'])]
    if receipt.get('live_unavailable'):
        parts.append('实时进度暂时无法查询。')
    if receipt['source']!='completion_notice':
        parts.append('完成后会在本对话通知。')
    return ''.join(parts)


def delivery_text(receipt):
    if not receipt:
        return '目前没有查到可核实的发送记录，暂时无法确认结果通知是否发出。'
    if receipt['source'] != 'completion_notice':
        return progress_text(receipt)
    sent_at = datetime.fromisoformat(receipt['observed_at']).astimezone(ZoneInfo('Asia/Shanghai'))
    return (f"系统于 {sent_at:%Y-%m-%d %H:%M:%S}（北京时间）将最近一次运行 "
            f"{receipt['run_id']} 的结果自动写入本对话。运行状态为“{receipt['label']}”。"
            + _count_text(receipt['counts'])
            + '这条发送记录无法确认你当时的页面是否显示了结果。')


def _continuation(status, contract):
    spec = status.get('completion_continuation')
    if spec is None:
        return None
    terminal = {state for states in contract['states'].values() for state in states}
    if (not isinstance(spec, dict) or set(spec) not in ({'action', 'states'}, {'action','states','blocked_field'})
            or ('blocked_field' in spec and (not isinstance(spec['blocked_field'],str) or not _PATH.fullmatch(spec['blocked_field'])))
            or not isinstance(spec['action'], str) or not _PATH.fullmatch(spec['action'])
            or '.' in spec['action'] or spec['action'] == status.get('action')
            or not isinstance(spec['states'], list) or not 1 <= len(spec['states']) <= 8
            or any(not isinstance(s, str) or not _ID.fullmatch(s) or s in terminal for s in spec['states'])
            or len(set(spec['states'])) != len(spec['states'])):
        raise ValueError('completion_continuation_invalid')
    return copy.deepcopy(spec)


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def _path(body, path):
    value=body
    for key in path.split('.'):
        if not isinstance(value,dict) or key not in value:return None
        value=value[key]
    return value


def declared_contract(item):
    raw=item.get('completion_watch')
    if raw is None:return None
    if not isinstance(raw,dict) or set(raw)-{'status_tool','id_field','state_field','states','identity_fields','counters','success_summary_field','success_file_field'}:
        raise ValueError('completion_contract_invalid')
    value=copy.deepcopy(raw)
    value.setdefault('state_field','state');value.setdefault('identity_fields',[]);value.setdefault('counters',{})
    if (not all(isinstance(value.get(k),str) and _PATH.fullmatch(value[k]) and '.' not in value[k] for k in ('status_tool','id_field'))
            or not isinstance(value['state_field'],str) or not _PATH.fullmatch(value['state_field'])):
        raise ValueError('completion_contract_invalid')
    for key in ('success_summary_field', 'success_file_field'):
        if key in value and (not isinstance(value[key], str) or not _PATH.fullmatch(value[key])):
            raise ValueError('completion_contract_invalid')
    states=value.get('states')
    if not isinstance(states,dict) or set(states)!={'success','failure','stopped'}:
        raise ValueError('completion_contract_invalid')
    seen=set()
    for names in states.values():
        if not isinstance(names,list) or not 1<=len(names)<=12:
            raise ValueError('completion_contract_invalid')
        for name in names:
            if not isinstance(name,str) or not _ID.fullmatch(name) or name in seen:
                raise ValueError('completion_contract_invalid')
            seen.add(name)
    fields=value['identity_fields'];counters=value['counters']
    if (not isinstance(fields,list) or len(fields)>8
            or any(not isinstance(k,str) or not _PATH.fullmatch(k) for k in fields) or len(set(fields))!=len(fields)
            or not isinstance(counters,dict) or set(counters)-set(_LABELS)
            or any(not isinstance(v,str) or not _PATH.fullmatch(v) for v in counters.values())):
        raise ValueError('completion_contract_invalid')
    return value


def _success_summary(body, contract):
    field = contract.get("success_summary_field")
    summary = _path(body, field) if field else None
    if (not isinstance(summary, str) or not 0 < len(summary) <= _SUMMARY_LIMIT
            or any(not char.isprintable() and char != "\n" for char in summary)):
        return ""
    summary = "\n".join(line.strip() for line in summary.strip().split("\n"))
    summary = re.sub(r"([\\`*_{}\[\]<>|~])", r"\\\1", summary)
    return re.sub(r"(?m)^(#|[+=-]|[0-9]{1,9}[.)])(?=\s|$)", lambda match:
                  match[1][:-1] + "\\" + match[1][-1], summary)


def _result_file(body, contract, run_id):
    field = contract.get('success_file_field')
    value = _path(body, field) if field else None
    if not isinstance(value, dict) or set(value) != {'object_id','file_ref','name','content_sha256'}:
        return None
    fid, name, digest = value['file_ref'], value['name'], value['content_sha256']
    if (value['object_id'] != run_id or not isinstance(fid, str)
            or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', fid)
            or not isinstance(name, str) or not 0 < len(name) <= 255 or not name.isprintable()
            or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)):
        return None
    return value


def _verify_result_file(lookup, account, file):
    fid = file['file_ref']
    owner = lookup({'action':'get_file','file_id':fid}, account)
    if (owner.get('id') != fid or owner.get('tenant') != account['tenant_id']
            or owner.get('owner_account_id') != account['account_id']
            or owner.get('source') != 'public_service:library_assets'):
        return False
    info = lookup({'action':'file','request':{'action':'describe','file_ref':fid}}, account)
    return (info.get('file_ref') == fid and info.get('name') == file['name']
            and info.get('sha256') == file['content_sha256'] and info.get('lifecycle') == 'saved'
            and type(info.get('total_bytes')) is int and info['total_bytes'] > 0)


class PluginCompletionNotices:
    def __init__(self, store, *, resolve, call_status, binding=None, validate_arguments=None,
                 select_declaration=None, clock=time.time, call_timeout=5, lifetime=86400,
                 call_continuation=None, resolve_receipt=None, blocked_after=60, verify_result_file=None):
        self.store=store;self.resolve=resolve;self.call_status=call_status;self.clock=clock
        if binding is None or validate_arguments is None or select_declaration is None:
            from ..plugin_dialogue import _binding,_readonly_arguments,selected_declaration
            binding=binding or _binding;validate_arguments=validate_arguments or _readonly_arguments
            select_declaration=select_declaration or selected_declaration
        self.binding=binding;self.validate_arguments=validate_arguments;self.select_declaration=select_declaration
        self.call_timeout=call_timeout;self.lifetime=lifetime
        self.call_continuation=call_continuation;self.resolve_receipt=resolve_receipt
        self.verify_result_file=verify_result_file
        self.blocked_after=blocked_after
        self._stop=threading.Event();self._thread=None;self._lock=threading.Lock();self._inflight={}
        self._settling={}
        self.store._completion_schema()

    def _authority(self, tenant, account_id, cid, tool_name, arguments, *, resolved=None):
        if resolved is None:
            conv=self.store.get(cid)
            if not conv or (conv['tenant'],conv['owner_account_id'])!=(tenant,account_id):
                raise PermissionError('completion_confirmation_not_owned')
            live=self.resolve(account_id,tenant,cid)
        else:
            live=resolved
        if not live or (live['account'].get('tenant_id'),live['account'].get('account_id'))!=(tenant,account_id):
            raise PermissionError('completion_account_revoked')
        chosen=self.select_declaration(live['tools'].get(tool_name),arguments)
        if not chosen:
            raise PermissionError('completion_tool_unavailable')
        row,item=chosen
        if (row.get('account',{}).get('tenant_id'),row.get('account',{}).get('account_id'))!=(tenant,account_id):
            raise PermissionError('completion_account_revoked')
        return live,row,item

    def register(self, *, account, conversation_id, confirmation_message_id, tool_name,
                 tool_arguments, receipt, plugin_id=None, asset_id=None, binding=None):
        tenant,aid=account['tenant_id'],account['account_id']
        live,row,item=self._authority(tenant,aid,conversation_id,tool_name,tool_arguments)
        contract=declared_contract(item)
        if contract is None:return None
        mount_binding=self.binding(row)
        if ((plugin_id is not None and plugin_id!=row['plugin']) or
                (asset_id is not None and asset_id!=row.get('asset_id')) or
                (binding is not None and binding!=mount_binding)):
            raise PermissionError('completion_authority_changed')
        if not isinstance(receipt,dict):raise ValueError('completion_receipt_invalid')
        run_id=receipt.get(contract['id_field'])
        if not isinstance(run_id,str) or not _ID.fullmatch(run_id):
            raise ValueError('completion_receipt_invalid')
        identities={field:_path(receipt,field) for field in contract['identity_fields']}
        if any(not isinstance(v,str) or not _ID.fullmatch(v) for v in identities.values()):
            raise ValueError('completion_identity_required')
        status_args={contract['id_field']:run_id}
        _,status_row,status=self._authority(tenant,aid,conversation_id,contract['status_tool'],status_args,resolved=live)
        if (status.get('read_only') is not True or any(status.get(k) for k in ('confirmation_action','confirmation_provider','confirmation_kind','cancellation_action'))
                or status_row['plugin']!=row['plugin'] or self.binding(status_row)!=mount_binding
                or not self.validate_arguments(status,status_args)):
            raise ValueError('completion_status_contract_invalid')
        frozen={'tool_name':tool_name,'route_arguments':{k:v for k,v in tool_arguments.items() if k in ('source','operation')},
            'tool_digest':_digest(item),'status_digest':_digest(status),'contract':contract,
            'mount_binding':mount_binding,'identities':identities,'asset_id':row.get('asset_id')}
        continuation=_continuation(status,contract)
        if continuation:
            frozen['continuation']=continuation
        now=self.clock()
        return self.store.completion_register({'watch_id':uuid.uuid4().hex,'conversation_id':conversation_id,
            'tenant':tenant,'account_id':aid,'plugin_id':row['plugin'],'run_id':run_id,
            'confirmation_message_id':confirmation_message_id,'binding_json':json.dumps(frozen,ensure_ascii=False),
            'next_poll':now,'expires_at':now+self.lifetime})

    def _current(self,watch,frozen,*,resolved=None):
        contract=frozen['contract'];cid=watch['conversation_id']
        live,row,item=self._authority(watch['tenant'],watch['account_id'],cid,frozen['tool_name'],frozen['route_arguments'],resolved=resolved)
        args={contract['id_field']:watch['run_id']}
        _,status_row,status=self._authority(watch['tenant'],watch['account_id'],cid,contract['status_tool'],args,resolved=live)
        if (row['plugin']!=watch['plugin_id'] or status_row['plugin']!=watch['plugin_id']
                or row.get('asset_id')!=frozen['asset_id'] or self.binding(row)!=frozen['mount_binding']
                or self.binding(status_row)!=frozen['mount_binding'] or _digest(item)!=frozen['tool_digest']
                or _digest(status)!=frozen['status_digest'] or status.get('read_only') is not True
                or any(status.get(k) for k in ('confirmation_action','confirmation_provider','confirmation_kind','cancellation_action')) or not self.validate_arguments(status,args)):
            raise PermissionError('completion_authority_changed')
        return live['account'],args

    def _receipt_authorized(self, watch, frozen):
        if self.resolve_receipt is None:
            return False
        live = self.resolve_receipt(watch)
        if live is None:
            return False
        self._current(watch, frozen, resolved=live)
        return True

    def _terminal_read_allowed(self, watch, frozen, live):
        # A previously delivered message is already part of this user's history.
        # Reading it can survive an upgrade; it never authorizes a new callback.
        if not live:
            return False
        contract=frozen['contract']
        args={contract['id_field']:watch['run_id']}
        _,row,item=self._authority(watch['tenant'],watch['account_id'],watch['conversation_id'],
            contract['status_tool'],args,resolved=live)
        return (row['plugin']==watch['plugin_id'] and row.get('asset_id')==frozen['asset_id']
                and item.get('read_only') is True and not any(item.get(k) for k in
                    ('confirmation_action','confirmation_provider','confirmation_kind','cancellation_action'))
                and self.validate_arguments(item,args))

    def latest_progress(self, *, account, conversation_id, source):
        if not isinstance(source, dict) or source.get('conversation_ref') != conversation_id:
            return None
        candidate = self.store.completion_progress_candidate(conversation_id, account,
            plugin_id=source.get('provider'), work_id=source.get('work_id'),
            platform_project_id=source.get('platform_project_id'), now=self.clock())
        if candidate:
            watch, receipt = candidate
            frozen = json.loads(watch['binding_json'])
            unavailable=False
            try:
                self._current(watch, frozen)
            except (PermissionError, ValueError, RuntimeError):
                try:
                    if receipt['source']=='completion_notice':
                        live=self.resolve(watch['account_id'],watch['tenant'],conversation_id)
                        try:
                            current_read=self._terminal_read_allowed(watch,frozen,live)
                        except PermissionError:
                            current_read=False
                        if not current_read:
                            offline=self.resolve_receipt(watch) if self.resolve_receipt else None
                            if not self._terminal_read_allowed(watch,frozen,offline):return None
                            unavailable=True
                    else:
                        if not self._receipt_authorized(watch, frozen):return None
                        unavailable=True
                except (PermissionError, ValueError, RuntimeError):
                    return None
            latest=self.store.completion_progress_candidate(conversation_id,account,
                plugin_id=source.get('provider'),work_id=source.get('work_id'),
                platform_project_id=source.get('platform_project_id'),now=self.clock())
            if latest and latest[0]['watch_id']==watch['watch_id']:
                return {**latest[1], 'live_unavailable':unavailable}

    def _call(self, watch, frozen, account, args):
        wid=watch['watch_id']
        with self._lock:
            previous=self._inflight.get(wid)
            if previous and previous[0].is_alive():raise TimeoutError('status_timeout')
            self._inflight={k:v for k,v in self._inflight.items() if v[0].is_alive()}
            if len(self._inflight)>=4:raise TimeoutError('status_capacity')
            done=threading.Event();cancel=threading.Event();box={}
            def invoke():
                try:box['result']=self.call_status(frozen['contract']['status_tool'],args,account,watch['conversation_id'],cancel)
                except Exception as exc:box['error']=type(exc).__name__
                finally:done.set()
            thread=threading.Thread(target=invoke,daemon=True,name='plugin-status-'+wid[:8])
            self._inflight[wid]=(thread,cancel);thread.start()
        if not done.wait(self.call_timeout):
            cancel.set();raise TimeoutError('status_timeout')
        if self._stop.is_set():raise TimeoutError('status_cancelled')
        if 'error' in box:raise ValueError('status_unavailable')
        reply=box.get('result')
        if not isinstance(reply,dict) or reply.get('ok') is not True or not isinstance(reply.get('result'),dict):
            raise ValueError('status_unavailable')
        return reply['result']

    def _record(self, watch, frozen, body, lease_until, *, completed_step=False):
        contract=frozen['contract']
        account, _ = self._current(watch,frozen)
        if (not isinstance(body,dict) or body.get(contract['id_field'])!=watch['run_id']
                or any(_path(body,k)!=v for k,v in frozen['identities'].items())):
            raise PermissionError('completion_object_changed')
        state=_path(body,contract['state_field'])
        if not isinstance(state,str) or not _ID.fullmatch(state):
            raise ValueError('status_invalid')
        category=next((k for k,values in contract['states'].items() if state in values),None)
        counts={}
        for key,path in contract['counters'].items():
            count=_path(body,path)
            if type(count) is int and 0<=count<2**63 and (category or key=='rows'):
                counts[key]=count
        now=self.clock()
        wid=watch['watch_id']
        if category is None:
            progress={'state':state,'counts':counts}
            continuation=frozen.get('continuation')
            if continuation and state in continuation['states']:
                if completed_step:
                    # The provider may be writing a large set locally or waiting for a dependency.
                    unavailable='blocked_field' in continuation and bool(_path(body,continuation['blocked_field']))
                    self.store.completion_retry(wid, state='retrying' if unavailable else 'pending',
                        next_poll=now+(30 if unavailable else 5), error='continuation_pending' if unavailable else '',
                        observed_at=now,lease_until=lease_until,blocked_after=self.blocked_after if unavailable else None)
                else:
                    if watch['last_error']!='continuation_pending' and not self.store.completion_checkpoint(
                            wid,observed_at=now,lease_until=lease_until,checkpoint=progress):
                        return
                    self._continue(watch,frozen,lease_until)
                return
            self.store.completion_retry(wid,state='pending',next_poll=now+5,error='',
                observed_at=now,lease_until=lease_until,checkpoint=progress)
            return
        label={'success':'已完成','failure':'失败','stopped':'已停止'}[category]
        text=f"任务 {watch['run_id']} {label}。"
        for key,count in counts.items():
            text+=f" {_LABELS[key]} {count}。"
        if 'hit' in counts or 'pending' in counts:
            text+='各类分别统计，待核或未覆盖不代表已确认违规或合格。'
        if category == 'success':
            summary = _success_summary(body, contract)
            if summary:
                text += '\n\n' + summary
            file = _result_file(body, contract, watch['run_id'])
            if file and self.verify_result_file:
                verified = self.verify_result_file(account, file)
                self._current(watch, frozen)
                if verified:
                    text += f"\n\n[打开或下载结果文件](?file={file['file_ref']})"
        meta={'plugin_completion':{'plugin_id':watch['plugin_id'],'run_id':watch['run_id'],
            'confirmation_message_id':watch['confirmation_message_id'],'state':state,'outcome':category,'counts':counts}}
        self.store.completion_deliver(wid,text,meta,observed_at=now,lease_until=lease_until)

    def _defer(self,watch,frozen,lease_until,exc):
        now=self.clock()
        temporary=False
        if isinstance(exc,PermissionError):
            reason={'completion_account_revoked':'account_revoked','completion_tool_unavailable':'tool_unavailable',
                'completion_confirmation_not_owned':'owner_changed','completion_object_changed':'object_changed'}.get(str(exc),'authority_changed')
            state='suspended';delay=30
            if reason=='tool_unavailable':
                try:temporary=self._receipt_authorized(watch,frozen)
                except (ValueError,PermissionError,RuntimeError):pass
        else:
            state='retrying'
            reason=str(exc) if isinstance(exc,TimeoutError) else 'status_unavailable'
            delay=30 if isinstance(exc,TimeoutError) else min(60,5*2**min(watch['attempts'],4))
            try:
                self._current(watch,frozen)
                temporary=True
            except (ValueError,PermissionError,RuntimeError):pass
        self.store.completion_retry(watch['watch_id'],state=state,next_poll=now+delay,error=reason,
            observed_at=now,lease_until=lease_until,blocked_after=self.blocked_after if temporary else None)

    def _continue(self,watch,frozen,lease_until):
        """Only a genuine confirmed watch can schedule its frozen, idempotent finalizer."""
        wid=watch['watch_id']
        def run(cancel):
            try:
                account,args=self._current(watch,frozen)
                reply=self.call_continuation(frozen['continuation']['action'],args,account,watch['conversation_id'],cancel,
                    plugin_id=watch['plugin_id'],status_tool=frozen['contract']['status_tool'],
                    mount_binding=frozen['mount_binding'],status_digest=frozen['status_digest'])
                if cancel.is_set():
                    raise TimeoutError('status_cancelled')
                if not isinstance(reply,dict) or reply.get('ok') is not True:
                    raise ValueError('continuation_unavailable')
                self._record(watch,frozen,reply.get('result'),lease_until,completed_step=True)
            except Exception as exc:
                self._defer(watch,frozen,lease_until,exc)
            finally:
                with self._lock:self._settling.pop(wid,None)
        with self._lock:
            if self._stop.is_set():
                raise TimeoutError('status_cancelled')
            if wid in self._settling or len(self._settling)>=4:
                raise TimeoutError('status_capacity')
            if self.call_continuation is None:
                raise ValueError('completion_continuation_unavailable')
            cancel=threading.Event()
            thread=threading.Thread(target=run,args=(cancel,),daemon=True,name='plugin-completion-'+wid[:8])
            self._settling[wid]=(thread,cancel)
            try:thread.start()
            except RuntimeError:
                self._settling.pop(wid,None)
                raise

    def tick(self, limit=20):
        for watch in self.store.completion_due(self.clock(),limit):
            now=self.clock()
            wid=watch['watch_id'];frozen=json.loads(watch['binding_json'])
            lease_until=now+max(180 if frozen.get('continuation') else 60,self.call_timeout+10)
            if not self.store.completion_claim(wid,now,lease_until):continue
            if watch['expires_at']<=now:
                self.store.completion_retry(wid,state='expired',next_poll=now,error='watch_expired',
                    observed_at=now,lease_until=lease_until)
                continue
            try:
                account,args=self._current(watch,frozen)
                self._record(watch,frozen,self._call(watch,frozen,account,args),lease_until)
            except Exception as exc:
                self._defer(watch,frozen,lease_until,exc)

    def start(self):
        if self._thread and self._thread.is_alive():return
        self._stop.clear()
        def run():
            while not self._stop.is_set():
                try:self.tick()
                except Exception as exc:
                    _LOG.warning('Plugin completion poll deferred: %s',type(exc).__name__)  # durable queue retained
                self._stop.wait(2)
        self._thread=threading.Thread(target=run,daemon=True,name='plugin-completion-notices');self._thread.start()

    def close(self):
        self._stop.set()
        with self._lock:
            for _,cancel in (*self._inflight.values(), *self._settling.values()):cancel.set()
        if self._thread:self._thread.join(timeout=1)


def create_host_adapter(store, *, account_context, get_chat_assets, plugin_ready,
                        dialogue_tools_for, hosting_call, principal_from):
    """Reuse the existing live mount and read-tool dispatcher, with no second ACL."""
    from ..plugin_dialogue import _binding,declared,with_system_dialogue_rows,invoke,selected_declaration
    def resolve(aid,tenant,cid):
        account=account_context(aid)
        if not account or account.get('tenant_id')!=tenant:return None
        visible={t['function']['name'] for t in dialogue_tools_for(account,cid)}
        rows=with_system_dialogue_rows(get_chat_assets(account),account,plugin_ready)
        return {'account':account,'tools':{n:v for n,v in declared(rows,plugin_ready).items() if n in visible}}
    def call_status(name,args,account,cid,cancel):
        # Resolve fresh rows again and call the plugin-only dispatcher: no
        # same-named built-in tool fallback can execute here.
        current=account_context(account['account_id'])
        if not current or current.get('tenant_id')!=account.get('tenant_id'):
            return {'ok':False,'error':'completion_account_revoked'}
        visible={t['function']['name'] for t in dialogue_tools_for(current,cid)}
        if name not in visible:return {'ok':False,'error':'completion_tool_unavailable'}
        rows=with_system_dialogue_rows(get_chat_assets(current),current,plugin_ready)
        return invoke(name,args,rows,plugin_ready,hosting_call,principal_from,store,cid,cancel_event=cancel)
    def call_continuation(action,args,account,cid,cancel,*,plugin_id,status_tool,mount_binding,status_digest):
        from dsh_plugin_runtime.call_source import _dialogue_source_scope
        from ..hosting import get_host
        live=resolve(account['account_id'],account['tenant_id'],cid)
        selected=selected_declaration(live['tools'].get(status_tool),args) if live else None
        if not selected:
            raise PermissionError('completion_tool_unavailable')
        row,item=selected
        if (row['plugin']!=plugin_id or _binding(row)!=mount_binding or _digest(item)!=status_digest
                or item.get('completion_continuation',{}).get('action')!=action):
            raise PermissionError('completion_authority_changed')
        metadata=get_host().manifests[plugin_id].metadata
        tools=metadata.get('hosting',{}).get('dialogue_tools',[])
        exposed={decl.get(k) for tool in tools for decl in [tool,*tool.get('confirmation_variants',[])]
                 for k in ('action','confirmation_action','cancellation_action')}
        if action not in metadata.get('actions',[]) or action in exposed:
            raise PermissionError('completion_authority_changed')
        principal=principal_from(live['account'])
        with _dialogue_source_scope(principal,cid):
            return hosting_call(plugin_id,'invoke',{'action':action,**args},principal,row['spec'].config,cancel_event=cancel)

    def resolve_receipt(watch):
        # Recover disclosure authority from the current personal mount and manifest.
        # These rows are used solely to compare a stored receipt and cannot dispatch a call.
        from ..hosting import get_host
        from ..dialogue_profiles import binding_matches_profile,declared_profile
        aid,tenant,cid,provider=(watch[k] for k in ('account_id','tenant','conversation_id','plugin_id'))
        account=account_context(aid)
        conv=store.get(cid)
        if not account or (account.get('account_id'),account.get('tenant_id'))!=(aid,tenant) or not conv:
            return None
        binding=conv.get('professional_profile') or {}
        if ((conv.get('owner_account_id'),conv.get('tenant'))!=(aid,tenant)
                or binding.get('provider')!=provider or conv.get('project')!=binding.get('platform_project_id')):
            return None
        host=get_host()
        manifest=host.manifests.get(provider)
        if not manifest:return None
        profile=declared_profile(provider,manifest.metadata,host.manifests)
        if not binding_matches_profile(binding,profile):return None
        required=set(getattr(manifest,'required_permissions',()) or ())
        factory=getattr(host,'_factory_manifests',{}).get(provider)
        required.update(getattr(factory,'required_permissions',()) or ())
        if not required.issubset(account.get('permissions',())):return None
        rows=[row for row in get_chat_assets(account,include_unavailable=True)
              if row.get('plugin')==provider and row.get('reason_code') in _TEMPORARY_MOUNT_STATES and row.get('spec')]
        if not rows:return None
        allowed=set(binding.get('allowed_tools',())) & set(profile.get('allowed_tools',()))
        metadata_tools=declared(rows,lambda pid:pid==provider)
        return {'account':account,'tools':{name:entry for name,entry in metadata_tools.items() if name in allowed}}
    def file_lookup(payload, account):
        envelope = hosting_call('resource-library', 'query', payload, principal_from(account))
        if not isinstance(envelope, dict):
            raise RuntimeError('completion_file_verification_unavailable')
        if not envelope.get('ok'):
            code = envelope.get('error')
            if (envelope.get('status_code') in (403, 404, 410)
                    or code in ('file_not_found','file_changed','file_expired','asset_not_found','permission_denied')):
                return {}
            raise RuntimeError('completion_file_verification_unavailable')
        result = envelope.get('result')
        return result if isinstance(result, dict) else {}

    return PluginCompletionNotices(store,resolve=resolve,call_status=call_status,
        call_continuation=call_continuation,resolve_receipt=resolve_receipt,
        verify_result_file=lambda account, file: _verify_result_file(file_lookup, account, file))


def mount_lifecycle(app, get_service, *, enabled=True):
    """Install after the native lifespan wrapper so watches stop before host shutdown."""
    from contextlib import asynccontextmanager
    previous=app.router.lifespan_context
    @asynccontextmanager
    async def lifespan(application):
        async with previous(application):
            service=get_service() if enabled else None
            if service:service.start()
            try:yield
            finally:
                if service:service.close()
    app.router.lifespan_context=lifespan
