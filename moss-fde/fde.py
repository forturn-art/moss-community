"""Start a standalone Moss FDE installation with deployer-owned local state."""
import argparse
from getpass import getpass
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sys
import uuid

HERE=Path(__file__).resolve().parent
PROJECT=HERE/'project'
RUNTIME=PROJECT/'plugins/_runtime'
MODULES=(PROJECT/'apps/server',RUNTIME,RUNTIME/'src',PROJECT/'packages/dsh-plugin-sdk/src')
PLUGINS=('fde_task_management','diagnostics','version_records','resource_library','fde_testing','backup','development_assets','menu_management','fde_interaction_archive','security_audit')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',required=True,type=Path,help='Private deployment data directory outside this application')
    sub=parser.add_subparsers(dest='action',required=True)
    init=sub.add_parser('init-admin');init.add_argument('--origin',required=True,help='Your public HTTPS origin');init.add_argument('--username',required=True)
    serve=sub.add_parser('serve');serve.add_argument('--port',type=int,default=8765);serve.add_argument('--tls-cert');serve.add_argument('--tls-key')
    provider=sub.add_parser('allow-provider');provider.add_argument('--name',required=True);provider.add_argument('--url',required=True)
    args=parser.parse_args();path=args.data.expanduser().absolute()
    if path.resolve()!=path or path.is_relative_to(HERE) or HERE.is_relative_to(path):parser.error('Choose a separate private, non-symlink data directory')
    os.umask(0o077)
    for name in tuple(os.environ):
        if name.startswith(('DSH_','FDE_','OPENAI_','DEEPSEEK_','ANTHROPIC_','AZURE_OPENAI_','HF_','GH_','GITHUB_')) or name in ('NODE_PATH','NODE_OPTIONS','PYTHONPATH','PYTHONHOME'):
            os.environ.pop(name,None)
    os.environ.update(DSH_DATA_DIR=str(path/'app-data'),PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1', GH_CONFIG_DIR=str(path/'github-config'))
    sys.path[:0]=list(map(str,MODULES))
    db=path/'identity.sqlite3';task_data=path/'runtime/fde-task-management';marker=task_data/'central-instance.json'
    if args.action=='init-admin':
        if path.exists():parser.error('Data directory already exists; initialization requires a new directory')
        if not re.fullmatch(r'https://[a-z0-9.-]+(?::[0-9]{1,5})?',args.origin):parser.error('Invalid HTTPS origin')
        if not re.fullmatch(r'[a-z0-9_.-]{3,64}',args.username):parser.error('Use 3 to 64 lowercase letters, digits, dots, dashes or underscores')
        pw=getpass('Administrator password: ')
        if not 12<=len(pw)<=128 or pw!=getpass('Confirm password: '):parser.error('Passwords must match and be 12 to 128 characters')
        from app.store import TenantStore
        path.mkdir(mode=0o700,parents=False)
        try:
            store=TenantStore(db)
            try:
                tenant=store.create_tenant('Moss FDE','standalone-fde')
                account=store.create_account(tenant['id'],args.username,args.username,password=pw,permissions=['platform:admin','task:manage','backup:tenant'])
            finally:store._conn.close()
            instance=uuid.uuid4().hex
            task_data.mkdir(parents=True);marker.write_text(json.dumps(dict(host=socket.gethostname(),origin=args.origin,instance_id=instance)))
            binding=dict(central_id=instance,project_id='fde-operations',tenant_id=tenant['id'],account_id=account['id'],approval_reference='Initial deployment administrator')
            (path/'authority-binding.json').write_text(json.dumps(binding));print('Moss FDE initialized.')
        except BaseException:
            shutil.rmtree(path);raise
        return
    if not db.is_file() or not marker.is_file() or path.stat().st_mode&0o077:parser.error('Expected a private, initialized data directory')
    if args.action=='allow-provider':
        import fcntl,tempfile
        from fde_models import approved_providers,_valid_base
        if not _valid_base(args.url) or not 1<=len(args.name.strip())<=80:parser.error('Supply a name and a valid public HTTPS API base')
        with (path/'provider-settings.lock').open('a+b') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX);rows=approved_providers(path)
            rows=[r for r in rows if r['api_base']!=args.url]+[dict(name=args.name.strip(),api_base=args.url)]
            if len(rows)>20:parser.error('Maximum 20 approved providers')
            with tempfile.NamedTemporaryFile(dir=path,mode='w',delete=False) as temp:json.dump(dict(schema=1,providers=rows),temp)
            os.replace(temp.name,path/'fde-model-providers.json')
        print('Provider approved. Each user can add their own connection in the workbench.');return
    if bool(args.tls_cert)!=bool(args.tls_key):parser.error('Supply both TLS certificate and key')
    import uvicorn
    from dsh_plugin_runtime.host import read_manifest
    from serve_central import create_app
    manifests=[read_manifest(PROJECT/'plugins'/n/'plugin.json') for n in PLUGINS]
    app=create_app(approved_manifests={m.plugin_id:m for m in manifests},identity_path=db,client_access_path=path/'clients.sqlite3',runtime_dir=path/'runtime',installation=HERE/'sdk',sdk_state_root=path/'sdk',project_root=PROJECT,platform_source_root=PROJECT,developer_signup=True,self_registration=False,write_authority_binding=json.loads((path/'authority-binding.json').read_text()))
    uvicorn.run(app,host='127.0.0.1',port=args.port,ssl_certfile=args.tls_cert,ssl_keyfile=args.tls_key,access_log=False)

if __name__=='__main__':main()
