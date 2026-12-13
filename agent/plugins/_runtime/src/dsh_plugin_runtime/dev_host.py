"""Explicit loopback test host. No apps, real account login or deployment API."""
import argparse
from contextlib import asynccontextmanager
import hashlib
import json
from pathlib import Path
import secrets

from . import __version__
from .asgi import mount_hosted_plugins
from .host import PluginHost, read_manifest


def create_dev_app(plugin_dir,instance_dir,*,tenant,account,admin=False,test_mode=False,dependencies=None,test_services_factory=None,artifact_root=None):
    if test_mode is not True:raise ValueError('explicit_test_mode_required')
    from fastapi import FastAPI,Request,HTTPException,Depends
    from fastapi.responses import RedirectResponse
    plugin_dir=Path(plugin_dir).resolve();instance_dir=Path(instance_dir).resolve()
    manifest=read_manifest(plugin_dir/'plugin.json')
    dependency_manifests={pid:read_manifest(Path(directory)/'plugin.json') for pid,directory in (dependencies or {}).items()}
    if any(pid!=m.plugin_id for pid,m in dependency_manifests.items()) or set(dependency_manifests)!=set(manifest.dependencies):raise ValueError('declare_test_services_for_dependencies')
    identity={'tenant_id':tenant,'account_id':account,'permissions':list(manifest.required_permissions)+(['platform:admin'] if admin else [])}
    if not tenant.startswith('dev-'):raise ValueError('dev_tenant_prefix_required')
    token=secrets.token_urlsafe(32);cookie_name='dsh_plugin_dev_'+hashlib.sha256(str(instance_dir).encode()).hexdigest()[:16]
    instance_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
    config_path=instance_dir/'account-config.json'
    services={'plugin_paths':{manifest.plugin_id:{'materials':str(instance_dir/'materials')}},'plugin_config':lambda pid,p:json.loads(config_path.read_text()) if config_path.exists() else {'top_k':8}}
    from .governance import method_catalog
    from copy import deepcopy
    catalog=method_catalog(manifest.metadata)
    if catalog['settings']:
        method_path=instance_dir/'method-settings.json'
        method_keys={m['enabled_key'] for m in catalog['items'] if m.get('enabled_key')}
        mapping=catalog['settings']; default_key=mapping.get('default_key'); enabled_key=mapping.get('enabled_key')
        defaults={k:False for k in method_keys}
        if enabled_key: defaults[enabled_key]=manifest.default_enabled
        first=catalog['items'][0]
        if first.get('enabled_key'): defaults[first['enabled_key']]=True
        if default_key: defaults[default_key]=first['id']
        class LocalTestSettings:
            def get_state(self,pid,tid):
                if pid!=manifest.plugin_id or tid!=tenant: raise PermissionError('test_scope_mismatch')
                return json.loads(method_path.read_text()) if method_path.exists() else {'config':deepcopy(defaults),'revision':0,'configured':False}
            def get(self,pid,principal): return self.get_state(pid,principal.tenant_id)['config']
        local_settings=LocalTestSettings();services['plugin_settings']=local_settings
    else: local_settings=None
    host=PluginHost(plugin_dir.parent,instance_dir/'runtime',services=services,artifact_root=artifact_root)
    if test_services_factory is not None:host.services.update(test_services_factory(host))
    from .plugin_calls import PluginCallService
    host.services.setdefault('plugin_calls',PluginCallService(lambda:host))
    # Discover only this explicitly selected plugin, regardless of neighboring files.
    host.discover=lambda:host.manifests.update({**dependency_manifests,manifest.plugin_id:read_manifest(plugin_dir/'plugin.json')})
    @asynccontextmanager
    async def lifespan(app):
        host.start()
        try:yield
        finally:host.close()
    app=FastAPI(lifespan=lifespan);app.state.plugin_host=host
    def authenticate(request:Request):
        if request.cookies.get(cookie_name)!=token:raise HTTPException(401,'开发预览会话未建立')
        origin=request.headers.get('origin')
        if origin and origin!=str(request.base_url).rstrip('/'):raise HTTPException(403,'foreign_origin')
        return identity
    mount_hosted_plugins(app,host,authenticate)
    from .governance_asgi import mount_plugin_governance
    mount_plugin_governance(app,host,authenticate)
    @app.get('/')
    def root():
        response=RedirectResponse(f'/api/v1/hosted-plugins/{manifest.plugin_id}/page')
        response.set_cookie(cookie_name,token,httponly=True,samesite='strict')
        return response
    @app.get('/api/v1/plugins/{pid}/settings')
    def method_settings(pid:str,tenant_id:str|None=None,who=Depends(authenticate)):
        if not admin:raise HTTPException(403,'test_admin_required')
        if pid!=manifest.plugin_id or tenant_id not in (None,tenant) or local_settings is None:raise HTTPException(404)
        return local_settings.get_state(pid,tenant)
    @app.put('/api/v1/plugins/{pid}/settings')
    async def method_settings_update(pid:str,request:Request,tenant_id:str|None=None,who=Depends(authenticate)):
        if not admin:raise HTTPException(403,'test_admin_required')
        if pid!=manifest.plugin_id or tenant_id not in (None,tenant) or local_settings is None:raise HTTPException(404)
        body=await request.json();state=local_settings.get_state(pid,tenant)
        if not isinstance(body,dict) or set(body)!={'config','expected_revision'}:raise HTTPException(400,'invalid_request')
        config=body['config']
        if type(body['expected_revision']) is not int or body['expected_revision']!=state['revision']:raise HTTPException(409,'revision_conflict')
        if not isinstance(config,dict) or set(config)!=set(defaults) or any(type(config[k]) is not bool for k in method_keys|({enabled_key} if enabled_key else set())):raise HTTPException(400,'invalid_settings')
        if default_key and config[default_key] not in {m['id'] for m in catalog['items']}:raise HTTPException(400,'unknown_method')
        state={'config':config,'revision':state['revision']+1,'configured':True}
        temporary=method_path.with_suffix('.tmp');temporary.write_text(json.dumps(state));temporary.replace(method_path)
        return state
    @app.get('/health')
    def health():return {'state':host.status().get(manifest.plugin_id,{}).get('state'),'mode':'explicit-test','independent_publish_enabled':False}
    @app.get('/dev/config')
    def config_get(who=Depends(authenticate)):return services['plugin_config'](manifest.plugin_id,who)
    @app.post('/dev/config')
    async def config_set(request:Request,who=Depends(authenticate)):
        value=await request.json()
        if not isinstance(value,dict) or set(value)!={'top_k'} or type(value['top_k']) is not int or not 1<=value['top_k']<=100:raise HTTPException(400,'invalid_config')
        temporary=config_path.with_suffix('.tmp');temporary.write_text(json.dumps(value));temporary.replace(config_path)
        return value
    @app.post('/dev/reload')
    def reload(who=Depends(authenticate)):
        # Source reload is a development action; no publish or rollback endpoint.
        with host._guard:
            host._stop_one(manifest.plugin_id);host.discover();host.factories.pop(manifest.plugin_id,None)
            host.recover(manifest.plugin_id);okay=host.enable(manifest.plugin_id)
        return {'ok':okay,'state':host.status()[manifest.plugin_id]}
    @app.get('/dev/relations')
    def relations(who=Depends(authenticate)):
        path=instance_dir/'runtime'/manifest.plugin_id/'calls.jsonl'
        calls=[x for line in path.read_text().splitlines() if (x:=json.loads(line)).get('tenant')==tenant and x.get('account')==account] if path.exists() else []
        current=host.manifests[manifest.plugin_id]
        return {'plugin':manifest.plugin_id,'plugin_version':current.version,'runtime_version':__version__,
            'manifest_sha256':hashlib.sha256((plugin_dir/'plugin.json').read_bytes()).hexdigest(),
            'declared':current.metadata['hosting'].get('public_interfaces',{}),
            'assembled':{'storage':'SQLite','office':'runtime.office.inspect.v1','models':False,'memory':False},
            'calls':calls[-50:],'independent_publish_enabled':False,'deployment':'whole-site'}
    return app


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plugin',type=Path,required=True);parser.add_argument('--instance',type=Path,required=True)
    parser.add_argument('--artifact-root',type=Path)
    parser.add_argument('--port',type=int,required=True);parser.add_argument('--test-mode',action='store_true')
    parser.add_argument('--tenant',required=True);parser.add_argument('--account',required=True);parser.add_argument('--admin',action='store_true')
    args=parser.parse_args()
    if args.port in (5173,8000) or not 1024<=args.port<=65535:parser.error('use a separate development port')
    app=create_dev_app(args.plugin,args.instance,tenant=args.tenant,account=args.account,admin=args.admin,test_mode=args.test_mode,artifact_root=args.artifact_root)
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=args.port)


if __name__=='__main__':main()
