"""Bounded, process-local single-use actions. No supplier or persistence policy."""
from copy import deepcopy
import hashlib
import json
import secrets
import threading
import time
from .call_source import get_call_source
from dsh_plugin_sdk import exception_message_metadata


class PreparedActions:
    def __init__(self, ttl=900, capacity=256):
        self.ttl, self.capacity = ttl, capacity
        self._items = {}
        self._lock = threading.Lock()

    @staticmethod
    def _binding(principal, config):
        source = get_call_source(principal)
        if source is None or source.kind != 'dialogue' or not source.conversation_ref:
            raise PermissionError('trusted_dialogue_required')
        digest = hashlib.sha256(json.dumps(config or {}, sort_keys=True, ensure_ascii=False,
                                          allow_nan=False).encode()).hexdigest()
        return principal.tenant_id, principal.account_id, source.conversation_ref, digest

    def prepare(self, principal, config, payload, display):
        binding = self._binding(principal, config)
        if not isinstance(display, str) or not display or len(display) > 24000:
            raise ValueError('confirmation_summary_invalid')
        frozen = json.loads(json.dumps(payload, ensure_ascii=False, allow_nan=False))
        with self._lock:
            now = time.monotonic()
            self._items = {k:v for k,v in self._items.items()
                           if v['expires'] > now or v['state'] == 'executing'}
            if len(self._items) >= self.capacity:
                return {'ok':False, 'error':'待确认发送过多，请先取消或等待到期'}
            token = secrets.token_urlsafe(32)
            self._items[token] = dict(binding=binding, payload=frozen,
                                     expires=now+self.ttl, state='prepared', result=None)
        return {'ok':True,'result':{'state':'prepared','display_text':display,
                'confirmation':{'action':'confirm_send','token':token}}}

    def _lookup(self, token, principal, config):
        item = self._items.get(token) if isinstance(token,str) else None
        binding = self._binding(principal, config)
        if not item or item['binding'] != binding or item['expires'] <= time.monotonic():
            return None
        return item

    def cancel(self, token, principal, config):
        with self._lock:
            item = self._lookup(token,principal,config)
            if item is None:
                return {'ok':False,'error':'候选已失效，未执行新的发送'}
            if item['state'] != 'prepared':
                return {'ok':False,'error':'发送已开始或已结束，不能撤回；请核对供应商回执'}
            item['state'] = 'cancelled'
            return {'ok':True,'result':{'state':'cancelled'}}

    def finish(self, token, principal, config, send):
        with self._lock:
            item = self._lookup(token,principal,config)
            if item is None:
                return {'ok':False,'error':'候选已失效或服务已重启；此前发送结果可能未知，请先核对回执再重新准备'}
            if item['result'] is not None:
                return deepcopy(item['result'])
            if item['state'] != 'prepared':
                return {'ok':False,'error':'候选已取消或正在处理，未重复发送'}
            item['state'] = 'executing'
            payload = deepcopy(item['payload'])
        try:
            result = send(payload)
            if not isinstance(result,dict):
                raise ValueError('supplier_receipt_invalid')
        except Exception:
            result = {'ok':False,'error':'发送结果未知，请核对供应商回执；不会自动重发',
                      'result':{'state':'unknown'}}
        with self._lock:
            item['result'] = deepcopy(result)
            item['state'] = 'terminal'
        return result


class PreparedSendMixin:
    """Compose into an existing adapter; plugin owns validation and supplier call."""
    def prepared_call(self, operation, payload, principal, config, send):
        action = payload.get('action', 'send')
        source = get_call_source(principal)
        if operation != 'invoke':
            return None
        if source is not None and source.kind == 'dialogue' and action in ('send','test'):
            return {'ok':False,'error':'对话发送必须先准备并由用户确认'}
        if action not in ('prepare_send','confirm_send','cancel_send'):
            return None
        # Instance-local, survives configuration instances but never restart.
        drafts = self.__dict__.setdefault('_prepared_actions', PreparedActions())
        if action == 'prepare_send':
            try:
                frozen, display = self.prepare_send_payload(payload, config)
                return drafts.prepare(principal,config,frozen,display)
            except (ValueError,TypeError) as exc:
                missing={'missing_sms_template':'短信通道未配置签名或模板编号，请管理员先在原短信插件配置中补齐。',
                         'missing_email_configuration':'邮件通道未配置发件人或SMTP服务器，请管理员先在原邮件插件配置中补齐。'}
                error = missing.get(str(exc), '发送参数无效：请核对明确收件人及完整内容；对话不支持附件、HTML或覆盖通道配置')
                metadata = exception_message_metadata(exc, getattr(getattr(self, 'context', None), 'plugin_id', None))
                if metadata.get('message_descriptor', {}).get('fallback') != error:
                    metadata = {}
                return {'ok': False, 'error': error, **metadata}
        if set(payload) - {'action','confirmation_token'}:
            return {'ok':False,'error':'确认时不能修改发送参数，请取消后重新准备'}
        if action == 'cancel_send':
            return drafts.cancel(payload.get('confirmation_token'),principal,config)
        return drafts.finish(payload.get('confirmation_token'),principal,config,send)
