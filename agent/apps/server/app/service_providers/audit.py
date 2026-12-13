"""Platform-owned current identity and existing audit store assembly."""
from dsh_plugin_runtime.audit_service import PluginAudit as PublicPluginAudit, PluginAuditReceipts as PublicAuditReceipts, DESCRIPTORS, EVENTS, FIELDS

__all__=["PluginAudit","PluginAuditReceipts","DESCRIPTORS","EVENTS","FIELDS","create"]

CORDIS_OWNER='platform-audit'


def fixed_receiver_factory(options):
    """Trusted deployment input only; no discovery, worker self-approval or fallback."""
    import json
    import os
    import re
    from dsh_plugin_runtime.audit_receiver import AuditReceiverBinding
    selected=options.get('audit_receiver_binding')
    if selected is None:
        raw=os.environ.get('DSH_AUDIT_RECEIVER_BINDING')
        try:selected=json.loads(raw) if raw else None
        except (ValueError,TypeError):selected=None
    valid=(type(selected) is dict and set(selected)=={'receiver_id','expected_artifact'}
           and type(selected.get('receiver_id')) is str
           and re.fullmatch('[a-z0-9][a-z0-9_-]{0,79}',selected['receiver_id'])
           and type(selected.get('expected_artifact')) is str
           and re.fullmatch('[0-9a-f]{64}',selected['expected_artifact']))
    selection=dict(selected) if valid else None
    trusted=options.get('_trusted_background_supply')
    if trusted is None:trusted={}
    if type(trusted) is not dict:raise ValueError('audit_receiver_unavailable')
    def current():
        if selection is None:raise ValueError('audit_receiver_not_configured')
        loader=trusted.get('host_loader')
        if not callable(loader):raise ValueError('audit_receiver_unavailable')
        try:host=loader()
        except (RuntimeError,KeyError):raise ValueError('audit_receiver_unavailable') from None
        return AuditReceiverBinding.from_host(host,**selection,
            source_runtime=trusted.get('source_runtime') is True)
    return current



def fixed_notification_factory(options):
    """Trusted deployment selection; rules and both stores remain in their owners."""
    import json
    import os
    import re
    from dsh_plugin_runtime.system_notifications import NotificationBinding,relay,canonical,notification
    from ..auth import identity_source_for_account_resolver
    selected=options.get('system_notification_binding')
    if selected is None:
        raw=os.environ.get('DSH_SYSTEM_NOTIFICATION_BINDING')
        if raw is None:return None
        if len(raw.encode())>32768:raise ValueError('invalid_notification_binding')
        try:selected=json.loads(raw)
        except (ValueError,TypeError):raise ValueError('invalid_notification_binding') from None
    fields={'source_id','source_artifact','receiver_id','receiver_artifact','tenant_id','recipients','source_label','subscription'}
    if type(selected) is not dict or set(selected)!=fields:raise ValueError('invalid_notification_binding')
    selected=json.loads(canonical(selected))
    for key in ('source_id','receiver_id'):
        if type(selected[key]) is not str or not re.fullmatch('[a-z0-9][a-z0-9_-]{0,79}',selected[key]):raise ValueError('invalid_notification_binding')
    for key in ('source_artifact','receiver_artifact'):
        if type(selected[key]) is not str or not re.fullmatch('[0-9a-f]{64}',selected[key]):raise ValueError('invalid_notification_binding')
    scope={key:selected[key] for key in ('tenant_id','recipients','source_id','source_label','subscription')}
    notification({**{key:scope[key] for key in ('tenant_id','recipients','source_id','source_label')},
                  'notification_id':'binding','reference':'binding','title':'binding','body':'binding'})
    trusted=options.get('_trusted_background_supply') or {}
    loader=trusted.get('host_loader');resolver=trusted.get('account_resolver')
    if not callable(loader) or not callable(resolver):raise ValueError('notification_trusted_supply_required')
    identity_source=identity_source_for_account_resolver(resolver)
    if identity_source is None:raise ValueError('notification_identity_source_required')
    def valid_recipients(tenant,recipients):
        if identity_source_for_account_resolver(resolver)!=identity_source:return False
        for account in recipients:
            from ..store import _authority_read
            from dsh_plugin_runtime.execution_scope import require_execution_active
            from dsh_plugin_runtime.background_tasks import AuthorityReadBusy
            import sqlite3
            require_execution_active()
            try:
                with _authority_read(resolver):row=resolver(account)
            except (AuthorityReadBusy,sqlite3.Error,OSError):raise PermissionError('notification_recipient_unavailable') from None
            require_execution_active()
            if (type(row) is not dict or row.get('disabled') or row.get('tenant_id')!=tenant or row.get('account_id')!=account
                    or not isinstance(row.get('permissions'),(list,tuple,set,frozenset))
                    or not set(row['permissions']).intersection(('audit:read','platform:admin'))):return False
        return identity_source_for_account_resolver(resolver)==identity_source
    def deliver(*,cancel_event=None):
        import time
        from dsh_plugin_runtime.execution_scope import execution_scope
        if identity_source_for_account_resolver(resolver)!=identity_source:raise PermissionError('notification_identity_revoked')
        with execution_scope(deadline=time.monotonic()+1.4,cancel_event=cancel_event):
            try:host=loader()
            except (KeyError,RuntimeError):raise ValueError('notification_host_unavailable') from None
            source=NotificationBinding.from_host(host,plugin_id=selected['source_id'],role='source',expected_artifact=selected['source_artifact'],scope=scope)
            receiver=NotificationBinding.from_host(host,plugin_id=selected['receiver_id'],role='receive',expected_artifact=selected['receiver_artifact'],
                scope={key:scope[key] for key in ('tenant_id','recipients','source_id','source_label')},recipient_validator=valid_recipients)
            return relay(source,receiver,limit=20,cancel_event=cancel_event)
    return deliver


def _current_account(account_id):
    from ..auth import account_context
    return account_context(account_id)


class PluginAudit(PublicPluginAudit):
    """Compatibility constructor; all validation stays in the public provider."""
    def __init__(self, store, *, account_resolver=None, plugin_enabled=None, owns_store=False):
        self._owns_store=owns_store
        self._closed=False
        super().__init__(store,account_resolver=_current_account if account_resolver is None else account_resolver,
                         plugin_enabled=plugin_enabled)


    def emit(self,payload,principal,*,plugin_id,cancel_event=None,deadline=None):
        from dsh_plugin_runtime.execution_scope import execution_scope
        if self._closed:raise ValueError('audit_unavailable')
        self._check(cancel_event,deadline)
        # Process uses +inf for its legitimate no-deadline mode; inherit parent scope.
        import math
        selected_deadline=None if deadline==math.inf else deadline
        with execution_scope(deadline=selected_deadline,cancel_event=cancel_event):
            return super().emit(payload,principal,plugin_id=plugin_id,cancel_event=cancel_event,deadline=deadline)

    def close(self):
        if not self._closed:
            self._closed=True
            if self._owns_store and self.store is not None:self.store._conn.close()


class PluginAuditReceipts(PublicAuditReceipts):
    """Platform owns identity, durable seals and delivery; providers own private data."""
    def __init__(self, database_path, *, plugin_enabled=None, receiver_factory=None, account_resolver=None, legacy_identity_source=None, notification_factory=None, local_first=False):
        from pathlib import Path
        import threading
        self._root = Path(database_path).with_name('audit-receipts')
        self._database_path = Path(database_path)
        self._legacy_identity_source = None if legacy_identity_source is None else Path(legacy_identity_source).resolve()
        if self._legacy_identity_source is not None and self._legacy_identity_source!=self._database_path.resolve():
            raise PermissionError('audit_receipt_identity_mismatch')
        self._plugin_enabled = plugin_enabled
        self._receiver_factory = receiver_factory
        self._local_first = local_first
        self._notification_factory = notification_factory
        self._notification_delivery = {'delivered':0,'failed':0}
        from ..auth import account_context
        self._account_resolver = account_context if account_resolver is None else account_resolver
        self._stop = threading.Event()
        self._platform_cancel = threading.Event()
        self._worker = None
        self._delivery = {'recorded': 0, 'failed': 0, 'busy': False}
        self._source_cursors = {}
        self._source_offset = 0
        super().__init__(self._create_authority)
        from ..auth import identity_source_for_account_resolver
        from ..security_audit import bind_platform_sources
        self._identity_source = identity_source_for_account_resolver(self._account_resolver)
        if self._identity_source is not None:
            if self._database_path.resolve()!=self._identity_source:
                raise PermissionError('audit_source_identity_mismatch')
            bind_platform_sources(self._identity_source,self)
        # Restart recovery does not require starting a disabled business plugin.
        if self._root.exists() or notification_factory is not None: self._start_delivery()

    def _receiver(self):
        if self._stop.is_set():raise ValueError('audit_receiver_unavailable')
        from dsh_plugin_runtime.audit_receiver import AuditReceiverBinding
        if not callable(self._receiver_factory):raise ValueError('audit_receiver_not_configured')
        receiver=self._receiver_factory()
        if type(receiver) is not AuditReceiverBinding:raise PermissionError('trusted_audit_receiver_binding_required')
        return receiver

    def _check_receipt_identity(self):
        """Durable root ownership. Existing unlabelled seals require trusted confirmation."""
        import json,os,stat
        raw=self._root.absolute()
        if any(part.is_symlink() for part in (raw,*raw.parents)):
            raise ValueError('audit_receipt_unsafe_root')
        raw.mkdir(parents=True,exist_ok=True,mode=0o700)
        if not stat.S_ISDIR(raw.stat().st_mode) or stat.S_IMODE(raw.stat().st_mode)&0o077:
            raise ValueError('audit_receipt_private_root_required')
        marker=raw/'platform-identity.json'
        expected={'version':1,'identity_source':str(self._database_path.resolve())}
        if not marker.exists():
            if any(raw.iterdir()) and self._legacy_identity_source!=self._database_path.resolve():
                raise ValueError('audit_receipt_identity_confirmation_required')
            try:fd=os.open(marker,os.O_CREAT|os.O_EXCL|os.O_WRONLY|getattr(os,'O_NOFOLLOW',0),0o600)
            except FileExistsError:pass
            else:
                with os.fdopen(fd,'w') as output:
                    json.dump(expected,output,sort_keys=True,separators=(',',':'))
                    output.flush();os.fsync(output.fileno())
                directory=os.open(raw,os.O_RDONLY)
                try:os.fsync(directory)
                finally:os.close(directory)
        fd=os.open(marker,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
        try:
            info=os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or stat.S_IMODE(info.st_mode)&0o077 or info.st_size>16384):
                raise ValueError('audit_receipt_private_file_required')
            with os.fdopen(fd,'r',closefd=False) as source:value=json.load(source)
        finally:os.close(fd)
        if value!=expected:raise PermissionError('audit_receipt_identity_mismatch')

    def _create_authority(self):
        from dsh_plugin_runtime.audit_outbox import ReceiptAuthority
        from ..security_audit import _facts, _queue_facts, init_outbox
        self._check_receipt_identity()
        def sink(facts):
            from dsh_plugin_runtime.host import HostError
            event=dict(facts)
            identity={key:event.pop(key) for key in ('tenant_id','account_id')}
            scope=event.pop('scope_tenant_id',None)
            normalized=_facts(event,identity,scope_tenant_id=scope)
            if self._local_first:
                import sqlite3
                from contextlib import closing
                uri = self._database_path.resolve().as_uri() + '?mode=rw'
                with closing(sqlite3.connect(uri, uri=True, timeout=.25)) as db:
                    init_outbox(db)
                    with db:
                        db.execute('BEGIN IMMEDIATE')
                        event_id = _queue_facts(db, normalized)
                # This acknowledges local durability, never FDE delivery.
                return {'recorded': True, 'event_id': event_id}
            try:return self._receiver().deliver(normalized)
            except HostError as exc:raise ValueError('audit_receiver_unavailable') from exc
        def authorize(provider, principal):
            from ..auth import identity_source_for_account_resolver
            def same_identity():
                return self._identity_source is None or identity_source_for_account_resolver(self._account_resolver)==self._identity_source
            if self._stop.is_set() or not same_identity():return None
            if self._plugin_enabled is not None and not self._plugin_enabled(provider): return None
            current=self._account_resolver(principal.account_id)
            return current if same_identity() else None
        return ReceiptAuthority(self._root, sink=sink, authorize=authorize)

    def prepare(self,payload,principal,*,plugin_id,installation,cancel_event=None,deadline=None):
        from dsh_plugin_runtime.execution_scope import execution_scope
        from dsh_plugin_runtime.host import HostError
        PublicPluginAudit._check(cancel_event,deadline)
        if type(payload) is not dict or set(payload)!={'action','candidate'} or payload['action']!='prepare':
            raise ValueError('invalid_audit_receipt_request')
        with execution_scope(deadline=deadline,cancel_event=cancel_event):
            if not self._local_first:
                try:self._receiver().probe(cancel_event=cancel_event)
                except HostError as exc:raise ValueError('audit_receiver_unavailable') from exc
            return super().prepare(payload,principal,plugin_id=plugin_id,installation=installation,
                                   cancel_event=cancel_event,deadline=deadline)

    def bind_process(self, *args, **kwargs):
        if self._stop.is_set():raise ValueError('audit_receipt_unavailable')
        installation = super().bind_process(*args, **kwargs)
        self._start_delivery()
        return installation

    def _start_delivery(self):
        import threading
        with self._lock:
            if self._worker is not None or self._stop.is_set(): return
            self._worker = threading.Thread(target=self._deliver, name='audit-receipt-delivery', daemon=True)
            self._worker.start()

    def _recover_platform_sources(self):
        import time
        import sqlite3
        from ..security_audit import AuditSource,registered_platform_sources,platform_source_delivery
        result={'recorded':0,'failed':0,'busy':False}
        if self._local_first:return result
        sources=registered_platform_sources(self._identity_source,self)
        if not sources:return result
        deadline=time.monotonic()+1.4
        offset=self._source_offset % len(sources)
        self._source_offset+=1
        for source in sources[offset:]+sources[:offset]:
            if self._stop.is_set() or time.monotonic()>=deadline:break
            try:
                relay=AuditSource(source,receiver_factory=self._receiver,
                    delivery_scope=lambda:platform_source_delivery(self._identity_source,self))
                page=relay.recover_outbox_page(source,after=self._source_cursors.get(source,0),limit=20,deadline=deadline,cancel_event=self._stop)
                self._source_cursors[source]=page['cursor']
                result['recorded']+=page['recorded'];result['failed']+=page['failed']
            except (ValueError,PermissionError,OSError,sqlite3.Error):result['failed']+=1
        return result

    def _deliver(self):
        import time
        import sqlite3
        from dsh_plugin_runtime.execution_scope import execution_scope
        from dsh_plugin_runtime.host import HostError
        first_platform=False
        while not self._stop.is_set():
            result={'recorded':0,'failed':0,'busy':False}
            # Each family gets its own bounded budget; neither consumes the other's.
            families=('platform','plugins','notifications') if first_platform else ('plugins','platform','notifications')
            first_platform=not first_platform
            for family in families:
                if self._stop.is_set():break
                try:
                    if family=='notifications':
                        if self._notification_factory is not None:
                            reply=self._notification_factory(cancel_event=self._stop)
                            self._notification_delivery={'delivered':reply['delivered'],'failed':0}
                        continue
                    if family=='platform':part=self._recover_platform_sources()
                    elif self._root.exists():
                        deadline=time.monotonic()+1.4
                        with execution_scope(deadline=deadline,cancel_event=self._stop):
                            part=self.recover_pending(installations=5,limit=20,deadline=deadline)
                    else:continue
                    result['recorded']+=part['recorded'];result['failed']+=part['failed']
                    result['busy']=result['busy'] or part.get('busy',False)
                except (ValueError,PermissionError,OSError,sqlite3.Error,HostError):
                    if family=='notifications':self._notification_delivery={'delivered':0,'failed':1}
                    else:result['failed']+=1
            self._delivery=result
            if self._stop.wait(2):break

    def notification_status(self):
        return dict(self._notification_delivery)

    def delivery_status(self):
        return dict(self._delivery)

    def close(self):
        from ..security_audit import unbind_platform_sources
        self._stop.set()
        self._platform_cancel.set()
        unbind_platform_sources(self._identity_source,self)
        worker = self._worker
        if worker is not None:
            worker.join(4)
            if worker.is_alive(): raise RuntimeError('audit_recovery_shutdown_pending')


class _LegacySourceStore:
    """v1 compatibility source only; no audit master/query database."""
    def __init__(self,receipts):
        from ..security_audit import AuditSource,platform_source_delivery
        self.db_path=receipts._database_path
        self._local_first=receipts._local_first
        from contextlib import contextmanager
        from ..auth import identity_source_for_account_resolver
        def identity_check():
            if identity_source_for_account_resolver(receipts._account_resolver)!=receipts._identity_source:
                raise PermissionError('audit_identity_revoked')
        self._identity_check=identity_check
        @contextmanager
        def scope():
            identity_check()
            entered=False
            try:
                with platform_source_delivery(receipts._identity_source,receipts):
                    entered=True
                    yield
            except ValueError as error:
                if not entered and str(error)=='audit_receiver_unavailable':raise ValueError('audit_unavailable') from None
                raise
        self._scope=scope
        self._source=AuditSource(self.db_path,receiver_factory=receipts._receiver,delivery_scope=self._scope)

    def record_checked(self,action,subject,obj,tenant,*,account,op_type,check):
        import json,sqlite3
        from contextlib import closing
        from dsh_plugin_runtime.audit_service import legacy_audit_metadata
        from dsh_plugin_runtime.host import HostError
        from ..security_audit import init_outbox,queue_event
        payload=json.loads(obj);event_id=payload.pop('event_id')
        if action!='plugin.'+payload.get('event','') or op_type!='important':raise ValueError('invalid_audit_event')
        event=legacy_audit_metadata(payload,plugin_id=subject,event_id=event_id)
        from ..store import _authority_read
        from dsh_plugin_runtime.background_tasks import AuthorityReadBusy
        from dsh_plugin_runtime.execution_scope import require_execution_active
        import time
        def current():
            require_execution_active()
            with _authority_read(check):
                self._identity_check();check();self._identity_check()
        with self._scope():
            if not self._local_first:
                try:self._source.ready()
                except (ValueError,PermissionError,HostError):raise ValueError('audit_unavailable') from None
            while True:
                connection=None
                try:
                    current()
                    connection=sqlite3.connect(self.db_path,timeout=.25)
                    init_outbox(connection)
                    connection.execute('BEGIN IMMEDIATE');current()
                    queue_event(connection,event,{'tenant_id':tenant,'account_id':account})
                    current();connection.commit()
                    break
                except AuthorityReadBusy:pass
                except sqlite3.OperationalError as error:
                    if getattr(error,'sqlite_errorcode',None) not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):raise
                finally:
                    if connection is not None:
                        try:
                            if connection.in_transaction:connection.rollback()
                        finally:connection.close()
                require_execution_active();time.sleep(.02)
            if self._local_first:
                return {'recorded':False,'pending':True,'committed':True}
            try:result=self._source.drain_outbox(self.db_path,limit=1,event_id=event_id)
            except (ValueError,PermissionError,OSError,sqlite3.Error,HostError):
                return {'recorded':False,'pending':True,'committed':True}
            recorded=result['pending']==0
            return {'recorded':recorded,'pending':not recorded,'committed':True}


def create(options):
    import os
    from pathlib import Path
    from .fde_audit_sender import load_fde_audit_cutoff, load_fde_audit_sender_config
    # Cutover is explicit and requires a valid, securely provisioned sender.
    # Deployment enables this only after a real FDE receipt and target readback.
    local_first = os.environ.get('DSH_FDE_AUDIT_LOCAL_FIRST') == '1'
    if local_first:
        load_fde_audit_sender_config(os.environ.get('DSH_FDE_AUDIT_SENDER_FILE'))
        load_fde_audit_cutoff(required=True)

    from ..store import DB_PATH
    from ..auth import account_context,identity_source_for_account_resolver
    injected=options.get('audit_store')
    database=Path(injected.db_path if injected is not None else options.get('db_path') or DB_PATH)
    trusted=options.get('_trusted_background_supply') or {}
    resolver=trusted.get('account_resolver',account_context)
    identity=identity_source_for_account_resolver(resolver)
    if identity is None:raise ValueError('audit_identity_source_required')
    if database.resolve()!=identity:raise PermissionError('audit_source_identity_mismatch')
    receipts=PluginAuditReceipts(database,plugin_enabled=options.get('plugin_enabled'),
        receiver_factory=fixed_receiver_factory(options),account_resolver=resolver,
        legacy_identity_source=trusted.get('audit_receipt_legacy_identity_source'),
        notification_factory=fixed_notification_factory(options),
        local_first=local_first)
    try:
        legacy=PluginAudit(_LegacySourceStore(receipts),account_resolver=resolver,
            plugin_enabled=options.get('plugin_enabled'))
        return {'audit':legacy,'audit_receipts':receipts}
    except BaseException:receipts.close();raise
