"""同租户用户目录公开接口：只读、脱敏，供插件选收件人。"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import time

from dsh_plugin_runtime.public_services import ServiceDescriptor, validate_rule_dto
from dsh_plugin_runtime.execution_scope import require_execution_active, current_execution_cancel
from dsh_plugin_runtime.host import require_principal
from ..tenant_authorization import tenant_authorization_live


class DirectoryService:
    def __init__(self, db_path=None, *, rules=None, manifest_for=None, client_access_path=None):
        self._db_path = db_path
        self._client_access_path = Path(client_access_path).resolve() if client_access_path is not None else None
        self._rules = rules
        self._manifest_for = manifest_for
        self._closed = False

    def close(self):
        self._closed = True

    @contextmanager
    def _read(self):
        from ..store import DB_PATH
        path=Path(self._db_path or DB_PATH).resolve()
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            yield db

    def list_users(self, principal, query="", org_id=None, limit=100, offset=0):
        principal=require_principal(principal)
        plan=self._decision('list_users',{'query':query or '', 'org_id':org_id,'limit':limit,'offset':offset},principal)
        if (set(plan)!={'kind','match','query','org_id','limit','offset','fields','order'}
            or plan['kind']!='users' or plan['match'] not in ('contains','prefix')
            or plan['fields']!=['id','name','org_id','status'] or plan['order']!='created_at'
            or not isinstance(plan['query'],str) or len(plan['query'])>256
            or plan['org_id']!=org_id or type(plan['limit']) is not int or not 0<=plan['limit']<=100
            or type(plan['offset']) is not int or not 0<=plan['offset']<=2147483647):
            raise RuntimeError('invalid_directory_plan')
        try:
            with self._read() as db:
                tenant=db.execute('SELECT status,expires_at FROM tenant WHERE id=?',(principal.tenant_id,)).fetchone()
                if not tenant or not tenant_authorization_live(dict(tenant),datetime.now(timezone.utc)):return []
                db.create_function('directory_lower',1,lambda value:str(value or '').lower(),deterministic=True)
                where=["tenant_id=?", "status='active'"];args=[principal.tenant_id]
                if plan['org_id']:where.append('org_id=?');args.append(plan['org_id'])
                if plan['query']:
                    comparator='>0' if plan['match']=='contains' else '=1'
                    where.append('(instr(directory_lower(name),?)'+comparator+' OR instr(directory_lower(username),?)'+comparator+')')
                    args.extend([plan['query'],plan['query']])
                rows=db.execute("SELECT id,COALESCE(name,'') AS name,org_id,status FROM account WHERE "+
                    ' AND '.join(where)+' ORDER BY created_at LIMIT ? OFFSET ?',(*args,plan['limit'],plan['offset'])).fetchall()
                result=[dict(row) for row in rows]
            require_execution_active()
            return result
        except (sqlite3.Error,OSError):raise RuntimeError('user_directory_unavailable') from None

    def _decision(self, action, request, principal):
        # The principal is passed directly, never retained across concurrent calls.
        if self._closed or self._rules is None:raise RuntimeError('directory_rules_unavailable')
        require_execution_active()
        body=validate_rule_dto({'schema_version':1,'action':action,'request':request,'facts':{}})
        value=validate_rule_dto(self._rules.decide(body,principal,cancel_event=current_execution_cancel()),response=True,expected_action=action)['result']
        if set(value)=={'error_code'}:
            allowed={'invalid_account_id','invalid_tenant_id','invalid_plugin_id','invalid_receiver_assignment','invalid_pagination','invalid_query','invalid_org_id'}
            if value['error_code'] not in allowed:raise RuntimeError('invalid_directory_plan')
            raise ValueError(value['error_code'])
        require_execution_active()
        if self._closed:raise RuntimeError('directory_rules_unavailable')
        return value

    def validate_user(self, account_id, principal):
        """Validate one same-tenant active user without opening a writable store."""
        require_principal(principal)
        plan=self._decision('validate_user',{'account_id':account_id},principal)
        if plan!={'kind':'user_active','account_id':account_id,'fields':['id','active']}:raise RuntimeError('invalid_directory_plan')
        if not isinstance(account_id, str) or not account_id.strip() or len(account_id) > 200:
            raise ValueError("invalid_account_id")
        if self._db_path is None:
            from ..store import DB_PATH
            path = Path(DB_PATH).resolve()
        else:
            path = Path(self._db_path).resolve()
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                row = db.execute(
                    "SELECT a.status AS account_status, t.status, t.expires_at "
                    "FROM account a JOIN tenant t ON t.id=a.tenant_id "
                    "WHERE a.id=? AND a.tenant_id=?",
                    (account_id, principal.tenant_id),
                ).fetchone()
                active = bool(row and row["account_status"] == "active" and
                              tenant_authorization_live(dict(row), datetime.now(timezone.utc)))
        except (sqlite3.Error, OSError):
            raise RuntimeError("user_directory_unavailable") from None
        return {"id": account_id, "active": active}

    def validate_receiver_tenant(self, tenant_id, principal):
        """Check one trusted-configured receiver without exposing a tenant roster."""
        require_principal(principal)
        if not isinstance(tenant_id, str) or not tenant_id.strip() or len(tenant_id) > 200:
            raise ValueError("invalid_tenant_id")
        plan=self._decision('validate_receiver_tenant',{'tenant_id':tenant_id},principal)
        if plan!={'kind':'receiver_tenant_active','tenant_id':tenant_id,'fields':['tenant_id','active']}:raise RuntimeError('invalid_directory_plan')
        try:
            with self._read() as db:
                row=db.execute('SELECT status,expires_at FROM tenant WHERE id=?',(tenant_id,)).fetchone()
                active=tenant_authorization_live(dict(row) if row else None,datetime.now(timezone.utc))
            return {'tenant_id':tenant_id,'active':active}
        except (sqlite3.Error,OSError):raise RuntimeError('user_directory_unavailable') from None

    def _authorize_source(self, source):
        from dsh_plugin_runtime.governance_usage import active_plugin
        caller=active_plugin.get()
        if caller is None or source==caller:return
        manifest=self._manifest_for(caller) if callable(self._manifest_for) else None
        metadata=getattr(manifest,'metadata',None)
        access=metadata.get('client_access') if isinstance(metadata,dict) else None
        if not isinstance(access,dict):raise PermissionError('untrusted_service_scope')
        registered=access.get('registration_source');trusted=access.get('trusted_sources')
        if (not isinstance(registered,str) or not registered or source!=registered or type(trusted) is not list
            or any(not isinstance(item,str) or not item for item in trusted) or registered not in trusted):
            raise PermissionError('untrusted_service_scope')

    def list_clients(self, plugin_id, principal, limit=100):
        """Bounded same-tenant authorized roots; never read an entire account roster."""
        require_principal(principal)
        if (not isinstance(plugin_id,str) or not plugin_id.strip() or len(plugin_id)>100
            or any(not(char.isalnum() or char in '_.-') for char in plugin_id)):raise ValueError('invalid_plugin_id')
        if type(limit) is not int or limit<0:raise ValueError('invalid_pagination')
        self._authorize_source(plugin_id)
        plan=self._decision('list_clients',{'plugin_id':plugin_id,'limit':limit},principal)
        result_limit=plan.get('limit')
        if (set(plan)!={'kind','plugin_id','limit','fields','order'} or plan['kind']!='clients'
            or plan['plugin_id']!=plugin_id or type(result_limit) is not int or not 0<=result_limit<=100
            or plan['fields']!=['id','account_id','user','tool','source_plugin'] or plan['order']!='created_desc_id'):
            raise RuntimeError('invalid_directory_plan')
        from ..store import DB_PATH
        main_path=Path(self._db_path or DB_PATH).resolve()
        access_path=self._client_access_path or main_path.with_name('client-access.sqlite3')
        if not main_path.is_file():raise RuntimeError('client_directory_unavailable')
        if self._client_access_path is not None and not access_path.exists():return []
        if not access_path.is_file():raise RuntimeError('client_directory_unavailable')
        def columns(db,table):
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone() is None:raise RuntimeError('client_directory_incompatible')
            return {row[1] for row in db.execute('PRAGMA table_info('+table+')')}
        try:
            with self._read() as db:
                if (not {'id','status','expires_at'}.issubset(columns(db,'tenant'))
                    or not {'id','tenant_id','username','name','status'}.issubset(columns(db,'account'))):raise RuntimeError('client_directory_incompatible')
                tenant=db.execute('SELECT status,expires_at FROM tenant WHERE id=?',(principal.tenant_id,)).fetchone()
                if tenant is None or not tenant_authorization_live(dict(tenant),datetime.now(timezone.utc)):return []
            with closing(sqlite3.connect(access_path.as_uri()+'?mode=ro',uri=True)) as db:
                db.row_factory=sqlite3.Row
                required={'id','plugin','state','kind','account','tenant','expires','client','tool','created','parent_id','last_used_at','idle_timeout_seconds'}
                if not required.issubset(columns(db,'grants')):raise RuntimeError('client_directory_incompatible')
                db.execute('ATTACH DATABASE ? AS identitydb',(main_path.as_uri()+'?mode=ro',))
                now=time.time()
                grants=db.execute("""SELECT g.id,g.account AS account_id,a.name,a.username,g.tool,g.client,g.plugin
                    FROM grants g JOIN identitydb.account a ON a.id=g.account AND a.tenant_id=?
                    WHERE g.plugin=? AND g.tenant=? AND g.state='approved' AND g.kind='client'
                    AND (g.parent_id IS NULL OR g.parent_id='') AND a.status='active'
                    AND typeof(g.expires) IN ('integer','real') AND g.expires>?
                    AND (g.idle_timeout_seconds IS NULL OR
                        (typeof(g.idle_timeout_seconds) IN ('integer','real') AND typeof(g.last_used_at) IN ('integer','real')
                         AND g.last_used_at+g.idle_timeout_seconds>?))
                    ORDER BY g.created DESC,g.id LIMIT ?""",(principal.tenant_id,plugin_id,principal.tenant_id,now,now,result_limit)).fetchall()
                rows=[{'id':row['id'],'account_id':row['account_id'],'user':row['name'] or row['username'] or row['account_id'],
                       'tool':row['tool'] or row['client'],'source_plugin':row['plugin']} for row in grants]
            require_execution_active()
            return rows
        except RuntimeError:raise
        except (sqlite3.Error,OSError):raise RuntimeError('client_directory_unavailable') from None

    def validate_receiver_assignment(self, tenant_id, account_id, client_id, plugin_id, principal):
        """Validate a trusted-source assignee and approved client without exposing the directory.

        Both stores are opened read-only. In particular, do not instantiate
        ClientAccessStore here: its normal transaction path performs schema
        creation, migrations, and expiry cleanup.
        """
        require_principal(principal)
        values = (tenant_id, account_id, client_id, plugin_id)
        if any(not isinstance(value, str) or not value.strip() or len(value) > 200
               for value in values):
            raise ValueError("invalid_receiver_assignment")
        self._authorize_source(plugin_id)
        plan=self._decision('validate_receiver_assignment',dict(zip(('tenant_id','account_id','client_id','plugin_id'),values)),principal)
        if plan!={'kind':'receiver_assignment',**dict(zip(('tenant_id','account_id','client_id','plugin_id'),values)),'fields':['eligible']}:raise RuntimeError('invalid_directory_plan')
        if tenant_id != principal.tenant_id:
            return {"eligible": False}

        from ..store import DB_PATH

        main_path = Path(self._db_path or DB_PATH).resolve()
        access_path = self._client_access_path or main_path.with_name("client-access.sqlite3")
        if not main_path.is_file() or not access_path.is_file():
            return {"eligible": False}

        now = time.time()
        try:
            with closing(sqlite3.connect(main_path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                row = db.execute(
                    "SELECT a.id, a.status AS account_status, a.tenant_id, "
                    "t.status AS tenant_status, t.expires_at "
                    "FROM account AS a JOIN tenant AS t ON t.id=a.tenant_id "
                    "WHERE a.id=? AND a.tenant_id=?",
                    (account_id, tenant_id),
                ).fetchone()
                if row is None or row["account_status"] != "active" or row["tenant_status"] != "active":
                    return {"eligible": False}
                if not tenant_authorization_live(
                        {"status": row["tenant_status"], "expires_at": row["expires_at"]},
                        datetime.now(timezone.utc)):
                    return {"eligible": False}

            with closing(sqlite3.connect(access_path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if "grants" not in tables:
                    return {"eligible": False}
                columns = {row[1] for row in db.execute("PRAGMA table_info(grants)")}
                required = {
                    "id", "plugin", "state", "kind", "account", "tenant", "expires",
                    "last_used_at", "idle_timeout_seconds", "parent_id",
                }
                if not required.issubset(columns):
                    return {"eligible": False}
                grant = db.execute(
                    "SELECT plugin, state, kind, account, tenant, expires, last_used_at, "
                    "idle_timeout_seconds, parent_id FROM grants WHERE id=?",
                    (client_id,),
                ).fetchone()
                if (grant is None or grant["plugin"] != plugin_id or grant["kind"] != "client"
                        or grant["state"] != "approved" or grant["account"] != account_id
                        or grant["tenant"] != tenant_id or grant["parent_id"] not in (None, "")
                        or isinstance(grant["expires"], bool)
                        or not isinstance(grant["expires"], (int, float))
                        or grant["expires"] <= now):
                    return {"eligible": False}
                idle = grant["idle_timeout_seconds"]
                if idle is not None:
                    last_used = grant["last_used_at"]
                    if (isinstance(idle, bool) or not isinstance(idle, (int, float))
                            or isinstance(last_used, bool) or not isinstance(last_used, (int, float))
                            or last_used + idle <= now):
                        return {"eligible": False}
        except sqlite3.Error:
            # Missing/corrupt/incompatible stores fail closed and are never
            # initialized by this read-only validation path.
            return {"eligible": False}
        return {"eligible": True}


CORDIS_OWNER='platform-directory-service'
DEPENDENCIES=('platform.rules.directory.v1',)
DESCRIPTORS=(ServiceDescriptor('platform.identity.directory.v1','directory','platform.identity','request'),)
RULE_MANIFEST_OWNER='platform-directory'
RULE_DESCRIPTORS=(ServiceDescriptor('platform.rules.directory.v1','directory_rules','platform.rules','request'),)

class _Rules:
    def __init__(self,owner):self._owner=owner
    def decide(self,payload,principal,*,cancel_event=None):
        request=validate_rule_dto(payload)
        # Only this metadata-free, strictly checked read plan may be memoized.
        # DirectoryService performs live SQL authorization on every use.
        from dsh_plugin_runtime.public_services import _memoized_read_plan
        if request['facts']!={}:raise ValueError('invalid_directory_request')
        def load():
            value=self._owner.call('query',request,require_principal(principal),cancel_event=cancel_event)
            response=validate_rule_dto(value,response=True,expected_action=request['action'])
            _validate_pure_plan(request,response['result'])
            return response
        return _memoized_read_plan(request,principal,load)

def bind_rules(owner,host_provider):return {'directory_rules':_Rules(owner)}

def create(options):
    services=options.get('services')
    return {'directory':DirectoryService(options.get('db_path'),rules=services['directory_rules'] if services is not None else options.get('directory_rules'),manifest_for=options.get('manifest_for'))}

def _validate_pure_plan(body,plan):
    action=body['action'];request=body['request']
    if set(plan)=={'error_code'}:return
    fixed={
      'validate_user':({'kind':'user_active','account_id':request.get('account_id'),'fields':['id','active']},{'account_id'}),
      'validate_receiver_tenant':({'kind':'receiver_tenant_active','tenant_id':request.get('tenant_id'),'fields':['tenant_id','active']},{'tenant_id'}),
      'validate_receiver_assignment':({'kind':'receiver_assignment',**request,'fields':['eligible']},{'tenant_id','account_id','client_id','plugin_id'}),
    }
    if action in fixed:
        expected,keys=fixed[action]
        valid=set(request)==keys and plan==expected
    elif action=='list_users':
        valid=(set(request)=={'query','org_id','limit','offset'}
          and set(plan)=={'kind','match','query','org_id','limit','offset','fields','order'}
          and plan['kind']=='users' and plan['match'] in ('contains','prefix')
          and isinstance(plan['query'],str) and len(plan['query'])<=256
          and plan['org_id']==request['org_id'] and type(plan['limit']) is int and 0<=plan['limit']<=100
          and type(plan['offset']) is int and 0<=plan['offset']<=2147483647
          and plan['fields']==['id','name','org_id','status'] and plan['order']=='created_at')
    elif action=='list_clients':
        valid=(set(request)=={'plugin_id','limit'}
          and set(plan)=={'kind','plugin_id','limit','fields','order'}
          and plan['kind']=='clients' and plan['plugin_id']==request['plugin_id']
          and type(plan['limit']) is int and 0<=plan['limit']<=100
          and plan['fields']==['id','account_id','user','tool','source_plugin'] and plan['order']=='created_desc_id')
    else:valid=False
    if not valid:raise RuntimeError('invalid_directory_plan')
