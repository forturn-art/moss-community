"""Model configuration: equivalent handlers with explicit dynamic dependencies."""
from __future__ import annotations
from .request_models import CredentialRequest
from .request_models import ModelSettingsRequest, ModelCapacityRequest, ModelVerificationRequest, ChatRequest
from fastapi import Depends, Request
from fastapi import HTTPException
import re
import asyncio
import threading
import time
from email.message import Message

from ..model_catalog import catalog_items, catalog_store
from dsh_plugin_sdk.localization import MessageDescriptor


def create_handlers(*,
    get_LLM_CONSUMERS,
    _entry_view,
    _mask_key,
    _read_credentials,
    _require_config_write_tenant,
    get_credential_store,
    get_current_account,
    get_llm_usage_store,
    require_permission,
    get_capacity_store=None,
    run_model_verification=None,
    get_model_selection_supported=None,
    get_model_verification_supported=None,
    get_plugin_host=None,
    get_model_rules=None,
):
    def actor(acct):
        from dsh_plugin_runtime.adapters import principal_from_account
        return principal_from_account(acct)

    def rules(acct):
        from ..model_catalog_store import ModelCatalogError
        if callable(get_model_rules):return get_model_rules(acct)
        if callable(get_plugin_host):return get_plugin_host().services['model_selection_rules']
        raise ModelCatalogError('model_policy_unavailable')

    def native_sources(tid, *, required=False):
        # Existing host getter is the sole public composition point. No key leaves it.
        from ..runtime import get_host_model_service
        host=get_host_model_service()
        if host is None:
            if required:raise HTTPException(503,'model_source_unavailable')
            return {}
        try:return host.native_sources(tid,deadline=time.monotonic()+5)
        except Exception:
            if required:raise HTTPException(503,'model_source_unavailable') from None
            return {}

    def model_policy_supported():
        return {'selection_mode', 'purposes'} <= set(ModelSettingsRequest.model_fields)

    def model_selection_supported():
        try:
            return ('requested_model' in ChatRequest.model_fields
                    and callable(get_model_selection_supported) and get_model_selection_supported() is True)
        except Exception:
            return False

    def model_verification_supported():
        try:
            return ({'requested_model', 'purpose'} <= set(ModelVerificationRequest.model_fields)
                    and callable(run_model_verification)
                    and callable(get_model_verification_supported) and get_model_verification_supported() is True)
        except Exception:
            return False

    async def require_policy_schema(request: Request):
        # Reuse this endpoint's cached raw body and the single current schema.
        # Reject unsupported/unknown input before any credential mutation and
        # before FastAPI can include a secret input value in validation output.
        # Match FastAPI's accepted JSON media types before it can validate
        # an unparsed byte body and echo that body in its default 422 output.
        content_type = request.headers.get('content-type')
        media = Message()
        if content_type:
            media['content-type'] = content_type
        subtype = media.get_content_subtype()
        if not content_type or media.get_content_maintype() != 'application' or not (subtype == 'json' or subtype.endswith('+json')):
            raise HTTPException(422, 'invalid_request')
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise HTTPException(400, 'invalid_request') from None
        if not model_policy_supported() and isinstance(body, dict) and {'selection_mode', 'purposes'} & body.keys():
            raise HTTPException(409, 'model_policy_schema_unavailable')
        if not isinstance(body, dict):
            raise HTTPException(422, 'invalid_request')
        if set(body) - set(ModelSettingsRequest.model_fields):
            raise HTTPException(422, 'invalid_request')
        try:
            ModelSettingsRequest.model_validate(body)
        except ValueError:
            raise HTTPException(422, 'invalid_request') from None

    def get_model_settings(tenant_id: str | None = None, acct: dict = Depends(get_current_account)):
        """读集中模型 API 配置：main（集中 key，脱敏）+ consumers（消费方注册清单）。决定账 #55 复验阻断6：tenant:admin 读本租户，platform:admin 可指定任意租户，普通账号 403。

    key 真源 = credential 表（provider='__model__'，按租户）；产品继承连接可用状态未知，不读取开发 DSH key。
    """
        tid = _require_config_write_tenant(acct, tenant_id)
        value = settings_view(tid,acct)
        from ..model_configuration_policy import management_ui_target
        try:
            if get_plugin_host is None:
                from ..hosting import get_host
                host = get_host()
            else:
                host = get_plugin_host()
            target = management_ui_target(host)
        except RuntimeError:
            target = {'available':False,'reason':'model_configuration_policy_unavailable'}
        return {**value, 'management_ui':target}

    def settings_view(tid,acct):
        credential = get_credential_store()
        selected_rules,selected_actor=rules(acct),actor(acct)
        from ..model_catalog_store import ModelCatalogStore, ModelCatalogError
        from ..model_catalog import deployment_items
        try:
            if hasattr(credential, 'db_path'):
                snapshot = ModelCatalogStore(credential.db_path, seed=deployment_items, decrypt=credential._decrypt, rules=selected_rules, principal=selected_actor).snapshot(tid)
                entry = snapshot['entry']
            else:
                snapshot = catalog_store(rules=selected_rules, principal=selected_actor).read()
                entry = credential.get("__model__", tid) or {}
        except ModelCatalogError as error:
            raise HTTPException(503, error.code) from None
        try:
            policy = ModelCatalogStore.policy(entry, snapshot, rules=selected_rules, principal=selected_actor)
            defaults = ModelCatalogStore.defaults(entry, snapshot, rules=selected_rules, principal=selected_actor)
            policies = ModelCatalogStore.model_policies(entry, snapshot, validate_capabilities=False, validate_connections=False, rules=selected_rules, principal=selected_actor)
            policy_revision = entry.get('policy_revision', 0)
            if type(policy_revision) is not int or policy_revision < 0:
                raise ModelCatalogError('configuration_unreadable')
        except ModelCatalogError as error:
            raise HTTPException(503, error.code) from None
        view = _entry_view(entry)
        catalog = snapshot['items']
        saved = (entry.get("model") or "").strip()
        effective = saved if any(item['id'] == saved for item in catalog) else 'main' 
        # 清单与来源：几个模型、几个密钥、来自哪里；只回脱敏状态，不回明文。
        return {"configuration_scope": "platform_default_template" if tid == "" else "tenant",
                "default_masked": None,
                "main": view,
                "connection": {"name": entry.get("connection_name", ""), "api_base": entry.get("api_base", "")},
                "model_policy_supported": model_policy_supported(),
                "model_selection_supported": model_selection_supported(),
                "model_verification_supported": model_verification_supported(),
                "smart_routing": bool(tid) and entry.get('smart_routing') is True,
                **policy, **defaults,
                'model_policies': policies, 'policy_revision': policy_revision,
                'model_aliases': ModelCatalogStore.model_aliases(entry, snapshot, rules=selected_rules, principal=selected_actor),
                'native_sources': native_sources(tid),
                'connection_revision': snapshot.get('connection_revision', 0),
                'providers': [{'id': identifier, 'label': label, 'capabilities': ['chat']}
                              for identifier, label in [('deepseek-official', 'DeepSeek'), ('glm-official', 'GLM'),
                                                        ('openai-compatible', 'OpenAI compatible')]],
                "selected": saved,
                "effective": effective,
                "save_effective": bool(saved) and effective == saved,
                "selection_resolved": effective == saved or saved in ("", "main", "default", "product-main"),
                "runtime_confirmed": False,
                "consumer_basis": "declared",
                "key_state": {"tenant_configured": bool(entry.get("model_api_key")),
                              "source": "tenant" if entry.get("model_api_key") else "product_unknown",
                              "masked": _mask_key(entry.get("model_api_key") or ""),
                              "count": 1 if entry.get("model_api_key") else 0,
                              "default_available": None},
                "catalog": [dict(item, selected=item["id"] == saved,
                                 effective=item["id"] == effective) for item in catalog],
                "catalog_count": len(catalog),
                "catalog_revision": snapshot['revision'],
                "consumers": [{"plugin_id": pid, "label": label} for pid, label in get_LLM_CONSUMERS()]}


    def set_model_settings(req: ModelSettingsRequest, tenant_id: str | None = None, acct: dict = Depends(get_current_account), _policy_schema=Depends(require_policy_schema)):
        """保存集中模型 API key（留空保留已有租户凭据；无覆盖继承产品连接）。决定账 #55 复验阻断6：platform:admin 写任意租户，tenant:admin 写本租户。"""
        tid = _require_config_write_tenant(acct, tenant_id)
        credential = get_credential_store()
        selected_rules,selected_actor=rules(acct),actor(acct)
        if hasattr(credential, "db_path"):
            from ..model_catalog import deployment_items
            from ..model_catalog_store import ModelCatalogStore, ModelCatalogError
            directory = ModelCatalogStore(credential.db_path, seed=deployment_items, decrypt=credential._decrypt, rules=selected_rules, principal=selected_actor)
            changes = req.model_dump(exclude_unset=True, exclude={'expected_revision', 'expected_policy_revision', 'expected_connection_revision'})
            saved_snapshot=directory.snapshot(tid)
            source_policies=changes.get('model_policies',saved_snapshot['entry'].get('model_policies',{}))
            aliases=changes.get('model_aliases',saved_snapshot['entry'].get('model_aliases',{}))
            needs_native=('model_aliases' in changes or any(isinstance(policy,dict) and policy.get('source_ref') for policy in source_policies.values()))
            sources=native_sources(tid,required=True) if needs_native else {}
            trusted={}
            for item in saved_snapshot['items']:
                policy=source_policies.get(item['id'],{})
                if not policy:
                    policy=next((source_policies.get(key,{}) for key,binding in aliases.items()
                                 if binding.get('canonical_id')==item['id'] and source_policies.get(key)),{})
                reference=policy.get('source_ref')
                facts=sources.get(reference,{}).get('capabilities',{}).get(item['model'])
                if facts is not None:trusted[item['id']]=facts
            try:
                entry = directory.update_selection(tid, changes, encrypt=credential._encrypt,
                                                   expected_revision=req.expected_revision,
                                                   expected_policy_revision=req.expected_policy_revision,
                                                   expected_connection_revision=req.expected_connection_revision,
                                                   native_sources=sources, trusted_capabilities=trusted)
            except ModelCatalogError as error:
                status = {'revision_conflict': 409, 'model_in_use': 409, 'policy_revision_required': 409,
                          'managed_policy_required': 409, 'source_revision_conflict': 409, 'model_alias_in_use': 409, 'configuration_unreadable': 503}.get(error.code, 422)
                raise HTTPException(status, error.code) from None
            return {**settings_view(tid,acct), "configured": bool(entry.get("model_api_key"))}
        # Lightweight injected stores retain their established test/adapter contract.
        if {'model_policies', 'model_aliases', 'smart_routing', 'expected_policy_revision',
            'expected_connection_revision'} & req.model_fields_set:
            raise HTTPException(503, 'model_policy_store_unavailable')
        entry = dict(credential.get("__model__", tid) or {})
        if "connection_name" in req.model_fields_set:
            entry["connection_name"] = (req.connection_name or "").strip()
        if "api_base" in req.model_fields_set:
            entry["api_base"] = (req.api_base or "").strip()
        # 只在本轮显式提交了密钥字段时才改密钥：只切模型不会误清空已保存的 Key。
        if "model_api_key" in req.model_fields_set and req.model_api_key.strip():
            entry["model_api_key"] = (req.model_api_key or "").strip()
        if req.model:
            wanted = req.model.strip()
            # 目录外的模型名不写入：保存成功不能冒充运行生效，未知模型明确拒绝。
            if wanted not in ("", "main", "default", "product-main") and not any(item["id"] == wanted for item in catalog_items(rules=selected_rules, principal=selected_actor)):
                raise HTTPException(status_code=400, detail="该模型不在当前模型目录中，不能保存；请先在目录中登记。")
            entry["model"] = wanted
        policy_changes = {key: getattr(req, key) for key in ('selection_mode', 'purposes')
                          if key in req.model_fields_set}
        if policy_changes:
            from ..model_catalog_store import ModelCatalogStore, ModelCatalogError
            try:
                entry.update(ModelCatalogStore.policy({**entry, **policy_changes}, {'items': catalog_items(rules=selected_rules, principal=selected_actor)}, rules=selected_rules, principal=selected_actor))
            except ModelCatalogError as error:
                raise HTTPException(400, error.code) from None
        from ..model_catalog_store import ModelCatalogStore, ModelCatalogError
        try:
            updates = {k: getattr(req,k) for k in ('chat_models','plugin_model') if k in req.model_fields_set}
            if updates: entry.update(ModelCatalogStore.defaults({**entry, **updates}, {'items': catalog_items(rules=selected_rules, principal=selected_actor)}, rules=selected_rules, principal=selected_actor))
        except ModelCatalogError as error: raise HTTPException(400, error.code) from None
        get_credential_store().set("__model__", entry, tid)
        return {**settings_view(tid,acct), "configured": bool(entry.get("model_api_key"))}


    async def require_verification_schema(request: Request):
        media = Message()
        content_type = request.headers.get('content-type')
        if content_type: media['content-type'] = content_type
        subtype = media.get_content_subtype()
        if not content_type or media.get_content_maintype() != 'application' or not (subtype == 'json' or subtype.endswith('+json')):
            raise HTTPException(422, 'invalid_request')
        try:
            body = await request.json()
            ModelVerificationRequest.model_validate(body)
        except (ValueError, TypeError):
            raise HTTPException(422, 'invalid_request') from None

    async def verify_model(req: ModelVerificationRequest, request: Request,
                           acct: dict = Depends(get_current_account), _schema=Depends(require_verification_schema)):
        # Only this authenticated administrator's own tenant; never a body/query target.
        _require_config_write_tenant(acct, None)  # Permission only: empty config domain is a template.
        tenant = acct.get('tenant_id')
        account = acct.get('account_id')
        if not tenant or not account: raise HTTPException(403, 'model_identity_unavailable')
        if run_model_verification is None:
            raise HTTPException(503, 'model_host_unavailable')
        cancel = threading.Event()
        started = time.monotonic()
        timeout = min(20, capacity_store().get()['request_seconds'])
        worker = asyncio.create_task(asyncio.to_thread(run_model_verification,
            tenant=tenant, account=account, requested_model=req.requested_model,
            purpose=req.purpose, cancel_event=cancel, timeout=timeout))
        try:
            while not worker.done():
                if await request.is_disconnected():
                    cancel.set()
                await asyncio.sleep(.025)
            result = await worker
        except asyncio.CancelledError:
            cancel.set()
            raise
        except Exception:
            return {'ok': False, 'status': 'failed', 'response_received': False,
                    'model_routing': None, 'usage': None, 'elapsed_ms': int((time.monotonic()-started)*1000),
                    'error': 'model_verification_failed'}
        finally:
            # The existing cancellation chain stops real sockets; no second request or retry.
            if not worker.done(): cancel.set()
        from ..host_model_service import public_model_receipt, public_model_usage
        ok = bool(result.ok) and not cancel.is_set()
        status = 'ok' if ok else ('cancelled' if cancel.is_set() else result.status)
        if status not in ('ok', 'failed', 'timeout', 'cancelled'): status = 'failed'
        code = None if ok else (result.error or 'model_verification_failed')
        if code is not None and not re.fullmatch(r'[a-z][a-z0-9_]{0,79}', code): code = 'model_verification_failed'
        return {'ok': ok, 'status': status, 'response_received': ok,
                'model_routing': public_model_receipt(result.model_routing) if ok else None,
                'usage': public_model_usage(result.model_usage) if ok else None,
                'elapsed_ms': max(0, int((time.monotonic()-started)*1000)), 'error': code}

    def get_model_receipts(acct: dict = Depends(get_current_account)):
        tenant, account = acct.get('tenant_id'), acct.get('account_id')
        if not tenant or not account: raise HTTPException(403, 'model_identity_unavailable')
        administrator = bool({'platform:admin', 'tenant:admin'} & set(acct.get('permissions') or ()))
        return {'items': get_llm_usage_store().receipts(tenant, None if administrator else account)}

    def get_model_usage(acct: dict = Depends(require_permission("platform:admin"))):
        """集中模型 API 调用情况（决定账 §8/§22.3 运行事实）。仅平台管理员。"""
        return get_llm_usage_store().stats()


    def cost_store():
        from ..model_costs import ModelCostStore
        return ModelCostStore(get_llm_usage_store().db_path)

    def price_candidates(acct, tenant_id=None):
        from ..model_catalog import resolve_model, deployment_items
        from ..model_catalog_store import ModelCatalogStore, ModelCatalogError
        from ..model_costs import target_key, CostError
        tid = _require_config_write_tenant(acct, tenant_id)
        if not tid:
            raise HTTPException(403, 'model_identity_unavailable')
        credential = get_credential_store()
        selected_rules,selected_actor=rules(acct),actor(acct)
        catalog = ModelCatalogStore(credential.db_path, seed=deployment_items, decrypt=credential._decrypt, rules=selected_rules, principal=selected_actor)
        result = {target_key(item['target']): item for item in cost_store().observed_targets(tid)}
        try:
            items = catalog.read()['items']
        except ModelCatalogError:
            raise HTTPException(503, 'model_configuration_unavailable') from None
        for item in items:
            try:
                receipt = resolve_model(catalog, tid, requested_model=item['id'])['receipt']
                target = {'tenant': tid, 'connection_id': receipt.get('connection_id'),
                          'provider': receipt.get('provider'), 'model': receipt.get('resolved_model')}
                key = target_key(target)
            except (ModelCatalogError, CostError):
                continue
            result[key] = {'target': target, 'label': item.get('display_name') or item['model'], 'source': 'configured'}
        return tid, list(result.values())

    def get_model_costs(tenant: str | None = None, account: str | None = None, model: str | None = None,
                        source: str | None = None, execution_status: str | None = None,
                        provider: str | None = None, connection_id: str | None = None,
                        date_from: str | None = None, date_to: str | None = None, page: int = 1, page_size: int = 25,
                        view: str | None = None, group_key: str | None = None,
                        acct: dict = Depends(require_permission('platform:admin'))):
        from ..model_costs import CostError, COST_COVERAGE_NOTE
        try:
            result = cost_store().summary(tenant=tenant, account=account, model=model, source=source, execution_status=execution_status, provider=provider, connection_id=connection_id, date_from=date_from,
                                        date_to=date_to, page=page, page_size=page_size, view=view, group_key=group_key)
            coverage = result.get('coverage')
            if isinstance(coverage, dict) and coverage.get('note') == COST_COVERAGE_NOTE:
                return {**result, 'coverage': {**coverage, 'note_descriptor': MessageDescriptor(
                    'platform.common', 'modelCosts.coverage', {}, COST_COVERAGE_NOTE).to_dict()}}
            return result
        except CostError as error:
            raise HTTPException(422, str(error)) from None

    def get_model_prices(tenant_id: str | None = None, acct: dict = Depends(require_permission('platform:admin'))):
        tid, candidates = price_candidates(acct, tenant_id)
        result = cost_store().prices()
        return {**result, 'items': [item for item in result['items'] if item['target']['tenant'] == tid],
                'tenant': tid, 'candidates': candidates}

    async def set_model_price(request: Request, acct: dict = Depends(require_permission('platform:admin'))):
        from ..model_costs import CostError
        try:
            body = await request.json()
        except (ValueError, TypeError):
            raise HTTPException(422, 'invalid_request') from None
        expected = {'target', 'rates', 'currency', 'cache_mode', 'expected_revision'}
        if not isinstance(body, dict) or set(body) != expected or not isinstance(body.get('target'), dict):
            raise HTTPException(422, 'invalid_request')
        tid = body['target'].get('tenant')
        if not isinstance(tid, str) or not tid or len(tid) > 160:
            raise HTTPException(422, 'invalid_price_target')
        _, candidates = price_candidates(acct, tid)
        if not any(item['target'] == body['target'] for item in candidates):
            raise HTTPException(422, 'price_target_unavailable')
        try:
            return cost_store().save_price(**body, actor=acct.get('account_id') or acct.get('id'))
        except CostError as error:
            raise HTTPException(409 if str(error) == 'revision_conflict' else 422, str(error)) from None


    def capacity_store():
        if get_capacity_store is not None: return get_capacity_store()
        from ..model_capacity import capacity_store as get_store
        return get_store()

    def capacity_view(apply=False):
        from .. import runtime, conversation_session
        from ..model_capacity import bridge_capacity, sync_bridge_capacity
        store = capacity_store()
        versions = {}
        try:
            if callable(getattr(store, 'snapshot', None)):
                snapshot = store.snapshot()
                settings = snapshot['values']
                versions = {'revision': snapshot['revision']}
            else:
                settings = store.get()
        except ValueError:
            raise HTTPException(503, 'configuration_unreadable') from None
        conversation_session._SLOTS.configure(settings['conversation_limit'])
        error = None
        display = {}
        try:
            if apply and runtime._model_bridge:
                sync_bridge_capacity(runtime._model_bridge, settings, force=True)
            bridge = bridge_capacity(runtime._model_bridge)
        except Exception:
            bridge = None
            error = '模型通道运行状态暂不可读；配置已保存，但模型容量未确认生效。'
            display['error_descriptor'] = MessageDescriptor('platform.common', 'modelCapacity.unreadable', {}, error).to_dict()
        return {**versions, 'saved':settings, 'conversation':conversation_session._SLOTS.snapshot(), 'model':bridge,
                'applied':bool(bridge and bridge.get('maxConcurrent') == settings['model_limit'] and bridge.get('maxQueue') == settings['queue_limit'] and bridge.get('queueTimeoutMs') == settings['queue_seconds']*1000 and bridge.get('timeoutMs') == settings['request_seconds']*1000), 'error':error, **display}

    def get_model_capacity(acct: dict = Depends(require_permission('platform:admin'))):
        return capacity_view()

    async def require_capacity_schema(request: Request):
        try:
            body = await request.json()
            ModelCapacityRequest.model_validate(body)
        except (ValueError, TypeError):
            raise HTTPException(422, 'invalid_request') from None

    def set_model_capacity(req: ModelCapacityRequest, acct: dict = Depends(require_permission('platform:admin')),
                           _schema=Depends(require_capacity_schema)):
        values = req.model_dump(exclude_unset=True, exclude={'expected_revision'})
        try:
            if 'expected_revision' in req.model_fields_set:
                capacity_store().set(values, expected_revision=req.expected_revision)
            else:
                capacity_store().set(values)
        except ValueError as error:
            code = str(error) if str(error) in {'revision_conflict', 'configuration_unreadable'} else 'invalid_capacity'
            raise HTTPException({'revision_conflict': 409, 'configuration_unreadable': 503}.get(code, 422), code) from None
        return capacity_view(apply=True)

    def get_credentials(tenant_id: str | None = None, acct: dict = Depends(get_current_account)):
        """读外部账号凭证列表（脱敏：ID 部分显示，secret 不回读明文）。决定账 #55 复验阻断6：tenant:admin 读本租户，platform:admin 可指定任意租户，普通账号 403。"""
        tid = _require_config_write_tenant(acct, tenant_id)
        out = {}
        from ..service_providers.credentials import RETIRED_CREDENTIAL_PROVIDERS
        for provider, c in _read_credentials(tid).items():
            from ..service_providers.authority_receipts import RESERVED_PROVIDER
            if provider == RESERVED_PROVIDER or provider.casefold() in RETIRED_CREDENTIAL_PROVIDERS:continue
            out[provider] = {
                "name": c.get("name") or provider,
                "configured": bool((c.get("access_key_secret") or "").strip()),
                "masked_id": _mask_key(c.get("access_key_id") or ""),
            }
        return {"credentials": out}


    def set_credential(provider: str, req: CredentialRequest, tenant_id: str | None = None, acct: dict = Depends(get_current_account)):
        """保存外部账号凭证（secret 只写不读回；字段留空表示保持不变）。决定账 #55 复验阻断6：platform:admin 写任意租户，tenant:admin 写本租户。"""
        tid = _require_config_write_tenant(acct, tenant_id)
        from ..service_providers.authority_receipts import RESERVED_PROVIDER
        from ..service_providers.credentials import RETIRED_CREDENTIAL_PROVIDERS
        if provider == RESERVED_PROVIDER:raise HTTPException(403, 'reserved_credential_namespace')
        if provider.casefold() in RETIRED_CREDENTIAL_PROVIDERS:raise HTTPException(410, 'credential_provider_retired')
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", provider):
            raise HTTPException(status_code=400, detail="非法 provider")
        c = dict(get_credential_store().get(provider, tid) or {})
        if req.name.strip():
            c["name"] = req.name.strip()
        if req.access_key_id.strip():
            c["access_key_id"] = req.access_key_id.strip()
        if req.access_key_secret.strip():
            c["access_key_secret"] = req.access_key_secret.strip()
        get_credential_store().set(provider, c, tid)
        return {"provider": provider, "configured": bool((c.get("access_key_secret") or "").strip())}


    return {
        'get_model_capacity':get_model_capacity,
        'set_model_capacity':set_model_capacity,
        'get_model_settings': get_model_settings,
        'set_model_settings': set_model_settings,
        'get_model_usage': get_model_usage,
        'get_model_costs': get_model_costs,
        'get_model_prices': get_model_prices,
        'set_model_price': set_model_price,
        'verify_model': verify_model,
        'get_model_receipts': get_model_receipts,
        'get_credentials': get_credentials,
        'set_credential': set_credential,
    }
