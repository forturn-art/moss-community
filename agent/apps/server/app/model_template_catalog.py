"""Finite non-secret templates from the host's approved immutable deployment catalog."""
from collections.abc import Mapping
from copy import copy, deepcopy
import hashlib,json,re
from .model_catalog_store import ModelCatalogError

_ERROR='model_templates_unavailable'
OCR_ARCHIVED = object()
# Existing config authority only; declarations/requests cannot grant a new namespace.
AUTHORIZED_TEMPLATE_BINDINGS={'ocr-config':{'owner':'ocr','namespace':'ocr'}}
_FIELDS={'record_id','storage_id','name','model','api_base','protocol','location','credential_fields','immutable_fields','editable_fields','deletable','initial_values'}
def _fail():raise ModelCatalogError(_ERROR)
def _hash(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

class TemplateSnapshot:
    def __init__(self,manifest):
        from dsh_plugin_runtime.host import Manifest
        if type(manifest) is not Manifest or manifest.metadata.get('plugin_type')!=manifest.plugin_id:_fail()
        value=deepcopy(manifest.metadata.get('hosting',{}).get('special_model_templates'))
        binding=AUTHORIZED_TEMPLATE_BINDINGS.get(value.get('config_id')) if type(value) is dict else None
        if binding is None or manifest.plugin_id!=binding['owner']:_fail()
        if type(value) is not dict or set(value)!={'schema_version','namespace','config_id','records','legacy_group'} or type(value['schema_version']) is not int or value['schema_version']!=1 or value['namespace']!=binding['namespace']:_fail()
        if len(json.dumps(value,ensure_ascii=False).encode())>16384:_fail()
        rows=value['records'];seen=set();storage=set()
        if type(rows) is not list or not 1<=len(rows)<=16:_fail()
        for row in rows:
            if type(row) is not dict or set(row)!=_FIELDS:_fail()
            for key in ('record_id','storage_id','name','model','api_base','protocol','location'):
                if type(row[key]) is not str or len(row[key])>1024 or any(ord(c)<32 for c in row[key]):_fail()
            if not re.fullmatch('[a-z][a-z0-9_-]{0,63}',row['storage_id']) or row['record_id']!=value['namespace']+'.'+row['storage_id'] or row['record_id'] in seen or row['storage_id'] in storage:_fail()
            seen.add(row['record_id']);storage.add(row['storage_id'])
            if row['location'] not in {'cloud','local'} or type(row['deletable']) is not bool:_fail()
            for field in ('credential_fields','immutable_fields','editable_fields'):
                if type(row[field]) is not list or len(row[field])!=len(set(row[field])) or any(type(x) is not str for x in row[field]):_fail()
            if set(row['credential_fields'])-{'api_key'} or row['immutable_fields']!=['name','model','api_base','protocol','location'] or row['editable_fields']!=['enabled','credentials']:_fail()
            initial=row['initial_values']
            if type(initial) is not dict or set(initial)-{'enabled','priority'} or type(initial.get('enabled')) is not bool or ('priority' in initial and (type(initial['priority']) is not int or not 1<=initial['priority']<=16)):_fail()
            if row['location']=='local' and (row['credential_fields'] or row['deletable'] or row['api_base'] or 'priority' in initial):_fail()
        legacy=value['legacy_group']
        if type(legacy) is not dict or set(legacy)!={'storage_ids','priorities','local_first'} or type(legacy['local_first']) is not bool or type(legacy['storage_ids']) is not list or type(legacy['priorities']) is not list:_fail()
        cloud=[r['storage_id'] for r in rows if r['location']=='cloud']
        if legacy['storage_ids']!=cloud or len(legacy['priorities'])!=len(cloud) or legacy['priorities']!=list(range(1,len(cloud)+1)):_fail()
        if [r['initial_values'].get('priority') for r in rows if r['location']=='cloud']!=legacy['priorities']:_fail()
        self.owner=manifest.plugin_id;self.digest=_hash(value);self._value=value
    def value(self):return deepcopy(self._value)
    def retired(self):
        source=getattr(self,'_status_source',None)
        if source is None:return False
        try:
            row=source()[self.owner]
            if row.get('observation',{}).get('status') not in {'fresh','no_instance'} or type(row.get('retired')) is not bool:_fail()
            return row['retired']
        except Exception:_fail()
    def check(self,manifest):
        if manifest is None or manifest.plugin_id!=self.owner or _hash(manifest.metadata.get('hosting',{}).get('special_model_templates'))!=self.digest:_fail()


def snapshot_from_host(host,*,write=False):
    # The fixed catalog identifies an intentionally omitted owner even when
    # provider startup fails. An owned plugin with a failed supply stays an error.
    manifests = getattr(host, 'manifests', None)
    if (getattr(host, 'native_lifecycle', False) is True
            and isinstance(manifests, Mapping) and 'ocr' not in manifests):
        return OCR_ARCHIVED
    service=host.services.get('config_supply')
    get_snapshot=getattr(service,'get_model_template_snapshot',None)
    if callable(get_snapshot):
        snapshot=get_snapshot('ocr-config')
    else:
        supply=(service or {}).get('ocr-config')
        snapshot=getattr(supply,'template_snapshot',None)
    if type(snapshot) is not TemplateSnapshot:
        if snapshot is not None:_fail()
        # Retired history uses approved catalog metadata even when business
        # preparation failed. Never inspect workspace declarations or start it.
        try:
            if getattr(host,'native_lifecycle',False) is not True:_fail()
            row=host.status()['ocr']
            if row.get('retired') is not True or row.get('observation',{}).get('status') not in {'fresh','no_instance'}:_fail()
            snapshot=TemplateSnapshot(host.manifests.get('ocr'))
        except Exception:_fail()
    if write:
        current=host.manifests.get(snapshot.owner)
        snapshot.check(current)
    if getattr(host,'native_lifecycle',False):
        snapshot=copy(snapshot)
        snapshot._status_source=host.status
    return snapshot
