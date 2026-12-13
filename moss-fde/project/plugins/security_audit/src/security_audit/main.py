"""Security/audit plugin lifecycle and declared user operations."""
from pathlib import Path
from dsh_plugin_runtime.identity import CurrentIdentityClient
from .store import AuditStore
from .policies import PolicyStore
from .operations import Operations
from .materials import Materials
from .integrity import Archives
from .notifications import Notifications


class SecurityAuditPlugin:
    def __init__(self,context):
        self.context=context
        self.identity=CurrentIdentityClient(context.services.get('current_identity'))
        self.store=None

    def start(self):
        if self.store is None:
            self.store=AuditStore(Path(self.context.data_dir)/'audit.sqlite3',identity=self.identity)
            self.policies=PolicyStore(self.store)
            self.operations=Operations(self.store,plugin_version=getattr(getattr(self.context,'manifest',None),'version',None))
            self.materials=Materials(self.store)
            self.archives=Archives(self.store)
            self.notifications=Notifications(self.store)

    def close(self):
        self.store=None

    def health(self):
        return {'state':'ready' if self.store is not None else 'stopped'}

    def receive(self,delivery):
        from dsh_plugin_runtime.audit_receiver import require_audit_delivery,delivery_ack,readiness_ack
        value=require_audit_delivery(self.context,delivery)
        if self.store is None:raise ValueError('audit_plugin_stopped')
        if value=={'check':'durable'}:
            self.store.probe()
            return readiness_ack(self.context,delivery,storage_version='audit-store-v1')
        ack=delivery_ack(self.context,delivery)
        try:
            self.store.ingest(value,fingerprint=ack['fingerprint'])
        except ValueError as error:
            if str(error) in ('audit_idempotency_conflict','audit_delivery_content_conflict'):
                return {'recorded':False,'error':'audit_delivery_content_conflict'}
            if str(error).startswith(('invalid_', 'missing_audit_')):
                return {'recorded':False,'error':'invalid_audit_delivery'}
            raise
        return ack

    def system_notification(self,proof):
        from dsh_plugin_runtime.system_notifications import require_notification_request
        packet=require_notification_request(self.context,proof)
        if self.store is None:raise ValueError('audit_plugin_stopped')
        return self.notifications.handle(packet)

    def call(self,operation,payload,principal,config=None,cancel_event=None):
        try:return self._call(operation,payload,principal,config,cancel_event)
        except ValueError as error:
            code = str(error)
            if code.startswith('invalid_') or code in {
                'missing_audit_field', 'audit_snapshot_expired', 'audit_snapshot_filter_changed',
                'audit_export_too_large_narrow_filters', 'audit_archive_too_large_narrow_filters',
                'audit_archive_limit_or_format', 'audit_archive_integrity_failed', 'checkpoint_mismatch',
                'review_idempotency_conflict', 'policy_revision_changed'}:
                return {'ok':False,'code':'invalid_request','error':'请求、筛选或快照无效，请检查后重试'}
            raise
        except LookupError as error:
            if str(error)!='audit_event_not_found':raise
            return {'ok':False,'code':'not_found','error':'记录不存在或无权查看'}

    def _call(self,operation,payload,principal,config=None,cancel_event=None):
        if self.store is None:raise ValueError('audit_plugin_stopped')
        if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
        if type(payload) is not dict:raise ValueError('invalid_audit_request')
        self.store._actor(principal)
        action=payload.get('action','page' if operation=='query' else '')
        fields={
            ('query','page'):{'action','filters','page','page_size','snapshot'},
            ('query','detail'):{'action','event_id'},
            ('query','overview'):{'action'},
            ('invoke','export'):{'action','filters','snapshot'},
            ('invoke','export_archive'):{'action','filters','snapshot'},
            ('query','verify_archive'):{'action','archive','expected_digest'},
            ('invoke','verify_archive'):{'action','archive','expected_digest'},
            ('query','policies'):{'action'},
            ('query','reviews'):{'action','event_id','page','page_size'},
            ('query','checks'):{'action','page','page_size'},
            ('query','materials'):{'action','page','page_size'},
            ('invoke','save_policy'):{'action','expected_revision','settings'},
            ('invoke','append_review'):{'action','event_id','operation_id','note','status'},
            ('invoke','add_material'):{'action','kind','version','reference','note'},
            ('invoke','run_checks'):{'action'},
        }.get((operation,action))
        if fields is None or set(payload)-fields:raise ValueError('invalid_audit_request')
        if action=='page':
            return self.store.page(principal,**{k:v for k,v in payload.items() if k!='action'})
        if action=='detail':return self.store.detail(principal,payload.get('event_id',''))
        if action=='export':
            return self.store.export(principal,**{k:v for k,v in payload.items() if k!='action'})
        arguments={k:v for k,v in payload.items() if k!='action'}
        handlers={'policies':self.policies.read,'save_policy':self.policies.save,
                  'reviews':self.operations.reviews,
                  'append_review':self.operations.append_review,
                  'checks':self.operations.checks,'run_checks':self.operations.run_checks,
                  'materials':self.materials.read,'add_material':self.materials.add,
                  'export_archive':self.archives.export,'verify_archive':self.archives.verify}
        if action in handlers:
            try:return handlers[action](principal,**arguments)
            except TypeError:raise ValueError('invalid_audit_request') from None
        page=self.store.page(principal,page_size=1)
        return {'storage':'ready','event_total':page['total'],'policies':'draft_only',
                'archive':'authorized_export_and_verification','notifications':self.notifications.summary(principal),'materials':'templates_and_unverified_references'}


def create_plugin(context):return SecurityAuditPlugin(context)
