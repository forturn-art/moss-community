"""Atomic entry commands over the existing catalog, credential and connection stores."""
from datetime import datetime, timezone
from copy import deepcopy
import hashlib
import json
import sqlite3
import time
import http.client
import socket
import threading
from urllib.parse import urlsplit
import uuid
from fastapi import Body, Depends, HTTPException
from ..model_catalog_store import ModelCatalogError, ModelCatalogStore
from ..central_model_config import CHAT_PROVIDERS, validate_base, normalize_transport


def fetch_models(url, key, transport=None):
    """One bounded GET; no redirects, retries, proxy or secret-bearing errors."""
    validate_base(url,transport)
    if not isinstance(key,str) or not key or any(not 0x21<=ord(c)<=0x7e for c in key):
        raise ModelCatalogError('connection_unavailable')
    parsed=urlsplit(url)
    cls=http.client.HTTPSConnection if parsed.scheme=='https' else http.client.HTTPConnection
    connection=cls(parsed.hostname,parsed.port,timeout=5)
    expired=threading.Event()
    def stop():
        expired.set()
        peer=connection.sock
        if peer is not None:
            try:peer.shutdown(socket.SHUT_RDWR)
            except OSError:pass
        connection.close()
    timer=threading.Timer(5,stop);timer.daemon=True;timer.start()
    try:
        options=transport or {}
        headers={'Authorization':key if options.get('auth')=='raw' else 'Bearer '+key,'Accept':'application/json'}
        if options.get('host'):headers['Host']=options['host']
        connection.request('GET',parsed.path or '/',headers=headers)
        response=connection.getresponse()
        if 300<=response.status<400:raise ModelCatalogError('directory_redirect_rejected')
        if response.status in (404,405):raise ModelCatalogError('directory_unsupported')
        if response.status!=200:raise ModelCatalogError('directory_upstream_failed')
        raw=response.read(1024*1024+1)
        if expired.is_set():raise ModelCatalogError('directory_timeout')
        if len(raw)>1024*1024:raise ModelCatalogError('directory_too_large')
        return json.loads(raw)
    except ModelCatalogError:raise
    except Exception:
        raise ModelCatalogError('directory_timeout' if expired.is_set() else 'directory_upstream_failed') from None
    finally:
        timer.cancel();connection.close()


class ModelEntryService:
    def __init__(self, catalog, central, *, encrypt, capabilities=None, rules=None, native_sources=None):
        if catalog.db_path != central.db_path: raise ModelCatalogError('configuration_store_mismatch')
        self.catalog, self.central, self.encrypt, self.capabilities = catalog, central, encrypt, capabilities
        self.rules=rules
        self.native_sources=native_sources

    @staticmethod
    def _request_id(value):
        try:
            if not isinstance(value,str) or str(uuid.UUID(value))!=value: raise ValueError()
        except (ValueError,AttributeError): raise ModelCatalogError('invalid_request_id') from None
        return value

    @staticmethod
    def _schema(body):
        if not isinstance(body,dict) or not {'request_id','expected','models'}<=set(body) or set(body)-{'request_id','expected','models','connection','policies'}:
            raise ModelCatalogError('invalid_entry_request')
        ModelEntryService._request_id(body['request_id'])
        expected=body['expected']
        if not isinstance(expected,dict) or set(expected)!={'catalog_revision','connection_revision','policy_revision'} or any(type(v)is not int or v<0 for v in expected.values()):
            raise ModelCatalogError('invalid_revision')
        if not isinstance(body['models'],list) or not 1<=len(body['models'])<=64:
            raise ModelCatalogError('invalid_catalog')
        if any(isinstance(v,dict) and 'capability_metadata' in v for v in body['models']):
            raise ModelCatalogError('model_capabilities_readonly')
        if any(not isinstance(v,dict) or set(v)-{'id','provider','model','display_name','description','capabilities'} for v in body['models']):
            raise ModelCatalogError('invalid_entry_model')
        # This boundary only rejects unsafe shapes. Non-secret business rules
        # execute in the declared plugin; there is no platform business fallback.
        return body['models']

    def _available(self):
        if self.rules is None or not callable(getattr(self.rules,'ensure_available',None)):
            raise ModelCatalogError('model_configuration_policy_unavailable')
        self.rules.ensure_available()

    @staticmethod
    def _reject_secret_reflection(value, secrets, code):
        if isinstance(value,str):
            if any(secret and secret in value for secret in secrets):raise ModelCatalogError(code)
        elif isinstance(value,dict):
            for key,item in value.items():
                ModelEntryService._reject_secret_reflection(key,secrets,code)
                ModelEntryService._reject_secret_reflection(item,secrets,code)
        elif isinstance(value,list):
            for item in value:ModelEntryService._reject_secret_reflection(item,secrets,code)

    def _normalize_entry(self,body,initial):
        # Allowlisted projection prevents keys/credentials/capability facts from
        # crossing into business instances, even in unknown nested input fields.
        entry={'models':deepcopy(body['models'])}
        for row in entry['models']:
            if any(not isinstance(v,str) for k,v in row.items() if k!='capabilities'):
                raise ModelCatalogError('invalid_entry_model')
            if 'capabilities' in row and (not isinstance(row['capabilities'],list) or any(not isinstance(v,str) for v in row['capabilities'])):
                raise ModelCatalogError('invalid_entry_model')
        secrets=[c.get('api_key') for c in initial['connections'].values() if isinstance(c,dict) and isinstance(c.get('api_key'),str)]
        if 'connection' in body:
            raw=body['connection']
            if not isinstance(raw,dict) or set(raw)-{'id','provider','name','api_base','api_key','capabilities','transport'}:
                raise ModelCatalogError('invalid_connections')
            if 'api_key' in raw:
                if not isinstance(raw['api_key'],str):raise ModelCatalogError('invalid_connections')
                secrets.append(raw['api_key'])
            entry['connection']={k:deepcopy(v) for k,v in raw.items() if k!='api_key'}
            if any(not isinstance(v,str) for k,v in entry['connection'].items() if k not in {'capabilities','transport'}):
                raise ModelCatalogError('invalid_connections')
            caps=entry['connection'].get('capabilities',[])
            if not isinstance(caps,list) or any(not isinstance(v,str) for v in caps):raise ModelCatalogError('invalid_connections')
            previous=initial['connections'].get(raw.get('id'),{})
            transport=normalize_transport(raw.get('transport',previous.get('transport')),raw.get('provider'))
            if transport is not None:entry['connection']['transport']=transport
            if 'api_base' in raw:validate_base(raw['api_base'],transport)
        if 'policies' in body:
            policies=body['policies']
            fields={'connection_id','source_ref','source_revision','tenant_enabled','allow_text','allow_images','managed','context_budget','max_output','reasoning_effort'}
            if not isinstance(policies,dict) or any(not isinstance(k,str) or not isinstance(v,dict) or set(v)-fields for k,v in policies.items()):
                raise ModelCatalogError('invalid_model_policy')
            if any(isinstance(v,(dict,list)) for policy in policies.values() for v in policy.values()):raise ModelCatalogError('invalid_model_policy')
            for policy in policies.values():
                if policy.get('source_ref') and policy.get('connection_id'):
                    raise ModelCatalogError('model_source_conflict')
                if policy.get('source_ref') and policy.get('managed') is not True:
                    raise ModelCatalogError('managed_policy_required')
            entry['policies']=deepcopy(policies)
        identifiers={row['id'].strip() for row in entry['models'] if 'id' in row}
        snapshot={'models':[{key:row[key] for key in ('id','provider','model')} for row in initial['items'] if row['id'] in identifiers]}
        self._reject_secret_reflection({'entry':entry,'snapshot':snapshot},secrets,'invalid_entry_request')
        result=self.rules('normalize_entry',{'entry':entry,'snapshot':snapshot})
        if set(result)!={'models'} or not isinstance(result['models'],list) or len(result['models'])!=len(entry['models']):
            raise ModelCatalogError('model_configuration_policy_invalid_response')
        # A rule result cannot inject authority fields or change the command's
        # identities. Shared registry validation remains the safety boundary.
        expected=[{k:[*v] if k=='capabilities' else v.strip() for k,v in row.items()} for row in entry['models']]
        if result['models']!=expected:raise ModelCatalogError('model_configuration_policy_invalid_response')
        return ModelCatalogStore._validate(result['models'],rules=self.catalog.rules,principal=self.catalog.principal)

    @staticmethod
    def _prior(db, tenant, request_id, digest=None):
        if not ModelCatalogStore._exists(db,'model_entry_commands'): return None
        row=db.execute('SELECT request_hash,result FROM model_entry_commands WHERE tenant_id=? AND request_id=?',(tenant,request_id)).fetchone()
        if row:
            if digest is not None and row[0]!=digest: raise ModelCatalogError('request_id_conflict')
            try:return json.loads(row[1])
            except (TypeError,ValueError):raise ModelCatalogError('configuration_unreadable') from None
        return None

    def result(self, tenant, request_id):
        self._request_id(request_id)
        with sqlite3.connect(self.catalog.db_path) as db:value=self._prior(db,tenant,request_id)
        if value is None:raise ModelCatalogError('request_not_found')
        return value

    def save(self, tenant, body, *, actor, platform_admin):
        self._schema(body)
        self._available()
        try:digest=hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        except (TypeError,ValueError):raise ModelCatalogError('invalid_entry_request') from None
        initial=self.catalog.snapshot(tenant)
        models=self._normalize_entry(body,initial)
        # Preview only public native metadata; do not hold a writer lock over I/O.
        with sqlite3.connect(self.catalog.db_path) as db:
            prior=self._prior(db,tenant,body['request_id'],digest)
        if prior is not None:return prior
        old_models={v['id']:v for v in initial['items']}
        prepared=[]
        for model in models:
            old=old_models.get(model['id'])
            item={**(old or {}),**model}
            if old and (old['provider'],old['model'])!=(model['provider'],model['model']):
                raise ModelCatalogError('model_identity_immutable')
            if old and (old['provider'],old['model'])!=(item['provider'],item['model']):
                item.pop('capability_metadata',None)
            if not platform_admin and item!=old:raise ModelCatalogError('platform_catalog_forbidden')
            prepared.append(item)
        connections=initial['connections']
        with sqlite3.connect(self.catalog.db_path) as db:
            if 'connection' in body:
                items=[dict(v) for k,v in connections.items() if k!='__main_model_id__' and k!=body['connection'].get('id')] if isinstance(body['connection'],dict) else []
                items.append(body['connection'])
                connections=self.central._normalize_connections(items,connections,db,actor=actor)
        trusted={}
        merged_policies={**initial['entry'].get('model_policies', {}), **body.get('policies', {})}
        candidate_items={item['id']:item for item in [*initial['items'], *prepared]}
        native_items=[item for identifier,item in candidate_items.items()
                      if isinstance(merged_policies.get(identifier),dict) and merged_policies[identifier].get('source_ref')]
        sources={}
        if native_items:
            if not callable(self.native_sources):raise ModelCatalogError('model_source_unavailable')
            sources=self.native_sources(tenant, native_items, initial['revision'])
            if not isinstance(sources,dict):raise ModelCatalogError('model_source_unavailable')
            for item in native_items:
                policy=merged_policies[item['id']]
                # Normalize the command before source I/O facts can grant any authority.
                checked=ModelCatalogStore.model_policies({'model_policies':{item['id']:policy}},
                    {'items':[item], 'connections':{}, 'native_sources':sources},validate_capabilities=False, rules=self.catalog.rules, principal=self.catalog.principal)
                source=ModelCatalogStore.native_source(checked[item['id']],item,{'native_sources':sources})
                facts=source.get('capabilities',{}).get(item['model'])
                if facts is not None:trusted[item['id']]=ModelCatalogStore.capability_metadata(facts)
        for item in prepared:
            policy=body.get('policies',{}).get(item['id'],{})
            if not isinstance(policy,dict):raise ModelCatalogError('invalid_model_policy')
            if merged_policies.get(item['id'],{}).get('source_ref'):
                continue
            binding=policy.get('connection_id') or initial['entry'].get('model_policies',{}).get(item['id'],{}).get('connection_id') or item.get('connection_id')
            connection=connections.get(binding)
            if self.capabilities and isinstance(connection,dict) and connection.get('provider')==item['provider'] and connection.get('api_key'):
                # The bridge route uses the trusted snapshot; expected remains the write CAS.
                facts=self.capabilities({**{k:item[k] for k in ('id','provider','model')},'configuration_revision':initial['revision'],'api_base':connection['api_base'],'api_key':connection['api_key'],**({'transport':deepcopy(connection['transport'])} if 'transport' in connection else {})})
                if facts is not None:
                    trusted[item['id']]=ModelCatalogStore.capability_metadata(facts)
                    if platform_admin:item['capability_metadata']=trusted[item['id']]
        with sqlite3.connect(self.catalog.db_path,timeout=10) as db:
            db.execute('BEGIN IMMEDIATE')
            prior=self._prior(db,tenant,body['request_id'],digest)
            if prior is not None:return prior
            catalog=self.catalog._read(db)
            central=self.central._read(db,tenant,'connections')
            row=db.execute("SELECT value FROM credential WHERE tenant_id=? AND provider='__model__'",(tenant,)).fetchone()
            try:entry=self.catalog.decrypt(row[0]) if row else {}
            except Exception:raise ModelCatalogError('configuration_unreadable') from None
            if not isinstance(entry,dict) or type(entry.get('policy_revision',0))is not int:raise ModelCatalogError('configuration_unreadable')
            vector={'catalog_revision':catalog['revision'],'connection_revision':central['revision'],'policy_revision':entry.get('policy_revision',0)}
            if vector!=body['expected']:raise ModelCatalogError('revision_conflict')
            # Recompute normalization against the same transaction snapshot.
            updated_connections=central['value'] or {}
            if 'connection' in body:
                items=[dict(v) for k,v in updated_connections.items() if k!='__main_model_id__' and k!=body['connection'].get('id')]+[body['connection']]
                updated_connections=self.central._normalize_connections(items,updated_connections,db,actor=actor)
            replacements={v['id']:v for v in prepared}
            merged=[replacements.pop(v['id'],v) for v in catalog['items']]+list(replacements.values())
            self.catalog._validate(merged,require_supported=False)
            self.catalog._check_policy_capabilities(db,catalog['items'],merged)
            snapshot={'items':merged,'connections':updated_connections,'trusted_capabilities':trusted,'native_sources':sources}
            policies=ModelCatalogStore.model_policies(entry,{'items':catalog['items'],'connections':central['value'] or {}},validate_capabilities=False,validate_connections=False, rules=self.catalog.rules, principal=self.catalog.principal)
            new_entry={**entry,'model_policies':{**policies,**body.get('policies',{})}}
            normalized=ModelCatalogStore.model_policies(new_entry,snapshot, rules=self.catalog.rules, principal=self.catalog.principal)
            if any(value['managed'] and not normalized.get(key,{}).get('managed') for key,value in policies.items()):raise ModelCatalogError('managed_policy_required')
            new_entry['model_policies']=normalized
            seen_bindings={}
            old_items={v['id']:v for v in catalog['items']}
            def signature(item, bindings):
                connection=bindings.get(item['id'],{}).get('source_ref') or bindings.get(item['id'],{}).get('connection_id') or item.get('connection_id')
                return (connection,item['provider'],item['model']) if connection else None
            changed_bindings={v['id'] for v in prepared if v['id'] not in old_items or signature(v,normalized)!=signature(old_items[v['id']],policies)}
            for item in merged:
                key=signature(item,normalized)
                if key is None:continue
                other=seen_bindings.get(key)
                if other and (item['id'] in changed_bindings or other in changed_bindings):
                    raise ModelCatalogError('duplicate_model_binding')
                seen_bindings[key]=item['id']

            ModelCatalogStore.validate_references(new_entry,snapshot, rules=self.catalog.rules, principal=self.catalog.principal)
            catalog_changed=merged!=catalog['items'];connection_changed=updated_connections!=(central['value'] or {})
            policy_changed=new_entry!=entry
            versions={key:value+int(changed) for (key,value),changed in zip(vector.items(),(catalog_changed,connection_changed,policy_changed))}
            if catalog_changed:
                db.execute('CREATE TABLE IF NOT EXISTS platform_model_catalog (id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL,value TEXT NOT NULL)')
                db.execute('INSERT INTO platform_model_catalog VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,value=excluded.value',(versions['catalog_revision'],json.dumps(merged)))
            if connection_changed:
                db.execute('CREATE TABLE IF NOT EXISTS central_model_config (tenant_id TEXT NOT NULL,kind TEXT NOT NULL,revision INTEGER NOT NULL,value TEXT NOT NULL,PRIMARY KEY(tenant_id,kind))')
                db.execute("INSERT INTO central_model_config VALUES (?,'connections',?,?) ON CONFLICT(tenant_id,kind) DO UPDATE SET revision=excluded.revision,value=excluded.value",(tenant,versions['connection_revision'],self.encrypt(updated_connections)))
            if policy_changed:
                new_entry['policy_revision']=versions['policy_revision']
                db.execute("INSERT INTO credential (tenant_id,provider,value,created_at) VALUES (?,'__model__',?,?) ON CONFLICT(tenant_id,provider) DO UPDATE SET value=excluded.value",(tenant,self.encrypt(new_entry),datetime.now(timezone.utc).isoformat()))
            result={'saved':True,'versions':versions,'model_ids':[v['id'] for v in prepared]}
            db.execute('CREATE TABLE IF NOT EXISTS model_entry_commands (tenant_id TEXT NOT NULL,request_id TEXT NOT NULL,request_hash TEXT NOT NULL,result TEXT NOT NULL,PRIMARY KEY(tenant_id,request_id))')
            db.execute('INSERT INTO model_entry_commands VALUES (?,?,?,?)',(tenant,body['request_id'],digest,json.dumps(result)))
        return result

    def models(self, tenant, connection_id, *, fetch=fetch_models):
        self._available()
        record=self.central.read(tenant,'connections');connection=(record['value'] or {}).get(connection_id)
        if not isinstance(connection,dict):raise ModelCatalogError('connection_not_found')
        if connection.get('provider') not in CHAT_PROVIDERS or not connection.get('api_key'):raise ModelCatalogError('connection_unavailable')
        validate_base(connection.get('api_base'),connection.get('transport'))
        args=(connection['api_base'].rstrip('/')+'/models',connection['api_key'])
        raw=fetch(*args,transport=connection['transport']) if 'transport' in connection else fetch(*args)
        values=raw.get('data') if isinstance(raw,dict) else None
        if not isinstance(values,list) or len(values)>5000:raise ModelCatalogError('directory_invalid_response')
        # Only IDs enter business code; even provider-reflected credentials
        # in IDs are rejected before crossing the public plugin boundary.
        projection=[{'id':value.get('id')} if isinstance(value,dict) else {'id':None} for value in values]
        if any(not isinstance(item['id'],str) for item in projection):raise ModelCatalogError('directory_invalid_response')
        self._reject_secret_reflection(projection,[connection['api_key']],'directory_invalid_response')
        result=self.rules('parse_directory',{'items':projection})
        items=result.get('items')
        if set(result)!={'items'} or not isinstance(items,list) or len(items)>len(projection):
            raise ModelCatalogError('model_configuration_policy_invalid_response')
        allowed={item['id'] for item in projection};seen=set()
        for item in items:
            if not isinstance(item,dict) or set(item)!={'id'} or not isinstance(item['id'],str) or item['id'] not in allowed or item['id'] in seen:
                raise ModelCatalogError('model_configuration_policy_invalid_response')
            seen.add(item['id'])
        if seen!=allowed:raise ModelCatalogError('model_configuration_policy_invalid_response')
        if self.central.read(tenant,'connections')['revision']!=record['revision']:raise ModelCatalogError('revision_conflict')
        return {'connection_id':connection_id,'connection_revision':record['revision'],'items':items,'source':'upstream'}


def create_handlers(*,get_credential_store,get_catalog_store,get_current_account,require_config_write_tenant,get_host_model_service,get_plugin_host=None):
    if get_plugin_host is None:
        def get_plugin_host():
            from ..hosting import get_host
            return get_host()
    def service(acct,tenant):
        c=get_credential_store()
        from ..central_model_config import CentralModelConfigStore
        def capabilities(route):
            host=get_host_model_service()
            if host is None:return None
            try:return host.resolve_capabilities(route,deadline=time.monotonic()+5).get('model_capabilities')
            except Exception:raise ModelCatalogError('model_capability_probe_failed') from None
        def native_sources(tenant_id, items, revision):
            host=get_host_model_service()
            if host is None:raise ModelCatalogError('model_source_unavailable')
            sources={};deadline=time.monotonic()+5
            try:
                for item in items:
                    source=host.native_source_for(item,revision,deadline=deadline)
                    previous=sources.get(source['source_ref'])
                    if previous is not None:
                        if previous['source_revision']!=source['source_revision']:
                            raise ModelCatalogError('source_revision_conflict')
                        previous['models']=list(dict.fromkeys([*previous['models'],*source['models']]))
                        previous['capabilities'].update(source['capabilities'])
                    else:sources[source['source_ref']]=source
                return sources
            except ModelCatalogError:raise
            except Exception:raise ModelCatalogError('model_source_unavailable') from None
        from ..model_configuration_policy import ModelConfigurationPolicy
        from dsh_plugin_runtime.host import Principal
        principal=Principal(tenant,acct['account_id'],frozenset(acct.get('permissions') or ()))
        return ModelEntryService(get_catalog_store(acct),CentralModelConfigStore(c.db_path,decrypt=c._decrypt,encrypt=c._encrypt),encrypt=c._encrypt,capabilities=capabilities,rules=ModelConfigurationPolicy(get_plugin_host,principal),native_sources=native_sources)
    def run(call):
        try:return call()
        except ModelCatalogError as error:
            status=404 if error.code in ('request_not_found','connection_not_found') else 403 if error.code=='platform_catalog_forbidden' else 409 if error.code in ('revision_conflict','source_revision_conflict','request_id_conflict','model_in_use') else 503 if error.code.startswith('model_configuration_policy_') or error.code in ('configuration_unreadable','model_capability_probe_failed') else 502 if error.code.startswith('directory_') else 422
            raise HTTPException(status,error.code) from None
    def post(body:object=Body(...),tenant_id:str|None=None,acct:dict=Depends(get_current_account)):
        tenant=require_config_write_tenant(acct,tenant_id)
        return run(lambda:service(acct,tenant).save(tenant,body,actor=acct.get('name') or acct.get('account_id'),platform_admin='platform:admin' in (acct.get('permissions') or [])))
    def result(request_id:str,tenant_id:str|None=None,acct:dict=Depends(get_current_account)):
        tenant=require_config_write_tenant(acct,tenant_id)
        return run(lambda:service(acct,tenant).result(tenant,request_id))
    def models(connection_id:str,tenant_id:str|None=None,acct:dict=Depends(get_current_account)):
        tenant=require_config_write_tenant(acct,tenant_id)
        return run(lambda:service(acct,tenant).models(tenant,connection_id))
    return {'post_model_entries':post,'get_model_entry_result':result,'get_connection_models':models}
