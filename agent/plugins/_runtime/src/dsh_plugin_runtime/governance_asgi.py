"""Authenticated governance adapters, separately mounted from business endpoints."""
from __future__ import annotations

import json
from starlette.requests import Request

from .adapters import principal_from_account
from .governance import baseline_check, governance_catalog, method_view, wiring_snapshot, _snapshot


def mount_plugin_governance(app, host, get_current_account):
    from fastapi import Depends, HTTPException
    from fastapi.responses import JSONResponse
    from starlette.concurrency import run_in_threadpool
    from .host import require_principal, HostError

    def response(value):
        return JSONResponse(value, headers={'Cache-Control': 'no-store'})

    def administrator(account):
        if not {'platform:admin', 'tenant:admin'}.intersection(account.get('permissions') or []):
            raise HTTPException(403, detail='缺少插件治理权限')
        return principal_from_account(account)

    def translate(exc):
        if isinstance(exc, KeyError): raise HTTPException(404, detail='插件不存在') from None
        if isinstance(exc, ValueError): raise HTTPException(400, detail='方法或请求无效') from None
        if isinstance(exc, PermissionError): raise HTTPException(403, detail='缺少插件权限') from None
        raise HTTPException(503, detail='检查暂不可用，请重试') from None

    @app.get('/api/v1/hosted-plugins/{plugin_id}/governance')
    async def methods(plugin_id: str, account=Depends(get_current_account)):
        administrator(account)
        try: return response(await run_in_threadpool(governance_catalog, host, plugin_id))
        except Exception as exc: translate(exc)

    @app.get('/api/v1/hosted-plugins/{plugin_id}/governance/usage')
    async def usage(plugin_id: str, request: Request, account=Depends(get_current_account)):
        principal = administrator(account)
        try:
            if plugin_id not in host.manifests: raise KeyError()
            from .governance_usage import resolve_usage_range
            pairs = list(request.query_params.multi_items())
            if len(dict(pairs)) != len(pairs): raise ValueError('duplicate_parameter')
            bounds = resolve_usage_range(dict(pairs))
            result = await run_in_threadpool(host.usage_snapshot, principal, plugin_id,
                                            since=bounds['since'], until=bounds['until'])
            result['range'] = bounds
            return response(result)
        except Exception as exc: translate(exc)

    @app.get('/api/v1/plugin-governance/wiring')
    async def wiring(account=Depends(get_current_account)):
        administrator(account)
        try: return response(await run_in_threadpool(wiring_snapshot, host))
        except Exception as exc: translate(exc)

    @app.post('/api/v1/hosted-plugins/{plugin_id}/governance/checks')
    async def check(plugin_id: str, request: Request, account=Depends(get_current_account)):
        principal = administrator(account)
        if request.query_params: raise HTTPException(400, detail='检查不接受指定身份或作用域')
        try:
            if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
                raise ValueError('json_required')
            chunks, size = [], 0
            async for chunk in request.stream():
                size += len(chunk)
                if size > 4096: raise ValueError('body_too_large')
                chunks.append(chunk)
            def unique(items):
                result = {}
                for key, value in items:
                    if key in result: raise ValueError('duplicate_key')
                    result[key] = value
                return result
            body = json.loads(b''.join(chunks), object_pairs_hook=unique)
            if not isinstance(body, dict) or body.keys() - {'method_id'}: raise ValueError('invalid_request')
            method_id = body.get('method_id')
            if method_id is not None and (not isinstance(method_id, str) or len(method_id) > 64):
                raise ValueError('invalid_method')
            return response(await run_in_threadpool(baseline_check, host, plugin_id, principal, method_id))
        except Exception as exc: translate(exc)

    @app.get('/api/v1/hosted-plugins/{plugin_id}/methods/{method_id}/views/{view}/identity')
    def view_identity(plugin_id: str, method_id: str, view: str, account=Depends(get_current_account)):
        # Professional view access is still authenticated; backend UI requires admin.
        principal = principal_from_account(account)
        if view == 'admin': administrator(account)
        try:
            registered, loaded, _, _ = _snapshot(host, plugin_id)
            manifest = loaded or registered
            require_principal(principal, set(registered.required_permissions) | set(manifest.required_permissions))
            if loaded is None: raise HostError('plugin_unavailable')
            resolved = method_view(manifest.metadata, method_id, view)
            if resolved is None: raise KeyError('view_not_provided')
            if getattr(host, 'native_lifecycle', False) is True:
                if not host.can_invoke(plugin_id): raise HostError('plugin_unavailable')
                identity = principal  # Native public execution already uses this trusted identity.
            else:
                instance = host.get(plugin_id)
                mapper = getattr(instance, 'principal', None)
                identity = mapper(principal) if callable(mapper) else principal
            from .ui_assets import published_ui_bundle
            bundle = published_ui_bundle(host,plugin_id,manifest)
            return response({'identity': {'tenant_id': identity.tenant_id, 'account_id': identity.account_id,
                             'permissions': sorted(identity.permissions)}, 'method_id': method_id,
                             'view': view, 'ui': {'module': resolved['module'], view: resolved['export'],
                                 **({'asset_revision': bundle.revision} if bundle is not None else {}),
                                 **({'localization':bundle.localization} if bundle is not None and bundle.localization is not None else {}),
                                 **({'http_routes': manifest.metadata.get('hosting', {}).get('ui', {})['http_routes']}
                                    if 'http_routes' in manifest.metadata.get('hosting', {}).get('ui', {}) else {})},
                             'loaded_version': loaded.version})
        except Exception as exc: translate(exc)
