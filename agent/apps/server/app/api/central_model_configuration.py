"""Central model connections/ASR; trusted domain and ordinary chat availability."""
from fastapi import Body, Depends, HTTPException
from typing import Literal
from ..model_catalog_store import ModelCatalogError, ModelCatalogStore
from ..central_model_config import CentralModelConfigStore


def create_handlers(*, get_credential_store, get_catalog_store,
                    get_current_account, require_config_write_tenant,
                    get_legacy_asr_config, get_model_selection_supported, get_host_model_service=None, get_template_snapshot=None):
    def central(acct):
        c=get_credential_store()
        directory=get_catalog_store(acct)
        return CentralModelConfigStore(c.db_path,decrypt=c._decrypt,encrypt=c._encrypt,template_snapshot=get_template_snapshot,rules=directory.rules,principal=directory.principal)

    def execute(call):
        try: return call()
        except ModelCatalogError as e:
            raise HTTPException({'revision_conflict':409,'configuration_unreadable':503,'model_templates_unavailable':503,'plugin_retired':410}.get(e.code,422),e.code) from None

    def domain(acct,tenant_id): return require_config_write_tenant(acct,tenant_id)

    def get_connections(tenant_id: str | None=None,acct:dict=Depends(get_current_account)):
        tid=domain(acct,tenant_id)
        view=execute(lambda:central(acct).connections_view(tid))
        snapshots=[(tid, 'tenant' if tid else 'platform_default_template')]
        if tid and 'platform:admin' in (acct.get('permissions') or []): snapshots.append(('', 'platform_default_template'))
        legacy=[]
        warnings=[]
        for target, scope in snapshots:
            try:
                snapshot=get_catalog_store(acct).snapshot(target)
            except ModelCatalogError as error:
                # Only the additional historical platform template is optional.
                # The requested tenant/template itself must still fail closed.
                if not tid or target or error.code != 'configuration_unreadable':
                    raise HTTPException({'revision_conflict':409, 'configuration_unreadable':503,'model_templates_unavailable':503}.get(error.code,422), error.code) from None
                warnings.append({'scope':'platform_default_template',
                    'code':'historical_template_unreadable',
                    'message':'历史平台默认模板读取失败，当前租户配置仍可使用；请管理员核对原模板，不要重新填写或覆盖凭据。'})
                continue
            entry=snapshot['entry'];key=entry.get('model_api_key') or ''
            if key:
                legacy.append({'scope':scope, 'name':entry.get('connection_name') or '旧集中连接',
                    'configured':True, 'masked_key':(key[:7]+'…'+key[-4:]) if len(key)>12 else '***',
                    'model_ids':[i['id'] for i in snapshot['items'] if target and not i.get('connection_id') and i['provider']=='deepseek-official'],
                    'source':'租户旧连接' if target else '平台模板，仅历史核对，当前租户不继承', 'requires_confirmation':True})
        return {**view, **({'legacy_connections':legacy} if legacy else {}),
                **({'warnings':warnings} if warnings else {})}

    def put_connections(body:object=Body(...),tenant_id:str | None=None,acct:dict=Depends(get_current_account)):
        tid=domain(acct,tenant_id)
        if not isinstance(body,dict) or not {'items','expected_revision'}<=set(body) or set(body)-{'items','expected_revision','main_model_id'}: raise HTTPException(422,'invalid_connection_request')
        return execute(lambda:central(acct).save_connections(tid,body['items'],body['expected_revision'],main_model_id=body.get('main_model_id'),actor=acct.get('account_id')))

    def get_asr(tenant_id:str | None=None,acct:dict=Depends(get_current_account)):
        tid=domain(acct,tenant_id)
        return execute(lambda:central(acct).asr_view(tid,fallback=lambda:get_legacy_asr_config(tid)))

    def put_asr(body:object=Body(...),tenant_id:str | None=None,acct:dict=Depends(get_current_account)):
        tid=domain(acct,tenant_id)
        if not isinstance(body,dict) or set(body)!={'values','expected_revision'}: raise HTTPException(422,'invalid_asr_request')
        return execute(lambda:central(acct).save_asr(tid,body['values'],body['expected_revision'],fallback=lambda:get_legacy_asr_config(tid)))

    def get_ocr(tenant_id:str | None=None,acct:dict=Depends(get_current_account)):
        tid=domain(acct,tenant_id)
        return execute(lambda:central(acct).ocr_view(tid))

    def put_ocr(body:object=Body(...),tenant_id:str | None=None,acct:dict=Depends(get_current_account)):
        tid=domain(acct,tenant_id)
        if not isinstance(body,dict) or set(body)!={'items','expected_revision'}:
            raise HTTPException(422,'invalid_ocr_request')
        return execute(lambda:central(acct).save_ocr(tid,body['items'],body['expected_revision']))

    def available(acct:dict=Depends(get_current_account), device: Literal['desktop','mobile'] | None=None, setup_status: bool=False):
        tenant,account=acct.get('tenant_id'),acct.get('account_id')
        if not tenant or not account: raise HTTPException(403,'model_identity_unavailable')
        directory=get_catalog_store(acct)
        snapshot=execute(lambda:directory.snapshot(tenant))
        # No private base/key or administrative metadata is returned. Each item
        # refers only to this tenant's connection; no cross-tenant inheritance.
        items=[]
        from ..model_catalog import resolve_model
        # Resolve from this one detached tenant snapshot, avoiding an N+1 read race.
        class FrozenCatalog:
            rules=directory.rules
            principal=directory.principal
            def snapshot(self, _tenant):
                return snapshot
        import time
        deadline=time.monotonic()+5
        metadata_cache={}
        native_host=None
        host_checked=False
        def native_metadata(item, revision):
            nonlocal native_host, host_checked
            key=(item['id'],item['provider'],item['model'],revision)
            if key not in metadata_cache:
                if not host_checked:
                    native_host=get_host_model_service() if callable(get_host_model_service) else None
                    host_checked=True
                if native_host is None:
                    raise ModelCatalogError('model_source_unavailable')
                try:
                    metadata_cache[key]=native_host.native_source_for(item,revision,deadline=deadline)
                except Exception:
                    raise ModelCatalogError('model_source_unavailable') from None
            return metadata_cache[key]
        if setup_status:
            # Resolve only this device's ordinary-chat default. A catalog entry
            # can exist without a usable connection. Never send a model request.
            import threading
            from ..host_model_service import HostModelError
            if not snapshot['entry'] and not snapshot.get('connections', {}).get('__main_model_id__'):
                return {'setup_status': 'required'}
            try:
                selected = resolve_model(FrozenCatalog(), tenant,
                    purpose='chat.' + device if device else None,
                    consumer='main-conversation', native_source_resolver=native_metadata)
                route = selected['route']
                if (not route and selected['receipt'].get('source') == 'product_main'
                        and not snapshot['entry'].get('model')):
                    return {'setup_status': 'required'}
                if not route or selected['receipt'].get('connection_source') != 'tenant_override':
                    host = get_host_model_service() if callable(get_host_model_service) else None
                    if host is None:
                        return {'setup_status': 'unknown'}
                    facts = host.inspect_selection(selected, tenant_id=tenant, account_id=account,
                        deadline=deadline, cancel_event=threading.Event())
                    if not facts.get('resolved_model') or not facts.get('provider'):
                        return {'setup_status': 'unknown'}
                return {'setup_status': 'ready'}
            except ModelCatalogError as exc:
                return {'setup_status': 'required' if exc.code in {
                    'connection_unavailable', 'model_unavailable', 'model_binding_unconfirmed'} else 'unknown'}
            except HostModelError as exc:
                return {'setup_status': 'required' if exc.bridge_code in {
                    'MISSING_MAIN_MODEL', 'MISSING_PROVIDER', 'MISSING_CREDENTIAL'
                } else 'unknown'}

        aliases=ModelCatalogStore.model_aliases(snapshot['entry'],snapshot, rules=directory.rules, principal=directory.principal)
        for item in snapshot['items']:
            if item['id'] in aliases:
                continue
            try:
                selected = resolve_model(FrozenCatalog(), tenant, requested_model=item['id'],
                                         native_source_resolver=native_metadata)
            except ModelCatalogError:
                continue
            public = {k:v for k,v in item.items() if k in {'id','provider','model','display_name','description','capabilities'}}
            limits = selected.get('execution_limits', {})
            facts = selected.get('model_capabilities', {})
            public['allow_images'] = limits.get('allow_images') is True and 'image' in facts.get('input_modalities', [])
            items.append(public)
        default_id=None
        try:
            purpose='chat.'+device if device else None
            resolved=resolve_model(FrozenCatalog(),tenant,purpose=purpose,consumer='main-conversation',
                                   native_source_resolver=native_metadata)
            route=resolved['route']
            if route and any(i['id']==route['id'] for i in items): default_id=route['id']
            elif callable(get_host_model_service):
                import time, threading
                host=get_host_model_service()
                if host is not None:
                    facts=host.inspect_selection(resolved,tenant_id=tenant,account_id=account,deadline=deadline,cancel_event=threading.Event())
                    matches=[i['id'] for i in items if i['model']==facts.get('resolved_model') and i['provider']==facts.get('provider')]
                    if len(matches)==1: default_id=matches[0]
        except (ModelCatalogError, ValueError): pass
        return {'model_selection_supported':get_model_selection_supported() is True,'catalog':items,
                'revision':snapshot['revision'], 'catalog_revision':snapshot['revision'],
                'policy_revision':snapshot['entry'].get('policy_revision', 0),
                'connection_revision':snapshot.get('connection_revision', 0), 'default_model_id':default_id}

    return {'get_model_connections':get_connections,'put_model_connections':put_connections,
            'get_model_asr':get_asr,'put_model_asr':put_asr,
            'get_model_ocr':get_ocr,'put_model_ocr':put_ocr,'get_available_models':available}
