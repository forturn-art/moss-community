"""Central tenant connections and ASR configuration; encrypted, CAS, no key readback."""
import re
import ipaddress
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from .model_catalog_store import ModelCatalogError

CHAT_PROVIDERS = {'deepseek-official', 'glm-official', 'openai-compatible'}


def _validate_credential_audit(value):
    if not isinstance(value,dict) or set(value)-{'by','at'} or any(item is not None and not isinstance(item,str) for item in value.values()):
        raise ValueError()


def normalize_transport(value, provider):
    """Non-secret connection options; never arbitrary headers or executable adapters."""
    if value is None:
        return None
    fields={'profile','auth','host','allow_private_http','thinking'}
    if provider!='openai-compatible' or not isinstance(value,dict) or set(value)-fields:
        raise ModelCatalogError('invalid_connection')
    result={'profile':'standard','auth':'bearer','host':'','allow_private_http':False,'thinking':'inherit',**value}
    if (result['profile'] not in ('standard','gateway-v1') or result['auth'] not in ('bearer','raw')
            or result['thinking'] not in ('inherit','omit','enabled','disabled')
            or type(result['allow_private_http']) is not bool or not isinstance(result['host'],str)):
        raise ModelCatalogError('invalid_connection')
    host=result['host']
    if host:
        try:
            target=urlsplit('//'+host)
            if (not re.fullmatch(r'[A-Za-z0-9.\-\[\]:]+',host) or not target.hostname
                    or target.username or target.password or target.path or target.query or target.fragment
                    or target.port is not None and not 1<=target.port<=65535):
                raise ValueError()
        except ValueError:
            raise ModelCatalogError('invalid_connection') from None
    return result


def validate_base(base, transport=None):
    try:
        u = urlsplit(base)
        private=False
        if isinstance(transport,dict) and transport.get('allow_private_http') is True:
            try:
                address=ipaddress.ip_address(u.hostname)
                private=any(address in ipaddress.ip_network(net) for net in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))
            except ValueError:
                pass
        valid = (u.scheme in {'https', 'http'} and u.hostname and not u.username and not u.password
                 and not u.query and not u.fragment and not any(c.isspace() for c in base)
                 and (u.scheme == 'https' or u.hostname in {'localhost', '127.0.0.1', '::1'} or private))
        u.port
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise ModelCatalogError('invalid_connection')


class CentralModelConfigStore:
    def __init__(self, db_path, *, decrypt, encrypt, template_snapshot=None, rules=None, principal=None):
        self.db_path = Path(db_path).resolve()
        self.rules,self.principal=rules,principal
        self.decrypt, self.encrypt = decrypt, encrypt
        self._template_source = template_snapshot

    def _snapshot(self, *, write=False):
        from .model_template_catalog import OCR_ARCHIVED, TemplateSnapshot
        snapshot = self._template_source(write=write) if callable(self._template_source) else self._template_source
        if snapshot is OCR_ARCHIVED or type(snapshot) is TemplateSnapshot:
            return snapshot
        raise ModelCatalogError('model_templates_unavailable')

    def _templates(self, *, write=False):
        from .model_template_catalog import OCR_ARCHIVED
        snapshot = self._snapshot(write=write)
        if snapshot is OCR_ARCHIVED:
            raise ModelCatalogError('plugin_retired')
        return snapshot.value()

    def _special_templates(self, identifier=''):
        from .model_template_catalog import OCR_ARCHIVED
        snapshot = self._snapshot()
        if snapshot is OCR_ARCHIVED:
            if identifier.startswith('ocr.'):
                raise ModelCatalogError('plugin_retired')
            return []
        return snapshot.value()['records']

    def _template_kind(self,kind):
        return kind not in {'asr','connections'} and kind==self._templates()['namespace']

    def _ocr_retired(self):
        from .model_template_catalog import OCR_ARCHIVED
        snapshot = self._snapshot()
        if snapshot is OCR_ARCHIVED:
            raise ModelCatalogError('plugin_retired')
        return snapshot.retired()

    def _validate_ocr_record(self,value):
        if set(value)-{'items','methods','managed_records','deleted_records'}:raise ValueError()
        rows=self._templates()['records'];cloud={r['storage_id'] for r in rows if r['location']=='cloud'};local={r['storage_id'] for r in rows if r['location']=='local'}
        priorities=self._templates()['legacy_group']['priorities']
        deleted = value.get('deleted_records', [])
        if not isinstance(deleted, list) or any(not isinstance(x, str) for x in deleted) or set(deleted) - cloud or len(deleted) != len(set(deleted)): raise ValueError()
        if 'items' in value:
            items = value['items']
            if not isinstance(items, list) or len(items) != len(cloud) - len(deleted) or any(not isinstance(row, dict) for row in items): raise ValueError()
            if {row.get('id') for row in items} != cloud - set(deleted): raise ValueError()
            for row in items:
                if set(row)-{'id','name','model','api_base','enabled','priority','api_key','_credential_audit'}:raise ValueError()
                if type(row.get('enabled')) is not bool or type(row.get('priority')) is not int or row['priority'] not in priorities: raise ValueError()
                if any(not isinstance(row.get(key), str) for key in ('model', 'api_base')): raise ValueError()
                if 'api_key' in row and not isinstance(row['api_key'], str): raise ValueError()
                if 'name' in row and not isinstance(row['name'], str): raise ValueError()
                if '_credential_audit' in row:
                    _validate_credential_audit(row['_credential_audit'])
        methods = value.get('methods', {})
        if not isinstance(methods, dict) or set(methods) - local: raise ValueError()
        for row in methods.values():
            if not isinstance(row, dict) or set(row)!={'enabled'} or type(row.get('enabled')) is not bool: raise ValueError()
        managed = value.get('managed_records', [])
        if not isinstance(managed, list) or any(not isinstance(item, str) for item in managed) or set(managed) - cloud or len(managed) != len(set(managed)): raise ValueError()
        if deleted and ('items' not in value or not set(deleted).issubset(managed)): raise ValueError()

    def _read(self, db, tenant, kind):
        exists = db and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='central_model_config'").fetchone()
        row = db.execute('SELECT revision,value FROM central_model_config WHERE tenant_id=? AND kind=?', (tenant,kind)).fetchone() if exists else None
        try:
            value = self.decrypt(row[1]) if row else None
            if row is not None and not isinstance(value, dict): raise ValueError()
            if value is not None and self._template_kind(kind):
                self._validate_ocr_record(value)
            if value is not None and kind == 'connections':
                for key, item in value.items():
                    if key == '__main_model_id__':
                        if not isinstance(item, str): raise ValueError()
                    elif not isinstance(item, dict): raise ValueError()
            if value is not None and kind == 'asr':
                if any(not isinstance(v, str) for k,v in value.items() if k not in {'enabled','_credential_audit'}): raise ValueError()
                if 'enabled' in value and type(value['enabled']) is not bool: raise ValueError()
                if '_credential_audit' in value:_validate_credential_audit(value['_credential_audit'])
        except ModelCatalogError:
            raise
        except Exception:
            raise ModelCatalogError('configuration_unreadable') from None
        return {'revision':row[0] if row else 0,'value':value}

    def read(self, tenant, kind):
        if not self.db_path.exists(): return self._read(None,tenant,kind)
        with sqlite3.connect(self.db_path.as_uri()+'?mode=ro',uri=True) as db:
            return self._read(db,tenant,kind)

    def _save(self, tenant, kind, expected, normalize):
        if type(expected) is not int or expected<0: raise ModelCatalogError('invalid_revision')
        with sqlite3.connect(self.db_path,timeout=10) as db:
            db.execute('BEGIN IMMEDIATE')
            old=self._read(db,tenant,kind)
            if old['revision']!=expected: raise ModelCatalogError('revision_conflict')
            template=self._templates(write=True) if self._template_kind(kind) else None
            value=normalize(old['value'],db)
            if self._template_kind(kind) and self._templates(write=True)!=template:raise ModelCatalogError('model_templates_unavailable')
            if template is not None and self._ocr_retired():raise ModelCatalogError('plugin_retired')
            db.execute('CREATE TABLE IF NOT EXISTS central_model_config (tenant_id TEXT NOT NULL,kind TEXT NOT NULL,revision INTEGER NOT NULL,value TEXT NOT NULL,PRIMARY KEY(tenant_id,kind))')
            db.execute('INSERT INTO central_model_config VALUES (?,?,?,?) ON CONFLICT(tenant_id,kind) DO UPDATE SET revision=excluded.revision,value=excluded.value',(tenant,kind,expected+1,self.encrypt(value)))
        return expected+1

    def _normalize_connections(self, items, old, db, *, main_model_id=None, actor=None):
        if not isinstance(items,list): raise ModelCatalogError('invalid_connection')
        result={}
        for item in items:
            if not isinstance(item,dict) or set(item)-{'id','provider','name','api_base','api_key','capabilities','key_added_by','key_added_at','transport'}: raise ModelCatalogError('invalid_connection')
            if not all(isinstance(item.get(k),str) and item[k].strip() for k in ('id','provider','name','api_base')): raise ModelCatalogError('invalid_connection')
            previous=(old or {}).get(item.get('id'),{})
            if any(k in item and item[k]!=previous.get(k) for k in ('key_added_by','key_added_at')):
                raise ModelCatalogError('readonly_credential_metadata')
            entry={k:v.strip() if isinstance(v,str) else v for k,v in item.items() if k not in {'key_added_by','key_added_at'}}
            identifier=entry['id']
            if not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}',identifier) or identifier in result: raise ModelCatalogError('invalid_connection')
            previous=(old or {}).get(identifier,{})
            if entry['provider'] not in CHAT_PROVIDERS or entry.get('capabilities',['chat'])!=['chat']:
                old_public={k:v for k,v in previous.items() if k not in {'api_key','key_added_by','key_added_at'}}
                requested_public={k:v for k,v in entry.items() if k!='api_key'}
                if not previous or requested_public!=old_public or entry.get('api_key'): raise ModelCatalogError('invalid_connection')
                result[identifier]=dict(previous)
                continue
            if entry.get('capabilities',['chat'])!=['chat']: raise ModelCatalogError('invalid_connection')
            transport=normalize_transport(entry.get('transport',previous.get('transport')),entry['provider'])
            if transport is not None:entry['transport']=transport
            else:entry.pop('transport',None)
            validate_base(entry['api_base'],transport)
            key=entry.get('api_key','')
            if not isinstance(key,str): raise ModelCatalogError('invalid_connection')
            previous=(old or {}).get(identifier,{})
            if not key:
                if previous and previous.get('provider')!=entry['provider']: raise ModelCatalogError('connection_key_required')
                key=previous.get('api_key','')
            if key and any(not 0x21<=ord(c)<=0x7e for c in key): raise ModelCatalogError('invalid_connection')
            if entry.get('api_key') and entry.get('api_key')!=previous.get('api_key'):
                entry.update(key_added_by=actor or None,key_added_at=datetime.now(timezone.utc).isoformat())
            else:
                entry.update({k:previous[k] for k in ('key_added_by','key_added_at') if k in previous})
            entry['api_key']=key
            entry['capabilities']=['chat']
            result[identifier]=entry
        if main_model_id is not None:
            if not isinstance(main_model_id, str): raise ModelCatalogError('unknown_model')
            binding=main_model_id.strip()
            if binding:
                from .model_catalog_store import ModelCatalogStore
                directory=ModelCatalogStore(self.db_path,seed=lambda:[],decrypt=self.decrypt, rules=self.rules, principal=self.principal)._read(db)
                hit=next((item for item in directory['items'] if item['id']==binding),None)
                if not hit or 'chat' not in hit.get('capabilities',['chat']): raise ModelCatalogError('unknown_model')
                if hit.get('enabled', True) is False: raise ModelCatalogError('model_disabled')
            result['__main_model_id__'] = binding
        elif old and '__main_model_id__' in old:
            result['__main_model_id__'] = old['__main_model_id__']
        return result

    def save_connections(self, tenant, items, expected, *, main_model_id=None, actor=None):
        self._save(tenant,'connections',expected,lambda old,db:self._normalize_connections(items,old,db,main_model_id=main_model_id,actor=actor))
        return self.connections_view(tenant)

    def connections_view(self, tenant):
        from .model_catalog_store import ModelCatalogStore
        from .model_catalog import deployment_items
        snapshot = ModelCatalogStore(self.db_path, seed=deployment_items, decrypt=self.decrypt, rules=self.rules, principal=self.principal).snapshot(tenant)
        connections = snapshot['connections']
        policies = ModelCatalogStore.model_policies(snapshot['entry'], snapshot,
                                                    validate_capabilities=False, validate_connections=False, rules=self.rules, principal=self.principal)
        items=[]
        for item in connections.values():
            if not isinstance(item,dict): continue
            key=item.get('api_key','')
            items.append({k:v for k,v in item.items() if k!='api_key'} | {
                'configured':bool(key), 'masked_key':self._masked_key(key),
                'model_ids':[model['id'] for model in snapshot['items']
                             if policies.get(model['id'], {}).get('connection_id', model.get('connection_id')) == item.get('id')]})
        return {'revision':snapshot['connection_revision'],'items':items,
                **({'main_model_id':connections['__main_model_id__']} if '__main_model_id__' in connections else {})}

    def asr_value(self,tenant): return self.read(tenant,'asr')['value']

    def ocr_value(self, tenant):
        retired = self._ocr_retired()
        value = self.read(tenant, 'ocr')['value']
        if not retired:
            return value
        from copy import deepcopy
        value=deepcopy(value or {'items':self.ocr_defaults()})
        for item in value.get('items',[]):item['enabled']=False
        value['methods']={r['storage_id']:{'enabled':False} for r in self._templates()['records'] if r['location']=='local'}
        return value

    def ocr_defaults(self):
        return [{'id':r['storage_id'],'name':r['name'],'model':r['model'],'api_base':r['api_base'],**r['initial_values']}
                for r in self._templates()['records'] if r['location']=='cloud']

    def ocr_view(self, tenant):
        retired = self._ocr_retired()
        record = self.read(tenant, 'ocr')
        items = (record['value'] or {}).get('items', self.ocr_defaults())
        return {'revision':record['revision'], 'items':[
            {k:v for k,v in item.items() if k not in {'api_key','_credential_audit'}} | {'configured':bool(item.get('api_key'))} | ({'retired':True,'enabled':False,'reason_code':'plugin_retired'} if retired else {})
            for item in sorted(items, key=lambda item:item['priority'])], 'local_first':self._templates()['legacy_group']['local_first']}

    def save_ocr(self, tenant, items, expected):
        self._templates()

        def normalize(old, db):
            if old and 'managed_records' in old:
                raise ModelCatalogError('managed_special_records_required')
            if not isinstance(items,list) or len(items)!=len(self._templates()['legacy_group']['storage_ids']):
                raise ModelCatalogError('invalid_ocr_sequence')
            defaults={item['id']:item for item in self.ocr_defaults()}
            previous={item['id']:item for item in (old or {}).get('items',[])}
            result=[]; seen=set(); priorities=set()
            for item in items:
                if not isinstance(item,dict) or set(item)-{'id','name','model','api_base','enabled','priority','api_key','configured'}:
                    raise ModelCatalogError('invalid_ocr_sequence')
                identifier=item.get('id'); template=defaults.get(identifier)
                if not template or identifier in seen or type(item.get('enabled')) is not bool or type(item.get('priority')) is not int or item['priority'] not in self._templates()['legacy_group']['priorities'] or item['priority'] in priorities:
                    raise ModelCatalogError('invalid_ocr_sequence')
                if item.get('api_base')!=template['api_base'] or item.get('model')!=template['model']:
                    raise ModelCatalogError('invalid_ocr_sequence')
                key=item.get('api_key','')
                if not isinstance(key,str) or len(key)>1024 or any(not 0x21<=ord(c)<=0x7e for c in key):
                    raise ModelCatalogError('invalid_ocr_credentials')
                prior=previous.get(identifier,{})
                if not key and prior and any(prior.get(k)!=template[k] for k in ('model','api_base')):raise ModelCatalogError('invalid_ocr_sequence')
                key=key or prior.get('api_key','')
                result.append({**template,'enabled':item['enabled'],'priority':item['priority'],'api_key':key,**({ '_credential_audit':previous[identifier]['_credential_audit']} if previous.get(identifier,{}).get('_credential_audit') else {})})
                seen.add(identifier); priorities.add(item['priority'])
            return {**(old or {}),'items':sorted(result,key=lambda item:item['priority'])}
        self._save(tenant,'ocr',expected,normalize)
        return self.ocr_view(tenant)

    def asr_view(self, tenant, *, fallback=None):
        record=self.read(tenant,'asr'); value=record['value'] if record['value'] is not None else ((fallback() if callable(fallback) else fallback) or {})
        return {'revision':record['revision'],'enabled':value.get('enabled',True),'values':{k:v for k,v in value.items() if k in {'region_id','endpoint','meta_endpoint'}},'configured':bool(value.get('appkey') and value.get('access_key_id') and value.get('access_key_secret')),'legacy_fallback':record['value'] is None, 'credential_source': value.get('__credential_source','legacy_resource_compatibility') if record['value'] is None else 'central_tenant', 'appkey_masked':'***' if value.get('appkey') else '', 'access_key_id_masked': (value.get('access_key_id','')[:8]+'…') if len(value.get('access_key_id',''))>8 else ('***' if value.get('access_key_id') else '')}

    def save_asr(self, tenant, values, expected, *, fallback=None):
        # Legacy stores initialise tables on read. Resolve only absent central
        # data before BEGIN IMMEDIATE, then recheck CAS under the writer lock.
        if type(expected) is not int or expected < 0:
            raise ModelCatalogError('invalid_revision')
        snapshot = self.read(tenant, 'asr')
        if snapshot['revision'] != expected:
            raise ModelCatalogError('revision_conflict')
        legacy = ((fallback() if callable(fallback) else fallback) or {}) if snapshot['value'] is None else None
        allowed={'appkey','region_id','endpoint','meta_endpoint','access_key_id','access_key_secret'}
        def normalize(old,db):
            if not isinstance(values,dict) or set(values)-allowed or any(not isinstance(v,str) for v in values.values()): raise ModelCatalogError('invalid_asr_settings')
            result=dict(old if old is not None else (legacy or {}))
            for key,value in values.items():
                if key in {'access_key_id','access_key_secret','appkey'} and not value.strip(): continue
                value=value.strip()
                if any(c in value for c in '\r\n') or len(value)>1024: raise ModelCatalogError('invalid_asr_settings')
                if key in {'endpoint','meta_endpoint'} and value and not re.fullmatch(r'[a-zA-Z0-9.-]+',value): raise ModelCatalogError('invalid_asr_settings')
                result[key]=value
            return {k:v for k,v in result.items() if k in allowed or k in {'enabled','_credential_audit'}}
        self._save(tenant,'asr',expected,normalize)
        return self.asr_view(tenant)

    @staticmethod
    def _masked_key(key):
        return key[:7]+'…'+key[-8:] if isinstance(key,str) and len(key)>24 else ('••••••••' if key else '')

    def _ocr_special_records(self, tenant, templates):
        ocr=self.read(tenant,'ocr'); data=ocr['value'] or {}; items={x['id']:x for x in data.get('items',self.ocr_defaults())}
        retired=self._ocr_retired()
        rows=[]
        deleted=set(data.get('deleted_records', []))
        for template in templates:
            identifier=template['storage_id'];name=template['name'];model=template['model'];location=template['location'];protocol=template['protocol'];fields=template['credential_fields']
            if identifier in deleted: continue
            value=items.get(identifier,{}) if fields else data.get('methods',{}).get(identifier,{})
            audit=value.get('_credential_audit') or {};key=value.get('api_key','')
            rows.append({'id':'ocr.'+identifier,'call_id':'ocr.'+identifier,'name':name,'model':value.get('model',model),'kind':'ocr','location':location,'protocol':protocol,'api_base':value.get('api_base',''),'revision':ocr['revision'],'enabled':value.get('enabled',False),'configured':bool(key) if fields else True,'available':None,'fields':fields,'credential':{'masked_key':self._masked_key(key),'added_by':audit.get('by'),'added_at':audit.get('at')}})
        if retired:
            for row in rows:row.update(retired=True,retirement_source='ocr',enabled=False,available=False,reason_code='plugin_retired')
        return rows

    def special_records(self, tenant, *, fallback_asr=None):
        templates = self._special_templates()
        rows = self._ocr_special_records(tenant, templates) if templates else []
        record=self.read(tenant,'asr');value=record['value']
        if value is None:value=(fallback_asr() if callable(fallback_asr) else fallback_asr) or {}
        audit=value.get('_credential_audit') or {}
        if not any(value.get(key) for key in ('appkey','endpoint','access_key_id')):
            return {'items':rows}
        rows.append({'id':'asr.aliyun','call_id':'asr.aliyun','name':'阿里云语音识别','model':'aliyun-nls','kind':'asr','location':'cloud','protocol':'阿里云NLS','api_base':value.get('endpoint','nls-gateway-cn-shanghai.aliyuncs.com'),'revision':record['revision'],'enabled':value.get('enabled',True),'configured':all(value.get(k) for k in ('appkey','access_key_id','access_key_secret')),'available':None,'fields':['appkey','access_key_id','access_key_secret'],'credential':{'masked_key':self._masked_key(value.get('access_key_id','')),'added_by':audit.get('by'),'added_at':audit.get('at')}})
        return {'items':rows}

    def delete_special(self, tenant, identifier, expected):
        if identifier not in {r['record_id'] for r in self._special_templates(identifier) if r['deletable']}:
            raise ModelCatalogError('special_record_not_found')
        engine=identifier.split('.',1)[1]
        def normalize(old, db):
            from copy import deepcopy
            data=deepcopy(old or {})
            deleted=data.get('deleted_records', [])
            if engine in deleted: raise ModelCatalogError('special_record_not_found')
            items=data.get('items', self.ocr_defaults())
            if not any(row['id']==engine for row in items): raise ModelCatalogError('special_record_not_found')
            data['items']=[row for row in items if row['id']!=engine]
            data['deleted_records']=[*deleted,engine]
            # A tombstone remains governed, so old clients cannot borrow legacy keys.
            data['managed_records']=list(dict.fromkeys([*data.get('managed_records', [row['id'] for row in (old or {}).get('items', [])]),engine]))
            return data
        revision=self._save(tenant,'ocr',expected,normalize)
        return {'deleted':True,'record_id':identifier,'revision':revision}

    def save_special(self, tenant, identifier, body, *, actor=None, fallback_asr=None):
        if not isinstance(body,dict) or 'expected_revision' not in body or set(body)-{'expected_revision','enabled','credentials'} or not ({'enabled','credentials'}&set(body)):
            raise ModelCatalogError('invalid_special_request')
        if 'enabled' in body and type(body['enabled']) is not bool:raise ModelCatalogError('invalid_special_request')
        templates={r['record_id']:r for r in self._special_templates(identifier)} if identifier!='asr.aliyun' else {}
        template=templates.get(identifier)
        cloud=template is not None and template['location']=='cloud';local=template is not None and template['location']=='local';asr=identifier=='asr.aliyun'
        if not (cloud or local or asr):raise ModelCatalogError('special_record_not_found')
        fields=set(template['credential_fields']) if template is not None else {'appkey','access_key_id','access_key_secret'} if asr else set()
        credentials=body.get('credentials',{})
        if not isinstance(credentials,dict) or set(credentials)-fields or any(not isinstance(v,str) or len(v)>1024 or any(ord(c)<33 or ord(c)>126 for c in v) for v in credentials.values()):raise ModelCatalogError('invalid_special_credentials')
        kind='asr' if asr else 'ocr';legacy=None
        # Legacy config can initialise storage; read outside the transaction.
        if asr and self.read(tenant,'asr')['value'] is None:legacy=(fallback_asr() if callable(fallback_asr) else fallback_asr) or {}
        def normalize(old,db):
            from copy import deepcopy
            data=deepcopy(old if old is not None else legacy or {})
            if cloud and identifier.split('.',1)[1] in data.get('deleted_records', []):
                raise ModelCatalogError('special_record_not_found')
            if asr:target=data
            else:
                engine=identifier.split('.',1)[1]
                if cloud:
                    managed = data.get('managed_records', [row['id'] for row in data.get('items', [])])
                    data['managed_records'] = list(dict.fromkeys([*managed, engine]))
                    data.setdefault('items',self.ocr_defaults())
                    target=next(x for x in data['items'] if x['id']==engine)
                else:target=data.setdefault('methods',{}).setdefault(engine,{'enabled':False})
            if 'enabled' in body:target['enabled']=body['enabled']
            changed=False
            for key,value in credentials.items():
                if value and target.get(key)!=value:target[key]=value;changed=True
            if asr and credentials and not all(target.get(k) for k in fields):raise ModelCatalogError('incomplete_special_credentials')
            if changed:target['_credential_audit']={'by':actor or None,'at':datetime.now(timezone.utc).isoformat()}
            return data
        self._save(tenant,kind,body['expected_revision'],normalize)
        return next(x for x in self.special_records(tenant,fallback_asr=fallback_asr)['items'] if x['id']==identifier)
