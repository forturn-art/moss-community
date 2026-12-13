"""Trusted frozen-source adoption into the existing storage budget ledger.

Not a ServiceDescriptor/RPC: the root migration command owns the write freeze,
verified export and inactive target. Plugin code receives only ledger receipts.
"""
from datetime import datetime, timezone
import json
import re
import uuid
import sqlite3
from contextlib import closing

from dsh_plugin_runtime.governance_usage import active_plugin
from dsh_plugin_runtime.host import Principal
from .storage_budget import StorageBudgetService, StorageBudgetError, _digest, _identifier, _check_limits, _execution_limits


def _root(service, source_epoch, manifest_sha256):
    if active_plugin.get() is not None:raise PermissionError('migration_platform_only')
    if not isinstance(service,StorageBudgetService):raise ValueError('migration_budget_unavailable')
    _identifier(source_epoch,'migration_epoch')
    if not isinstance(manifest_sha256,str) or re.fullmatch(r'[0-9a-f]{64}',manifest_sha256) is None:
        raise ValueError('migration_manifest_changed')


def _schema(db):
    StorageBudgetService._ensure_schema(db)
    db.execute('''CREATE TABLE IF NOT EXISTS storage_budget_migration_object(
        kind TEXT NOT NULL,object_id TEXT NOT NULL,source_epoch TEXT NOT NULL,
        manifest_sha256 TEXT NOT NULL,tenant_id TEXT NOT NULL,account_id TEXT NOT NULL,
        source_json TEXT NOT NULL,lifecycle_json TEXT NOT NULL,source_digest TEXT NOT NULL,
        resource_id TEXT NOT NULL,reservation_id TEXT NOT NULL,state TEXT NOT NULL,
        receipt_json TEXT NOT NULL,PRIMARY KEY(kind,object_id))''')
    db.execute("CREATE TABLE IF NOT EXISTS storage_budget_migration_event(seq INTEGER PRIMARY KEY AUTOINCREMENT,source_epoch TEXT NOT NULL,manifest_sha256 TEXT NOT NULL,object_id TEXT NOT NULL,action TEXT NOT NULL,receipt_json TEXT NOT NULL,created_at TEXT NOT NULL)")


def _event(db,epoch,manifest,fid,action,receipt):
    db.execute('INSERT INTO storage_budget_migration_event(source_epoch,manifest_sha256,object_id,action,receipt_json,created_at) VALUES(?,?,?,?,?,?)',
        (epoch,manifest,fid,action,json.dumps(receipt,sort_keys=True),datetime.now(timezone.utc).isoformat()))


_RESOURCE_SOURCES = {
    'dataset': ('index.sqlite','dataset_transaction','id','dataset'),
    'template': ('index.sqlite','dataset_template','id','dataset-template'),
    'scan': ('calculation-grants/index.sqlite','scan_grant','scan_ref','dataset-scan'),
}


def _object_id(item):
    return item['source']['scan_ref' if item.get('kind')=='scan' else 'id']


def _scope(item):
    row=item['source']
    return row['tenant'],row['owner_account_id' if item.get('kind','file')=='file' else 'owner']


def _verified_resources(verify_resources, source_epoch, manifest_sha256):
    """Root constructor authority, just like verify_frozen; never an RPC field.

    The trusted producer must fully verify the original bundle. Structural/hash
    checks here bind its frozen result, not authenticate arbitrary Python code.
    """
    if not callable(verify_resources):raise ValueError('migration_resource_verifier_required')
    raw=verify_resources(source_epoch,manifest_sha256)
    if not isinstance(raw,bytes):raise ValueError('migration_invalid_resource_projection')
    projection=json.loads(raw)
    if (not isinstance(projection,dict) or set(projection)!={'source_epoch','manifest_sha256','objects','quarantine'}
            or projection['source_epoch']!=source_epoch or projection['manifest_sha256']!=manifest_sha256
            or not isinstance(projection['objects'],list) or not isinstance(projection['quarantine'],list)):
        raise ValueError('migration_invalid_resource_projection')
    return projection['objects']


def _accounting(item):
    # Exactly the original authoritative baseline; payload quantities are not
    # allowed to discount it. Any later policy reclassification is a separate
    # normal budget resize, subject to current admission.
    from .store import _parse_size_bytes
    source=item['source'];life=item['lifecycle'] or {}
    kind=item.get('kind','file')
    if kind!='file':
        if kind=='dataset':expected=(source['bytes'] if source['state']=='committed' else source['bytes']*2,1,0 if source['state']=='committed' else source['bytes'])
        elif kind=='template':expected=(source['bytes'],1,0)
        elif kind=='scan' and source['state'] in ('preparing','open','cleanup_pending'):expected=(source['reserved_bytes'],0,source['reserved_bytes'])
        else:raise StorageBudgetError('migration_accounting_mismatch')
        if (item['size_bytes'],item['count'],item['temporary_bytes'])!=expected:raise StorageBudgetError('migration_accounting_mismatch')
        return
    size=int(source.get('size_bytes') or 0)
    if size<=0:size=_parse_size_bytes(source.get('size'))
    temporary=int(source.get('size_bytes') or 0) if life.get('policy')=='excel-intake' and life.get('lifecycle')!='saved' else 0
    if (item['size_bytes'],item['count'],item['temporary_bytes'])!=(size,1,temporary):
        raise StorageBudgetError('migration_accounting_mismatch')


def _live_source(service, db, item):
    expected=item['source'];fid=_object_id(item)
    kind=item.get('kind','file')
    if kind!='file':
        relative,table,key,purpose=_RESOURCE_SOURCES[kind]
        database,_=service._paths();path=database.parent/'datasets'/relative
        if path.is_symlink() or path.parent.is_symlink():raise StorageBudgetError('migration_source_changed')
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as source_db:
            source_db.row_factory=sqlite3.Row;row=source_db.execute('SELECT * FROM '+table+' WHERE '+key+'=?',(fid,)).fetchone()
        if row is None or _digest(dict(row))!=_digest(expected) or item['lifecycle'] is not None or item['purpose']!=purpose:
            raise StorageBudgetError('migration_source_changed')
        return {**dict(row),'id':fid,'owner_account_id':row['owner']}
    row=db.execute('SELECT * FROM file WHERE id=?',(fid,)).fetchone()
    life=(db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
          if service._table_exists(db,'file_lifecycle') else None)
    if (row is None or _digest(dict(row))!=_digest(expected)
            or _digest(dict(life) if life else None)!=_digest(item['lifecycle'])):
        raise StorageBudgetError('migration_source_changed')
    if life is not None and life['lifecycle']=='expired':raise StorageBudgetError('migration_expired_asset')
    return row


def _policy(service, db, principal):
    service._authorize(db,principal)
    config=service._policy_config(db,principal.tenant_id)
    policy=service._policy(config)
    policy['tenant_policy']=service._tenant_policy(db,config)
    policy['policy_digest']=_digest({**service._policy_identity(policy),'tenant_policy':policy['tenant_policy']})
    policy['policy_version']='sha256:'+policy['policy_digest']
    return policy


def adopt_files(service, objects, *, source_epoch, manifest_sha256, cancel_event=None, deadline=None):
    if not isinstance(objects,list) or any('kind' in item for item in objects):raise ValueError('migration_invalid_transfer')
    return _adopt(service,objects,source_epoch=source_epoch,manifest_sha256=manifest_sha256,
        cancel_event=cancel_event,deadline=deadline)


def adopt_resources(service, objects, *, source_epoch, manifest_sha256, verify_frozen, verify_resources=None, cancel_event=None, deadline=None):
    _root(service,source_epoch,manifest_sha256)
    expected=_verified_resources(verify_resources,source_epoch,manifest_sha256)
    if _digest(objects)!=_digest(expected):raise ValueError('migration_resource_projection_changed')
    objects=expected
    if not callable(verify_frozen) or verify_frozen() is not True:raise ValueError('migration_write_freeze_required')
    return _adopt(service,objects,source_epoch=source_epoch,manifest_sha256=manifest_sha256,
        verify_frozen=verify_frozen,cancel_event=cancel_event,deadline=deadline)


def _adopt(service, objects, *, source_epoch, manifest_sha256, verify_frozen=None, cancel_event=None, deadline=None):
    """All supplied source rows transfer atomically; replay keeps original receipts.

    Exact old rows/lifecycles are checked again inside the single budget writer.
    No data file is moved/deleted here and no arbitrary tenant RPC is added.
    """
    _root(service,source_epoch,manifest_sha256)
    if not isinstance(objects,list) or not objects:raise ValueError('migration_empty_transfer')
    objects=json.loads(json.dumps(objects))
    seen=set();resources=set()
    for item in objects:
        if set(item)-{'kind'}!={'source','lifecycle','resource_id','purpose','size_bytes','count','temporary_bytes'} or item.get('kind','file') not in ('file',*_RESOURCE_SOURCES):
            raise ValueError('migration_invalid_transfer')
        fid=_object_id(item);resource=_identifier(item['resource_id'],'resource_id')
        if fid in seen or resource in resources:raise ValueError('migration_id_conflict')
        seen.add(fid);resources.add(resource)
        if (item['purpose'] not in ('library-upload','library-asset','dataset','dataset-template','dataset-scan') or type(item['count']) is not int or item['count'] not in (0,1)
                or any(type(item[k]) is not int or item[k]<0 for k in ('size_bytes','temporary_bytes'))
                or item['temporary_bytes']>item['size_bytes']):
            raise ValueError('migration_invalid_transfer')
    database,datasets=service._paths()
    scopes={Principal(*_scope(item),frozenset()) for item in objects}
    def authorized(db):
        if verify_frozen is not None and verify_frozen() is not True:raise ValueError('migration_write_freeze_required')
        for principal in scopes:service._authorize(db,principal)
    with _execution_limits(cancel_event,deadline),service._write_db(database,before_commit=authorized) as db:
        _schema(db);policies={p:_policy(service,db,p) for p in scopes}
        before={p:service._sum_usage(service._legacy_usage(db,database,datasets,p.tenant_id,p.account_id),
            service._ledger_usage(db,p.tenant_id,p.account_id)) for p in scopes}
        tenant_before={p.tenant_id:service._tenant_usage(db,database,datasets,p.tenant_id) for p in scopes}
        result={}
        for item in objects:
            _check_limits();row=_live_source(service,db,item);_accounting(item);fid=row['id'];kind=item.get('kind','file')
            principal=Principal(row['tenant'],row['owner_account_id'],frozenset());policy=policies[principal]
            source_digest=_digest(item)
            previous=db.execute("SELECT * FROM storage_budget_migration_object WHERE kind=? AND object_id=?",(kind,fid)).fetchone()
            if previous is not None:
                if (previous['source_epoch']!=source_epoch or previous['manifest_sha256']!=manifest_sha256
                        or previous['source_digest']!=source_digest or previous['state'] not in ('adopted','rolled_back')):
                    raise StorageBudgetError('migration_id_conflict')
                if previous['state']=='adopted':
                    result[fid]=json.loads(previous['receipt_json']);continue
                original=json.loads(previous['receipt_json'])
                released=db.execute('SELECT * FROM storage_budget_reservation WHERE reservation_id=?',(previous['reservation_id'],)).fetchone()
                if (released is None or released['state']!='released' or released['revision']!=original['revision']+1
                        or released['resource_id']!=item['resource_id']
                        or db.execute("SELECT 1 FROM storage_budget_reservation WHERE provider_id='resource-library' AND resource_id=? AND state!='released'",(item['resource_id'],)).fetchone()):
                    raise StorageBudgetError('migration_rollback_conflict')
                changed=db.execute("UPDATE storage_budget_reservation SET state=?,revision=revision+1,policy_digest=?,updated_at=? WHERE reservation_id=? AND revision=? AND state='released'",
                    (original['state'],policy['policy_digest'],datetime.now(timezone.utc).isoformat(),released['reservation_id'],released['revision'])).rowcount
                if changed!=1:raise StorageBudgetError('migration_rollback_conflict')
                current=db.execute('SELECT * FROM storage_budget_reservation WHERE reservation_id=?',(released['reservation_id'],)).fetchone()
                receipt=service._receipt(current,policy)
                db.execute("UPDATE storage_budget_migration_object SET state='adopted',receipt_json=? WHERE kind=? AND object_id=?",(json.dumps(receipt,sort_keys=True),kind,fid))
                _event(db,source_epoch,manifest_sha256,fid,'re_adopt',receipt)
                result[fid]=receipt;continue
            if db.execute("SELECT 1 FROM storage_budget_reservation WHERE provider_id='resource-library' AND resource_id=? AND state!='released'",(item['resource_id'],)).fetchone():
                raise StorageBudgetError('migration_target_conflict')
            now=datetime.now(timezone.utc).isoformat();reservation=uuid.uuid4().hex
            key=service._key_hash('migration:'+source_epoch+':'+fid)
            state='reserved' if item['temporary_bytes'] else 'committed'
            db.execute('INSERT INTO storage_budget_reservation VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (reservation,row['tenant'],row['owner_account_id'],'resource-library',item['resource_id'],
                 key,source_digest,item['purpose'],state,item['size_bytes'],item['count'],item['temporary_bytes'],
                 1,policy['policy_digest'],now,now))
            created=db.execute('SELECT * FROM storage_budget_reservation WHERE reservation_id=?',(reservation,)).fetchone()
            receipt=service._receipt(created,policy)
            db.execute('INSERT INTO storage_budget_migration_object VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (kind,fid,source_epoch,manifest_sha256,row['tenant'],row['owner_account_id'],
                 json.dumps(item['source'],sort_keys=True),json.dumps(item['lifecycle'],sort_keys=True),source_digest,
                 item['resource_id'],reservation,'adopted',json.dumps(receipt,sort_keys=True)))
            _event(db,source_epoch,manifest_sha256,fid,'adopt',receipt)
            result[fid]=receipt
        for principal in scopes:
            after=service._sum_usage(service._legacy_usage(db,database,datasets,principal.tenant_id,principal.account_id),
                service._ledger_usage(db,principal.tenant_id,principal.account_id))
            service._check_capacity(policies[principal],before[principal],after)
            service._check_capacity(policies[principal]['tenant_policy'],tenant_before[principal.tenant_id],
                service._tenant_usage(db,database,datasets,principal.tenant_id))
        return result


def rollback_files(service, *, source_epoch, manifest_sha256, verify_inactive):
    """Pre-activation compensation only; advanced consumer receipts fail closed.

    Caller must retain the original frozen source and charge physical copies.
    This does not erase target data or replay any post-cutover writes.
    """
    _root(service,source_epoch,manifest_sha256)
    if not callable(verify_inactive) or verify_inactive() is not True:
        raise ValueError('migration_target_active')
    database,_=service._paths()
    with service._write_db(database) as db:
        _schema(db)
        rows=db.execute("SELECT * FROM storage_budget_migration_object WHERE source_epoch=? AND manifest_sha256=? AND state='adopted'",(source_epoch,manifest_sha256)).fetchall()
        for old in rows:
            original_source=json.loads(old['source_json'])
            _live_source(service,db,{'kind':old['kind'],'source':original_source,'lifecycle':json.loads(old['lifecycle_json']),
                'purpose':_RESOURCE_SOURCES[old['kind']][3] if old['kind']!='file' else json.loads(old['receipt_json'])['purpose']})
            receipt=db.execute('SELECT * FROM storage_budget_reservation WHERE reservation_id=?',(old['reservation_id'],)).fetchone()
            original=json.loads(old['receipt_json'])
            if (receipt is None or receipt['revision']!=original['revision']
                    or receipt['state']!=original['state'] or receipt['resource_id']!=old['resource_id']):
                raise StorageBudgetError('migration_rollback_conflict')
        for old in rows:
            db.execute("UPDATE storage_budget_reservation SET state='released',revision=revision+1,updated_at=? WHERE reservation_id=?",
                (datetime.now(timezone.utc).isoformat(),old['reservation_id']))
            db.execute("UPDATE storage_budget_migration_object SET state='rolled_back' WHERE kind=? AND object_id=?",(old['kind'],old['object_id']))
            released=db.execute('SELECT * FROM storage_budget_reservation WHERE reservation_id=?',(old['reservation_id'],)).fetchone()
            policy={'policy_version':'sha256:'+released['policy_digest'],'policy_digest':released['policy_digest']}
            _event(db,source_epoch,manifest_sha256,old['object_id'],'rollback',service._receipt(released,policy))
        return {'rolled_back':len(rows)}
