"""Offline archive checksums. Data access and trusted checkpoint custody are external.

Self consistency is not tamper-proof storage. Replacing an archive and its local
hash is detectable only against an independently retained trusted digest.
"""
import hashlib
import json
import re

_DOMAIN=b'DSH_SECURITY_AUDIT_ARCHIVE_V1\0'
_HEX=re.compile(r'[0-9a-f]{64}')

def _canonical(value):
    try:return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf-8')
    except (TypeError,ValueError,OverflowError,RecursionError):raise ValueError('invalid_audit_archive') from None

def build_archive(records):
    """Encode already authorized event projections; return archive and digest."""
    if type(records) is not list:raise ValueError('invalid_audit_archive')
    previous='0'*64;entries=[];seen=set()
    for value in records:
        if (type(value) is not dict or type(value.get('event_id')) is not str
                or not value['event_id'].strip() or len(value['event_id'])>160 or value['event_id'] in seen):
            raise ValueError('invalid_audit_archive_event')
        event=json.loads(_canonical(value))
        seen.add(event['event_id'])
        previous=hashlib.sha256(_DOMAIN+bytes.fromhex(previous)+_canonical(event)).hexdigest()
        entries.append({'event':event,'digest':previous})
    archive={'schema_version':1,'event_count':len(entries),'entries':entries,'head_digest':previous}
    return {'archive':archive,'digest':hashlib.sha256(_DOMAIN+_canonical(archive)).hexdigest()}

def verify_archive(archive,*,trusted_digest=None):
    """Check contents; report a checkpoint match only when supplied separately."""
    if (type(archive) is not dict or set(archive)!={'schema_version','event_count','entries','head_digest'}
            or type(archive['schema_version']) is not int or archive['schema_version']!=1
            or type(archive['event_count']) is not int or type(archive['entries']) is not list
            or archive['event_count']!=len(archive['entries'])):
        raise ValueError('invalid_audit_archive')
    events=[]
    for item in archive['entries']:
        if type(item) is not dict or set(item)!={'event','digest'}:raise ValueError('invalid_audit_archive')
        events.append(item['event'])
    expected=build_archive(events)
    if expected['archive']!=archive:raise ValueError('audit_archive_integrity_failed')
    if trusted_digest is not None:
        if type(trusted_digest) is not str or not _HEX.fullmatch(trusted_digest):raise ValueError('invalid_checkpoint_digest')
        if expected['digest']!=trusted_digest:raise ValueError('checkpoint_mismatch')
    return {'event_count':len(events),'digest':expected['digest'],
            'proof':'checkpoint_matched' if trusted_digest is not None else 'self_consistent'}


_MAX_EVENTS=10000
_MAX_BYTES=8*1024*1024


def _bounded_archive(archive):
    if (type(archive) is not dict or type(archive.get('entries')) is not list
            or len(archive['entries'])>_MAX_EVENTS
            or type(archive.get('event_count')) is not int
            or not 0<=archive['event_count']<=_MAX_EVENTS):
        raise ValueError('audit_archive_limit_or_format')
    if len(_canonical(archive))>_MAX_BYTES:raise ValueError('audit_archive_too_large_narrow_filters')


class Archives:
    """Own-store authorized projection; uploads are never trusted event ingestion."""
    def __init__(self,store):self.store=store

    def _scope(self,actor,scope,*,export=False):
        if self.store._actor(actor,export=export)[1]!=scope:
            raise PermissionError('audit_archive_scope_changed')

    def export(self,actor,*,filters=None,snapshot=None):
        from .store import _projection
        current,reference,where,parameters,scope=self.store._query(actor,filters or {},snapshot,export=True)
        records=[];size=0
        with self.store._connect() as conn:
            total=conn.execute('SELECT COUNT(*) FROM security_audit_events WHERE '+where,parameters).fetchone()[0]
            if total>_MAX_EVENTS:raise ValueError('audit_archive_too_large_narrow_filters')
            cursor=conn.execute('SELECT body FROM security_audit_events WHERE '+where+' ORDER BY seq',parameters)
            while rows:=cursor.fetchmany(100):
                self._scope(actor,scope,export=True)
                for row in rows:
                    record=_projection(json.loads(row['body']),scope)
                    size+=len(_canonical(record))
                    if size>_MAX_BYTES:raise ValueError('audit_archive_too_large_narrow_filters')
                    records.append(record)
        built=build_archive(records);_bounded_archive(built['archive'])
        self._scope(actor,scope,export=True)
        self.store._access(current,'audit.archive_export_prepared')
        self._scope(actor,scope,export=True)
        return {**built,'count':len(records),'snapshot':reference,'proof':'self_consistent','checkpoint_custody':'external_required'}

    def verify(self,actor,*,archive,expected_digest=None):
        current,scope=self.store._actor(actor)
        _bounded_archive(archive)
        for item in archive['entries']:
            if type(item) is not dict or type(item.get('event')) is not dict:raise ValueError('invalid_audit_archive')
            tenant=item['event'].get('tenant_id')
            if type(tenant) is not str:raise ValueError('invalid_audit_archive_scope')
            if scope!='*' and tenant!=scope:raise PermissionError('audit_archive_scope_denied')
        result=verify_archive(archive,trusted_digest=expected_digest)
        self._scope(actor,scope)
        self.store._access(current,'audit.archive_verified')
        self._scope(actor,scope)
        return {**result,'proof':'supplied_digest_matched' if expected_digest is not None else 'self_consistent',
                'checkpoint_custody':'unverified','imported':False}
