"""Versioned platform model metadata; credentials stay in the credential store."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone


class ModelCatalogError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class ModelCatalogStore:
    def __init__(self, db_path, *, seed, decrypt, rules=None, principal=None):
        self.db_path = Path(db_path).resolve()
        self.seed = seed
        self.decrypt = decrypt
        self.rules,self.principal=rules,principal

    @staticmethod
    def _validate(items, *, require_supported=True, rules=None, principal=None):
        if rules is not None:
            return _rules_decision(rules,principal,'validate_catalog',{'items':items,'require_supported':require_supported})['items']
        if require_supported:raise ModelCatalogError('model_policy_unavailable')
        if not isinstance(items, list):
            raise ModelCatalogError('invalid_catalog')
        result, seen = [], set()
        for item in items:
            required = {'id', 'provider', 'model'}
            optional = {'connection_id', 'display_name', 'description', 'capabilities', 'enabled', 'capability_metadata'}
            if not isinstance(item, dict) or not required <= set(item) or set(item) - required - optional:
                raise ModelCatalogError('invalid_catalog')
            if any(not isinstance(item[k], str) or not item[k].strip() for k in required):
                raise ModelCatalogError('invalid_catalog')
            entry = {}
            for key, value in item.items():
                if key == 'enabled':
                    if type(value) is not bool: raise ModelCatalogError('invalid_catalog')
                    entry[key] = value
                elif key == 'capability_metadata':
                    entry[key] = ModelCatalogStore.capability_metadata(value)
                elif key == 'capabilities':
                    if value not in (['chat'], ['asr']): raise ModelCatalogError('invalid_catalog')
                    entry[key] = list(value)
                else:
                    if not isinstance(value, str): raise ModelCatalogError('invalid_catalog')
                    entry[key] = value.strip()
            if len(entry.get('display_name', '')) > 80 or len(entry.get('description', '')) > 240:
                raise ModelCatalogError('invalid_catalog')
            if entry.get('connection_id') == '': raise ModelCatalogError('invalid_catalog')
            if entry['provider'] == 'aliyun-nls' and entry.get('capabilities') != ['asr']:
                raise ModelCatalogError('invalid_catalog')
            if entry['id'] in seen or entry['id'] in {'main', 'default', 'product-main'}:
                raise ModelCatalogError('invalid_catalog')
            if require_supported and entry['provider'] not in {'deepseek-official', 'glm-official', 'openai-compatible', 'aliyun-nls'}:
                raise ModelCatalogError('unsupported_provider')
            seen.add(entry['id'])
            result.append(entry)
        return result

    @staticmethod
    def capability_metadata(value):
        """Validated capability facts, populated only by the trusted capability resolver."""
        fields = {'verified', 'source', 'source_version', 'context_window', 'max_output_tokens',
                  'input_modalities', 'reasoning_efforts', 'adapter_default_output_guard'}
        if not isinstance(value, dict) or set(value) - fields:
            raise ModelCatalogError('invalid_model_capabilities')
        if type(value.get('verified')) is not bool or not isinstance(value.get('source'), str) or not value['source'].strip():
            raise ModelCatalogError('invalid_model_capabilities')
        result = dict(value)
        for key in ('context_window', 'max_output_tokens', 'adapter_default_output_guard'):
            if key in value and (type(value[key]) is not int or value[key] <= 0):
                raise ModelCatalogError('invalid_model_capabilities')
        for key in ('input_modalities', 'reasoning_efforts'):
            if key in value and (not isinstance(value[key], list) or any(not isinstance(v, str) or not v for v in value[key])
                                 or len(value[key]) != len(set(value[key]))):
                raise ModelCatalogError('invalid_model_capabilities')
        if 'input_modalities' in value and set(value['input_modalities']) - {'text', 'image', 'audio', 'video'}:
            raise ModelCatalogError('invalid_model_capabilities')
        if 'source_version' in value and (not isinstance(value['source_version'], str) or not value['source_version']):
            raise ModelCatalogError('invalid_model_capabilities')
        return result

    @staticmethod
    def native_source(policy, item, snapshot):
        """Resolve only a host-supplied nonsecret source projection, never a client route."""
        reference = policy.get('source_ref')
        source = snapshot.get('native_sources', {}).get(reference)
        if (not isinstance(source, dict) or source.get('source_ref') != reference or
                source.get('kind') != 'product' or source.get('provider') != item['provider'] or
                source.get('available') is not True or source.get('configured') is not True or
                not isinstance(source.get('models'), list) or item['model'] not in source['models']):
            raise ModelCatalogError('model_source_unavailable')
        revision = source.get('source_revision')
        if not isinstance(revision, str) or not revision or policy.get('source_revision') != revision:
            raise ModelCatalogError('source_revision_conflict')
        return source

    @staticmethod
    def model_aliases(entry,snapshot,*,validate_sources=False,rules=None,principal=None):
            result=_rules_decision(rules,principal,'model_aliases',{'entry':_safe_entry(entry),'validate_sources':validate_sources},snapshot)
            if validate_sources:
                items={item['id']:item for item in snapshot['items']}
                for identifier,binding in result.items():
                    source=ModelCatalogStore.native_source(binding,items[binding['canonical_id']],snapshot)
                    declarations=source.get('model_aliases',{})
                    if items[identifier]['model'] not in source['models'] or not isinstance(declarations,dict) or declarations.get(items[identifier]['model'])!=items[binding['canonical_id']]['model']:
                        raise ModelCatalogError('model_alias_unconfirmed')
            return result

    @staticmethod
    def model_policies(entry,snapshot,*,validate_capabilities=True,validate_connections=True,rules=None,principal=None):
            result=_rules_decision(rules,principal,'model_policies',{'entry':_safe_entry(entry),'validate_capabilities':validate_capabilities,'validate_connections':validate_connections},snapshot)
            if not isinstance(result,dict):raise ModelCatalogError('invalid_model_policy_result')
            if validate_connections:
                items={item['id']:item for item in snapshot['items']}
                for identifier,value in result.items():
                    if identifier not in items or not isinstance(value,dict):raise ModelCatalogError('invalid_model_policy_result')
                    item=items[identifier];source_ref=value.get('source_ref','');connection_id=value.get('connection_id','')
                    if value.get('managed') and not (connection_id or source_ref):raise ModelCatalogError('connection_unavailable')
                    if source_ref:ModelCatalogStore.native_source(value,item,snapshot)
                    if connection_id:
                        connection=snapshot.get('connections',{}).get(connection_id)
                        if not isinstance(connection,dict) or connection.get('provider')!=item['provider'] or 'chat' not in connection.get('capabilities',[]):raise ModelCatalogError('connection_unavailable')
                        if value.get('tenant_enabled') and value.get('managed'):
                            from .central_model_config import validate_base
                            key=connection.get('api_key')
                            if not isinstance(key,str) or not key or any(not 0x21<=ord(c)<=0x7e for c in key):raise ModelCatalogError('connection_unavailable')
                            validate_base(connection.get('api_base'),connection.get('transport'))
            return result

    @staticmethod
    def validate_references(entry,snapshot,*,rules=None,principal=None):
            result=_rules_decision(rules,principal,'validate_references',{'entry':_safe_entry(entry)},snapshot)
            if result!={'valid':True}:raise ModelCatalogError('invalid_model_policy_result')

    @staticmethod
    def _exists(db, table):
        return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None

    def _read(self, db):
        row = None
        if db is not None and self._exists(db, 'platform_model_catalog'):
            row = db.execute('SELECT revision, value FROM platform_model_catalog WHERE id=1').fetchone()
        if row is None:
            return {'revision': 0, 'items': self._validate(self.seed(), require_supported=False)}
        try:
            return {'revision': row[0], 'items': self._validate(json.loads(row[1]), require_supported=False)}
        except (TypeError, ValueError):
            raise ModelCatalogError('configuration_unreadable') from None

    def read(self):
        # GET does not create an empty database or populate a configuration record.
        if not self.db_path.exists():
            return self._read(None)
        with sqlite3.connect(self.db_path.as_uri() + '?mode=ro', uri=True) as db:
            return self._read(db)

    def snapshot(self, tenant_id):
        """Internal trusted snapshot, including encrypted-store values; never UI output."""
        if not self.db_path.exists():
            return {**self._read(None), 'entry': {}, 'connections': {}, 'connection_revision': 0}
        with sqlite3.connect(self.db_path.as_uri() + '?mode=ro', uri=True) as db:
            db.execute('BEGIN')
            catalog = self._read(db)
            row = db.execute("SELECT value FROM credential WHERE tenant_id=? AND provider='__model__'", (tenant_id,)).fetchone() if self._exists(db, 'credential') else None
            try:
                entry = self.decrypt(row[0]) if row else {}
                if not isinstance(entry, dict):
                    raise ValueError()
            except Exception:
                raise ModelCatalogError('configuration_unreadable') from None
            from .central_model_config import CentralModelConfigStore
            connections = CentralModelConfigStore(self.db_path, decrypt=self.decrypt, encrypt=None)._read(db, tenant_id, 'connections')
            return {**catalog, 'entry': entry, 'connections': connections['value'] or {},
                    'connection_revision': connections['revision']}

    def _check_references(self, db, removed, *, check_unbound=False, valid_bindings=None):
        if not removed:
            return
        bindings = {}
        if self._exists(db, 'central_model_config'):
            from .central_model_config import CentralModelConfigStore
            central = CentralModelConfigStore(self.db_path, decrypt=self.decrypt, encrypt=None)
            tenants = db.execute("SELECT tenant_id FROM central_model_config WHERE kind='connections'").fetchall()
            for (tenant,) in tenants:
                record = central._read(db, tenant, 'connections')
                binding = (record['value'] or {}).get('__main_model_id__')
                bindings[tenant] = binding
                if isinstance(binding, str) and binding.strip() in removed:
                    raise ModelCatalogError('model_in_use')
        if not self._exists(db, 'credential'):
            return bindings
        for tenant, value in db.execute("SELECT tenant_id,value FROM credential WHERE provider='__model__'"):
            try:
                entry = self.decrypt(value)
                if not isinstance(entry, dict):
                    raise ValueError()
                selections = [entry.get('model')]
                purposes = entry.get('purposes', {})
                if not isinstance(purposes, dict):
                    raise ValueError()
                selections.extend(purposes.values())
                devices = entry.get('chat_models', {})
                if not isinstance(devices, dict): raise ValueError()
                selections.extend(devices.values())
                selections.append(entry.get('plugin_model'))
                # Tenant bindings also reference the global model identity.
                policies = entry.get('model_policies', {})
                if not isinstance(policies, dict): raise ValueError()
                selections.extend(policies.keys())
                aliases = self.model_aliases(entry, self._read(db), rules=self.rules, principal=self.principal)
                selections.extend(aliases)
                selections.extend(binding['canonical_id'] for binding in aliases.values())
                if any(v is not None and not isinstance(v, str) for v in selections):
                    raise ValueError()
            except Exception:
                raise ModelCatalogError('configuration_unreadable') from None
            if any(isinstance(v, str) and v.strip() in removed for v in selections):
                raise ModelCatalogError('model_in_use')
            native_selections = [entry.get('model')]
            if entry.get('selection_mode') == 'purpose': native_selections.extend(purposes.values())
            aliases = ('', None, 'main', 'default', 'product-main')
            if check_unbound and any((v.strip() if isinstance(v,str) else v) in aliases for v in native_selections) and bindings.get(tenant) not in (valid_bindings or set()):
                raise ModelCatalogError('model_binding_unconfirmed')
        return bindings

    def _check_policy_capabilities(self, db, old_items, items):
        """Platform edits must not invalidate another tenant's active model budget."""
        fields = ('provider', 'model', 'capability_metadata', 'capabilities', 'connection_id')
        previous = {item['id']: item for item in old_items}
        changed = {item['id'] for item in items if any(item.get(key) != previous.get(item['id'], {}).get(key) for key in fields)}
        if not changed or not self._exists(db, 'credential'):
            return
        from .central_model_config import CentralModelConfigStore
        central = CentralModelConfigStore(self.db_path, decrypt=self.decrypt, encrypt=None)
        for tenant, raw in db.execute("SELECT tenant_id,value FROM credential WHERE provider='__model__'"):
            try:
                entry = self.decrypt(raw)
                policies = entry.get('model_policies', {})
                if not isinstance(policies, dict): raise ValueError()
            except Exception:
                raise ModelCatalogError('configuration_unreadable') from None
            aliases = self.model_aliases(entry, {'items': old_items}, rules=self.rules, principal=self.principal)
            current_items = {item['id']: item for item in items}
            for key, binding in aliases.items():
                for identifier in (key, binding['canonical_id']):
                    if any(previous[identifier].get(field) != current_items.get(identifier, {}).get(field)
                           for field in ('provider', 'model', 'connection_id')):
                        raise ModelCatalogError('model_alias_in_use')
            affected = {key: value for key, value in policies.items() if key in changed}
            if not affected:
                continue
            connections = central._read(db, tenant, 'connections')
            self.model_policies({'model_policies': affected}, {'items': items, 'connections': connections['value'] or {}},
                                validate_connections=False, rules=self.rules, principal=self.principal)

    def save(self, items, expected_revision):
        normalized = _rules_decision(self.rules,self.principal,'validate_catalog',{'items':items,'require_supported':False})['items']
        if type(expected_revision) is not int or expected_revision < 0:
            raise ModelCatalogError('invalid_revision')
        with sqlite3.connect(self.db_path, timeout=10) as db:
            db.execute('BEGIN IMMEDIATE')
            old = self._read(db)
            if old['revision'] != expected_revision:
                raise ModelCatalogError('revision_conflict')
            previous = {item['id']: item for item in old['items']}
            for item in normalized:
                if 'capability_metadata' in item:
                    source = previous.get(item['id'], {})
                    if (item['capability_metadata'] != source.get('capability_metadata') or
                            any(item[key] != source.get(key) for key in ('provider', 'model'))):
                        raise ModelCatalogError('model_capabilities_readonly')
                if item.get('capabilities') == ['asr'] and item not in old['items']:
                    raise ModelCatalogError('model_capability_unavailable')
                if item['provider'] not in {'deepseek-official', 'glm-official', 'openai-compatible', 'aliyun-nls'} and item not in old['items']:
                    raise ModelCatalogError('unsupported_provider')
            removed = {v['id'] for v in old['items']} - {v['id'] for v in normalized}
            disabled = {v['id'] for v in normalized if v.get('enabled', True) is False}
            newly_disabled = disabled - {v['id'] for v in old['items'] if v.get('enabled', True) is False}
            valid_bindings = {i['id'] for i in normalized if i.get('enabled',True) is not False and 'chat' in i.get('capabilities',['chat'])}
            bindings = self._check_references(db, removed | newly_disabled, check_unbound=bool(newly_disabled),valid_bindings=valid_bindings)
            if newly_disabled and self._exists(db, 'tenant'):
                # Existing unconfigured tenants still inherit the native model.
                # Do not accept a global stop that would break their next turn.
                tenants = {r[0] for r in db.execute('SELECT id FROM tenant')}
                configured = {r[0] for r in db.execute("SELECT tenant_id FROM credential WHERE provider='__model__'")} if self._exists(db,'credential') else set()
                bound = {tenant for tenant,binding in (bindings or {}).items() if binding in valid_bindings}
                if tenants - configured - bound: raise ModelCatalogError('model_binding_unconfirmed')
            self._check_policy_capabilities(db, old['items'], normalized)
            db.execute('CREATE TABLE IF NOT EXISTS platform_model_catalog (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, value TEXT NOT NULL)')
            revision = expected_revision + 1
            db.execute('INSERT INTO platform_model_catalog (id,revision,value) VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,value=excluded.value', (revision, json.dumps(normalized)))
        return {'revision': revision, 'items': normalized}

    @staticmethod
    def policy(entry,catalog,*,rules=None,principal=None):
            return _rules_decision(rules,principal,'policy',{'entry':_safe_entry(entry)},catalog)

    @staticmethod
    def defaults(entry,catalog,*,rules=None,principal=None):
            return _rules_decision(rules,principal,'defaults',{'entry':_safe_entry(entry)},catalog)

    def update_selection(self, tenant_id, changes, *, encrypt, expected_revision=None,
                         expected_policy_revision=None, expected_connection_revision=None, trusted_capabilities=None, native_sources=None):
        """Validate directory and update the existing encrypted credential atomically."""
        for revision in (expected_revision, expected_policy_revision, expected_connection_revision):
            if revision is not None and (type(revision) is not int or revision < 0):
                raise ModelCatalogError('invalid_revision')
        if not isinstance(changes, dict):
            raise ModelCatalogError('invalid_settings')
        vector = expected_policy_revision is not None or expected_connection_revision is not None
        if (vector or {'model_policies', 'model_aliases', 'smart_routing'} & changes.keys()) and any(
                v is None for v in (expected_revision, expected_policy_revision, expected_connection_revision)):
            raise ModelCatalogError('policy_revision_required')
        if changes.keys() - {'model', 'model_api_key', 'connection_name', 'api_base', 'selection_mode',
                             'purposes', 'chat_models', 'plugin_model', 'model_policies', 'model_aliases',
                             'smart_routing'}:
            raise ModelCatalogError('invalid_settings')
        if 'smart_routing' in changes and (not tenant_id or type(changes['smart_routing']) is not bool):
            raise ModelCatalogError('invalid_settings')
        with sqlite3.connect(self.db_path, timeout=10) as db:
            db.execute('BEGIN IMMEDIATE')
            catalog = self._read(db)
            if expected_revision is not None and catalog['revision'] != expected_revision:
                raise ModelCatalogError('revision_conflict')
            row = db.execute("SELECT value FROM credential WHERE tenant_id=? AND provider='__model__'", (tenant_id,)).fetchone()
            try:
                entry = self.decrypt(row[0]) if row else {}
                if not isinstance(entry, dict):
                    raise ValueError()
            except Exception:
                raise ModelCatalogError('configuration_unreadable') from None
            from .central_model_config import CentralModelConfigStore
            connections = CentralModelConfigStore(self.db_path, decrypt=self.decrypt, encrypt=None)._read(db, tenant_id, 'connections')
            snapshot = {**catalog, 'connections': connections['value'] or {}, 'native_sources': native_sources or {}}
            if trusted_capabilities is not None:
                snapshot['trusted_capabilities'] = trusted_capabilities
            old_policies = self.model_policies(entry, snapshot, validate_capabilities=False, validate_connections=False, rules=self.rules, principal=self.principal)
            old_revision = entry.get('policy_revision', 0)
            if type(old_revision) is not int or old_revision < 0:
                raise ModelCatalogError('configuration_unreadable')
            if vector and (old_revision != expected_policy_revision or connections['revision'] != expected_connection_revision):
                raise ModelCatalogError('revision_conflict')
            if not vector and any(p['managed'] for p in old_policies.values()):
                raise ModelCatalogError('policy_revision_required')
            previous_model = entry.get('model') or 'main'
            snapshot_entry = dict(entry)
            entry = dict(entry)
            for key, value in changes.items():
                if key in {'selection_mode', 'purposes', 'chat_models', 'plugin_model', 'model_policies',
                           'model_aliases', 'smart_routing'}:
                    entry[key] = value
                    continue
                if not isinstance(value, str):
                    raise ModelCatalogError('invalid_settings')
                if key == 'model_api_key' and not value.strip():
                    continue
                entry[key] = value.strip()
            selected = entry.get('model') or 'main'
            if not isinstance(selected, str):
                raise ModelCatalogError('configuration_unreadable')
            selected = selected.strip()
            if selected not in {'main', 'default', 'product-main', ''} and selected not in {v['id'] for v in catalog['items']}:
                # Metadata edits may retain an existing legacy selection; they
                # must never introduce a new unknown model or bypass policy checks.
                if not isinstance(previous_model, str) or selected != previous_model.strip():
                    raise ModelCatalogError('unknown_model')
            selected_item = next((v for v in catalog['items'] if v['id'] == selected), None)
            if selected_item and selected_item.get('enabled', True) is False: raise ModelCatalogError('model_disabled')
            if selected_item and 'chat' not in selected_item.get('capabilities', ['chat']):
                raise ModelCatalogError('model_capability_unavailable')
            defaults = self.defaults(entry, catalog, rules=self.rules, principal=self.principal)
            for field in ('chat_models', 'plugin_model'):
                if field in changes: entry[field] = defaults[field]
            policy = self.policy(entry, catalog, rules=self.rules, principal=self.principal)
            if 'selection_mode' in changes:
                entry['selection_mode'] = policy['selection_mode']
            if 'purposes' in changes:
                entry['purposes'] = policy['purposes']
            if {'model_policies', 'model_aliases'} & set(changes):
                aliases = self.model_aliases(entry, snapshot, validate_sources='model_aliases' in changes, rules=self.rules, principal=self.principal)
                if 'model_aliases' in changes:
                    previous_aliases = self.model_aliases(snapshot_entry, snapshot, rules=self.rules, principal=self.principal)
                    # Compare saved endpoints before this PUT can replace either policy.
                    for identifier, binding in aliases.items():
                        if identifier not in previous_aliases:
                            old = old_policies.get(identifier)
                            canonical = old_policies.get(binding['canonical_id'])
                            if old is not None and canonical is not None and old != canonical:
                                raise ModelCatalogError('model_alias_policy_conflict')
                    if any(key not in aliases or any(aliases[key][field] != binding[field]
                           for field in ('canonical_id', 'source_ref', 'version'))
                           for key, binding in previous_aliases.items()):
                        raise ModelCatalogError('model_alias_in_use')
                policies = self.model_policies(entry, snapshot, rules=self.rules, principal=self.principal)
                if 'model_aliases' in changes:
                    for identifier, binding in aliases.items():
                        if identifier not in previous_aliases:
                            target = binding['canonical_id']
                            for endpoint in (identifier, target):
                                saved = old_policies.get(endpoint)
                                if saved is not None and policies.get(target) != saved:
                                    raise ModelCatalogError('model_alias_policy_conflict')
                for identifier, old in old_policies.items():
                    target = aliases.get(identifier, {}).get('canonical_id', identifier)
                    if old['managed'] and (target not in policies or not policies[target]['managed']):
                        raise ModelCatalogError('managed_policy_required')
                    if identifier != target and old['managed'] and policies[target] != old:
                        raise ModelCatalogError('model_alias_policy_conflict')
                entry['model_policies'] = policies
            self.validate_references(entry, snapshot, rules=self.rules, principal=self.principal)
            if vector or 'policy_revision' in entry:
                entry['policy_revision'] = old_revision + 1
            value = encrypt(entry)
            if not vector:
                # Bounded old-client compatibility; new tenant saves never bump global metadata.
                db.execute('CREATE TABLE IF NOT EXISTS platform_model_catalog (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, value TEXT NOT NULL)')
                db.execute('INSERT INTO platform_model_catalog (id,revision,value) VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,value=excluded.value', (catalog['revision'] + 1, json.dumps(catalog['items'])))
            db.execute("INSERT INTO credential (tenant_id,provider,value,created_at) VALUES (?,'__model__',?,?) ON CONFLICT(tenant_id,provider) DO UPDATE SET value=excluded.value", (tenant_id, value, datetime.now(timezone.utc).isoformat()))
        return entry


_POLICY_ITEM_FIELDS={'id','provider','model','connection_id','display_name','description','capabilities','enabled','capability_metadata'}
_POLICY_ENTRY_FIELDS={'model','selection_mode','purposes','chat_models','plugin_model','model_policies','model_aliases','policy_revision'}
_POLICY_FIELDS={'connection_id','source_ref','source_revision','tenant_enabled','allow_text','allow_images','context_budget','max_output','reasoning_effort','managed'}
_ALIAS_FIELDS={'canonical_id','source_ref','source_revision','version'}
_CAPABILITY_FIELDS={'verified','source','source_version','context_window','max_output_tokens','input_modalities','reasoning_efforts','adapter_default_output_guard'}
_SOURCE_FIELDS={'source_ref','source_revision','kind','provider','protocol','scope','available','configured','models','capabilities','model_aliases'}

def _safe_atom(value):
    if value is None or type(value) in (str,bool,int,float):return value
    if isinstance(value,list) and all(isinstance(item,str) for item in value):return list(value)
    return {'__invalid__':True}

def _safe_fields(value,allowed):
    if not isinstance(value,dict) or set(value)-allowed:return {'__invalid__':True}
    return {key:_safe_atom(item) for key,item in value.items()}

def _safe_entry(entry):
    if not isinstance(entry,dict):raise ModelCatalogError('configuration_unreadable')
    result={key:_safe_atom(value) for key,value in entry.items() if key in _POLICY_ENTRY_FIELDS}
    result['legacy_key_present']=bool(entry.get('model_api_key'))
    result['legacy_base_present']=bool(entry.get('api_base'))
    for field,allowed in (('model_policies',_POLICY_FIELDS),('model_aliases',_ALIAS_FIELDS)):
        raw=entry.get(field,{})
        result[field]=({key:_safe_fields(value,allowed) for key,value in raw.items()} if isinstance(raw,dict) else {'__invalid__':True})
    if 'purposes' in entry:
        raw=entry['purposes']
        result['purposes']=({key:_safe_atom(value) for key,value in raw.items()} if isinstance(raw,dict) else _safe_atom(raw))
    if 'chat_models' in entry:
        raw=entry['chat_models']
        # Device defaults are a fixed schema. Preserve invalidity without sending
        # the original unknown field or its value to the rule worker.
        result['chat_models']=({key:_safe_atom(value) for key,value in raw.items()}
            if isinstance(raw,dict) and not set(raw)-{'desktop','mobile'} else {'__invalid__':True})
    return result

def _safe_snapshot(snapshot):
    from .central_model_config import validate_base
    if not isinstance(snapshot,dict):raise ModelCatalogError('configuration_unreadable')
    items=[]
    for item in snapshot.get('items',[]):
        if not isinstance(item,dict) or set(item)-_POLICY_ITEM_FIELDS:items.append({'__invalid__':True})
        else:items.append({key:(_safe_fields(value,_CAPABILITY_FIELDS) if key=='capability_metadata' else _safe_atom(value)) for key,value in item.items()})
    facts={}
    connections=snapshot.get('connections',{})
    for identifier,connection in connections.items():
        if identifier=='__main_model_id__':continue
        if not isinstance(connection,dict):facts[identifier]=None;continue
        key=connection.get('api_key')
        credential_valid=isinstance(key,str) and bool(key) and all(0x21<=ord(c)<=0x7e for c in key)
        try:validate_base(connection.get('api_base'),connection.get('transport'));base_valid=True
        except ModelCatalogError:base_valid=False
        facts[identifier]={'provider':_safe_atom(connection.get('provider')),'capabilities':_safe_atom(connection.get('capabilities',[])),
                           'credential_valid':credential_valid,'base_valid':base_valid}
    sources=snapshot.get('native_sources',{})
    safe_sources={}
    for key,source in sources.items():
        if not isinstance(source,dict):safe_sources[key]=None;continue
        projected={field:_safe_atom(value) for field,value in source.items() if field in _SOURCE_FIELDS}
        for field in ('capabilities','model_aliases'):
            if field in source:
                raw=source[field]
                projected[field]=({name:(_safe_fields(value,_CAPABILITY_FIELDS) if field=='capabilities' else _safe_atom(value)) for name,value in raw.items()} if isinstance(raw,dict) else _safe_atom(raw))
        safe_sources[key]=projected
    return {'items':items,'entry':_safe_entry(snapshot.get('entry',{})),
            'revision':snapshot.get('revision',0),'connection_revision':snapshot.get('connection_revision',0),
            'connection_facts':facts,'central_main_present':'__main_model_id__' in connections,
            **({'central_main_model_id':_safe_atom(connections['__main_model_id__'])} if '__main_model_id__' in connections else {}),
            'native_sources':safe_sources,'trusted_capabilities':{key:_safe_fields(value,_CAPABILITY_FIELDS) for key,value in snapshot.get('trusted_capabilities',{}).items()}}

def _rules_decision(rules,principal,action,request,snapshot=None):
    from dsh_plugin_runtime.public_services import validate_rule_dto
    from dsh_plugin_runtime.host import Principal
    from dsh_plugin_runtime.execution_scope import current_execution_cancel
    if rules is None:raise ModelCatalogError('model_policy_unavailable')
    if not isinstance(principal,Principal):raise ModelCatalogError('model_identity_unavailable')
    if action=='select_model':request={key:_safe_atom(value) for key,value in request.items()}
    if action=='validate_catalog':
        request={**request,'items':ModelCatalogStore._validate(request.get('items'),require_supported=False)}
    body=validate_rule_dto({'schema_version':1,'action':action,'request':request,
                            'facts':{} if snapshot is None else {'snapshot':_safe_snapshot(snapshot)}})
    try:value=validate_rule_dto(rules.decide(body,principal,cancel_event=current_execution_cancel()),response=True,expected_action=action)['result']
    except (RuntimeError,KeyError):raise ModelCatalogError('model_policy_unavailable') from None
    if set(value)=={'error_code'}:
        code=value['error_code']
        if code not in _POLICY_ERRORS:raise ModelCatalogError('invalid_model_policy_result')
        raise ModelCatalogError(code)
    return value

_POLICY_ERRORS=frozenset(['configuration_unreadable', 'connection_unavailable', 'invalid_catalog', 'invalid_connection', 'invalid_model_alias', 'invalid_model_budget', 'invalid_model_capabilities', 'invalid_model_defaults', 'invalid_model_policy', 'invalid_model_selection', 'invalid_purpose', 'invalid_purpose_mapping', 'invalid_revision', 'invalid_selection_mode', 'invalid_settings', 'managed_policy_required', 'model_alias_in_use', 'model_alias_policy_conflict', 'model_alias_source_conflict', 'model_alias_unconfirmed', 'model_binding_unconfirmed', 'model_budget_exceeds_capacity', 'model_capabilities_readonly', 'model_capability_unavailable', 'model_disabled', 'model_in_use', 'model_source_conflict', 'model_source_unavailable', 'model_text_unavailable', 'policy_revision_required', 'revision_conflict', 'source_revision_conflict', 'unknown_model', 'unsupported_provider'])
