"""插件设置存储与服务：租户级非密配置（plugin_settings 表）。

表：plugin_settings(tenant_id, plugin_id, revision, config_json, updated_at)，复合主键
(tenant_id, plugin_id)。只存非密字段（如 enabled / max_results）；密钥走 CredentialStore。
revision 乐观锁：update 传 expected_revision，不匹配返回版本冲突（HTTP 409）。
"""
from __future__ import annotations

import json
from contextlib import nullcontext
import sqlite3
import threading
from pathlib import Path

from .models import now_iso
from .store import DB_PATH, _db_exec

def _row_config(row) -> dict | None:
    if row is None:
        return None
    try:
        return json.loads(row["config_json"])
    except Exception:
        return None


class PluginSettingsStore:
    """plugin_settings 表的原始 CRUD（含 revision 乐观锁）。"""

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, isolation_level=None)
        self.lock = threading.RLock()
        self._conn.row_factory = sqlite3.Row
        self._closed = False
        self._connection_closed = False
        self._init()

    def _init(self) -> None:
        _db_exec(self._conn,
            "CREATE TABLE IF NOT EXISTS plugin_settings ("
            "tenant_id TEXT NOT NULL, plugin_id TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0, "
            "config_json TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL, "
            "PRIMARY KEY (tenant_id, plugin_id))"
        )
        self._conn.commit()

    def close(self):
        """Close this store's own SQLite connection once; preserve all saved rows."""
        with self.lock:
            self._closed = True
            if not self._connection_closed:
                self._conn.close()
                self._connection_closed = True

    def _require_open(self):
        if self._closed:
            raise RuntimeError('plugin_settings_closed')

    def get_row(self, tenant_id: str, plugin_id: str):
        with self.lock:
            self._require_open()
            return _db_exec(self._conn,
                "SELECT revision, config_json FROM plugin_settings WHERE tenant_id=? AND plugin_id=?",
                (tenant_id, plugin_id)).fetchone()

    def get(self, tenant_id: str, plugin_id: str) -> dict | None:
        return _row_config(self.get_row(tenant_id, plugin_id))

    def get_revision(self, tenant_id: str, plugin_id: str) -> int:
        row = self.get_row(tenant_id, plugin_id)
        return int(row["revision"]) if row else 0

    def upsert(self, tenant_id: str, plugin_id: str, config: dict, revision: int) -> None:
        with self.lock:
            self._require_open()
            _db_exec(self._conn,
                "INSERT INTO plugin_settings (tenant_id, plugin_id, revision, config_json, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(tenant_id, plugin_id) DO UPDATE SET "
                "  revision=excluded.revision, config_json=excluded.config_json, updated_at=excluded.updated_at",
                (tenant_id, plugin_id, revision, json.dumps(config, ensure_ascii=False), now_iso()))
            self._conn.commit()


    def upsert_if_revision(self, tenant_id, plugin_id, config, expected_revision):
        """One SQLite statement arbitrates all connections; no check/write gap."""
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError('invalid_settings_revision')
        with self.lock:
            self._require_open()
            cursor = _db_exec(self._conn,
                "INSERT INTO plugin_settings (tenant_id, plugin_id, revision, config_json, updated_at) "
                "SELECT ?, ?, ?, ?, ? WHERE ?=0 OR EXISTS ("
                "SELECT 1 FROM plugin_settings WHERE tenant_id=? AND plugin_id=? AND revision=?) "
                "ON CONFLICT(tenant_id, plugin_id) DO UPDATE SET "
                "revision=excluded.revision, config_json=excluded.config_json, updated_at=excluded.updated_at "
                "WHERE plugin_settings.revision=?",
                (tenant_id, plugin_id, expected_revision + 1, json.dumps(config, ensure_ascii=False), now_iso(),
                 expected_revision, tenant_id, plugin_id, expected_revision, expected_revision))
            self._conn.commit()
            return cursor.rowcount == 1

    def delete_if_revision(self, tenant_id: str, plugin_id: str, expected_revision: int) -> bool:
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("invalid_settings_revision")
        with self.lock:
            self._require_open()
            cursor = _db_exec(self._conn,
                "DELETE FROM plugin_settings WHERE tenant_id=? AND plugin_id=? AND revision=?",
                (tenant_id, plugin_id, expected_revision))
            self._conn.commit()
            return cursor.rowcount == 1


def _settings_declaration(plugin_id, manifest_for=None):
    """Read public shipped metadata; no plugin imports or runtime/model calls.

    Tenant method settings are distinct from resource config_schema (which may
    contain technical values and credential placeholders).
    """
    if manifest_for is not None:
        manifest = manifest_for(plugin_id)
        if manifest is None:
            return None
        meta = manifest.metadata
    else:
        from .hosting import get_host, plugin_code_dir
        try:
            host = get_host()
        except RuntimeError:
            host = None
        if host is not None and hasattr(host, 'manifests'):
            with getattr(host, '_guard', nullcontext()):
                manifest = host.manifests.get(plugin_id)
                if manifest is None:
                    return None
                instance = getattr(host, 'instances', {}).get(plugin_id)
                if instance is not None:
                    loaded = getattr(getattr(instance, 'context', None), 'manifest', None)
                    loaded = loaded or getattr(host, '_factory_manifests', {}).get(plugin_id)
                    if loaded is None:
                        raise ValueError('loaded_manifest_unavailable')
                    manifest = loaded
                meta = manifest.metadata
        else:
            directory = plugin_code_dir(plugin_id)
            if directory is None:
                return None
            meta = json.loads((directory / 'plugin.json').read_text(encoding='utf-8'))
    methods = meta.get('hosting', {}).get('methods', {})
    settings = methods.get('settings', {})
    if settings.get('service') != 'platform.plugin.settings.v1':
        from dsh_plugin_runtime.governance import internal_ai_catalog
        ai_uses=internal_ai_catalog(meta)
        if ai_uses is None:return None
    declaration = meta.get('hosting', {}).get('tenant_settings')
    if declaration is None:
        declaration = {'schema': meta.get('config_schema')}
    _validate_tenant_schema(declaration)
    from dsh_plugin_runtime.configuration_projections import parse_configuration_projections
    projected = {'configuration_projection_metadata': meta} if parse_configuration_projections(meta) else {}
    return {**declaration, 'methods': methods, **projected}


def _validate_tenant_schema(declaration):
    from .service_providers.configuration import is_nonsecret_configuration_field
    if (not isinstance(declaration, dict) or not isinstance(declaration.get('schema'), dict)
            or any(not is_nonsecret_configuration_field(key, spec)
                   for key, spec in declaration['schema'].items())):
        raise ValueError('invalid_tenant_settings_declaration')


def _checked_field(schema, key, value):
    from dsh_plugin_runtime.configuration import validate_configuration, ConfigValidationError
    spec = schema.get(key)
    if spec is None:
        raise ConfigValidationError('unknown_config_field')
    coercion = spec.get('legacy_coercion')
    if coercion == 'bounded_integer':
        try:
            value = max(spec['minimum'], min(spec['maximum'], int(value)))
        except (TypeError, ValueError, OverflowError):
            raise ConfigValidationError('invalid_config_type') from None
    elif coercion == 'trimmed_string':
        if not isinstance(value, str) or len(value) > spec['maxLength']:
            raise ConfigValidationError('invalid_config_type')
        value = value.strip()
    checked = validate_configuration(schema, {key: value})[key]
    if isinstance(checked, str) and len(checked) > spec.get('maxLength', 12000):
        raise ConfigValidationError('config_too_long')
    return checked


def _merge_declared(declaration, stored):
    from dsh_plugin_runtime.configuration import ConfigValidationError
    schema = declaration['schema']
    merged = {key: _checked_field(schema, key, spec['default'])
              for key, spec in schema.items() if 'default' in spec}
    options = declaration.get('compatibility', {})
    methods = declaration.get('methods', {})
    method_keys = [item['enabled_key'] for item in methods.get('items', []) if item.get('enabled_key')]
    alias = options.get('legacy_enabled_alias')
    if alias and isinstance(stored, dict) and not any(key in stored for key in method_keys):
        merged[alias] = stored.get(methods.get('settings', {}).get('enabled_key')) is True
    if stored is not None:
        if not isinstance(stored, dict):
            raise ConfigValidationError('invalid_config_object')
        for key, value in stored.items():
            try:
                merged[key] = _checked_field(schema, key, value)
            except ConfigValidationError:
                if not options.get('normalize_stored'):
                    raise
    return merged


def merge_settings(plugin_id: str, stored: dict | None) -> dict:
    """Compatibility public helper; field ownership remains in plugin metadata."""
    declaration = _settings_declaration(plugin_id)
    return _merge_declared(declaration, stored) if declaration is not None else {}


class PluginSettingsService:
    """Generic tenant CRUD and revision control; semantics belong to manifests."""
    def __init__(self, store: PluginSettingsStore, schema_provider=None, *, manifest_for=None, owns_store=False, configuration_validator=None):
        self.store = store
        self.schema_provider = schema_provider
        self.manifest_for = manifest_for
        self.configuration_validator = configuration_validator
        self._owns_store = owns_store
        self._closed = False

    def close(self):
        with self.store.lock:
            self._closed = True
            if self._owns_store:
                self.store.close()

    def _require_open(self):
        if self._closed:
            raise RuntimeError('plugin_settings_closed')

    def _declaration(self, plugin_id):
        self._require_open()
        if self.schema_provider is not None:
            schema = self.schema_provider(plugin_id)
            if schema is None:
                return None
            declaration = {**(_settings_declaration(plugin_id, self.manifest_for) or {}), 'schema': schema}
            _validate_tenant_schema(declaration)
            return declaration
        return _settings_declaration(plugin_id, self.manifest_for)

    def _schema(self, plugin_id):
        declaration = self._declaration(plugin_id)
        return declaration['schema'] if declaration is not None else None

    def _merge(self, plugin_id, stored):
        declaration = self._declaration(plugin_id)
        return _merge_declared(declaration, stored) if declaration is not None else {}

    def get(self, plugin_id: str, principal) -> dict:
        tenant_id = getattr(principal, 'tenant_id', '') or ''
        return self.get_for_tenant(plugin_id, tenant_id)

    def get_for_tenant(self, plugin_id: str, tenant_id: str) -> dict:
        with self.store.lock:
            self._require_open()
            return self._merge(plugin_id, self.store.get(tenant_id, plugin_id))

    def get_state(self, plugin_id: str, tenant_id: str) -> dict | None:
        with self.store.lock:
            self._require_open()
            declaration = self._declaration(plugin_id)
            if declaration is None:
                return None
            row = self.store.get_row(tenant_id, plugin_id)
            stored = _row_config(row)
            return {'plugin_id': plugin_id, 'tenant_id': tenant_id,
                    'config': _merge_declared(declaration, stored),
                    'revision': int(row['revision']) if row is not None else 0,
                    'configured': stored is not None}

    def update_for_tenant(self, plugin_id: str, tenant_id: str, patch: dict,
                          expected_revision: int | None) -> dict:
        with self.store.lock:
            self._require_open()
            return self._update_for_tenant(plugin_id, tenant_id, patch, expected_revision)

    def restore_unconfigured(self, plugin_id: str, tenant_id: str, expected_revision: int) -> bool:
        with self.store.lock:
            self._require_open()
            return self.store.delete_if_revision(tenant_id, plugin_id, expected_revision)

    def _update_for_tenant(self, plugin_id, tenant_id, patch, expected_revision):
        from dsh_plugin_runtime.configuration import ConfigValidationError
        declaration = self._declaration(plugin_id)
        if declaration is None:
            return {'ok': False, 'error': 'unknown_plugin', 'status': 404}
        if not isinstance(patch, dict):
            return {'ok': False, 'error': 'invalid_patch', 'status': 400}
        schema = declaration['schema']
        options = declaration.get('compatibility', {})
        checked = {}
        for key, value in patch.items():
            try:
                checked[key] = _checked_field(schema, key, value)
            except ConfigValidationError:
                if not options.get('ignore_invalid_patch'):
                    return {'ok': False, 'error': 'invalid_config', 'status': 400}
        revision = self.store.get_revision(tenant_id, plugin_id)
        if not (expected_revision is None and options.get('optional_revision')):
            if type(expected_revision) is not int or expected_revision != revision:
                return {'ok': False, 'error': 'revision_conflict', 'status': 409,
                        'current_revision': revision}
        current = self.store.get(tenant_id, plugin_id) or {}
        merged = _merge_declared(declaration, current)
        methods = declaration.get('methods', {})
        settings = methods.get('settings', {})
        alias = options.get('legacy_enabled_alias')
        method_keys = [item['enabled_key'] for item in methods.get('items', []) if item.get('enabled_key')]
        enabled_key = settings.get('enabled_key')
        if alias and enabled_key in checked and not any(key in current or key in patch for key in method_keys):
            merged[alias] = checked[enabled_key] is True
        merged.update(checked)
        default_key = settings.get('default_key')
        if default_key:
            selected = next((item for item in methods.get('items', [])
                             if item['id'] == merged.get(default_key)), None)
            if selected is None or selected.get('enabled_key') and merged.get(selected['enabled_key']) is not True:
                return {'ok': False, 'error': 'default_method_disabled', 'status': 400}
        if 'configuration_projection_metadata' in declaration:
            if self.configuration_validator is None:
                return {'ok': False, 'error': 'configuration_policy_unavailable', 'status': 503}
            from .configuration_policy import ConfigurationPolicyError, ConfigurationPolicyUnavailable
            try:
                self.configuration_validator(declaration['configuration_projection_metadata'], merged)
            except ConfigurationPolicyError:
                return {'ok': False, 'error': 'configuration_policy_invalid', 'status': 400}
            except ConfigurationPolicyUnavailable:
                return {'ok': False, 'error': 'configuration_policy_unavailable', 'status': 503}
        if 'configuration_projection_metadata' in declaration:
            if not self.store.upsert_if_revision(tenant_id, plugin_id, merged, revision):
                return {'ok': False, 'error': 'revision_conflict', 'status': 409,
                        'current_revision': self.store.get_revision(tenant_id, plugin_id)}
        else:
            self.store.upsert(tenant_id, plugin_id, merged, revision + 1)
        return {'ok': True, 'config': merged, 'revision': revision + 1}
