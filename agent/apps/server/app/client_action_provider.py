"""Trust boundary shared by foreground conversation and mounted browser workspaces."""
from copy import deepcopy
import json
import re
import secrets

from .native_interactions import digest
from .plugin_dialogue import _binding, _readonly_arguments


def bounded_object(value, limit):
    if not isinstance(value, dict):
        raise ValueError('invalid_client_action_payload')
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    except (TypeError, OverflowError, RecursionError, UnicodeError):
        raise ValueError('invalid_client_action_payload') from None
    if len(encoded) > limit:
        raise ValueError('client_action_payload_too_large')
    return value


def receipt_data(value):
    bounded_object(value, 24576)
    outcome = value.get('outcome')
    if outcome not in ('completed', 'unknown', 'rejected', 'unavailable'):
        raise ValueError('invalid_client_action_receipt')
    if set(value) - {'outcome', 'observation', 'reason'}:
        raise ValueError('invalid_client_action_receipt')
    if 'observation' in value and (outcome != 'completed' or not isinstance(value['observation'], dict)):
        raise ValueError('invalid_client_action_receipt')
    if 'reason' in value and (not isinstance(value['reason'],str) or len(value['reason']) > 240):
        raise ValueError('invalid_client_action_receipt')
    if value.get('reason') == 'observation_not_shared' and set(value) != {'outcome', 'reason'}:
        raise ValueError('invalid_client_action_receipt')
    return value


class ClientActionProvider:
    """Source identity and callable come from the host; neither is a model argument."""
    def __init__(self, chosen, args, *, resolve, call, principal_from, conversation_ref, cancel_event):
        row, item = chosen
        declaration = item.get('client_action')
        if (not isinstance(declaration, dict) or set(declaration) != {'handler','operation_field'}
                or declaration.get('handler') != row['plugin'] or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', row['plugin'])
                or item.get('action') != 'client_action_prepare' or item.get('read_only') is True
                or not isinstance(declaration.get('operation_field'), str) or not isinstance(args, dict)
                or set(args) != {declaration['operation_field']} or not _readonly_arguments(item, args)):
            raise ValueError('invalid_client_action_declaration_or_arguments')
        self.handler = row['plugin']
        self.operation = bounded_object(args[declaration['operation_field']], 16384)
        self.resolve, self.call, self.principal_from = resolve, call, principal_from
        self.conversation_ref, self.cancel_event = conversation_ref, cancel_event
        self.binding, self.item = _binding(row), deepcopy(item)
        self.projected_receipt = None

    def authorize(self):
        fresh = self.resolve()
        if (self.cancel_event.is_set() or not fresh or _binding(fresh[0]) != self.binding
                or fresh[1] != self.item):
            raise PermissionError('client_action_access_changed')
        return fresh[0]

    def _invoke(self, action, fields):
        from dsh_plugin_runtime.call_source import _dialogue_source_scope
        row = self.authorize()
        principal = self.principal_from(row['account'])
        with _dialogue_source_scope(principal, self.conversation_ref):
            data = self.call(self.handler, 'invoke', {'action':action, **fields}, principal,
                             row['spec'].config, cancel_event=self.cancel_event)
        self.authorize()
        if not isinstance(data, dict) or data.get('ok') is not True or not isinstance(data.get('result'), dict):
            raise ValueError('client_action_provider_rejected')
        return data['result']

    def prepare(self):
        result = self._invoke('client_action_prepare', {'operation': self.operation})
        if (type(result.get('requires_confirmation')) is not bool or not isinstance(result.get('summary'), str)
                or not 1 <= len(result['summary'].strip()) <= 1000):
            raise ValueError('invalid_client_action_preparation')
        self.operation = bounded_object(result.get('operation'), 16384)
        return {'kind':'client_action','tool_name':self.item['name'],'call_id':secrets.token_hex(16),
                'client_action':{'handler':self.handler, 'operation_digest':digest(self.operation),
                    'summary':result['summary'], 'requires_confirmation':result['requires_confirmation']}}

    def project(self, receipt):
        checked = receipt_data(receipt)
        result = receipt_data(self._invoke('client_action_result', {'operation':self.operation, 'receipt':checked}))
        if result['outcome'] != checked['outcome']:
            raise ValueError('client_action_receipt_changed')
        if checked.get('reason') == 'observation_not_shared' and result != checked:
            raise ValueError('client_action_receipt_changed')
        return {'ok':result['outcome']=='completed','result':{**result,'content_trust':'untrusted_local_observation'}}
