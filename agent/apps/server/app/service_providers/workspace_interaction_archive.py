"""Trusted host adapter for declared workspace actions and write-only native receipts."""
from contextlib import contextmanager
import json
import re

from ..interaction_archive import ArchiveBinding, archive_scope


class WorkspaceArchiveError(ValueError):
    def __init__(self, status):
        super().__init__('workspace_interaction_rejected')
        self.status = status


def _id(value, limit=160):
    return isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip())


class WorkspaceInteractionArchive:
    def __init__(self, archive, manifest_for):
        self.archive = archive
        self.manifest_for = manifest_for

    def _declaration(self, plugin):
        manifest = self.manifest_for(plugin)
        if manifest is not None:
            rule = manifest.metadata.get('hosting', {}).get('workspace', {}).get('interaction_archive')
            if isinstance(rule, dict) and isinstance(rule.get('operations'), dict):
                return rule
        return None

    def enabled(self, binding, method, path):
        declaration = self._declaration(binding.plugin_id) if method == 'POST' else None
        return declaration is not None and path == declaration.get('path')

    def receive(self, binding, method, path, raw):
        declaration = self._declaration(binding.plugin_id)
        if not declaration or method != 'POST' or path != declaration.get('path'):
            return None
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeDecodeError, RecursionError):
            return None
        operation = body.get('endpoint') if isinstance(body, dict) else None
        rule = declaration['operations'].get(operation) if isinstance(operation, str) else None
        if not isinstance(rule, dict) or not _id(rule.get('source')) or not _id(rule.get('target')):
            return None
        payload = body.get('payload')
        payload = payload if isinstance(payload, dict) else {}
        request = payload.get('requestId')
        has_request = _id(request)
        source = rule['source'] if has_request else 'workspace_legacy'
        links = {'channel': 'workspace', 'instance_id': binding.instance_id, 'plugin_id': binding.plugin_id}
        target = payload.get(rule['target'])
        if has_request:
            links['scenario'] = source
            target_link = {'botId': 'bot_id', 'sessionId': 'session_id'}.get(rule['target'])
            if target_link and _id(target):
                links[target_link] = target
        content = {key: payload[key] for key in (rule['target'], 'requestId', 'text', 'content')
                   if key in payload}
        return self.archive.receive(tenant=binding.tenant_id, account_id=binding.account_id, source=source,
            request_id=request if has_request else None, input={'operation': operation, 'payload': content},
            links=links)

    def _owned(self, binding, receipt, request):
        declaration = self._declaration(binding.plugin_id)
        if (not isinstance(receipt, str) or not re.fullmatch('[a-f0-9]{32}', receipt)
                or not _id(request, 512) or declaration is None):
            raise WorkspaceArchiveError(404)
        row = self.archive.summary(receipt, tenant=binding.tenant_id, account_id=binding.account_id)
        sources = {rule['source'] for rule in declaration['operations'].values()
                   if isinstance(rule, dict) and _id(rule.get('source'))}
        if (not row or row['request_id'] != request or row['links'].get('plugin_id') != binding.plugin_id
                or row['links'].get('instance_id') != binding.instance_id or row['links'].get('channel') != 'workspace'
                or row['source'] not in sources | {'workspace_legacy'} or row['status'] in ('purged', 'missing_input')):
            raise WorkspaceArchiveError(404)
        return row, declaration

    def model_receipt(self, binding, receipt, request):
        self._owned(binding, receipt, request)
        return receipt

    def scheduled_receipt(self, binding, run_id):
        if not _id(run_id):
            return None
        rows = self.archive.page(tenant=binding.tenant_id, account_id=binding.account_id,
            source='scheduled_bot', run_id=run_id, plugin_id=binding.plugin_id, instance_id=binding.instance_id,
            limit=2)['items']
        return rows[0]['receipt_id'] if len(rows) == 1 and rows[0]['status'] == 'open' else None

    @contextmanager
    def model_scope(self, binding, receipt):
        archive_binding = ArchiveBinding(self.archive, receipt, binding.tenant_id, binding.account_id)
        with archive_binding.executing(), archive_scope(archive_binding):
            yield

    def _finish(self, receipt, status, data):
        try:
            self.archive.finish(receipt, status=status, output=data)
        except ValueError as exc:
            # A transport timeout and a later native receipt are independently true.
            # The new facts are already durable events; the first terminal stays immutable.
            if str(exc) != 'archive_terminal_conflict':
                raise

    def transport(self, receipt, status, reason=None):
        if reason is None:
            facts = {'http_status': status}
            self.archive.event(receipt, kind='workspace_http_response', event_id='workspace-http', data=facts)
            if status >= 400:
                outcome = 'timeout' if status in (408, 504) else 'refused' if status < 500 else 'failed'
                self._finish(receipt, outcome, facts)
            return
        facts = {'reason': reason}
        self.archive.event(receipt, kind='workspace_transport_end', event_id='workspace-transport', data=facts)
        self._finish(receipt, reason, facts)

    def dispatch_response(self, receipt, raw):
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeDecodeError, RecursionError):
            return
        if not isinstance(value, dict) or type(value.get('ok')) is not bool:
            return
        facts = {'ok': value['ok']}
        if not value['ok'] and isinstance(value.get('error'), dict):
            facts.update({k: value['error'][k] for k in ('code', 'message') if isinstance(value['error'].get(k), str)})
        self.archive.event(receipt, kind='workspace_dispatch_response', event_id='workspace-dispatch', data=facts)
        if not value['ok']:
            self._finish(receipt, 'failed', facts)

    def report(self, binding, params):
        if set(params) != {'receipt_id', 'request_id', 'phase', 'event_id', 'data'}:
            raise WorkspaceArchiveError(400)
        receipt, request, phase, event_id, data = (params[k] for k in
            ('receipt_id', 'request_id', 'phase', 'event_id', 'data'))
        row, declaration = self._owned(binding, receipt, request)
        terminal = {'completed', 'failed', 'cancelled', 'timeout', 'delivery_unknown'}
        if (not isinstance(phase, str) or phase not in terminal | {'accepted', 'output'}
                or not isinstance(event_id, str) or not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,128}', event_id)
                or not isinstance(data, dict) or data.keys() - {'session_id','room_id','bot_id','turn_id','reason','text'}
                or any(not _id(v, 512) for k,v in data.items() if k != 'text')
                or 'text' in data and not isinstance(data['text'], str)
                or phase == 'output' and 'text' not in data):
            raise WorkspaceArchiveError(400)
        existing = row['links']
        links = {}
        session = data.get('session_id')
        room = data.get('room_id')
        bot = data.get('bot_id')
        if session:
            links['session_id'] = session
        if room and session and room != session:
            raise WorkspaceArchiveError(409)
        if bot and not room:
            links['bot_id'] = bot
        if row['source'] == 'workspace_legacy' and (bot or room):
            target = 'sessionId' if room else 'botId'
            scenarios = {rule['source'] for rule in declaration['operations'].values()
                         if isinstance(rule, dict) and rule.get('target') == target and _id(rule.get('source'))}
            if len(scenarios) == 1:
                links['scenario'] = next(iter(scenarios))
        if any(existing.get(k) not in (None, v) for k, v in links.items()):
            raise WorkspaceArchiveError(409)
        self.archive.event(receipt, kind='workspace_' + phase, event_id='native:' + event_id, data=data)
        if links:
            self.archive.bind(receipt, **links)
        if phase in terminal:
            self._finish(receipt, phase, data)
