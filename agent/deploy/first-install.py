"""Create the first local administrator and instance-owned Cordis catalog."""
import argparse
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

root = Path(__file__).resolve().parents[1]
state = root / 'instance'
os.umask(0o077)
os.environ['MOSS_EDITION'] = 'community'
os.environ['DSH_DATA_DIR'] = str(state / 'data')
sys.path[:0] = [str(root / rel) for rel in ('apps/server', 'packages/dsh-plugin-sdk/src', 'plugins/_runtime/src')]
from preview_plugin_catalog import initial_candidate
from app.stores.tenantstore import TenantStore
from app.auth import IDENTITY_TEMPLATES
from app.passwords import hash_password
from app.models import now_iso

parser = argparse.ArgumentParser()
parser.add_argument('--organization', required=True)
parser.add_argument('--tenant-code', required=True)
parser.add_argument('--username', required=True)
parser.add_argument('--password-stdin', action='store_true', help='read the password from a secure pipe')
args = parser.parse_args()
if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,62}',args.tenant_code) or not all(0 < len(v.strip()) <= 128 for v in (args.organization,args.username)):
    parser.error('invalid tenant code, organization, or account name')
state.mkdir(exist_ok=True, mode=0o700)
with (state / 'first-install.lock').open('a') as lease:
    fcntl.flock(lease,fcntl.LOCK_EX)
    store = TenantStore()
    if store.list_accounts() or store.list_tenants():
        raise SystemExit('This instance already has an organization or account.')
    password = sys.stdin.readline().rstrip('\r\n') if args.password_stdin else getpass.getpass('Administrator password (12+ characters): ')
    if len(password) < 12 or len(password) > 512:
        raise SystemExit('Choose a password of 12–512 characters.')
    digest = hash_password(password)
    del password
    catalog = initial_candidate(['model_management', 'platform_directory', 'platform_task_policy', 'platform_model_policy', 'platform_database_policy', 'platform_storage_policy', 'platform_navigation', 'platform_resource_context','resource_library'])
    bridge_home = root / 'sandbox/dsh-home'
    profile = bridge_home / 'profiles/headless'
    profile.mkdir(parents=True, exist_ok=True)
    expected = {'package.json': json.dumps({'dsh':{'profile':{'bundles':['@deepseek-ai/dsh-base','@deepseek-ai/dsh-headless'],'patchReload':'startup'}}})+'\n','cordis.yml':'[]\n'}
    for name, data in expected.items():
        file = profile / name
        if file.exists() and file.read_text()!=data:
            raise SystemExit('Existing model profile requires operator review.')
        if not file.exists():file.write_text(data)
    identity = bridge_home / '.anonymous-user-id'
    if not identity.exists():identity.write_text(str(uuid4())+'\n')
    (state / 'catalog.json').write_bytes(catalog)
    (state / 'catalog.sha256').write_text(hashlib.sha256(catalog).hexdigest()+'\n')
    # First-admin setup is a local operation under one SQLite write transaction.
    conn=store._conn
    try:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM tenant UNION ALL SELECT 1 FROM account LIMIT 1').fetchone():
            raise SystemExit('This instance is already initialized.')
        tid=str(uuid4())
        conn.execute("INSERT INTO tenant(id,name,code,status,seats,created_at) VALUES(?,?,?,'active',20,?)",(tid,args.organization.strip(),args.tenant_code,now_iso()))
        store._insert_account(conn,tid,args.username.strip(),args.username.strip(),None,None,digest,IDENTITY_TEMPLATES['平台管理员'],'','',False,False,[])
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
print('Created the organization and its first local administrator.')
