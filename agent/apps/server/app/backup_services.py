"""Thin platform identity and key supply; backup business stays in the plugin."""
import os
from dsh_plugin_runtime.adapters import principal_from_account
from dsh_plugin_runtime.backup import BlockCipher, BackupRegistry, BackupIdentityProvider
from .platform_paths import workspace_root

class BackupCrypto(BlockCipher):
    def __init__(self, load_key=None):
        self.load_key = load_key or self.platform_key
        self._closed=False
    @staticmethod
    def platform_key(create):
        from .secrets_store import _key_path, _load_or_create_key
        raw = os.environ.get('DSH_CREDENTIAL_KEY', '').strip()
        if raw:
            try:
                value = bytes.fromhex(raw)
            except ValueError:
                raise ValueError('backup_key_invalid') from None
            if len(value) != 32:
                raise ValueError('backup_key_invalid')
            return value
        if not create and not os.environ.get('DSH_CREDENTIAL_KEY', '').strip() and not _key_path().is_file():
            raise ValueError('backup_key_missing')
        return _load_or_create_key()
    def encrypt(self, raw, binding):
        if self._closed:raise ValueError('backup_key_missing')
        return BlockCipher(self.load_key(True)).encrypt(raw, binding)
    def decrypt(self, raw, binding):
        if self._closed:raise ValueError('backup_key_missing')
        return BlockCipher(self.load_key(False)).decrypt(raw, binding)

    def encrypt_file(self, source, destination, binding, *, check):
        if self._closed:raise ValueError('backup_key_missing')
        return BlockCipher(self.load_key(True)).encrypt_file(source,destination,binding,check=check)
    def decrypt_file(self, source, destination, binding, *, check):
        if self._closed:raise ValueError('backup_key_missing')
        return BlockCipher(self.load_key(False)).decrypt_file(source,destination,binding,check=check)

    def close(self):self._closed=True

class BackupIdentity(BackupIdentityProvider):
    def __init__(self, lookup=None):
        self.lookup = lookup
        self._closed=False
    def __call__(self, tenant, account):
        if self._closed:return None
        if self.lookup:
            value = self.lookup(account)
        else:
            from .auth import account_context
            value = account_context(account)
        if not value or value.get('tenant_id') != tenant or value.get('account_id') != account:
            return None
        return principal_from_account(value)

    def close(self):self._closed=True


def _load_backup_plan(meta):
    """Read an approved finite data resource; no plugin Python runs in the host."""
    import json
    import re
    import stat
    from dataclasses import fields
    from pathlib import  PurePosixPath
    from dsh_plugin_runtime.backup_records import FinitePlan, LinkedTable, AttachmentRef
    from .service_providers.backup import check_scope

    declaration = (meta.get('hosting') or {}).get('backup_plan')
    if declaration is None:
        raise ValueError('backup_process_contract_required')
    try:
        if (not isinstance(declaration, dict) or set(declaration) != {'schema_version', 'resource'}
                or type(declaration['schema_version']) is not int or declaration['schema_version'] != 1):
            raise ValueError()
        relative = declaration['resource']
        if not isinstance(relative, str) or not relative or '\\' in relative:
            raise ValueError()
        parts = PurePosixPath(relative)
        if parts.is_absolute() or '..' in parts.parts or str(parts) != relative:
            raise ValueError()
        directory = meta['dir']
        if not isinstance(directory, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', directory):
            raise ValueError()
        root = workspace_root() / 'plugins' / directory
        path = root / relative
        if any(item.is_symlink() for item in (path, *path.parents) if item == root or root in item.parents):
            raise ValueError()
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > 16384:
                raise ValueError()
            raw = stream.read(16385)
            after = os.fstat(stream.fileno())
            if len(raw) > 16384 or (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
                raise ValueError()
        payload = json.loads(raw)
        if (not isinstance(payload, dict) or set(payload) != {'schema_version', 'plan'}
                or type(payload['schema_version']) is not int or payload['schema_version'] != 1):
            raise ValueError()
        value = payload['plan']
        if not isinstance(value, dict) or set(value) != {f.name for f in fields(FinitePlan)}:
            raise ValueError()
        for key, item in value.items():
            if key not in {'linked', 'attachments'} and (not isinstance(item, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', item)):
                raise ValueError()
        for key, cls in (('linked', LinkedTable), ('attachments', AttachmentRef)):
            items = value[key]
            if not isinstance(items, list) or len(items) > 64:
                raise ValueError()
            for item in items:
                if (not isinstance(item, dict) or set(item) != {f.name for f in fields(cls)}
                        or any(not isinstance(v, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', v) for v in item.values())):
                    raise ValueError()
            value[key] = tuple(cls(**item) for item in items)
        plan = FinitePlan(**value)
    except (KeyError, TypeError, ValueError, OSError):
        raise ValueError('backup_plan_invalid') from None
    check_scope(meta.get('plugin_type') or meta.get('id'), plan)
    return plan


def _discover_backup_providers(approved_manifests=None):
    import re
    from collections.abc import Mapping
    from dsh_plugin_runtime.host import Manifest
    if approved_manifests is None:
        return [], []
    if not isinstance(approved_manifests, Mapping):
        raise ValueError('approved_manifest_mapping_required')
    root = workspace_root() / 'plugins'
    declarations = []
    for plugin_id, manifest in approved_manifests.items():
        if not isinstance(manifest, Manifest) or plugin_id != manifest.plugin_id or manifest.plugin_dir.is_symlink():
            raise ValueError('approved_manifest_identity_required')
        if manifest.plugin_dir.parent != root:
            # Market consumers share this catalog but supply no backup plan.
            managed = root.parent / '.dsh-market-imports'
            provides = manifest.metadata.get('hosting', {}).get('public_interfaces', {}).get('provides', [])
            if (manifest.plugin_dir.parent == managed and not managed.is_symlink()
                    and re.fullmatch(re.escape(plugin_id) + r'-[0-9a-f]{64}', manifest.plugin_dir.name)
                    and 'backup.v1' not in provides):
                continue
            raise ValueError('approved_manifest_identity_required')
        declarations.append(dict(manifest.metadata, dir=manifest.plugin_dir.name))
    providers, missing = [], []
    for meta in declarations:
        provides = ((meta.get('hosting') or {}).get('public_interfaces') or {}).get('provides') or []
        if 'backup.v1' not in provides:
            continue
        plugin_id = meta.get('plugin_type') or meta.get('id')
        if not plugin_id or not meta.get('dir'):
            missing.append({'plugin_id': plugin_id or '(unknown)', 'reason': 'missing_plugin_identity'})
            continue
        try:
            _load_backup_plan(meta)
        except ValueError as exc:
            code = str(exc)
            allowed = {'backup_process_contract_required', 'backup_plan_invalid', 'scope_not_registered', 'scope_consumer_mismatch', 'plan_digest_mismatch'}
            missing.append({'plugin_id': plugin_id, 'reason': code if code in allowed else 'backup_plan_invalid'})
            continue
        # Revalidate current approved data at binding; never cache a Python module.
        providers.append((plugin_id, lambda context, declaration=meta: _load_backup_plan(declaration)))
    return providers, missing


def backup_host_services(db_path=None, plugin_enabled=None, *, approved_manifests=None):
    registry = BackupRegistry()
    if db_path is not None:
        from .core_backup import create_core_provider
        from pathlib import Path
        from .service_providers.backup import bind_scope_storage
        registry.register_core(create_core_provider(db_path))
    # Only approved finite data declarations participate in the current chain.
    providers, missing = _discover_backup_providers(approved_manifests)
    for plugin_id, factory in providers:
        binding=bind_scope_storage(plugin_id,db_path,Path(db_path).parent/'files') if db_path is not None else None
        registry.register_factory(plugin_id,_wrap_finite_plan(plugin_id,factory,db_path,binding=binding))
    return {'backup_registry': registry, 'backup_cipher': BackupCrypto(), 'backup_identity': BackupIdentity(),
            'provider_discovery_missing': missing}


def _wrap_finite_plan(plugin_id, factory, db_path, *, binding=None):
    """平台适配器：插件只返回有限计划，这里绑定原存储并交给平台 RecordBackupService。"""
    from pathlib import Path
    from dsh_plugin_runtime.backup_records import FinitePlan
    from .service_providers.backup import RecordBackupService, check_scope

    def wrapped(context):
        result = factory(context)
        if not isinstance(result, FinitePlan):
            return result
        checked=check_scope(plugin_id,result)
        selected=binding or checked
        if selected.consumer!=plugin_id or selected.digest!=checked.digest:raise ValueError('plan_digest_mismatch')
        db=selected.db_path or db_path
        if not db:
            raise ValueError('backup_storage_unavailable')
        file_root = selected.file_root or (Path(db).parent / 'files')
        return RecordBackupService(plugin_id, db, file_root, result,
                                   name=selected.name, scope_id=selected.scope_id)

    return wrapped
