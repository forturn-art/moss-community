import json
import sqlite3
import time
import uuid
from dsh_plugin_runtime.host import require_principal


class PluginTaskService:
    supports_cancellation = True

    @staticmethod
    def _request_budget(cancel_event, deadline, maximum):
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError('request_cancelled')
        remaining = maximum if deadline is None else min(maximum, deadline - time.monotonic())
        if remaining <= 0:
            raise TimeoutError('request_timeout')
        return remaining

    def invoke(self, payload, principal, *, plugin_id, cancel_event, deadline):
        """Existing task operations; the supervising host supplies plugin identity."""
        self._request_budget(cancel_event, deadline, 180)
        operation = payload.get('action')
        if operation == 'targets':
            value = self.targets(principal)
            self._request_budget(cancel_event, deadline, 180)
            return value
        if operation == 'complete':
            return self.complete(principal, payload['prompt'], cancel_event=cancel_event, deadline=deadline)
        if operation == 'create':
            return self.create(principal, plugin_id, payload['prompt'], payload['target_conversation'],
                payload['idempotency_key'], payload['confirmation_token'], action=payload['task_action'],
                cancel_event=cancel_event, deadline=deadline)
        if operation == 'message_receipt':
            return self.message_receipt(principal, payload['delivery_key'], plugin_id=plugin_id,
                target_conversation=payload['target_conversation'], cancel_event=cancel_event, deadline=deadline)
        if operation == 'publish_message':
            return self.publish_message(principal, payload['content'], payload['metadata'], payload['delivery_key'],
                plugin_id=plugin_id, target_conversation=payload['target_conversation'],
                cancel_event=cancel_event, deadline=deadline)
        if operation == 'publish':
            return self.publish(principal, payload['prompt'], payload['articles'], payload['guidance'],
                payload['delivery_id'], target_conversation=payload['target_conversation'],
                delivery_key=payload['delivery_key'], notices=payload['notices'],
                cancel_event=cancel_event, deadline=deadline)
        raise ValueError('unsupported_task_operation')
    def __init__(self, app_loader=None, account_resolver=None, binding_resolver=None, *, execution=None, rules=None):
        self._execution=execution;self.rules=rules;self._closed=False
        self._app = None
        self._app_loader = app_loader
        self.account_resolver = account_resolver
        self.binding_resolver = binding_resolver

    def _load_app(self):
        if self._app is None:
            if self._app_loader is not None:
                self._app = self._app_loader()
            else:
                raise RuntimeError('main_execution_unavailable')
        return self._app

    def _resolve_account(self, principal, permission='resource:query'):
        p = require_principal(principal)
        resolver = self.account_resolver
        if resolver is None:
            from .auth import account_context
            resolver = account_context
        ctx = resolver(p.account_id)
        if not isinstance(ctx, dict) or ctx.get('tenant_id') != p.tenant_id or ctx.get('account_id') != p.account_id:
            raise PermissionError('Account context mismatch or disabled')
        rights = set(ctx.get('permissions') or [])
        if 'platform:admin' not in rights and permission not in rights:
            raise PermissionError('Account permission revoked')
        return dict(ctx, permissions=sorted(rights))

    def _validate_binding(self, plugin_id, action):
        if self.binding_resolver is not None:
            if not self.binding_resolver(plugin_id, action):
                raise ValueError('插件方法未声明或不可用')
            return
        from .hosting import get_host, plugin_ready
        manifest = get_host().manifests.get(plugin_id)
        if not manifest or action not in (manifest.metadata.get('actions') or []) or not plugin_ready(plugin_id):
            raise ValueError('插件方法未声明或尚未就绪')

    def targets(self, principal):
        if self._closed:raise RuntimeError('task_service_closed')
        if self._execution is not None:return self._execution.task_targets(principal)
        ctx=self._resolve_account(principal)
        rows=self._load_app().conv_store.list_all(ctx['tenant_id'],owner_account_id=ctx['account_id'])
        return [{'id':r['id'],'title':r['name']} for r in rows if r.get('owner_account_id')==ctx['account_id'] and not r.get('archived')]

    def complete(self, principal, prompt, *, cancel_event=None, deadline=None):
        if self._closed:raise RuntimeError('task_service_closed')
        if self._execution is not None:return self._execution.task_complete(principal, prompt, cancel_event=cancel_event, deadline=deadline)
        ctx=self._resolve_account(principal)
        if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>100000:
            raise ValueError('模型请求为空或过长')
        timeout=self._request_budget(cancel_event,deadline,180)
        options={'cancel_event':cancel_event} if cancel_event is not None else {}
        value=self._load_app().runtime.run_llm(prompt,timeout=timeout,tenant=ctx['tenant_id'],account=ctx['account_id'],**options)
        self._request_budget(cancel_event,deadline,180)
        self._resolve_account(principal)
        if not value.ok:
            if getattr(value,'status','') != 'cancelled' and (getattr(value,'status','') == 'timeout' or str(value.error or '') in ('timeout','model_timeout','request_timeout') or str(value.error or '').startswith(('模型调用超时', 'HTTP 504'))):
                raise TimeoutError('模型生成超时')
            raise RuntimeError(value.error or '模型未返回结果')
        return value.output

    def create(self, principal, plugin_id, prompt, target_conversation, idempotency_key,
               confirmation_token=None, *, action, cancel_event=None, deadline=None):
        if self._closed:raise RuntimeError('task_service_closed')
        if self._execution is not None:return self._execution.task_create(principal, plugin_id, prompt, target_conversation, idempotency_key, confirmation_token, action=action, cancel_event=cancel_event, deadline=deadline)
        from .plugin_task_plans import create_task
        return create_task(self, principal, plugin_id, prompt, target_conversation, idempotency_key,
                           confirmation_token, action=action, cancel_event=cancel_event, deadline=deadline)

    def execute(self, principal, binding, *, cancel_event=None, delivery_key=None):
        if self._closed:raise RuntimeError('task_service_closed')
        if self._execution is not None:return self._execution.task_execute(principal, binding, cancel_event=cancel_event, delivery_key=delivery_key)
        from dsh_plugin_runtime.host import Principal
        from .hosting import get_host
        if not isinstance(binding, dict) or set(binding) - {'plugin_id', 'action', 'prompt', 'target_conversation'}:
            raise ValueError('任务插件调用声明无效')
        ctx = self._resolve_account(principal, 'task:run')
        self._resolve_account(principal, 'resource:query')
        self._validate_binding(binding.get('plugin_id'), binding.get('action'))
        from .business_access import require_plugin_grant
        app = self._load_app()
        manifest = getattr(get_host(), 'manifests', {}).get(binding['plugin_id'])
        require_plugin_grant(ctx, binding['plugin_id'], app.resource_store, app.tool_store,
                             getattr(manifest, 'metadata', None))
        fresh = Principal(ctx['tenant_id'], ctx['account_id'], frozenset(ctx['permissions']))
        from .conversation_locale import freeze_conversation_locale, locale_call_authorized
        from dsh_plugin_runtime.localization_context import _locale_scope
        snapshot=freeze_conversation_locale(getattr(app,'freeze_locale_context',None),ctx,
            call_authorized=lambda: locale_call_authorized(get_host(),binding['plugin_id'],'invoke',fresh))
        with _locale_scope(snapshot,fresh):
            return get_host().call(binding['plugin_id'], 'invoke', {
                'action': binding['action'], 'prompt': binding.get('prompt', ''),
                'target_conversation': binding.get('target_conversation'), 'delivery_key': delivery_key,
            }, fresh, cancel_event=cancel_event, origin='scheduled_task')

    def _get_db_path(self, main):
        return main.conv_store.db_path

    def _fetch_receipt(self, conn, tenant, account, key):
        cur = conn.execute(
            'SELECT receipt FROM platform_plugin_delivery WHERE tenant = ? AND account = ? AND key = ?',
            (tenant, account, key)
        )
        row = cur.fetchone()
        return row['receipt'] if row else None

    def _check_conversation_ownership(self, conn, conversation_id, tenant, account):
        cur = conn.execute(
            'SELECT owner_account_id, tenant, archived FROM conversation WHERE id = ?',
            (conversation_id,)
        )
        row = cur.fetchone()
        if row is None:
            raise PermissionError('Conversation not found')
        if row['owner_account_id'] != account or row['tenant'] != tenant or row['archived'] != 0:
            raise PermissionError('Conversation ownership mismatch')

    def message_receipt(self, principal, delivery_key, *, plugin_id,
                        target_conversation=None, cancel_event=None, deadline=None):
        """Authorize a delivery before its producer spends model work."""
        if self._closed:raise RuntimeError('task_service_closed')
        if self._execution is not None:return self._execution.task_message_receipt(principal, delivery_key, plugin_id=plugin_id, target_conversation=target_conversation, cancel_event=cancel_event, deadline=deadline)
        self._request_budget(cancel_event, deadline, 120)
        if not isinstance(delivery_key, str) or not delivery_key or len(delivery_key)>200 or not isinstance(plugin_id,str) or not plugin_id:
            raise ValueError('invalid_message_delivery')
        from pathlib import Path
        main=self._load_app()
        current=self._resolve_account(principal)
        with sqlite3.connect(Path(self._get_db_path(main)).resolve().as_uri()+'?mode=ro',uri=True) as conn:
            conn.row_factory=sqlite3.Row
            tenant,account=current['tenant_id'],current['account_id']
            if target_conversation is not None:
                self._check_conversation_ownership(conn,target_conversation,tenant,account)
            exists=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='platform_plugin_delivery'").fetchone()
            raw=self._fetch_receipt(conn,tenant,account,'plugin:'+plugin_id+':'+delivery_key) if exists else None
            saved=json.loads(raw) if raw is not None else None
            if saved is not None:self._check_conversation_ownership(conn,saved['conversation_id'],tenant,account)
        self._resolve_account(principal)
        self._request_budget(cancel_event, deadline, 120)
        return saved

    def publish(self, *args, **kwargs):
        """Retired article protocol: callers must compose through their own plugin."""
        raise ValueError('legacy_task_publish_requires_generated_message')

    def publish_message(self, principal, content, metadata, delivery_key, *, plugin_id,
                        target_conversation=None, cancel_event=None, deadline=None):
        """Persist one generated message, with live identity and one atomic receipt."""
        if self._closed:raise RuntimeError('task_service_closed')
        if self._execution is not None:return self._execution.task_publish_message(principal, content, metadata, delivery_key, plugin_id=plugin_id, target_conversation=target_conversation, cancel_event=cancel_event, deadline=deadline)
        self._request_budget(cancel_event, deadline, 120)
        if (not isinstance(content, str) or not content.strip() or len(content) > 100000
                or not isinstance(metadata, dict) or not isinstance(plugin_id, str) or not plugin_id
                or not isinstance(delivery_key, str) or not delivery_key or len(delivery_key) > 200):
            raise ValueError('invalid_message_delivery')
        try:
            encoded = json.dumps(metadata, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError('invalid_message_metadata') from None
        if len(encoded.encode('utf-8')) > 65536:
            raise ValueError('invalid_message_metadata')
        duration_ms = metadata.get('duration_ms', 0)
        if type(duration_ms) is not int or not 0 <= duration_ms <= 86400000:
            raise ValueError('invalid_message_duration')
        delivery_key = 'plugin:' + plugin_id + ':' + delivery_key
        main = self._load_app()
        account_ctx = self._resolve_account(principal)
        tenant, account = account_ctx['tenant_id'], account_ctx['account_id']
        conn = sqlite3.connect(self._get_db_path(main), timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute('CREATE TABLE IF NOT EXISTS platform_plugin_delivery '
                         '(tenant TEXT, account TEXT, key TEXT, receipt TEXT, PRIMARY KEY (tenant, account, key))')
            receipt = self._fetch_receipt(conn, tenant, account, delivery_key)
            if receipt is not None:
                saved = json.loads(receipt)
                self._resolve_account(principal)
                self._check_conversation_ownership(conn, saved['conversation_id'], tenant, account)
                return saved
            account_ctx = self._resolve_account(principal)
            if target_conversation is not None:
                self._check_conversation_ownership(conn, target_conversation, tenant, account)
            self._request_budget(cancel_event, deadline, 120)
            # Begin transaction
            conn.execute('BEGIN IMMEDIATE')
            try:
                # Recheck receipt inside transaction
                receipt = self._fetch_receipt(conn, tenant, account, delivery_key)
                if receipt is not None:
                    conn.execute('ROLLBACK')
                    saved = json.loads(receipt)
                    self._check_conversation_ownership(conn, saved['conversation_id'], tenant, account)
                    return saved

                now = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

                if target_conversation is not None:
                    # Verify again inside transaction
                    self._check_conversation_ownership(conn, target_conversation, tenant, account)
                    conversation_id = target_conversation
                else:
                    # Create private conversation
                    conversation_id = str(uuid.uuid4())
                    conn.execute(
                        'INSERT INTO conversation (id, name, status, tenant, owner_account_id, archived, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                        (conversation_id, '插件阅读结果', 'done', tenant, account, 0, now, now)
                    )

                meta = {
                    'plugin_delivery': True, 'plugin_id': plugin_id,
                    'duration_ms': duration_ms, 'duration_counted': True,
                    'principal': {'tenant_id': tenant, 'account_id': account,
                                  'permissions': account_ctx['permissions']},
                    'answer': content,
                    'runtime': {'status': 'ok', 'elapsed': duration_ms / 1000, 'steps': []},
                    'plugin_metadata': metadata,
                }

                message_id = str(uuid.uuid4())
                meta_json = json.dumps(meta, ensure_ascii=False)
                conn.execute(
                    'INSERT INTO message (id, conversation_id, role, content, created_at, meta) VALUES (?, ?, ?, ?, ?, ?)',
                    (message_id, conversation_id, 'assistant', content, now, meta_json)
                )
                conn.execute(
                    'UPDATE conversation SET total_duration_ms = COALESCE(total_duration_ms, 0) + ?, updated_at = ? WHERE id = ?',
                    (duration_ms, now, conversation_id)
                )

                receipt_data = {
                    'message_id': message_id,
                    'conversation_id': conversation_id,
                    'conversation_url': f'/?dsh_view=chat&conversation_id={conversation_id}',
                    'answer': content,
                    'metadata': metadata
                }
                receipt_json = json.dumps(receipt_data, ensure_ascii=False)
                conn.execute(
                    'INSERT INTO platform_plugin_delivery (tenant, account, key, receipt) VALUES (?, ?, ?, ?)',
                    (tenant, account, delivery_key, receipt_json)
                )
                self._request_budget(cancel_event,deadline,120)
                conn.execute('COMMIT')
                return receipt_data
            except Exception:
                conn.execute('ROLLBACK')
                raise
        finally:
            conn.close()

    def close(self):self._closed=True
