"""Bounded workspace library consumption for trusted ordinary conversations."""
import json
from ..plugin_governance_display import WORKSPACE_SEARCH_TOOLS


class WorkspaceLibrarySession:
    """Ordinary-dialogue read declarations, scoped to one trusted workspace turn."""

    OPERATIONS = {name:(plugin,action) for plugin,(name,action) in WORKSPACE_SEARCH_TOOLS.items()}
    LIBRARIES = tuple(WORKSPACE_SEARCH_TOOLS)
    DOCUMENT_LIBRARIES = ('rule-library', 'policy-library')

    def __init__(self, account, turn, cancel, *, surface, account_lookup, get_chat_assets, ready, call, principal_from):
        from ..plugin_continuation import Continuations
        if surface not in ('bot','wechat'):
            raise ValueError('invalid_workspace_surface')
        self.account = dict(account)
        self.surface = surface
        self.account_lookup, self.get_chat_assets = account_lookup, get_chat_assets
        self.ready, self.call, self.principal_from = ready, call, principal_from
        self.cancel = cancel
        self.continuation = Continuations(account, 'workspace-library:'+turn, {}, lambda *_: False, cancel=cancel)
        self.calls = self.result_bytes = 0

    def _rows(self):
        live = self.account_lookup(self.account['account_id'])
        if (not live or any(live.get(key) != self.account.get(key) for key in ('account_id', 'tenant_id'))
                or not {'platform:admin', 'resource:query'}.intersection(live.get('permissions') or ())):
            return []
        # Use personal ordinary-chat mounts; no system/administrator fallback.
        return [row for row in self.get_chat_assets(live,surface=self.surface) if row.get('plugin') in self.LIBRARIES]

    @staticmethod
    def _readonly(chosen, expected):
        return bool(chosen and (chosen[0]['plugin'], chosen[1].get('action')) == expected
                    and chosen[1].get('read_only') is True
                    and not any(key in chosen[1] for key in ('confirmation_action','completion_receipt','confirmation_provider')))

    def _choices(self):
        from ..plugin_dialogue import declared, selected_declaration
        rows = self._rows()
        choices = declared(rows, self.ready)
        approved = {name: [pair[0]] for name,pair in self.OPERATIONS.items() if self._readonly(choices.get(name), pair)}
        sources = [source for source in self.DOCUMENT_LIBRARIES
                   if self._readonly(selected_declaration(choices.get('read_document'), {'source':source}),
                                     (source, 'dialogue_read_document'))]
        if sources:
            approved['read_document'] = sources
        return rows, choices, approved

    def catalog(self):
        _, _, approved = self._choices()
        return {'ok': True, 'tools': list(approved), 'sources': approved.get('read_document', []),
                'libraries': [key for key in self.LIBRARIES if any(key in ids for ids in approved.values())]}

    @staticmethod
    def _current_binding(choice):
        from ..plugin_dialogue import _binding, get_host
        row, item = choice
        metadata = get_host().manifests[row['plugin']].metadata
        return _binding(row), item, metadata.get('version')

    def execute(self, name, args):
        from ..plugin_dialogue import invoke, selected_declaration
        denied = {'ok':False, 'error':'tool_unavailable_or_forbidden'}
        if self.cancel.is_set() or self.calls >= 8 or self.result_bytes >= 96000:
            return {'ok':False, 'error':'workspace_library_budget_or_cancelled'}
        rows, choices, approved = self._choices()
        if name not in approved:
            return denied
        picked = selected_declaration(choices.get(name), args)
        if not picked or picked[0]['plugin'] not in approved[name]:
            return denied
        schema = picked[1]['parameters'].get('properties', {})
        if (not isinstance(args,dict) or set(args)-set(schema)
                or any(isinstance(value,str) and len(value)>1024 for value in args.values())
                or args.get('full_text') is True):
            return {'ok':False, 'error':'plugin_tool_argument_invalid'}
        args = dict(args)
        # Bound provider output at query time. Never clip an evidence item.
        for field, maximum in (('top_k',5),('page_size',5),('limit',4),('max_chars',6000)):
            if field in args and (type(args[field]) is not int or not 1<=args[field]<=maximum):
                return {'ok':False, 'error':'workspace_library_range_invalid'}
        for field, default in (('page_size',5),('top_k',5),('limit',3),('max_chars',6000)):
            if field in schema:
                args.setdefault(field, default)
        binding = self._current_binding(picked)
        self.calls += 1
        result = invoke(name, args, rows, self.ready, self.call, self.principal_from, None, None,
                        cancel_event=self.cancel, continuation=self.continuation)
        _, fresh, allowed = self._choices()
        after = selected_declaration(fresh.get(name), args)
        if (self.cancel.is_set() or name not in allowed or not after or after[0]['plugin'] not in allowed[name]
                or self._current_binding(after) != binding):
            return {'ok':False, 'error':'source_authority_changed'}
        encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
        if len(encoded) > 56000 or self.result_bytes + len(encoded) > 96000:
            return {'ok':False, 'error':'workspace_library_result_too_large',
                    'message':'结果超出本轮容量，请缩小查询范围或减少每页条数。'}
        self.result_bytes += len(encoded)
        return result

