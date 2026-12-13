"""Bind approved plugin-owned record declarations to the host-selected database.

The deployment registry approves an exact declaration digest. Plugin settings,
requests and package updates cannot grant themselves access to host tables.
"""
import hashlib
import json
from pathlib import Path
from collections.abc import Mapping
import re
from threading import RLock

from dsh_plugin_runtime.public_services import ServiceDescriptor
from dsh_plugin_runtime.record_gateway import RecordGateway, RecordScope

CORDIS_OWNER = 'platform-record'

DESCRIPTORS = (ServiceDescriptor('platform.record.v1', 'record', 'platform.record', 'request'),)
_IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,127}\Z')
_KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z')
_UNSET_DEPLOYMENT = object()


def _invalid():
    raise ValueError('invalid_record_binding')


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _invalid()
        result[key] = value
    return result


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
        _invalid()
    try:
        return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_pairs)
    except (OSError, UnicodeError, json.JSONDecodeError):
        _invalid()


def _name(value, pattern=_IDENTIFIER):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        _invalid()
    return value


def _scope(plugin_id, declaration, db_path, sources=None):
    allowed = {'id', 'tables', 'tenant_column', 'account_column', 'data_scope', 'source', 'write_operations', 'write_required_permissions'}
    if not isinstance(declaration, dict) or set(declaration) - allowed:
        _invalid()
    scope_id = _name(declaration.get('id'), _KEY)
    tenant = _name(declaration.get('tenant_column', 'tenant_id'))
    account = declaration.get('account_column', 'account_id')
    if account is not None:
        account = _name(account)
    kind = declaration.get('data_scope', 'account')
    if kind not in ('account', 'tenant', 'global_readonly', 'global_shared'):
        _invalid()
    if 'source' in declaration:
        alias = _name(declaration['source'], _KEY)
        if kind != 'global_readonly' or alias not in (sources or {}):
            _invalid()
        db_path = sources[alias]
    tables = declaration.get('tables')
    if not isinstance(tables, dict) or not 1 <= len(tables) <= 16:
        _invalid()
    fields = {}
    for table, columns in tables.items():
        _name(table)
        if not isinstance(columns, list) or not 1 <= len(columns) <= 128:
            _invalid()
        values = [_name(column) for column in columns]
        if len(set(values)) != len(values) or {tenant, account}.intersection(values):
            _invalid()
        fields[table] = frozenset(values)
    return RecordScope(plugin_id=plugin_id, data_scope_id=scope_id, db_path=str(db_path),
                       tables=fields, tenant_column=tenant, account_column=account, data_scope=kind,
                       write_operations=declaration.get('write_operations'),
                       write_required_permissions=declaration.get('write_required_permissions'))


def _sources(root, declarations):
    if not isinstance(declarations, dict) or len(declarations) > 128:
        _invalid()
    result = {}; missing = False
    for alias, relative in declarations.items():
        _name(alias, _KEY)
        if (not isinstance(relative, str) or not relative or '\\' in relative
                or Path(relative).is_absolute() or any(p in ('', '.', '..') for p in relative.split('/'))):
            _invalid()
        current = root
        for part in Path(relative).parts:
            current = current / part
            if current.is_symlink():
                _invalid()
        if not current.resolve().is_relative_to(root):
            _invalid()
        try:
            current.stat()
        except FileNotFoundError:
            missing = True
            continue
        if not current.is_file():
            _invalid()
        result[alias] = current
    if missing:
        raise BusinessSourceMissing('business_source_missing')
    return result


def _approved_manifests(value):
    """Validate trusted identities globally, without reading owner packages."""
    from collections.abc import Mapping
    from dsh_plugin_runtime.host import Manifest
    if value is None:return {}
    if not isinstance(value, Mapping):_invalid()
    result={};folders=set()
    for owner,manifest in value.items():
        _name(owner,_KEY)
        if type(manifest) is not Manifest or manifest.plugin_id!=owner or manifest.metadata.get("plugin_type")!=owner:_invalid()
        if not Path(manifest.plugin_dir).is_absolute() or Path(manifest.plugin_dir).resolve() in folders:_invalid()
        folders.add(Path(manifest.plugin_dir).resolve());result[owner]=manifest
    return result


def _approved_folder(approved,owner,folder):
    manifest=approved.get(owner)
    if manifest is None:return False
    if Path(manifest.plugin_dir).resolve()!=folder.resolve():_invalid()
    return True


def _manifest_file(manifest,folder=None):
    folder=Path(folder or manifest.plugin_dir)
    if folder.is_symlink() or not folder.is_dir():_invalid()
    actual=_read(folder/'plugin.json')
    if (not isinstance(actual,dict) or actual.get('plugin_type')!=manifest.plugin_id
            or actual.get('hosting')!=manifest.metadata.get('hosting')):_invalid()
    return actual


def _used_sources(root, registry, declarations):
    aliases={d['source'] for d in declarations if isinstance(d,dict) and 'source' in d}
    sources=registry.get('sources',{})
    if not isinstance(sources,dict) or aliases-set(sources):raise GlobalDeploymentError('deployment_catalog_unavailable')
    try:return _sources(root,{a:sources[a] for a in aliases})
    except BusinessSourceMissing:raise
    except (ValueError,OSError):raise GlobalDeploymentError('deployment_catalog_unavailable') from None


class BusinessSourceMissing(ValueError):
    """A valid declared business asset is absent; isolate only its consumer."""


class GlobalDeploymentError(ValueError):
    """Trusted catalog/host-wide failures must never become owner degradation."""


class _SupersededActivation(ValueError):
    """A detached activation must not publish or withdraw a newer owner."""


def _state(options):
    return options.setdefault('_deployment_state',{'owners':{},'outputs':{},'keys':{}})


def _global_failure(error):
    import sqlite3
    if isinstance(error,GlobalDeploymentError):return True
    return isinstance(error,sqlite3.Error) and (getattr(error,'sqlite_errorcode',0)&255) in {
        sqlite3.SQLITE_CANTOPEN,sqlite3.SQLITE_IOERR,sqlite3.SQLITE_CORRUPT,
        sqlite3.SQLITE_NOTADB,sqlite3.SQLITE_READONLY,sqlite3.SQLITE_FULL,
        sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED}


def _withdraw(options,owner):
    state=_state(options)
    for kind,output in state['outputs'].items():
        for key in state['keys'].get(kind,{}).pop(owner,[]):output.pop(key,None)


def _failure(options,owner,phase,error):
    if _global_failure(error):raise error
    state=_state(options);_withdraw(options,owner)
    row=state['owners'].setdefault(owner,{'owner':owner,'schema_commit':False,'initialization_commit':None,'cleanup':'not_started','source_digest':None})
    allowed={'record_binding_revision_mismatch','record_deployment_revision_mismatch','background_package_incomplete',
        'background_source_changed','request_timeout','request_cancelled','revision_conflict','worker_request_failed',
        'invalid_record_binding','invalid_config_binding','invalid_default_resource_declaration','business_source_missing'}
    code=str(error) if str(error) in allowed else 'deployment_'+phase+'_failed'
    row.update(phase=phase,safe_code=code,status='failed')


def _publish(options,kind,owner,values,output):
    state=_state(options);state['outputs'][kind]=output
    keys=state['keys'].setdefault(kind,{})
    for other,existing in keys.items():
        if other!=owner and set(existing).intersection(values):raise GlobalDeploymentError('duplicate_deployment_binding')
    for key in keys.get(owner,[]):output.pop(key,None)
    output.update(values);keys[owner]=list(values)


def _registry(root):
    plugins=root/'plugins';registry_dir=plugins/'_runtime'
    if plugins.is_symlink() or registry_dir.is_symlink():_invalid()
    registry=_read(registry_dir/'record-bindings.json')
    if (not isinstance(registry,dict) or set(registry)!=({'version','bindings','sources'} if registry.get('version')==2 else {'version','bindings'})
            or type(registry['version']) is not int or registry['version'] not in (1,2)
            or not isinstance(registry['bindings'],list) or len(registry['bindings'])>128):_invalid()
    if 'sources' in registry:
        if not isinstance(registry['sources'],dict) or len(registry['sources'])>128:_invalid()
        for key,value in registry['sources'].items():
            _name(key,_KEY)
            if not isinstance(value,str) or not value or Path(value).is_absolute() or '\\' in value or any(part in ('','.','..') for part in value.split('/')):_invalid()
    owners=set();directories=set()
    for binding in registry['bindings']:
        if not isinstance(binding,dict) or set(binding)-{'directory','plugin_id','record_scopes_sha256','record_schema_sha256','record_initialization_sha256','operation_projections_sha256'} or not {'directory','plugin_id','record_scopes_sha256'}.issubset(binding):_invalid()
        owner=_name(binding['plugin_id'],_KEY);directory=_name(binding['directory'],_KEY)
        if owner in owners or directory in directories:_invalid()
        for key,value in binding.items():
            if key.endswith('_sha256') and (not isinstance(value,str) or not re.fullmatch('[0-9a-f]{64}',value)):_invalid()
        owners.add(owner);directories.add(directory)
    return registry


def _prepare_binding(options,binding,manifest,folder):
    actual=_manifest_file(manifest,folder);hosting=actual.get('hosting')
    interfaces=hosting.get('public_interfaces',{}) if isinstance(hosting,dict) else {}
    if not isinstance(interfaces,dict) or not isinstance(interfaces.get('consumes'),list) or 'platform.record.v1' not in interfaces['consumes']:_invalid()
    declarations=hosting.get('record_scopes')
    if not isinstance(declarations,list) or not 1<=len(declarations)<=64:_invalid()
    canonical=json.dumps({'version':1,'record_scopes':declarations},sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
    if hashlib.sha256(canonical).hexdigest()!=binding['record_scopes_sha256']:raise ValueError('record_binding_revision_mismatch')
    if any(_OWNED_PREFIX.match(str(d.get('id',''))) or any(_OWNED_PREFIX.match(str(t)) for t in d.get('tables',{})) for d in declarations if isinstance(d,dict)):_invalid()
    root=Path(options.get('workspace_root') or Path(__file__).resolve().parents[4]).resolve()
    sources=_used_sources(root,options['_record_registry'],declarations)
    scopes={}
    for declaration in declarations:
        scope=_scope(manifest.plugin_id,declaration,options['db_path'],sources)
        if scope.data_scope_id in scopes:_invalid()
        scopes[scope.data_scope_id]=scope
    approved={}
    for key in ('record_schema','record_initialization','operation_projections'):
        declaration=hosting.get(key);expected=binding.get(key+'_sha256')
        if declaration is None and expected is None:continue
        encoded=json.dumps(declaration,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        if expected is None or hashlib.sha256(encoded).hexdigest()!=expected:raise ValueError('record_deployment_revision_mismatch')
        approved[key]=declaration
    if any(_OWNED_PREFIX.match(str(index.get('name',''))) for table in approved.get('record_schema',{}).get('tables',[]) for index in table.get('indexes',[])):_invalid()
    for projection in approved.get('operation_projections',[]):
        scope=scopes.get(projection.get('scope'))
        if scope is None:_invalid()
        _projection_contract(projection,{t:set(fields)|set(scope.ownership_columns) for t,fields in scope.tables.items()})
    return scopes,approved


def account_created_initializer(declarations, catalog):
    """Compile already-authorized record scopes; never grants scopes or calls workers.

    Only trusted deployment wiring supplies this callback and the same-connection
    catalog. Requests and manifests cannot register it through a public service.
    """
    if not callable(catalog) or not isinstance(declarations,(list,tuple)):_invalid()
    plans=[]
    for scope,declaration in declarations:
        if not isinstance(scope,RecordScope) or scope.data_scope!='account' or not scope.account_column:_invalid()
        if (not isinstance(declaration,dict) or set(declaration)!={'version','scope','table','id','document_field','template','catalog_field','select'}
                or type(declaration['version']) is not int or declaration['version']!=1
                or declaration['scope']!=scope.data_scope_id):_invalid()
        table=_name(declaration['table']);field=_name(declaration['document_field'])
        if table not in scope.tables or not {'id',field}.issubset(scope.tables[table]):_invalid()
        if field=='id' or field in scope.ownership_columns:_invalid()
        identity=declaration['id'];template=declaration['template'];target=_name(declaration['catalog_field'])
        select=declaration['select']
        if (not isinstance(identity,str) or not identity or len(identity)>128
                or not isinstance(template,dict) or template.get(target)!=[]
                or not isinstance(select,dict) or set(select)!={'front_keys','fields'}
                or not isinstance(select['front_keys'],list) or not select['front_keys']
                or any(not isinstance(key,str) or not key or len(key)>128 for key in select['front_keys'])
                or not isinstance(select['fields'],dict) or not select['fields']):_invalid()
        fields={_name(key):value for key,value in select['fields'].items()}
        if any(value not in ('id','$now','$index') for value in fields.values()):_invalid()
        # JSON copy freezes the approved declaration and rejects non-JSON/NaN data.
        try:template=json.loads(json.dumps(template,ensure_ascii=False,allow_nan=False))
        except (ValueError,TypeError):_invalid()
        plans.append((scope,table,field,identity,template,target,frozenset(select['front_keys']),fields))
    def initialize(connection,account):
        if not isinstance(account,dict) or not account.get('id') or not account.get('tenant_id'):_invalid()
        rows=catalog(connection) if plans else []
        for scope,table,field,identity,template,target,keys,fields in plans:
            document=json.loads(json.dumps(template))
            selected=[row for row in rows if row.get('front_key') in keys]
            document[target]=[{key:(row['id'] if value=='id' else account['created_at'] if value=='$now' else index)
                               for key,value in fields.items()} for index,row in enumerate(selected)]
            connection.execute(f'INSERT INTO "{table}" ("id","{scope.tenant_column}","{scope.account_column}","{field}") '
                f'VALUES (?,?,?,?) ON CONFLICT("{scope.tenant_column}","{scope.account_column}") DO NOTHING',
                (identity,account['tenant_id'],account['id'],json.dumps(document,ensure_ascii=False,allow_nan=False)))
    return initialize


_OWNED_PREFIX=re.compile(r'p_[0-9a-f]{64}__',re.IGNORECASE)


def _owned_name(owner,value):
    prefix='p_'+hashlib.sha256(owner.encode('utf-8')).hexdigest()+'__'
    if not isinstance(value,str) or len(value)>128 or not value.startswith(prefix) or not re.fullmatch(r'[a-z][a-z0-9_]*',value[len(prefix):]):_invalid()
    return value


def _owned_contract(options,manifest,folder):
    trusted=options.get('_trusted_catalog_manifests');provider=options.get('_trusted_catalog_provider')
    if trusted is None and callable(provider):trusted=provider()
    approved=_approved_manifests(trusted).get(manifest.plugin_id)
    if approved is None or approved.metadata!=manifest.metadata or approved.plugin_dir!=manifest.plugin_dir:
        raise ValueError('record_verified_catalog_required')
    hosting=_manifest_file(manifest,folder).get('hosting',{})
    if 'platform.record.v1' not in hosting.get('public_interfaces',{}).get('consumes',[]):_invalid()
    if any(key in hosting for key in ('record_initialization','operation_projections')):_invalid()
    declarations=hosting.get('record_scopes');schema=hosting.get('record_schema')
    if not isinstance(declarations,list) or not 1<=len(declarations)<=64:_invalid()
    if not isinstance(schema,dict) or set(schema)!={'version','tables'} or type(schema['version']) is not int or schema['version']!=1 or not isinstance(schema['tables'],list):_invalid()
    scopes={};tables={}
    for declaration in declarations:
        if (not isinstance(declaration,dict) or set(declaration)!={'id','tables','tenant_column','account_column','data_scope'}
                or declaration['data_scope']!='account' or declaration['tenant_column']!='tenant_id' or declaration['account_column']!='account_id'):_invalid()
        scope_id=_owned_name(manifest.plugin_id,declaration['id'])
        if scope_id in scopes:_invalid()
        for table in declaration['tables']:
            _owned_name(manifest.plugin_id,table)
            if table in tables:_invalid()
            tables[table]=scope_id
        scopes[scope_id]=_scope(manifest.plugin_id,declaration,options['db_path'])
    seen=set()
    for item in schema['tables']:
        if not isinstance(item,dict) or set(item)!={'scope','table','columns','indexes'}:_invalid()
        table=item['table']
        if table in seen or tables.get(table)!=item['scope']:_invalid()
        seen.add(table);columns={};indexes=set();owner_unique=False
        if not isinstance(item['columns'],list) or not isinstance(item['indexes'],list):_invalid()
        for col in item['columns']:
            if not isinstance(col,dict) or set(col)!={'name','type','not_null','default','primary_key'}:_invalid()
            name=_name(col['name'])
            if name in columns or type(col['not_null']) is not bool or type(col['primary_key']) is not bool or col['primary_key']:_invalid()
            columns[name]=col
        for key in ('tenant_id','account_id','id'):
            col=columns.get(key)
            if col is None or col['type']!='TEXT' or col['not_null'] is not True or col['default'] is not None:_invalid()
        for ix in item['indexes']:
            if not isinstance(ix,dict) or set(ix)!={'name','columns','unique'} or type(ix['unique']) is not bool:_invalid()
            name=_owned_name(manifest.plugin_id,ix['name'])
            if name in indexes:_invalid()
            indexes.add(name)
            if ix['columns']==['tenant_id','account_id'] and ix['unique'] is True:owner_unique=True
        if not owner_unique:_invalid()
    if seen!=set(tables):_invalid()
    initializer=hosting.get('account_created_record');plans=[]
    if initializer is not None:
        scope=scopes.get(initializer.get('scope')) if isinstance(initializer,dict) else None
        if scope is None:_invalid()
        plans=[(scope,initializer)]
    from ..store import ToolStore
    compiled=account_created_initializer(plans,ToolStore.initialization_snapshot)
    return scopes,schema,compiled


def _schema_receipt(conn,table):
    row=conn.execute('SELECT type,sql FROM sqlite_master WHERE name=?',(table,)).fetchone()
    if row is None or row[0]!='table':_invalid()
    if conn.execute('SELECT 1 FROM sqlite_master WHERE type=? AND tbl_name=?',('trigger',table)).fetchone():_invalid()
    if conn.execute(f'PRAGMA foreign_key_list("{table}")').fetchall():_invalid()
    columns=[tuple(col) for col in conn.execute(f'PRAGMA table_xinfo("{table}")')]
    if any(col[-1] for col in columns):_invalid()
    indexes={}
    for index in conn.execute(f'PRAGMA index_list("{table}")'):
        name=index[1];_name(name)
        sql=conn.execute('SELECT sql FROM sqlite_master WHERE type=? AND name=? AND tbl_name=?',('index',name,table)).fetchone()
        indexes[name]={'flags':list(index[2:]),'columns':[list(col) for col in conn.execute(f'PRAGMA index_info("{name}")')], 'sql':sql[0] if sql else None}
    return {'sql':row[1],'columns':columns,'indexes':indexes}


def _apply_owned_schema(db_path,owner,schema,scopes):
    import sqlite3
    encoded=lambda value:json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    with sqlite3.connect(db_path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('CREATE TABLE IF NOT EXISTS _platform_record_ownership (table_name TEXT PRIMARY KEY,owner TEXT NOT NULL,scope_id TEXT NOT NULL,schema_json TEXT NOT NULL,receipt_json TEXT NOT NULL)')
        ledger=[(r[1],r[2],r[3],r[5]) for r in conn.execute('PRAGMA table_info(_platform_record_ownership)')]
        if ledger!=[('table_name','TEXT',0,1),('owner','TEXT',1,0),('scope_id','TEXT',1,0),('schema_json','TEXT',1,0),('receipt_json','TEXT',1,0)]:_invalid()
        effective=[]
        for original in schema['tables']:
            item=json.loads(encoded(original));effective.append(item)
            table=item['table'];old=conn.execute('SELECT owner,scope_id,schema_json,receipt_json FROM _platform_record_ownership WHERE table_name=?',(table,)).fetchone()
            exists=conn.execute('SELECT type FROM sqlite_master WHERE name=?',(table,)).fetchone()
            if old is None:
                if exists:raise ValueError('record_unowned_object')
            else:
                if old[0]!=owner or old[1]!=item['scope'] or exists is None:raise ValueError('record_ownership_mismatch')
                prior=json.loads(old[2],object_pairs_hook=_pairs);receipt=json.loads(old[3],object_pairs_hook=_pairs)
                if encoded(_schema_receipt(conn,table))!=encoded(receipt):raise ValueError('record_schema_receipt_mismatch')
                for key in ('columns','indexes'):
                    previous={value['name']:value for value in prior[key]}
                    if any(value['name'] in previous and previous[value['name']]!=value for value in item[key]):raise ValueError('record_incompatible_schema')
                    # A rollback may expose fewer columns but never removes owned DDL.
                    item[key]=prior[key]+[value for value in item[key] if value['name'] not in previous]
            prior_indexes=set(json.loads(old[3])['indexes']) if old else set()
            for index in item['indexes']:
                if index['name'] not in prior_indexes and conn.execute('SELECT 1 FROM sqlite_master WHERE name=?',(index['name'],)).fetchone():raise ValueError('record_unowned_object')
        apply_schema(db_path,schema,scopes,_connection=conn)
        for item in effective:
            table=item['table'];receipt=_schema_receipt(conn,table)
            if set(receipt['indexes'])!={ix['name'] for ix in item['indexes']}:_invalid()
            actual={r[1]:r for r in receipt['columns']}
            for col in item['columns']:
                row=actual.get(col['name']);default=col['default']
                literal=None if default is None else ("'"+default.replace("'","''")+"'" if isinstance(default,str) else str(int(default)) if isinstance(default,bool) else str(default))
                if row is None or row[2]!=col['type'] or bool(row[3])!=col['not_null'] or row[4]!=literal or row[5]:_invalid()
            if set(actual)!={col['name'] for col in item['columns']}:_invalid()
            conn.execute('INSERT INTO _platform_record_ownership VALUES (?,?,?,?,?) ON CONFLICT(table_name) DO UPDATE SET schema_json=excluded.schema_json,receipt_json=excluded.receipt_json',
                (table,owner,item['scope'],encoded(item),encoded(receipt)))


def bind_account_created_records(tenant_store,options,catalog):
    """Bind a stable committed generation; worker lifecycle never gates signup."""
    if not callable(catalog):_invalid()
    def initialize(connection,account):
        for callback in _state(options).get('account_created_snapshot',()):callback(connection,account)
    tenant_store.set_account_created_initializer(initialize)


def prepare(options):
    db_path=options.get('db_path');state=_state(options)
    output=state['outputs'].setdefault('record',{})
    if not db_path:return {'record':output}
    import sqlite3
    # The shared DB itself remains a trusted-base failure, before owner isolation.
    with sqlite3.connect(db_path) as conn:conn.execute('PRAGMA schema_version').fetchone()
    root=Path(options.get('workspace_root') or Path(__file__).resolve().parents[4]).resolve()
    registry=_registry(root);options['_record_registry']=registry
    approved=_approved_manifests(options.get('approved_manifests'))
    selected=options.get('_selected_owners')
    bindings={binding['plugin_id']:binding for binding in registry['bindings']}
    initializers=dict(state.get('account_created_plans',{}))
    for owner,manifest in approved.items():
        binding=bindings.get(owner)
        if selected is not None and owner not in selected:continue
        if binding is None and not manifest.metadata.get('hosting',{}).get('record_scopes'):continue
        row=state['owners'].setdefault(owner,{'owner':owner,'schema_commit':False,'initialization_commit':None,'cleanup':'not_started','source_digest':None})
        if row.get('status')=='failed' and selected is None:continue
        phase='declaration'
        try:
            folder=root/'plugins'/(binding['directory'] if binding is not None else manifest.plugin_dir.name)
            if not _approved_folder(approved,owner,folder):continue
            override=options.get('_fixed_owner_package')
            folder=Path(override[1]) if override and override[0]==owner else folder
            if binding is not None:
                scopes,declarations=_prepare_binding(options,binding,approved[owner],folder)
                phase='schema'
                if 'record_schema' in declarations:
                    apply_schema(db_path,declarations['record_schema'],scopes);row['schema_commit']=True
            else:
                scopes,schema,compiled=_owned_contract(options,manifest,folder)
                phase='schema';_apply_owned_schema(db_path,owner,schema,scopes)
                declarations={};row['schema_commit']=True;initializers[owner]=compiled
            phase='initialization'
            if 'record_initialization' in declarations:
                row['initialization_commit']=run_initialization(db_path,folder,declarations['record_initialization'],scopes,
                    artifact_root=root/'.dsh-runtime-artifacts'/'initialization-receivers',diagnostics=row)
            _publish(options,'record',owner,{key:RecordGateway(scope) for key,scope in scopes.items()},output)
            row.update(status='ready',phase='ready',safe_code=None)
        except Exception as error:_failure(options,owner,'cleanup' if row.get('cleanup')=='failed' else phase,error)
    state['account_created_plans']=initializers
    state['account_created_snapshot']=tuple(initializers[key] for key in sorted(initializers))
    return {'record':output}


def activation_preflight(options,services):
    """Trusted host callback; arguments come only from the executor's fixed package."""
    candidate = None
    publication_lock = RLock()
    def active_options():
        return candidate['options'] if candidate is not None else options
    def require_current_activation(working,owner,approved_manifest):
        current=active_options()
        manifest=current.get('approved_manifests',{}).get(owner)
        if (_state(current) is not _state(working) or manifest is None
                or manifest.metadata!=approved_manifest.metadata
                or manifest.plugin_dir!=approved_manifest.plugin_dir):
            raise _SupersededActivation('deployment_activation_superseded')
    def clone_state(state):
        return {'owners':{key:dict(value) for key,value in state['owners'].items()},
            'outputs':{kind:dict(value) for kind,value in state['outputs'].items()},
            'keys':{kind:{key:list(value) for key,value in owners.items()} for kind,owners in state['keys'].items()},
            'account_created_plans':dict(state.get('account_created_plans',{})),
            'account_created_snapshot':state.get('account_created_snapshot',())}
    def check(manifest,fixed_directory,package_digest):
        with publication_lock:
            working=active_options()
            staged_catalog=candidate is not None
        approved=_approved_manifests(working.get('approved_manifests'))
        original=approved.get(manifest.plugin_id)
        if original is None or Path(original.plugin_dir).resolve()!=Path(manifest.plugin_dir).resolve():raise ValueError('deployment_identity_mismatch')
        if staged_catalog and original.metadata!=manifest.metadata:
            raise ValueError('deployment_identity_mismatch')
        owner=manifest.plugin_id
        with publication_lock:
            require_current_activation(working,owner,original)
            state=_state(working)
            row=state['owners'].setdefault(owner,{'owner':owner,'schema_commit':False,'initialization_commit':None,'cleanup':'not_started'})
            _withdraw(working,owner)
            row.update(status='preparing',phase='activation',source_digest=package_digest,safe_code=None)
            # Clone only under the publication gate; owner I/O stays outside it.
            staged=clone_state(state)
        current={**working,'_selected_owners':{owner},'_fixed_owner_package':(owner,str(fixed_directory)),
            '_deployment_state':staged}
        try:
            prepare(current)
            from . import config_supply
            config_supply.prepare(current)
            resources=working.get('_default_resources')
            if resources is not None:
                from ..services.bootstrap_support import ensure_declared_default_resources
                ensure_declared_default_resources(resources,{owner:manifest},deployment_options=current)
        finally:
            with publication_lock:
                require_current_activation(working,owner,original)
                state['owners'][owner]=dict(staged['owners'][owner])
        with publication_lock:
            require_current_activation(working,owner,original)
            row=state['owners'][owner]
            if row.get('status')=='failed':raise ValueError('plugin_deployment_failed')
            # A different owner may have committed after this activation cloned.
            # Replace only our contribution, then publish one complete snapshot.
            plans=dict(state.get('account_created_plans',{}))
            if owner in staged.get('account_created_plans',{}):
                plans[owner]=staged['account_created_plans'][owner]
            else:
                plans.pop(owner,None)
            state['account_created_plans']=plans
            state['account_created_snapshot']=tuple(plans[key] for key in sorted(plans))
            for kind,outputs in staged['outputs'].items():
                keys=staged['keys'].get(kind,{}).get(owner,[])
                _publish(working,kind,owner,{key:outputs[key] for key in keys},state['outputs'].setdefault(kind,{}))
            state['owners'][owner].update(status='ready',phase='ready',safe_code=None)
    def diagnostics(owner):
        row=_state(active_options())['owners'].get(owner)
        if row is None:return {'owner':owner,'phase':'unchecked','safe_code':None,'source_digest':None,'schema_commit':False,'initialization_commit':None,'cleanup':'not_started'}
        receipt=row.get('initialization_commit')
        return {'owner':owner,'phase':row.get('phase','unchecked'),'safe_code':row.get('safe_code'),
            'source_digest':row.get('source_digest'),'schema_commit':row.get('schema_commit',False),
            'initialization_commit':({'commit_completed':receipt['commit_completed'],'revision':receipt['revision'],
                'affected_count':len(receipt['affected_ids'])} if isinstance(receipt,dict) else None),
            'cleanup':row.get('cleanup','not_started')}
    def begin(owner):
        working=active_options()
        _withdraw(working,owner)
        row=_state(working)['owners'].setdefault(owner,{'owner':owner,'schema_commit':False,'initialization_commit':None,'cleanup':'not_started','source_digest':None})
        row.update(status='preparing',phase='activation',safe_code=None)
    def failed(owner,error):
        with publication_lock:
            if isinstance(error,_SupersededActivation):return
            working=active_options()
            _withdraw(working,owner)
            row=_state(working)['owners'].setdefault(owner,{'owner':owner,'schema_commit':False,'initialization_commit':None,'cleanup':'not_started','source_digest':None})
            if row.get('status')!='failed':row.update(status='failed',phase='activation',safe_code='deployment_activation_failed')
    def required(owner):
        working=active_options()
        manifest=_approved_manifests(working.get('approved_manifests')).get(owner)
        hosting=manifest.metadata.get('hosting',{}) if manifest is not None else {}
        return any(hosting.get(key) is not None for key in ('record_scopes','record_schema','record_initialization','operation_projections','config_supply_bindings','special_model_templates','default_resource')) or _state(working)['owners'].get(owner,{}).get('status')=='failed'
    def stage_catalog(manifests):
        nonlocal candidate
        approved=_approved_manifests(manifests)
        from ..services.bootstrap_support import declared_workbench_tools
        declared_workbench_tools(approved)  # Validate all new seeds before any writes.
        with publication_lock:
            if candidate is not None:raise RuntimeError('deployment_catalog_in_progress')
            staged=clone_state(_state(options))
            for kind in ('record','config_supply'):staged['outputs'].setdefault(kind,{})
            working={**options,'approved_manifests':approved,'_trusted_catalog_manifests':approved,
                '_deployment_state':staged}
            for owner in set(staged['owners'])-set(approved):
                _withdraw(working,owner);staged['account_created_plans'].pop(owner,None)
            # Cancellation belongs to the candidate generation, even when no
            # deployment callback is required for the now declaration-free owner.
            for owner,manifest in approved.items():
                hosting=manifest.metadata.get('hosting',{})
                if 'account_created_record' not in hosting:
                    staged['account_created_plans'].pop(owner,None)
                if not hosting.get('record_scopes'):
                    _publish(working,'record',owner,{},staged['outputs']['record'])
            staged['account_created_snapshot']=tuple(staged['account_created_plans'][key] for key in sorted(staged['account_created_plans']))
            candidate={'options':working,'views':[]}
    def services_for(owner,base_services):
        if candidate is None:return base_services
        if owner not in candidate['options']['approved_manifests']:
            raise ValueError('deployment_identity_mismatch')
        view=dict(base_services)
        view['_deployment_service_views']=dict(_state(candidate['options'])['outputs'])
        candidate['views'].append(view)
        return view
    def finish_catalog(*,committed=False):
        nonlocal candidate
        with publication_lock:
            if candidate is None:return
            pending=candidate
            try:
                if committed:
                    approved=_approved_manifests(options.get('approved_manifests'))
                    expected=pending['options']['approved_manifests']
                    if (set(approved)!=set(expected) or any(approved[key].metadata!=expected[key].metadata
                            or approved[key].plugin_dir!=expected[key].plugin_dir for key in approved)):
                        raise ValueError('deployment_catalog_commit_mismatch')
                    current=_state(options);staged=_state(pending['options'])
                    for kind,output in staged['outputs'].items():
                        target=current['outputs'].setdefault(kind,{})
                        target.clear();target.update(output)
                    current['owners'].clear();current['owners'].update(staged['owners'])
                    current['keys'].clear();current['keys'].update(staged['keys'])
                    current['account_created_plans']=dict(staged.get('account_created_plans',{}))
                    current['account_created_snapshot']=staged.get('account_created_snapshot',())
                    # Candidate HostContexts retain these exact top-level mappings.
                    for view in pending['views']:
                        view['_deployment_service_views']=dict(current['outputs'])
                    # NativeRuntime publishes once after every consumer has committed.
                else:
                    for view in pending['views']:
                        view['_deployment_service_views']={kind:{} for kind in _state(pending['options'])['outputs']}
            finally:
                candidate=None
    check.stage_catalog=stage_catalog;check.services_for=services_for;check.finish_catalog=finish_catalog
    check.diagnostics=diagnostics;check.begin=begin;check.failed=failed;check.required=required
    return check


def apply_schema(db_path, declaration, scopes, *, _connection=None):
    """Execute only a fully validated, deployment-approved structural plan."""
    import sqlite3
    if type(declaration) is not dict or set(declaration)!={'version','tables'} or declaration['version']!=1 or type(declaration['tables']) is not list:_invalid()
    statements=[];backfills=[];seen=set()
    for item in declaration['tables']:
        if type(item) is not dict or set(item)-{'scope','table','columns','indexes','ownership_backfill'}:_invalid()
        scope=scopes.get(item.get('scope'));table=_name(item.get('table'))
        if scope is None or table not in scope.tables or table in seen:_invalid()
        seen.add(table);allowed=set(scope.tables[table])|set(scope.ownership_columns);columns=[];names=set()
        for col in item['columns']:
            if type(col) is not dict or set(col)!={'name','type','not_null','default','primary_key'}:_invalid()
            name=_name(col['name']);kind=col['type'];default=col['default']
            if name not in allowed or name in names or kind not in ('TEXT','INTEGER','REAL') or type(col['not_null']) is not bool or type(col['primary_key']) is not bool or type(default) not in (str,int,float,bool,type(None)):_invalid()
            names.add(name)
            import math
            if type(default) is float and not math.isfinite(default):_invalid()
            literal='NULL' if default is None else ("'"+default.replace("'","''")+"'" if isinstance(default,str) else str(int(default)) if isinstance(default,bool) else str(default))
            ddl=f'"{name}" {kind}'+(' PRIMARY KEY' if col['primary_key'] else '')+(' NOT NULL' if col['not_null'] else '')+(f' DEFAULT {literal}' if default is not None else '')
            columns.append((name,ddl,col['primary_key']))
        if not names or 'id' not in names:_invalid()
        indexes=[]
        for index in item['indexes']:
            if type(index) is not dict or set(index)-{'name','columns','unique','where_nonempty'}:_invalid()
            index_name=_name(index['name']);ix=index['columns']
            if type(ix) is not list or not ix or not set(ix).issubset(names) or len(set(ix))!=len(ix) or type(index['unique']) is not bool:_invalid()
            columns_sql=','.join('"'+_name(x)+'"' for x in ix)
            suffix=''
            if 'where_nonempty' in index:
                column=_name(index['where_nonempty'])
                if column not in names:_invalid()
                suffix=f' WHERE "{column}" != \'\''
            indexes.append(f'CREATE {"UNIQUE " if index["unique"] else ""}INDEX IF NOT EXISTS "{index_name}" ON "{table}"({columns_sql}){suffix}')
        statements.append((table,columns,indexes))
        if item.get('ownership_backfill',False):
            if item['ownership_backfill'] is not True or scope.account_column is None or not {scope.tenant_column,scope.account_column}.issubset(names):_invalid()
            backfills.append((table,scope.tenant_column,scope.account_column))
    from contextlib import nullcontext
    with (sqlite3.connect(db_path) if _connection is None else nullcontext(_connection)) as conn:
        if _connection is None:conn.execute('BEGIN IMMEDIATE')
        for table,columns,indexes in statements:
            conn.execute(f'CREATE TABLE IF NOT EXISTS "{table}" ('+','.join(x[1] for x in columns)+')')
            present={row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
            for name,ddl,primary in columns:
                if name not in present:
                    if primary:raise ValueError('missing_primary_key')
                    conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {ddl}')
            for sql in indexes:conn.execute(sql)
        for table,tenant,account in backfills:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='account'").fetchone():
                conn.execute(f'UPDATE "{table}" SET "{tenant}"=COALESCE((SELECT tenant_id FROM account WHERE id="{table}"."{account}"),\'\') WHERE "{tenant}"=\'\'')


def _projection_contract(declaration, tables):
    if type(declaration) is not dict or set(declaration)!={'id','scope','table','order_by','constants','metrics','ratios','tie_breaker'}:_invalid()
    _name(declaration['id'],_KEY);_name(declaration['scope'],_KEY);table=_name(declaration['table'])
    if table not in tables or type(declaration['constants']) is not dict or type(declaration['metrics']) is not list or type(declaration['ratios']) is not list:_invalid()
    if declaration['tie_breaker']!='storage':_invalid()
    fields=tables[table];outputs=set(declaration['constants'])
    for key,value in declaration['constants'].items():
        _name(key)
        if type(value) not in (str,int,float,bool,type(None)):_invalid()
    for order in declaration['order_by']:
        if type(order) is not dict or set(order)!={'field','direction'} or order['field'] not in fields or order['direction'] not in ('asc','desc'):_invalid()
    for metric in declaration['metrics']:
        if type(metric) is not dict or set(metric)-{'output','op','field','transform','where','round','default','labels','sort','shape'}:_invalid()
        output=_name(metric.get('output'));op=metric.get('op')
        if output in outputs or op not in ('count','sum','distinct_count','avg','group_count'):_invalid()
        outputs.add(output)
        if ('field' in metric and metric['field'] not in fields) or (op!='count' and 'field' not in metric):_invalid()
        if metric.get('transform','raw') not in ('raw','float_skip_blank_invalid','int_or_zero','strip_or_default','beijing_day'):_invalid()
        if 'round' in metric and (type(metric['round']) is not int or not 0<=metric['round']<=8):_invalid()
        if 'where' in metric:
            condition=metric['where']
            if type(condition) is not dict or set(condition)-{'field','test','value'} or condition.get('field') not in fields or condition.get('test') not in ('truthy','trim_nonempty','gte'):_invalid()
            if condition['test']=='gte' and type(condition.get('value')) not in (int,float):_invalid()
        if 'labels' in metric and (type(metric['labels']) is not dict or any(type(k) is not str or type(v) is not str for k,v in metric['labels'].items())):_invalid()
        if metric.get('sort','key_asc') not in ('key_asc','count_desc_stable') or metric.get('shape','name_count') not in ('name_count','date_count'):_invalid()
    for ratio in declaration['ratios']:
        if type(ratio) is not dict or set(ratio)!={'output','numerator','denominator','digits'} or ratio['numerator'] not in outputs or ratio['denominator'] not in outputs or type(ratio['digits']) is not int or not 0<=ratio['digits']<=8:_invalid()
        output=_name(ratio['output'])
        if output in outputs:_invalid()
        outputs.add(output)
    return table


def evaluate_projection(db_path, declaration, tables):
    """Internal deployment-only projection; never exposed as a record RPC."""
    import sqlite3
    from datetime import datetime,timedelta,timezone
    from dsh_plugin_runtime.record_gateway import RecordGateway
    table=_projection_contract(declaration,tables)
    def transform(value,metric):
        kind=metric.get('transform','raw')
        if kind=='raw':return value
        if kind=='float_skip_blank_invalid':
            try:return None if value in (None,'') else float(value)
            except (TypeError,ValueError):return None
        if kind=='int_or_zero':return int(value or 0)
        if kind=='strip_or_default':return (value or '').strip() or metric.get('default','')
        if not value:return ''
        try:
            dt=datetime.fromisoformat(value.replace('Z','+00:00'))
            if dt.tzinfo is None:dt=dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone(timedelta(hours=8))).date().isoformat()
        except Exception:return (value or '')[:10]
    values=[[] for _ in declaration['metrics']]
    with sqlite3.connect(db_path) as conn:
        conn.row_factory=sqlite3.Row;conn.execute('BEGIN')
        storage=RecordGateway.storage_order_column(conn,table)
        order=','.join('"'+x['field']+'" '+x['direction'] for x in declaration['order_by'])
        order=(order+',' if order else '')+storage+' ASC'
        cursor=conn.execute('SELECT '+','.join('"'+f+'"' for f in sorted(tables[table]))+f' FROM "{table}" ORDER BY {order}')
        while True:
            batch=cursor.fetchmany(512)
            if not batch:break
            for row in batch:
                for index,metric in enumerate(declaration['metrics']):
                    condition=metric.get('where')
                    if condition:
                        v=row[condition['field']];test=condition['test']
                        if not (bool(v) if test=='truthy' else bool((v or '').strip()) if test=='trim_nonempty' else (v or 0)>=condition['value']):continue
                    value=transform(row[metric['field']],metric) if 'field' in metric else 1
                    if value is None or (metric.get('transform')=='beijing_day' and not value):continue
                    values[index].append(value)
    result=dict(declaration['constants'])
    for metric,items in zip(declaration['metrics'],values):
        op=metric['op']
        if op=='count':value=len(items)
        elif op=='sum':
            value=0.0
            for item in items:value+=item
        elif op=='distinct_count':value=len(set(items))
        elif op=='avg':value=sum(items)/len(items) if items else 0
        else:
            groups={}
            for item in items:groups[item]=groups.get(item,0)+1
            entries=sorted(groups.items(),key=(lambda item:-item[1]) if metric.get('sort')=='count_desc_stable' else (lambda item:item[0]))
            key='date' if metric.get('shape')=='date_count' else 'name'
            value=[{key:metric.get('labels',{}).get(str(k),str(k)),'count':n} for k,n in entries]
        if 'round' in metric:value=round(value) if metric['round']==0 else round(value,metric['round'])
        result[metric['output']]=value
    for ratio in declaration['ratios']:
        denominator=result[ratio['denominator']]
        result[ratio['output']]=round(result[ratio['numerator']]/denominator,ratio['digits']) if denominator else 0
    return result


def _snapshot(conn, table, fields):
    from dsh_plugin_runtime.record_gateway import RecordGateway,_opaque_revision
    conn.row_factory=__import__('sqlite3').Row
    order=RecordGateway.storage_order_column(conn,table)
    rows=[{key:row[key] for key in sorted(fields)} for row in conn.execute(f'SELECT * FROM "{table}" ORDER BY {order}')]
    return {'rows':rows,'revision':_opaque_revision(rows)}


def apply_initialization_plan(db_path, declaration, scope, plan, *, cancel_event=None, deadline=None):
    """Private parent CAS, without a substituted account or public gateway."""
    import sqlite3,time
    table=declaration['table'];fields=scope.tables[table]
    if type(plan) is not dict or set(plan)!={'expected_revision','writes'} or type(plan['expected_revision']) is not str or type(plan['writes']) is not list or len(plan['writes'])>10000:_invalid()
    if len(json.dumps(plan,ensure_ascii=False,allow_nan=False).encode())>16*1024*1024:_invalid()
    for write in plan['writes']:
        if type(write) is not dict or set(write)!={'action','table','row'} or write['action'] not in ('insert','update') or write['table']!=table:_invalid()
        row=write['row']
        if type(row) is not dict or not row.get('id') or not set(row).issubset(fields) or any(type(v) not in (str,int,float,bool,type(None)) for v in row.values()):_invalid()
        if write['action']=='insert' and set(row)!=set(fields):_invalid()
    def check():
        if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
        if deadline is not None and time.monotonic()>=deadline:raise TimeoutError('request_timeout')
    check()
    with sqlite3.connect(db_path) as conn:
        conn.execute('BEGIN IMMEDIATE')
        current=_snapshot(conn,table,fields)
        if current['revision']!=plan['expected_revision']:raise ValueError('revision_conflict')
        ids={row['id'] for row in current['rows']}
        for write in plan['writes']:
            check();row=write['row'];columns=list(row)
            if write['action']=='insert':
                conn.execute(f'INSERT INTO "{table}" ('+','.join('"'+x+'"' for x in columns)+') VALUES('+','.join('?' for _ in columns)+')',list(row.values()))
                ids.add(row['id'])
            else:
                if row['id'] not in ids:raise ValueError('initialization_target_changed')
                changed=[x for x in columns if x!='id']
                if changed:conn.execute(f'UPDATE "{table}" SET '+','.join('"'+x+'"=?' for x in changed)+' WHERE id=?',[row[x] for x in changed]+[row['id']])
        check();conn.commit()
        # A cancellation after this point cannot erase the real commit receipt.
        result=_snapshot(conn,table,fields)
    return {'commit_completed':True,'revision':result['revision'],'affected_ids':[w['row']['id'] for w in plan['writes']]}


def run_initialization(db_path, folder, declaration, scopes, *, artifact_root, diagnostics=None):
    import sqlite3
    from types import MappingProxyType
    from dsh_plugin_runtime.host import read_manifest,HostContext
    from dsh_plugin_runtime.process_initialization import InitializationRequest,InitializationScope
    from dsh_plugin_runtime.process_transport import ProcessPlugin
    from dsh_plugin_runtime.processes import ProcessSupervisor
    from dsh_plugin_runtime.development_sources import manifest_source_snapshot
    from ..store import CapabilityStore
    if type(declaration) is not dict or set(declaration)!={'version','scope','table'} or declaration['version']!=1:_invalid()
    scope=scopes.get(declaration['scope']);table=declaration['table']
    manifest=read_manifest(folder/'plugin.json')
    if scope is None or scope.plugin_id!=manifest.plugin_id or scope.data_scope!='global_shared' or table not in scope.tables:_invalid()
    with sqlite3.connect(db_path) as conn:
        conn.execute('BEGIN');snapshot=_snapshot(conn,table,scope.tables[table])
    capabilities=[];store=CapabilityStore(db_path)
    try:
        for capability in store.list_all():
            active=store.active_spec(capability.id)
            steps=None if active is None else [{'name':step.name or '', 'rules':list(step.rules or [])} for step in (active[1].ability.steps if active[1].ability else [])]
            capabilities.append({'name':capability.name or '', 'steps':steps})
    finally:
        connection=getattr(store,'_conn',None)
        if connection is not None:connection.close()
    request=InitializationRequest.from_payload({'capabilities':capabilities,'rules_snapshot':snapshot})
    source=manifest_source_snapshot(manifest.metadata)
    def same_source():
        current=read_manifest(folder/'plugin.json')
        return current.plugin_id==manifest.plugin_id and manifest_source_snapshot(current.metadata)==source
    authority=InitializationScope(same_source);processes=ProcessSupervisor()
    root=Path(db_path).resolve().parent/'plugin-initialization'
    context=HostContext(manifest.plugin_id,folder,root/manifest.plugin_id,MappingProxyType({}),MappingProxyType({}),processes,manifest=manifest,artifact_root=artifact_root)
    worker=ProcessPlugin(context,initialization_scope=authority)
    try:
        worker.start()
        if diagnostics is not None:diagnostics['source_digest']=worker._loaded_digests['loaded_package_digest']
        plan=worker.initialization_plan(request);authority.check(worker)
        receipt=apply_initialization_plan(db_path,declaration,scope,plan,deadline=authority.deadline)
        if diagnostics is not None:diagnostics['initialization_commit']=receipt
        return receipt
    finally:
        authority.close()
        try:
            try:worker.close()
            finally:processes.close()
        except BaseException:
            if diagnostics is not None:diagnostics['cleanup']='failed'
            raise
        else:
            if diagnostics is not None:diagnostics['cleanup']='closed'


def deployed_projections(db_path, *, workspace_root=None, projection_ids=None, approved_manifests=None, deployment_state=_UNSET_DEPLOYMENT):
    """Trusted HTTP composition only; no plugin-callable raw/statistics service."""
    root=Path(workspace_root or Path(__file__).resolve().parents[4]).resolve()
    registry=_registry(root)
    if deployment_state is not _UNSET_DEPLOYMENT and not isinstance(deployment_state,dict):raise ValueError('operation_projection_unavailable')
    selected=[];seen=set()
    approved=_approved_manifests(approved_manifests)
    for binding in registry['bindings']:
        owner=_name(binding['plugin_id'],_KEY)
        folder=root/'plugins'/_name(binding['directory'],_KEY)
        if not _approved_folder(approved,owner,folder):continue
        if deployment_state is not _UNSET_DEPLOYMENT:
            status=deployment_state.get('owners',{}).get(owner)
            if not isinstance(status,dict) or status.get('status')!='ready':raise ValueError('operation_projection_unavailable')
        manifest=_manifest_file(approved[owner],folder)
        if manifest.get('plugin_type')!=binding['plugin_id']:_invalid()
        hosting=manifest['hosting'];projections=hosting.get('operation_projections')
        if projections is None and 'operation_projections_sha256' not in binding:continue
        if type(projections) is not list or not projections:raise ValueError('operation_projection_missing')
        for key in ('record_scopes','operation_projections'):
            value={'version':1,'record_scopes':hosting[key]} if key=='record_scopes' else hosting.get(key)
            if hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()!=binding.get(key+'_sha256'):raise ValueError('record_deployment_revision_mismatch')
        sources=_used_sources(root,registry,hosting['record_scopes'])
        scopes={s['id']:_scope(binding['plugin_id'],s,db_path,sources) for s in hosting['record_scopes']}
        for projection in projections:
            if projection['id'] in seen:_invalid()
            seen.add(projection['id'])
            scope=scopes.get(projection['scope'])
            if scope is None:_invalid()
            tables={t:set(fields)|set(scope.ownership_columns) for t,fields in scope.tables.items()}
            _projection_contract(projection,tables)
            if projection_ids is None or projection['id'] in projection_ids:selected.append(evaluate_projection(db_path,projection,tables))
    if projection_ids is not None and set(projection_ids)-seen:raise ValueError('operation_projection_missing')
    return selected


def _runtime_view(options, context, kind):
    views=context.services.get('_deployment_service_views')
    return views[kind] if isinstance(views,dict) and kind in views else _state(options)['outputs'].get(kind,{})


class _RecordRuntime(Mapping):
    """Borrow deployment scopes; own only the original Cordis invocation lease."""
    def __init__(self,options):self.options=options
    def __iter__(self):return iter(_state(self.options)['outputs'].get('record',{}))
    def __len__(self):return len(_state(self.options)['outputs'].get('record',{}))
    def __getitem__(self,key):return _state(self.options)['outputs'].get('record',{})[key]
    def get(self,key,default=None):return _state(self.options)['outputs'].get('record',{}).get(key,default)
    def items(self):return tuple(_state(self.options)['outputs'].get('record',{}).items())
    def bootstrap(self,context):
        return [str(key) for key,gateway in _runtime_view(self.options,context,'record').items()
                if getattr(getattr(gateway,'scope',None),'plugin_id',None)==context.plugin_id]
    def record_call(self,context,payload,principal,budget=None,*,_commit_receipt=None):
        from types import SimpleNamespace
        from dsh_plugin_runtime.process_services import _record_call_raw,_ManagedWriteReceipt
        raw=SimpleNamespace(plugin_id=context.plugin_id,services={'record':_runtime_view(self.options,context,'record')})
        value=_record_call_raw(raw,payload,principal,budget)
        if (type(_commit_receipt) is _ManagedWriteReceipt
                and payload.get('action') in ('insert','update','delete')
                and getattr(budget,'record_write_committed',False) is True):
            _commit_receipt.capture(value)
        return value


def create(options):
    return {'record':_RecordRuntime(options)}
