"""Trusted foreground intake of persisted native replies; no scheduler or model."""
from dataclasses import dataclass
from datetime import datetime
import json
import re
import uuid

from .native_sdk_sessions import NativeSessionService


@dataclass(frozen=True)
class _CaptureBoundary:
    account: str
    tenant: str
    conversation: str
    project: str | None
    activation: str
    generation: int
    operation_receipts: bool = False


class NativeMemoryCapture:
    def __init__(self, *, documents, account_for, conversation_for, project_allowed, config_for,
                 on_activity=None):
        self._documents = documents
        self._account_for = account_for
        self._conversation_for = conversation_for
        self._project_allowed = project_allowed
        self._config_for = config_for
        self._on_activity = on_activity

    def _current(self, account_id, tenant, cid, project=None, *, frozen=False):
        account = self._account_for(account_id)
        conv = self._conversation_for(cid)
        if not isinstance(account, dict) or not isinstance(conv, dict):
            return None
        if account.get('account_id') != account_id or account.get('tenant_id') != tenant:
            return None
        if conv.get('tenant') != tenant or conv.get('owner_account_id') != account_id:
            return None
        pid = conv.get('project')
        if frozen and pid != project:
            return None
        if pid is not None and not self._project_allowed(account, pid):
            return None
        return account, pid

    def _enabled(self, account):
        config = self._config_for(account)
        return (isinstance(config, dict) and config.get('memory_enabled') is True
                and config.get('memory_auto_capture') is True)

    def begin(self, account, conversation_id):
        current = self._current(account.get('account_id'), account.get('tenant_id'), conversation_id)
        if current is None:
            return None
        actor, project = current
        if self._on_activity is not None:
            self._on_activity(actor['tenant_id'], actor['account_id'])
        self._documents('touch_capture', {}, actor, write=True)
        if not self._enabled(actor):
            return None
        status = self._documents('native_capture_status', {}, actor, write=False)
        if not isinstance(status, dict) or status.get('enabled') is not True:
            return None
        generation = status.get('generation')
        if type(generation) is not int or generation < 0 or status.get('processing_version') != 'native-personal-v1':
            return None
        boundary = status.get('boundary')
        if not isinstance(boundary, dict) or boundary.get('generation') != generation:
            boundary = self._documents('activate_native_capture', {'activation_id': uuid.uuid4().hex}, actor, write=True)
        if (not isinstance(boundary, dict) or type(boundary.get('generation')) is not int
                or boundary['generation'] != generation or not isinstance(boundary.get('activation_id'), str)
                or not boundary['activation_id'].strip()):
            return None
        return _CaptureBoundary(actor['account_id'], actor['tenant_id'], conversation_id,
                                project, boundary['activation_id'], generation,
                                project is not None and type(status.get('operation_receipts_schema')) is int
                                and status['operation_receipts_schema'] == 1)

    def complete(self, boundary, *, user_msg, reply, output, status, cancel_event=None, operation_receipts=None):
        rejected = {'accepted': False, 'reason': 'ineligible'}
        if (type(boundary) is not _CaptureBoundary or status != 'ok'
                or (cancel_event is not None and cancel_event.is_set())
                or not isinstance(output, dict) or output.get('terminal_complete') is not True
                or output.get('trial') is not False):
            return rejected
        current = self._current(boundary.account, boundary.tenant, boundary.conversation,
                                boundary.project, frozen=True)
        if current is None or not self._enabled(current[0]):
            return rejected
        source = output.get('native_source')
        if not isinstance(source, dict) or source.get('completed') is not True:
            return rejected
        turn = source.get('turn')
        if (type(turn) is not int or not 0 <= turn <= 2**53-1
                or source.get('session_id') != NativeSessionService.session_id(
                    boundary.tenant, boundary.account, boundary.conversation)):
            return rejected
        seq = source.get('event_range')
        if seq is not None and not (isinstance(seq, dict) and set(seq) == {'first_seq', 'last_seq'}
                and type(seq['first_seq']) is int and type(seq['last_seq']) is int
                and 0 <= seq['first_seq'] <= seq['last_seq']):
            return rejected
        if (not isinstance(reply, dict) or reply.get('role') != 'assistant'
                or reply.get('conversation_id') != boundary.conversation):
            return rejected
        for value in (reply.get('id'), reply.get('content'), user_msg, output.get('run_id')):
            if not isinstance(value, str) or not value.strip():
                return rejected
        try:
            metadata = json.loads(reply['meta']) if isinstance(reply.get('meta'), str) else reply.get('meta')
            if (not isinstance(metadata, dict) or metadata.get('run_id') != output['run_id']
                    or metadata.get('native_source') != source):
                return rejected
            completed = datetime.fromisoformat(reply['created_at'])
            if completed.tzinfo is None or completed.utcoffset() is None:
                return rejected
            event = dict(activation_id=boundary.activation, processing_version='native-personal-v1',
                conversation_id=boundary.conversation, project_id=boundary.project,
                native_run_id=output['run_id'], native_turn_id=str(turn), event_range=seq,
                answer_receipt_id=reply['id'], generation=boundary.generation,
                completed_at=completed.timestamp(), user_msg=user_msg, assistant_msg=reply['content'])
            if boundary.operation_receipts and operation_receipts:
                if not isinstance(operation_receipts,list) or len(operation_receipts)>8:return rejected
                rows, seen = [], set()
                for row in operation_receipts:
                    if (not isinstance(row,dict) or set(row)!={'provider_id','tool_name','receipt_sha256','label'}
                            or not all(isinstance(v,str) and v.strip() for v in row.values())
                            or any(len(row[k])>128 for k in ('provider_id','tool_name'))
                            or len(row['label'])>80
                            or not re.fullmatch('[0-9a-f]{64}',row['receipt_sha256'])):return rejected
                    key = tuple(row[k] for k in ('provider_id','tool_name','receipt_sha256'))
                    if key not in seen:rows.append(dict(row)); seen.add(key)
                if rows:event['operation_receipts'] = rows
            # Include the provider's persisted observation envelope in the same byte ceiling.
            persisted = dict(event, source='chat', observation_context={
                'run_id': output['run_id'], 'conversation_id': boundary.conversation})
            if len(json.dumps(persisted, ensure_ascii=False).encode('utf-8')) > 64000:
                # Optional workflow evidence cannot evict an otherwise eligible turn.
                event.pop('operation_receipts',None)
                persisted.pop('operation_receipts',None)
                if len(json.dumps(persisted, ensure_ascii=False).encode('utf-8')) > 64000:
                    return {'accepted': False, 'reason': 'oversize'}
        except (KeyError, TypeError, ValueError, OverflowError):
            return rejected
        if cancel_event is not None and cancel_event.is_set():
            return rejected
        return self._documents('enqueue_native_capture', event, current[0], write=True,
                               cancel_event=cancel_event)
