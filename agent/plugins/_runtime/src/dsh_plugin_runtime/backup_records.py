"""有限备份计划：插件只声明主记录/关联子集合/附件字段，SQL 由平台按计划生成。

插件不持有原数据库路径/Connection/SQL/WHERE；`build_specs` 由平台侧调用，把结构化计划
翻译为 backup_sqlite 需要的受限 WHERE，不暴露给插件。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from dataclasses import asdict
import hashlib
import json
import re
import time


@dataclass(frozen=True)
class LinkedTable:
    """关联子集合：child.parent_column == subject.id_column。"""
    table: str
    parent_column: str
    subject_column: str = "id"


@dataclass(frozen=True)
class AttachmentRef:
    """附件引用：主记录某列（csv 多值或 single 单值）引用 file.id。"""
    table: str
    column: str
    kind: str = "csv"  # "csv" | "single"


@dataclass(frozen=True)
class FinitePlan:
    subject_table: str
    subject_id_column: str = "id"
    tenant_column: str = "tenant"
    account_column: str = "account_id"
    linked: tuple = ()
    attachments: tuple = ()
    file_table: str = "file"
    folder_table: str = "folder"
    lifecycle_table: str = "file_lifecycle"


_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _ident(name, what):
    if not isinstance(name, str) or not _IDENT.match(name):
        raise ValueError(f"invalid_{what}")
    return name


def _validate_plan(plan: FinitePlan) -> None:
    for n, w in ((plan.subject_table, "subject_table"), (plan.subject_id_column, "subject_id_column"),
                 (plan.tenant_column, "tenant_column"), (plan.account_column, "account_column"),
                 (plan.file_table, "file_table"), (plan.folder_table, "folder_table"),
                 (plan.lifecycle_table, "lifecycle_table")):
        _ident(n, w)
    linked_seen = set()
    for link in plan.linked:
        _ident(link.table, "link_table")
        _ident(link.parent_column, "link_parent_column")
        _ident(link.subject_column, "link_subject_column")
        if link.table in linked_seen or link.table == plan.subject_table:
            raise ValueError("invalid_linked_table")
        linked_seen.add(link.table)
    att_seen = set()
    for a in plan.attachments:
        if a.table != plan.subject_table:
            raise ValueError("attachment_table_must_be_subject")
        _ident(a.column, "attachment_column")
        if a.kind not in ("csv", "single"):
            raise ValueError("invalid_attachment_kind")
        if (a.table, a.column) in att_seen:
            raise ValueError("duplicate_attachment")
        att_seen.add((a.table, a.column))


def _subject_where(plan: FinitePlan, subject) -> tuple[str, list]:
    scope = getattr(subject, "data_scope", "account")
    if scope == "tenant":
        return (f"{plan.tenant_column}=? AND {plan.account_column} != ''", [subject.tenant_id])
    return (f"{plan.tenant_column}=? AND {plan.account_column}=?", [subject.tenant_id, subject.account_id])


def build_specs(plan: FinitePlan, subject) -> dict:
    """平台侧把有限计划翻译为受限 WHERE（不返回给插件，也不接受插件自报 SQL）。"""
    _validate_plan(plan)
    where, args = _subject_where(plan, subject)
    subject_sql = f"SELECT {plan.subject_id_column} FROM {plan.subject_table} WHERE " + where
    specs = {plan.subject_table: (where, list(args))}
    for link in plan.linked:
        link_subject_sql = f"SELECT {link.subject_column} FROM {plan.subject_table} WHERE " + where
        specs[link.table] = (f"{link.parent_column} IN (" + link_subject_sql + ")", list(args))

    # 附件引用 → file.id 集合；再沿 folder/file_lifecycle 祖先闭包
    attach_or = " OR ".join(
        (f"instr(','||replace(r.{a.column},' ','')||',',','||f.id||',')>0" if a.kind == "csv"
         else f"r.{a.column}=f.id")
        for a in plan.attachments
    ) if plan.attachments else "0"
    files = '''WITH RECURSIVE related(id) AS (
        SELECT f.id FROM ''' + plan.file_table + ''' f JOIN ''' + plan.subject_table + ''' r ON
        (''' + attach_or + ''')
        WHERE ''' + where.replace(plan.tenant_column, "r." + plan.tenant_column).replace(plan.account_column, "r." + plan.account_column) + '''
        UNION SELECT l.parent_id FROM ''' + plan.lifecycle_table + ''' l JOIN related x ON l.file_id=x.id
        WHERE l.parent_id IS NOT NULL AND l.parent_id!='') SELECT id FROM related'''
    folders = '''WITH RECURSIVE related(id) AS (
        SELECT folder_id FROM ''' + plan.file_table + ''' WHERE id IN (''' + files + ''') AND folder_id IS NOT NULL
        UNION SELECT f.parent_id FROM ''' + plan.folder_table + ''' f JOIN related x ON f.id=x.id
        WHERE f.parent_id IS NOT NULL AND f.parent_id!='') SELECT id FROM related'''
    specs[plan.file_table] = ("id IN (" + files + ")", list(args))
    specs[plan.folder_table] = ("id IN (" + folders + ")", list(args))
    specs[plan.lifecycle_table] = ("file_id IN (" + files + ")", list(args))
    return specs


def plan_digest(plan: FinitePlan) -> str:
    payload = json.dumps(asdict(plan), sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class ScopeBinding:
    scope_id: str
    consumer: str
    db_path: str
    file_root: str
    digest: str
    name: str = "业务记录与原件"


class HandleRegistry:
    """Opaque handles retain their exact real provider/consumer until use ends."""
    def __init__(self):
        import threading
        self._handles={};self._resources={};self._lock=threading.RLock();self._closing=False;self._closed=False
        self._activity_lock=threading.Lock();self._handle_count=0

    def create(self,handle_id,actor,plugin_id,purpose,digest,scope_id,staging_path,ttl=300):
        from .public_services import current_service_binding
        if not handle_id or not actor or not plugin_id or not purpose:raise ValueError('invalid_handle_binding')
        with self._lock:
            if self._closing or self._closed:raise ValueError('handle_closed')
            if handle_id in self._handles:raise ValueError('invalid_handle_binding')
            binding=current_service_binding();resource=None
            if binding is not None:
                if binding._binding[0]!='record_backup' or binding._binding[1][0]!='platform-background-backup':
                    raise PermissionError('handle_binding_mismatch')
                resource=binding.retain(lambda capability:self.release(handle_id))
            self._handles[handle_id]={'actor':actor,'plugin_id':plugin_id,'purpose':purpose,
                'expires_at':time.monotonic()+ttl,'digest':digest,'scope_id':scope_id,
                'staging_path':staging_path,'sealed':True}
            if resource is not None:self._resources[handle_id]=resource
            self._publish_activity()
            return handle_id

    def _resolve(self,handle_id,actor,plugin_id,purpose,scope_id=None,digest=None):
        from .public_services import current_service_binding
        if self._closing or self._closed:raise PermissionError('handle_closed')
        h=self._handles.get(handle_id)
        if h is None:raise PermissionError('handle_not_found')
        if h['expires_at']<time.monotonic():
            self.release(handle_id);raise PermissionError('handle_expired')
        if h['actor']!=actor or h['plugin_id']!=plugin_id or h['purpose']!=purpose:raise PermissionError('handle_binding_mismatch')
        if scope_id is not None and h['scope_id']!=scope_id:raise PermissionError('handle_scope_mismatch')
        if digest is not None and h['digest']!=digest:raise PermissionError('handle_digest_mismatch')
        resource=self._resources.get(handle_id)
        if resource is not None:resource.check(current_service_binding())
        return h

    def resolve(self,handle_id,actor,plugin_id,purpose,scope_id=None,digest=None):
        with self._lock:return self._resolve(handle_id,actor,plugin_id,purpose,scope_id,digest)

    def use(self,handle_id,actor,plugin_id,purpose,scope_id=None,digest=None):
        from contextlib import contextmanager
        @contextmanager
        def physical_use():
            with self._lock:yield self._resolve(handle_id,actor,plugin_id,purpose,scope_id,digest)
        return physical_use()

    def release(self,handle_id):
        # A concurrent physical snapshot/restore holds this lock until it ends.
        with self._lock:
            resource=self._resources.get(handle_id)
            if resource is not None:resource.release()
            # Keep both retry entries and the activity count until release
            # succeeds; no executor operation runs under the short count lock.
            self._handles.pop(handle_id,None)
            self._resources.pop(handle_id,None)
            self._publish_activity()

    def close(self):
        self._closing=True
        with self._lock:
            self._closed=True
            for handle_id in tuple(self._handles):self.release(handle_id)

    def _publish_activity(self):
        # Called only while holding the physical handle lock. Readers never
        # acquire that lock or call executor code while holding this short lock.
        with self._activity_lock:self._handle_count=len(self._handles)

    def activity(self):
        with self._activity_lock:return self._handle_count


class RecordBackupCapability:
    """Typed owned handle lifetime; subclasses implement the approved finite data."""
    def close(self):self.handle_registry.close()
    def provider_activity(self):return self.handle_registry.activity()


class _ManagedRecordBackup:
    def __init__(self,reference,scope):self._reference,self._scope=reference,scope
    def _call(self,method,*args):
        reference=self._reference
        result=None
        try:
            with reference._executor._service_lease(reference._binding):
                values=reference._executor._service_target(reference._binding,())
                target=values.get(self._scope) if isinstance(values,dict) else None
                if not isinstance(target,RecordBackupCapability):raise ValueError('record_backup_scope_forbidden')
                result=getattr(target,method)(*args)
        except RuntimeError as error:
            # A committed restore returns its definite receipt even if the
            # lease detects cancellation/generation expiry on its way out.
            if not (method=='restore_handle' and isinstance(result,dict) and result.get('ok') is True
                    and str(error) in {'request_cancelled','request_timeout','provider_generation_expired','consumer_generation_expired'}):raise
        return result
    def snapshot_handle(self,principal,handle):return self._call('snapshot_handle',principal,handle)
    def validate_handle(self,principal,handle):return self._call('validate_handle',principal,handle)
    def restore_handle(self,principal,handle,revision,budget=None):return self._call('restore_handle',principal,handle,revision,budget)


def record_backup_service(value,scope):
    """Finite record-only capability. No arbitrary paths, factories or unwrap."""
    from .public_services import _ServiceReference
    if type(value) is _ServiceReference:
        if value._path or value._binding[0]!='record_backup' or value._binding[1][0]!='platform-background-backup':
            raise ValueError('record_backup_scope_forbidden')
        consumer=value._binding[2]
        if consumer is not None and scope!=consumer[0]:raise ValueError('record_backup_scope_forbidden')
        with value._executor._service_lease(value._binding):
            values=value._executor._service_target(value._binding,())
            if not isinstance(values,dict) or not isinstance(values.get(scope),RecordBackupCapability):
                raise ValueError('record_backup_scope_forbidden')
        return _ManagedRecordBackup(value,scope)
    # Existing explicit un-managed host compatibility, not a managed fallback.
    return value.get(scope) if isinstance(value,dict) else None
