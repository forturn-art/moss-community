"""Administrator-only upload and installation into the existing Cordis catalog."""
from contextlib import closing, contextmanager
from ipaddress import IPv4Address, IPv4Network
import json
import logging
import os
from pathlib import Path
import platform
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool
from packaging.version import Version

from dsh_plugin_runtime.adapters import principal_from_account
from dsh_plugin_runtime.cordis_governance_client import CordisControlError
from dsh_plugin_runtime import __version__ as runtime_version
from dsh_plugin_sdk import __version__ as sdk_version

from .market_package import InstallError, MAX_ARCHIVE, PLUGIN_ID, TrustedMarket, digest, inspect_package
from ..business_contract import contract, difference
from ..business_policy import BusinessPolicy, PolicyError, market_issuer
from ..version import __version__ as aap_version

PREFIX = '/api/v1/plugin-governance/cordis/market-packages'
TTL = 10 * 60
log = logging.getLogger(__name__)


def _private_directory(path):
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise InstallError('market_install_storage', 503)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if not path.is_dir() or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise InstallError('market_install_storage', 503)
    return path


def _publish_source(root, manifest, artifact_sha, files):
    root = _private_directory(root)
    dest = root / (manifest['plugin_type'] + '-' + artifact_sha)
    if dest.exists() or dest.is_symlink():
        if dest.is_symlink() or not dest.is_dir():
            raise InstallError('market_install_conflict', 409)
        paths = list(dest.rglob('*'))
        if (any(p.is_symlink() or not (p.is_file() or p.is_dir()) for p in paths)
                or {p.relative_to(dest).as_posix() for p in paths if p.is_file()} != set(files)
                or any((dest / name).stat().st_size != len(raw) or (dest / name).read_bytes() != raw
                       for name, raw in files.items())):
            raise InstallError('market_install_conflict', 409)
        return
    staged = Path(tempfile.mkdtemp(prefix='.incoming-', dir=root))
    try:
        for name, raw in files.items():
            path = staged / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open('xb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            path.chmod(0o400)
        staged.rename(dest)
    finally:
        if staged.exists():
            shutil.rmtree(staged)


class MarketPackageInstaller:
    def __init__(self, runtime, market, *, policy=None, reviewed=(), transfers=None):
        self.runtime = runtime
        self.reviewed = frozenset(reviewed)
        self.transfers = transfers or {}
        self.market = market
        self.directory = runtime.market_catalog_root.parent
        self.policy = policy or BusinessPolicy(self.directory / 'business-policy.sqlite3')
        self.lock = threading.Lock()

    @contextmanager
    def database(self):
        path = _private_directory(self.directory) / 'installs.sqlite3'
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            os.close(fd)
            if path.stat().st_mode & 0o077:
                raise InstallError('market_install_storage', 503)
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.row_factory = sqlite3.Row
                connection.execute('''CREATE TABLE IF NOT EXISTS candidate (
                    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, account TEXT NOT NULL,
                    expires INTEGER NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL,
                    raw BLOB
                )''')
                yield connection
        except (OSError, sqlite3.Error):
            raise InstallError('market_install_storage', 503) from None

    @staticmethod
    def inspect(raw):
        return inspect_package(raw, runtime_version, sdk_version, platform.python_version())

    def _transfer_pin(self, plugin, release_id, artifact, prior):
        pin = self.transfers.get(plugin)
        if (isinstance(pin, dict) and artifact in self.reviewed
                and pin.get('release_id') == release_id and pin.get('sha256') == artifact
                and prior and pin.get('from_version') == prior.version
                and isinstance(pin.get('from_fixed_sha256'), str) and len(pin['from_fixed_sha256']) == 64):
            return pin['from_fixed_sha256']
        return None

    def _trial_pin(self, plugin, release_id, artifact, principal):
        prior = self.runtime.host.manifests.get(plugin)
        pin = self.transfers.get(plugin)
        if (self._transfer_pin(plugin, release_id, artifact, prior) and pin.get('trial_tenant') == principal.tenant_id
                and prior.plugin_dir.parent != self.runtime.market_import_root):
            return pin
        return None

    def install_states(self, plugin_ids, principal):
        catalog = self.runtime.catalog_sha256
        if self.runtime.phase != 'running' or not catalog:
            raise InstallError('market_install_unavailable', 503)
        snapshot = self.runtime.governance.snapshot(principal)
        if snapshot['observation']['status'] != 'fresh' or self.runtime.catalog_sha256 != catalog:
            raise InstallError('market_install_unavailable', 503)
        nodes = {node['registration_id']: node for node in snapshot['nodes']
                 if node.get('registration_id') in plugin_ids and not node.get('retired')}
        loaded = self.runtime.host.manifests
        states = {}
        for plugin in plugin_ids:
            manifest = loaded.get(plugin)
            node = nodes.get(plugin, {})
            pin = self.transfers.get(plugin, {})
            if isinstance(pin, dict) and pin.get('trial_tenant') not in (None, principal.tenant_id):
                continue
            if manifest is None:
                states[plugin] = None
                continue
            managed = manifest.plugin_dir.parent == self.runtime.market_import_root
            state = {'version': manifest.version, 'enabled': node.get('effective_enabled') is True,
                     'source': 'market' if managed else 'builtin'}
            if managed:
                state['sha256'] = manifest.plugin_dir.name.removeprefix(plugin + '-')
            else:
                if isinstance(pin, dict) and self._transfer_pin(plugin, pin.get('release_id'), pin.get('sha256'), manifest):
                    state['transfer'] = {'release_id': pin['release_id'], 'sha256': pin['sha256']}
            states[plugin] = state
        return states

    def _upgrade(self, manifest, approval, *, online_artifact=None):
        plugin = manifest['plugin_type']
        prior = self.runtime.host.manifests.get(plugin)
        candidate = contract(manifest)
        issuer = market_issuer(approval)
        if candidate and not issuer:
            raise InstallError('market_issuer_unverified', 409)
        if prior is None:
            return {'operation': 'install', 'previous_sha256': None, 'permission_diff': difference(None, candidate)}
        # Built-in registrations and unbound historical imports cannot be replaced by an uploaded archive.
        if prior.plugin_dir.parent != self.runtime.market_import_root:
            pin = self._transfer_pin(plugin, approval['release_id'], online_artifact, prior)
            if pin:
                binding = self.policy.installed(plugin)
                if candidate or binding and (binding['artifact'] or binding['pending']):
                    raise InstallError('market_upgrade_review_required', 409)
                old = {k: v for k, v in prior.metadata.items() if k != 'version'}
                if old != {k: v for k, v in manifest.items() if k != 'version'}:
                    raise InstallError('market_upgrade_review_required', 409)
                return {'operation': 'transfer', 'from_version': prior.version, 'from_fixed_sha256': pin,
                        'previous_sha256': None, 'permission_diff': difference(contract(prior.metadata), candidate)}
            raise InstallError('market_plugin_exists', 409)
        previous_sha = prior.plugin_dir.name.removeprefix(plugin + '-')
        binding = self.policy.installed(plugin)
        if (not binding or binding['pending'] or binding['artifact'] != previous_sha
                or not issuer or binding['issuer'] != issuer):
            raise InstallError('market_issuer_unverified', 409)
        if manifest['version'] == prior.version:
            raise InstallError('market_plugin_exists', 409)
        previous = contract(prior.metadata)
        if not previous or not candidate:
            raise InstallError('market_upgrade_unverified', 409)
        diff = difference(previous, candidate)
        downgrade = Version(manifest['version']) < Version(prior.version)
        return {'operation': 'rollback' if downgrade else 'upgrade', 'from_version': prior.version,
                'previous_sha256': previous_sha, 'permission_diff': diff,
                'blocked': bool(diff['changed'] or diff['service_changed'])}

    def _close_policy(self, detail, identifier, *, adopted):
        if adopted:
            actions = {k: {'digest': v} for k, v in detail.get('business_digests', {}).items()}
            spec = {'id': detail['business_service'], 'actions': actions} if detail.get('business_service') else None
            self.policy.finish_release(detail['plugin_id'], identifier, detail['sha256'], market_issuer(detail), spec)
        elif detail.get('operation') != 'transfer':
            self.policy.finish_release(detail['plugin_id'], identifier)

    def prepare_release(self, plugin, release_id, expected_sha, principal):
        if (not PLUGIN_ID.fullmatch(plugin) or release_id < 1 or len(expected_sha) != 64
                or any(ch not in '0123456789abcdef' for ch in expected_sha)):
            raise InstallError('market_release_unapproved', 400)
        context = self._customer_context(principal)
        row = self.market._item(f'/api/v1/items/{plugin}?version={release_id}', **context)
        if (row.get('id') != release_id or row.get('item_id') != plugin or row.get('sha256') != expected_sha
                or row.get('kind') != 'plugin' or row.get('state') != 'published' or not row.get('download_available')):
            raise InstallError('market_release_unapproved', 409)
        prior = self.runtime.host.manifests.get(plugin)
        if prior and prior.plugin_dir == self.runtime.market_import_root / (plugin + '-' + expected_sha):
            return {'state': 'present', 'plugin_id': plugin, 'name': row['content']['name'], 'version': prior.version}
        if row.get('customer_exclusive') and not self._trial_pin(plugin, release_id, expected_sha, principal):
            raise InstallError('market_release_unapproved', 409)
        if (prior and prior.plugin_dir.parent != self.runtime.market_import_root
                and not self._transfer_pin(plugin, release_id, expected_sha, prior)):
            return {'state': 'host_managed', 'plugin_id': plugin, 'name': row['content']['name'],
                    'version': prior.version, 'requested_version': row['version']}
        raw, headers = self.market._get(f'/api/v1/versions/{release_id}/download', MAX_ARCHIVE, **context)
        if digest(raw) != expected_sha or headers.get('X-Artifact-SHA256') != expected_sha:
            raise InstallError('market_release_unapproved', 409)
        return self.prepare(raw, principal, selected=(plugin, release_id))

    def _customer_context(self, principal):
        return {'tenant': principal.tenant_id} if getattr(self.market, 'customer_proof', None) else {}

    def _inspect_source(self, raw, online, *, trial=None):
        if online and digest(raw) in self.reviewed:
            return inspect_package(raw, runtime_version, sdk_version, platform.python_version(),
                                   reviewed=True, equivalent_trial=trial)
        return self.inspect(raw)

    def _check_trial(self, manifest, files, pin, approval):
        if not approval.get('customer_exclusive'):
            if pin:
                raise InstallError('market_release_unapproved', 409)
            return
        if not pin:
            raise InstallError('market_release_unapproved', 409)
        fixed = self.runtime._catalog_fixed_input(manifest['plugin_type'])['fixed']
        # The wheel recipe and its documentation can be repacked. All code,
        # UI and carried assets must match the active fixed package exactly.
        def runtime_file(name):
            return (name.startswith(('src/', 'dist/')) and '.egg-info/' not in name)
        previous = {name: value for name, value in fixed['files'].items() if runtime_file(name)}
        incoming = {name: digest(raw) for name, raw in files.items() if runtime_file(name)}
        if (fixed['digest'] != pin['from_fixed_sha256'] or not previous or previous != incoming
                or any(name not in incoming and name not in {'plugin.json', 'pyproject.toml', 'DESIGN.md', 'THIRD-PARTY-NOTICES.txt'}
                       for name in files)):
            raise InstallError('market_upgrade_review_required', 409)

    def prepare(self, raw, principal, *, selected=None):
        trial = self._trial_pin(*selected, digest(raw), principal) if selected else None
        manifest, files = self._inspect_source(raw, selected is not None, trial=trial)
        if selected and manifest['plugin_type'] != selected[0]:
            raise InstallError('market_release_unapproved', 409)
        artifact_sha = digest(raw)
        plugin = manifest['plugin_type']
        current = self.runtime.catalog_sha256
        if not current or self.runtime.phase != 'running':
            raise InstallError('market_install_unavailable', 503)
        approval = (self.market.verify(manifest, artifact_sha, len(raw), aap_version, selected[1], online=True,
                                       **self._customer_context(principal))
                    if selected else self.market.verify(manifest, artifact_sha, len(raw), aap_version))
        self._check_trial(manifest, files, trial, approval)
        _private_directory(self.directory)
        upgrade = self._upgrade(manifest, approval, online_artifact=artifact_sha if selected else None)
        if upgrade['operation'] == 'rollback' and self.policy.artifact_issuer(plugin, artifact_sha) != market_issuer(approval):
            raise InstallError('market_rollback_unverified', 409)
        spec = contract(manifest)
        snapshot = self.runtime.governance.snapshot(principal)
        if not snapshot.get('runtime_id') or snapshot['observation']['status'] != 'fresh':
            raise InstallError('market_install_unavailable', 503)
        identifier = uuid.uuid4().hex
        expires = int(time.time()) + TTL
        detail = {'plugin_id': plugin, 'version': manifest['version'], 'name': manifest['name'],
                  'sha256': artifact_sha, 'size': len(raw), 'catalog_sha256': current,
                  'runtime_id': snapshot['runtime_id'], 'config_revision': snapshot['config_revision'],
                  'online': selected is not None, 'enabled_on_install': False, **approval, **upgrade,
                  'business_service': spec['id'] if spec else None,
                  'business_digests': {a: v['digest'] for a, v in spec['actions'].items()} if spec else {}}
        if upgrade['operation'] == 'transfer':
            node = next((n for n in snapshot['nodes'] if n['registration_id'] == plugin), None)
            if not node or node.get('retired'):
                raise InstallError('market_install_stale', 409)
            detail['enabled_on_install'] = bool(node['desired_enabled'])
        with self.database() as db:
            now = int(time.time())
            db.execute("UPDATE candidate SET state='expired',raw=NULL WHERE state='checked' AND expires<=?", (now,))
            db.execute("DELETE FROM candidate WHERE state IN ('expired','failed') AND expires<?", (now-86400,))
            if db.execute("SELECT count(*) FROM candidate WHERE state='checked'").fetchone()[0] >= 8:
                raise InstallError('market_install_capacity', 429)
            db.execute('INSERT INTO candidate VALUES (?, ?, ?, ?, ?, ?, ?)',
                       (identifier, principal.tenant_id, principal.account_id, expires, 'checked', json.dumps(detail), raw))
        return {'id': identifier, 'state': 'checked', 'expires_at': expires, **detail}

    @staticmethod
    def _find(db, identifier, principal, *, include_raw=False):
        fields = 'id,state,detail,expires' + (',raw' if include_raw else '')
        row = db.execute('SELECT ' + fields + ' FROM candidate WHERE id=? AND tenant=? AND account=?',
                         (identifier, principal.tenant_id, principal.account_id)).fetchone()
        if row is None:
            raise InstallError('market_install_not_found', 404)
        return row

    def _set(self, identifier, state, detail, *, clear=True):
        with self.database() as db:
            db.execute('UPDATE candidate SET state=?,detail=?' + (',raw=NULL' if clear else '') + ' WHERE id=?',
                       (state, json.dumps(detail), identifier))

    def status(self, identifier, principal):
        with self.database() as db:
            row = self._find(db, identifier, principal)
        state, detail = row['state'], json.loads(row['detail'])
        if state == 'checked' and row['expires'] <= time.time():
            state = 'expired'
        if state == 'restoring' and not self.lock.locked():
            if (self.runtime.phase == 'running' and self.runtime.catalog_sha256 == detail.get('restore_catalog_sha256')):
                self._restored(detail, identifier)
                state = 'restored'
        if state in {'installing', 'unknown'}:
            same_catalog = detail.get('target_catalog_sha256') == self.runtime.catalog_sha256
            manifest = self.runtime.host.manifests.get(detail['plugin_id'])
            path = self.runtime.market_import_root / (detail['plugin_id'] + '-' + detail['sha256'])
            if (self.runtime.phase == 'running' and same_catalog and manifest and manifest.plugin_dir == path
                    and manifest.version == detail['version']):
                if detail.get('operation') != 'transfer':
                    self._close_policy(detail, identifier, adopted=True)
                state = 'installed'
                detail.update(receipt='catalog_readback')
                detail.pop('error', None)
                self._set(identifier, state, detail)
            elif state == 'installing' and not self.lock.locked():
                state = 'unknown'
        return {'id': identifier, 'state': state, 'expires_at': row['expires'], **detail}

    def _restored(self, detail, identifier):
        if detail.get('transfer_status') == 'accepted':
            self.policy.restore_builtin_release(detail['plugin_id'], detail['sha256'], market_issuer(detail))
        detail.update(transfer_status='restored', receipt='builtin_restored')
        self._set(identifier, 'restored', detail)

    def resolve_transfer(self, identifier, principal, *, restore):
        # Serialize administrator decisions with normal installs. Read the ticket
        # under its original tenant/account before touching the catalog or policy.
        self.status(identifier, principal)
        with self.lock:
            with self.database() as db:
                row = self._find(db, identifier, principal)
            detail = json.loads(row['detail'])
            if detail.get('operation') != 'transfer':
                raise InstallError('market_install_conflict', 409)
            if row['state'] == 'restored' and restore or detail.get('transfer_status') == 'accepted' and not restore:
                return {'state': row['state'], **detail}
            if row['state'] != 'installed' or detail.get('transfer_status') not in {'trial', 'accepted'}:
                raise InstallError('market_install_conflict', 409)
            plugin = detail['plugin_id']
            current = self.runtime.host.manifests.get(plugin)
            directory = self.runtime.market_import_root / (plugin + '-' + detail['sha256'])
            if self.runtime.phase != 'running' or not current or current.plugin_dir != directory:
                raise InstallError('market_install_stale', 409)
            binding = self.policy.installed(plugin)
            if binding and binding['artifact'] == detail['sha256'] and not binding['pending']:
                detail['transfer_status'] = 'accepted'
                if not restore:
                    self._set(identifier, 'installed', detail)
                    return {'state': 'installed', **detail}
                pin = self.transfers.get(plugin)
                if (not isinstance(pin, dict) or detail['sha256'] not in self.reviewed
                        or any(pin.get(field) != detail[field] for field in
                               ('release_id', 'sha256', 'from_version', 'from_fixed_sha256'))
                        or binding['issuer'] != market_issuer(detail) or binding['service']):
                    raise InstallError('market_install_conflict', 409)
            elif detail.get('transfer_status') == 'accepted' or binding and (binding['artifact'] or binding['pending']):
                raise InstallError('market_install_stale', 409)
            if not restore:
                if detail.get('customer_exclusive'):
                    raise InstallError('market_install_conflict', 409)
                self.policy.stage_release(plugin, None, identifier)
                self._close_policy(detail, identifier, adopted=True)
                detail['transfer_status'] = 'accepted'
                self._set(identifier, 'installed', detail)
                return {'state': 'installed', **detail}
            plan = self.runtime.preview_market_transfer(plugin, detail['sha256'], principal,
                expected_catalog_sha256=self.runtime.catalog_sha256, restore=detail['restore_key'])
            detail['restore_catalog_sha256'] = plan['new_catalog_sha256']
            self._set(identifier, 'restoring', detail)
            outcome = self.runtime.governance.catalog_apply({
                'preview_id': plan['preview_id'], 'expected_revision': plan['config_revision']}, principal)
            if outcome.get('application') == 'applied' and outcome.get('adopted') and outcome.get('persisted'):
                self._restored(detail, identifier)
                return {'state': 'restored', **detail}
            if outcome.get('application') == 'failed' and self.runtime.phase == 'running':
                self._set(identifier, 'installed', detail)
            raise InstallError('market_install_unknown', 409)

    def install(self, identifier, principal):
        if not self.lock.acquire(blocking=False):
            status = self.status(identifier, principal)
            if status['state'] in {'installing', 'installed', 'unknown'}:
                return status
            raise InstallError('market_install_busy', 409)
        try:
            return self._install(identifier, principal)
        finally:
            self.lock.release()

    def _install(self, identifier, principal):
        status = self.status(identifier, principal)
        if status['state'] in {'installed', 'unknown', 'installing'}:
            return {**status, 'state': 'unknown'} if status['state']=='installing' else status
        if status['state'] != 'checked':
            raise InstallError('market_install_expired' if status['state']=='expired' else 'market_install_new_check', 409)
        with self.database() as db:
            row = self._find(db, identifier, principal, include_raw=True)
        detail = json.loads(row['detail'])
        raw = row['raw']
        if not raw or digest(raw) != detail['sha256']:
            raise InstallError('market_install_conflict', 409)
        trial = self._trial_pin(detail['plugin_id'], detail['release_id'], detail['sha256'], principal)
        manifest, files = self._inspect_source(raw, detail.get('online', False), trial=trial)
        options = {'online': True, **self._customer_context(principal)} if detail.get('online') else {}
        approval = self.market.verify(manifest, detail['sha256'], len(raw), aap_version, detail['release_id'], **options)
        self._check_trial(manifest, files, trial, approval)
        if bool(approval.get('customer_exclusive')) != bool(detail.get('customer_exclusive')):
            raise InstallError('market_release_unapproved', 409)
        if market_issuer(approval) != market_issuer(detail):
            raise InstallError('market_issuer_unverified', 409)
        snapshot = self.runtime.governance.snapshot(principal)
        if row['expires'] <= time.time():
            raise InstallError('market_install_expired', 409)
        if (self.runtime.catalog_sha256 != detail['catalog_sha256']
                or snapshot['runtime_id'] != detail['runtime_id']
                or snapshot['config_revision'] != detail['config_revision']
                or snapshot['observation']['status'] != 'fresh'):
            raise InstallError('market_install_stale', 409)
        if detail.get('operation', 'install') != 'install' or detail['plugin_id'] in self.runtime.host.manifests:
            change = self._upgrade(manifest, approval, online_artifact=detail['sha256'] if options else None)
            if change.get('blocked'):
                raise InstallError('market_upgrade_review_required', 409)
            if any(detail.get(k) != change.get(k) for k in ('operation', 'previous_sha256', 'permission_diff', 'from_fixed_sha256')):
                raise InstallError('market_install_stale', 409)
        dispatched = False
        try:
            _publish_source(self.runtime.market_import_root, manifest, detail['sha256'], files)
            previous = detail.get('previous_sha256')
            if detail['operation'] == 'transfer':
                plan = self.runtime.preview_market_transfer(detail['plugin_id'], detail['sha256'], principal,
                    expected_catalog_sha256=detail['catalog_sha256'], expected_fixed=detail['from_fixed_sha256'])
                target = plan['new_catalog_sha256']
                detail.update(restore_key=plan['restore_key'], transfer_status='trial')
            else:
                options = {'replace_artifact': previous} if previous else {}
                target = self.runtime.write_market_catalog(detail['plugin_id'], detail['sha256'], detail['catalog_sha256'], **options)
                plan = self.runtime.governance.catalog_preview({
                    'target_catalog_sha256': target, 'expected_catalog_sha256': detail['catalog_sha256'],
                    'existing_package_source': 'changed_workspace' if previous else 'current_fixed',
                }, principal)
            if plan['changed'] != [detail['plugin_id']] or plan['config_revision'] != detail['config_revision']:
                raise InstallError('market_install_stale', 409)
            detail.update(target_catalog_sha256=target, preview_id=plan['preview_id'])
            self._set(identifier, 'installing', detail, clear=False)
            if detail['operation'] != 'transfer':
                self.policy.stage_release(detail['plugin_id'], detail.get('previous_sha256'), identifier)
            dispatched = True
            result = self.runtime.governance.catalog_apply({
                'preview_id': plan['preview_id'], 'expected_revision': plan['config_revision'],
            }, principal)
            if result.get('application') == 'applied' and result.get('adopted') is True and result.get('persisted') is True:
                if detail.get('operation') != 'transfer':
                    self._close_policy(detail, identifier, adopted=True)
                detail.update(receipt='cordis_applied', installed_revision=result['config_revision'])
                self._set(identifier, 'installed', detail)
            else:
                definitive = result.get('application') == 'failed' and self.runtime.phase == 'running'
                if definitive:
                    self._close_policy(detail, identifier, adopted=False)
                detail.update(error='market_install_failed' if definitive else 'market_install_unknown')
                self._set(identifier, 'failed' if definitive else 'unknown', detail)
        except InstallError:
            raise
        except Exception as exc:
            code = getattr(exc, 'code', str(exc) if isinstance(exc, ValueError) else '')
            trace = exc.__traceback__
            while trace is not None and trace.tb_next is not None:
                trace = trace.tb_next
            log.warning('market_install_flow_failed phase=%s type=%s location=%s:%s',
                        'apply' if dispatched else 'preview', type(exc).__name__,
                        Path(trace.tb_frame.f_code.co_filename).name if trace else None,
                        trace.tb_lineno if trace else None)
            stale = code in {'catalog_revision_conflict', 'configuration_revision_conflict', 'preview_missing_or_expired',
                             'runtime_changed_since_preview', 'reload_candidate_changed'}
            definitive = (not dispatched or stale and self.runtime.phase == 'running')
            if definitive and dispatched:
                self._close_policy(detail, identifier, adopted=False)
            detail.update(error='market_install_stale' if stale else 'market_install_failed' if definitive else 'market_install_unknown')
            self._set(identifier, 'failed' if definitive else 'unknown', detail)
        return self.status(identifier, principal)


def mount_market_package_install(app, runtime, get_current_account):
    origin = os.environ.get('DSH_MARKET_INSTALL_ORIGIN')
    reviewed = ()
    transfers = {}
    lan_origins = []
    try:
        source_file = runtime.market_catalog_root.parent / 'source.json'
        if source_file.exists():
            if source_file.is_symlink() or source_file.stat().st_uid != os.getuid() or source_file.stat().st_mode & 0o077:
                raise ValueError('invalid private source configuration')
            source = json.loads(source_file.read_text())
            origin = origin or source['origin']
            if origin == source['origin']:
                reviewed = source.get('reviewed_sha256', ())
                transfers = source.get('builtin_transfers', {})
                if not isinstance(transfers, dict):
                    raise ValueError('invalid transfer configuration')
                aliases = source.get('lan_browser_origins', [])
                if not isinstance(aliases, list) or len(aliases) > 8:
                    raise ValueError('invalid market browser origins')
                private_ranges = [IPv4Network(block) for block in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')]
                for alias in aliases:
                    parsed = urlsplit(alias)
                    ip = IPv4Address(parsed.hostname)
                    if (not parsed.port or alias != f'http://{ip}:{parsed.port}'
                            or not any(ip in network for network in private_ranges)):
                        raise ValueError('invalid market browser origin')
                    lan_origins.append(alias)
        def customer_proof(tenant, path):
            sign = getattr(app.state, 'market_customer_proof', None)
            return sign(origin, 'install', tenant=tenant, path=path) if callable(sign) else None

        market = TrustedMarket(origin, customer_proof=customer_proof) if origin else None
    except (OSError, ValueError, KeyError, TypeError):
        log.error('market_install_origin_invalid')
        market = None
    from ..store_base import DB_PATH
    installer = MarketPackageInstaller(runtime, market, policy=BusinessPolicy(DB_PATH), reviewed=reviewed, transfers=transfers) if market and runtime.catalog_sha256 else None

    def manager(account=Depends(get_current_account)):
        if 'platform:admin' not in (account.get('permissions') or []):
            raise HTTPException(403, '缺少插件治理权限')
        return principal_from_account(account)

    def available():
        if installer is None:
            raise HTTPException(503, 'market_install_unavailable')
        return installer

    async def run(function, *args, **kwargs):
        try:
            return await run_in_threadpool(function, *args, **kwargs)
        except (InstallError, PolicyError) as exc:
            raise HTTPException(exc.status, str(exc)) from None
        except CordisControlError as exc:
            raise HTTPException(503, exc.code) from None

    @app.get(PREFIX + '/states')
    async def install_states(plugins: str, response: Response, principal=Depends(manager)):
        ids = set(plugins.split(','))
        if len(plugins) > 4500 or len(ids) > 50 or any(not PLUGIN_ID.fullmatch(plugin) for plugin in ids):
            raise HTTPException(400, 'market_plugin_invalid')
        response.headers['Cache-Control'] = 'no-store'
        return await run(available().install_states, ids, principal)

    @app.get(PREFIX + '/state-bridge', include_in_schema=False)
    def state_bridge():
        if installer is None:
            raise HTTPException(503, 'market_install_unavailable')
        market_origin = installer.market.origin
        allowed_origins = [market_origin, *lan_origins]
        nonce = secrets.token_urlsafe(18)
        trusted_origins = json.dumps(allowed_origins).replace('<', '\\u003c')
        page = f'''<!doctype html><html lang="zh"><meta charset="utf-8"><title>插件装配状态</title>
<script nonce="{nonce}">
const trustedOrigins = new Set({trusted_origins});
addEventListener('message', async event => {{
  if (!trustedOrigins.has(event.origin) || event.source !== parent || event.data?.type !== 'market-install-state') return;
  const {{ id, plugins, customerScope }} = event.data;
  if (typeof id !== 'string') return;
  const send = (status, states) => parent.postMessage({{type:'market-install-state-result', id, status, states}}, event.origin);
  try {{
    const token = localStorage.getItem('dsh_token');
    if (!token) return send('sign_in');
    if (customerScope === 'browse' || customerScope === 'directory') {{
      const response = await fetch('/api/v1/identity/market-audience/' + customerScope, {{
        headers:{{Authorization:'Bearer ' + token}}, cache:'no-store'
      }});
      if (response.status === 401) return send('sign_in');
      if (response.status === 403) return send('forbidden');
      if (!response.ok) return send('unavailable');
      const payload = await response.json();
      return payload.proof ? send('ready', payload) : send('unavailable');
    }}
    if (!Array.isArray(plugins)) return;
    const query = new URLSearchParams({{plugins:plugins.join(',')}});
    const response = await fetch('states?' + query, {{
      headers:{{Authorization:'Bearer ' + token}}, cache:'no-store'
    }});
    if (response.status === 401) return send('sign_in');
    if (response.status === 403) return send('forbidden');
    return response.ok ? send('ready', await response.json()) : send('unavailable');
  }} catch {{
    send('unavailable');
  }}
}});
for (const allowedOrigin of trustedOrigins) parent.postMessage({{type:'market-install-state-ready'}}, allowedOrigin);
</script></html>'''
        return HTMLResponse(page, headers={
            'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
            'Content-Security-Policy': f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; frame-ancestors {' '.join(allowed_origins)}; base-uri 'none'",
        })

    @app.get(PREFIX + '/config')
    def config(principal=Depends(manager)):
        return {'available': installer is not None, 'max_bytes': MAX_ARCHIVE}

    @app.post(PREFIX)
    async def prepare(request: Request, principal=Depends(manager)):
        install = available()
        if request.headers.get('content-type', '').split(';', 1)[0] not in {'application/gzip', 'application/x-gzip'}:
            raise HTTPException(415, 'market_package_format')
        length = request.headers.get('content-length')
        if length and (not length.isascii() or not length.isdigit() or len(length) > 12 or int(length) > MAX_ARCHIVE):
            raise HTTPException(413, 'market_package_size')
        raw = bytearray()
        async for data in request.stream():
            if len(raw) + len(data) > MAX_ARCHIVE:
                raise HTTPException(413, 'market_package_size')
            raw.extend(data)
        return await run(install.prepare, bytes(raw), principal)

    @app.post(PREFIX + '/releases/{plugin}/{release_id}')
    async def prepare_release(plugin: str, release_id: int, sha256: str, principal=Depends(manager)):
        return await run(available().prepare_release, plugin, release_id, sha256, principal)

    @app.get(PREFIX + '/{identifier}')
    async def status(identifier: uuid.UUID, principal=Depends(manager)):
        return await run(available().status, identifier.hex, principal)

    @app.post(PREFIX + '/{identifier}/confirm')
    async def confirm(identifier: uuid.UUID, principal=Depends(manager)):
        return await run(available().install, identifier.hex, principal)


    @app.post(PREFIX + '/{identifier}/accept-transfer')
    async def accept_transfer(identifier: uuid.UUID, principal=Depends(manager)):
        return await run(available().resolve_transfer, identifier.hex, principal, restore=False)

    @app.post(PREFIX + '/{identifier}/restore-builtin')
    async def restore_builtin(identifier: uuid.UUID, principal=Depends(manager)):
        return await run(available().resolve_transfer, identifier.hex, principal, restore=True)
