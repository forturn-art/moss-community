"""文件按用户分享与转存独立副本（maintenance）：platform.files.share.v1。"""
from __future__ import annotations

import shutil
import hashlib
import weakref
import sqlite3
from contextlib import contextmanager
from dsh_plugin_runtime.public_services import validate_rule_dto
from dsh_plugin_runtime.governance_usage import active_plugin
from pathlib import Path
from dsh_plugin_runtime.host import require_principal

from dsh_plugin_runtime.public_services import ServiceDescriptor


_BINDINGS=weakref.WeakKeyDictionary()


def bind_file_share_service(service,dispatch):
    """Root assembly only; the public facade exposes no binding/issuer method."""
    if active_plugin.get() is not None:raise PermissionError('trusted_action_platform_only')
    from dsh_plugin_runtime.public_services import _ServiceReference
    if type(service) is _ServiceReference:
        binding=service._binding
        if service._path or binding[0]!='file_share' or binding[2] is not None:raise PermissionError('trusted_file_share_binding_required')
        with service._executor._service_lease(binding):
            target=service._executor._service_target(binding,())
            if type(target) is not FileShareService:raise PermissionError('trusted_file_share_binding_required')
            bind_file_share_service(target,dispatch)
        return
    if type(service) is not FileShareService:return
    if not callable(dispatch):raise ValueError('file_share_binding_required')
    previous=_BINDINGS.get(service)
    if previous is not None and previous!=dispatch:raise ValueError('file_share_already_bound')
    _BINDINGS[service]=dispatch


class FileShareService:
    def __init__(self, db_path=None, files_root=None):
        self._db_path = db_path
        self._files_root = files_root
        self._closed = False

    def close(self):
        self._closed=True
        _BINDINGS.pop(self,None)

    @staticmethod
    @contextmanager
    def _owned(store):
        try:yield store
        finally:store._conn.close()

    def _legacy_plan(self,request,facts,principal):
        if self._closed:return {'error_code':'file_share_service_closed'}
        dispatch=_BINDINGS.get(self)
        if dispatch is None:return {'error_code':'file_share_service_not_bound'}
        try:
            value=validate_rule_dto({'schema_version':1,'action':'legacy_file_plan','request':request,'facts':facts})
            response=dispatch(value['request'],require_principal(principal),legacy_facts=value['facts'])
        except (ValueError,PermissionError,RuntimeError):return {'error_code':'file_share_denied'}
        if type(response) is not dict or response.get('ok') is not True:
            return {'error_code':'file_share_denied'}
        result=validate_rule_dto({'schema_version':1,'action':'legacy_file_plan','result':response.get('result')},response=True,expected_action='legacy_file_plan')['result']
        if set(result)=={'error_code'} and result['error_code'] not in {'forbidden','invalid_recipients','invalid_recipient','source_missing','quota_exceeded'}:return {'error_code':'invalid_legacy_file_plan'}
        return result

    @staticmethod
    def _file_fact(file_id,*,owner=False,accessible=False,source_exists=False):
        return {'file_id':file_id,'owner':owner,'accessible':accessible,'source_exists':source_exists}

    def _use_hosted(self):
        from ..library_migration import library_active
        from ..store import DB_PATH
        return library_active(self._db_path or DB_PATH)

    def _hosted(self,request,principal):
        dispatch=_BINDINGS.get(self)
        if dispatch is None:return {'ok':False,'error':'file_share_service_not_bound'}
        try:
            result=dispatch(request,require_principal(principal))
            if not isinstance(result,dict) or result.get('ok') is not True:
                return {'ok':False,'error':result.get('error','file_share_failed') if isinstance(result,dict) else 'file_share_failed'}
            return result['result']
        except (ValueError,PermissionError,RuntimeError):return {'ok':False,'error':'file_share_denied'}

    def _store(self):
        from ..store import FileStore
        return FileStore(self._db_path) if self._db_path else FileStore()

    def _disk(self, fid: str, name: str):
        from ..store import file_disk_path
        p = file_disk_path(fid, name)
        if self._files_root is not None:
            p = self._files_root / p.name
        return p

    def _can_access(self, store, fid: str, principal) -> bool:
        require_principal(principal)
        f = store.get(fid)
        if f is None or f.get("tenant") != principal.tenant_id:
            return False
        owner = str(f.get("owner_account_id") or "")
        if owner and owner == getattr(principal, "account_id", ""):
            return True
        if f.get("shared"):
            return True
        return getattr(principal, "account_id", "") in store.shared_with(fid)

    def share(self, file_id: str, recipient_ids: list[str], principal) -> dict:
        require_principal(principal)
        if self._closed:return {'ok':False,'error':'file_share_service_closed'}
        if self._use_hosted():return self._hosted({'action':'share','file_id':file_id,'recipient_ids':recipient_ids},principal)
        if not isinstance(file_id,str):return {'ok':False,'error':'file_not_found'}
        with self._owned(self._store()) as store:
            file=store.get(file_id)
            if file is None or file.get('tenant')!=principal.tenant_id:return {'ok':False,'error':'file_not_found'}
            if not file.get('owner_account_id') or file['owner_account_id']!=principal.account_id:return {'ok':False,'error':'forbidden'}
            if type(recipient_ids) is not list or not 1<=len(recipient_ids)<=1000 or any(not isinstance(item,str) or not item.strip() or len(item)>200 for item in recipient_ids):
                return {'ok':False,'error':'invalid_recipients'}
            from ..store import TenantStore
            with self._owned(TenantStore(store.db_path)) as accounts:
                recipients=[]
                for recipient in recipient_ids:
                    account=accounts.get_account(recipient)
                    recipients.append({'id':recipient,'active':bool(account and account.get('tenant_id')==principal.tenant_id and account.get('status')=='active')})
                facts={'file':self._file_fact(file_id,owner=True,accessible=True),'recipients':recipients,'copy':None}
                plan=self._legacy_plan({'action':'share','file_id':file_id,'recipient_ids':recipient_ids},facts,principal)
                if set(plan)=={'error_code'}:return {'ok':False,'error':plan['error_code']}
                if plan!={'mode':'share_grant','file_id':file_id,'recipient_ids':list(dict.fromkeys(recipient_ids))}:return {'ok':False,'error':'invalid_legacy_file_plan'}
                current=store.get(file_id)
                if current is None or current.get('tenant')!=principal.tenant_id or current.get('owner_account_id')!=principal.account_id:return {'ok':False,'error':'forbidden'}
                for recipient in plan['recipient_ids']:
                    account=accounts.get_account(recipient)
                    if not account or account.get('tenant_id')!=principal.tenant_id or account.get('status')!='active':return {'ok':False,'error':'invalid_recipient'}
                store.grant_share(file_id,plan['recipient_ids'])
                return {'ok':True,'file_id':file_id,'recipients':store.shared_with(file_id)}

    def copy(self, file_id: str, principal) -> dict:
        require_principal(principal)
        if self._closed:return {'ok':False,'error':'file_share_service_closed'}
        if self._use_hosted():return self._hosted({'action':'copy','file_id':file_id},principal)
        from ..store import StorageControlStore
        from ..library_datasets import LibraryQuotaLease
        store = self._store()
        quota = None
        publication_started = False
        lease = LibraryQuotaLease(Path(store.db_path).parent / "datasets")
        new = None
        dst = None
        committed = False
        try:
            try:
                lease.acquire()
            except BlockingIOError:
                return {"ok": False, "error": "allocation_busy"}
            f = store.get(file_id)
            if f is None or not self._can_access(store, file_id, principal):
                return {"ok": False, "error": "forbidden"}
            src = self._disk(f["id"], f["name"])
            if not src.is_file():
                return {"ok": False, "error": "source_missing"}
            def digest(path):
                h = hashlib.sha256()
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        h.update(block)
                return h.hexdigest()
            size = src.stat().st_size
            content_hash = digest(src)
            existing = store.find_by_hash(content_hash, principal.tenant_id, principal.account_id)
            existing_path=self._disk(existing['id'],existing['name']) if existing is not None else None
            duplicate_valid=bool(existing_path is not None and existing_path.is_file() and digest(existing_path)==content_hash)
            quota=StorageControlStore(store.db_path)
            cfg=quota.get_config(principal.tenant_id)['library']
            usage=quota.library_usage(principal.tenant_id,principal.account_id)
            facts={'file':self._file_fact(file_id,owner=f.get('owner_account_id')==principal.account_id,accessible=True,source_exists=True),'recipients':[],
                'copy':{'size_bytes':size,'duplicate_id':existing['id'] if existing is not None else None,'duplicate_valid':duplicate_valid,
                        'quota_count':usage['count'],'quota_size_bytes':usage['size_bytes'],'count_limit':cfg.get('count_limit'),'size_limit_bytes':cfg.get('size_limit_bytes')}}
            plan=self._legacy_plan({'action':'copy','file_id':file_id},facts,principal)
            if set(plan)=={'error_code'}:return {'ok':False,'error':plan['error_code']}
            if plan=={'mode':'copy_duplicate','file_id':file_id,'copy_id':existing['id'] if existing is not None else None} and duplicate_valid:
                if not self._can_access(store,file_id,principal):raise PermissionError('share_revoked')
                publication_started=True
                saved=store.save_file(existing['id'])
                if saved is not None and existing_path.is_file():return {'ok':True,'copy_id':existing['id'],'name':existing['name'],'owner':principal.account_id,'duplicate':True}
                raise OSError('duplicate_changed')
            if plan!={'mode':'copy_publish','file_id':file_id}:return {'ok':False,'error':'invalid_legacy_file_plan'}
            # Final root hard limit is authoritative even if a rule process is faulty.
            cfg=quota.get_config(principal.tenant_id)['library'];usage=quota.library_usage(principal.tenant_id,principal.account_id)
            if (cfg.get('count_limit') is not None and usage['count']+1>cfg['count_limit'] or cfg.get('size_limit_bytes') is not None and usage['size_bytes']+size>cfg['size_limit_bytes']):return {'ok':False,'error':'quota_exceeded'}
            new = store.define(
                name=f["name"], type=f.get("type", ""), size=f"{size / 1024:.1f} KB",
                source="", tenant=principal.tenant_id, owner_account_id=principal.account_id,
                size_bytes=size)
            dst = self._disk(new["id"], new["name"])
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            if not self._can_access(store, file_id, principal):
                raise PermissionError("share_revoked")
            if dst.stat().st_size != size or digest(dst) != content_hash:
                raise OSError("source_changed")
            publication_started = True
            store.update_size(new["id"], new["size"], size, content_hash)
            committed = True
            return {"ok": True, "copy_id": new["id"], "name": new["name"], "owner": principal.account_id}
        except (OSError, PermissionError, sqlite3.Error):
            if publication_started:return {'ok':False,'error':'copy_commit_unknown','copy_id':new['id'] if new is not None else existing['id']}
            return {"ok": False, "error": "copy_failed"}
        finally:
            try:
                if new is not None and not committed and not publication_started:
                    if dst is not None:
                        dst.unlink(missing_ok=True)
                    store.delete(new["id"])
            finally:
                try:lease.close()
                finally:
                    try:
                        if quota is not None:quota._conn.close()
                    finally:store._conn.close()

    def revoke(self, file_id: str, principal) -> dict:
        require_principal(principal)
        if self._closed:return {'ok':False,'error':'file_share_service_closed'}
        if self._use_hosted():return self._hosted({'action':'revoke','file_id':file_id},principal)
        with self._owned(self._store()) as store:
            file=store.get(file_id)
            if file is None or file.get('tenant')!=principal.tenant_id:return {'ok':False,'error':'file_not_found'}
            if not file.get('owner_account_id') or file['owner_account_id']!=principal.account_id:return {'ok':False,'error':'forbidden'}
            plan=self._legacy_plan({'action':'revoke','file_id':file_id},{'file':self._file_fact(file_id,owner=True,accessible=True),'recipients':[],'copy':None},principal)
            if set(plan)=={'error_code'}:return {'ok':False,'error':plan['error_code']}
            if plan!={'mode':'revoke_grants','file_id':file_id}:return {'ok':False,'error':'invalid_legacy_file_plan'}
            current=store.get(file_id)
            if current is None or current.get('tenant')!=principal.tenant_id or current.get('owner_account_id')!=principal.account_id:return {'ok':False,'error':'forbidden'}
            store.revoke_share(file_id)
            return {'ok':True,'file_id':file_id}

    def can_access(self, file_id: str, principal) -> bool:
        if self._closed:return False
        if self._use_hosted():
            from .library_files import HostedFileAccessService
            try:
                HostedFileAccessService().invoke({'action':'describe','file_ref':file_id},principal)
                return True
            except ValueError:return False
        if self._closed:return False
        with self._owned(self._store()) as store:return self._can_access(store,file_id,principal)


CORDIS_OWNER='platform-file-sharing'
DEPENDENCIES=('platform.identity.directory.v1',)
DESCRIPTORS = (ServiceDescriptor("platform.files.share.v1", "file_share", "platform.files", "request"),)


def create(options):
    service=FileShareService(options.get('db_path'),options.get('files_root'))
    dispatch=options.get('_trusted_file_share_dispatch')
    if dispatch is not None:bind_file_share_service(service,dispatch)
    return {'file_share':service}
