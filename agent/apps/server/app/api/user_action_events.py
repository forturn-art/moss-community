"""Fixed-purpose browser events and authenticated reads for the central change ledger."""
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
import hmac
import json
from pathlib import Path
import re
import sqlite3
import ssl
import stat
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request as URLRequest, build_opener
from uuid import uuid4

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool


PAGE_PATH = '/api/v1/me/user-action-events'
CENTRAL_PATH = '/api/v1/internal/user-action-events'
PURPOSE = 'plugin_change.v1'
REGISTRATION = 'fde-task-management'
_READ = {'plugin_change_capability', 'plugin_change_get', 'plugin_change_list'}
_WRITE = {'plugin_change_request', 'plugin_change_confirm', 'plugin_change_cancel'}
_PLATFORM = {'plugin_change_lock_init', 'plugin_change_lock_get',
             'plugin_change_execution_get', 'plugin_change_execution_receipt', 'plugin_change_rollback_reserve'}
_ISOLATED_TARGETS = frozenset()
_HEX = re.compile(r'[a-f0-9]{64}')
_MAX_BYTES = 12000


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode()


def _digest(value):
    return sha256(_canonical(value)).hexdigest()


def _text(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= len(value) <= limit


def normal_session(header):
    if not isinstance(header, str) or not header.startswith('Bearer '):
        raise PermissionError('normal_user_session_required')
    value = header[7:]
    if not _text(value, 256) or any(c.isspace() for c in value) or value.startswith('dsh-maint.'):
        raise PermissionError('normal_user_session_required')
    return value


def _command(value, actions):
    if type(value) is not dict or not isinstance(value.get('action'), str) or value['action'] not in actions:
        raise ValueError('user_event_invalid_command')
    action = value['action']
    keys = set(value) - {'action'}
    if action == 'plugin_change_request':
        operation = value.get('operation')
        expected = {'request_id', 'plugin_id', 'operation', 'scope'}
        if operation == 'replace':
            expected.add('candidate_ref')
        valid = (operation in ('unlock', 'replace') and keys == expected
                 and all(_text(value[key], 1000 if key == 'scope' else 256) for key in keys))
    elif action in _WRITE:
        valid = (keys == {'request_id', 'id', 'expected_revision', 'plan_digest'}
                 and _text(value['id'], 100) and type(value['expected_revision']) is int
                 and value['expected_revision'] > 0 and isinstance(value['plan_digest'], str)
                 and _HEX.fullmatch(value['plan_digest']))
    elif action == 'plugin_change_get':
        valid = (keys in ({'id'}, {'original_request_id'}, {'id', 'mutation_request_id'})
                 and all(_text(value[key], 100) for key in keys))
    elif action == 'plugin_change_list':
        valid = not keys or (keys == {'limit'} and type(value['limit']) is int and 1 <= value['limit'] <= 10)
    else:
        valid = not keys
    if not valid or (action in _WRITE and not _text(value.get('request_id'), 100)):
        raise ValueError('user_event_invalid_command')
    return value


def _origin(value):
    if not isinstance(value, str):
        raise ValueError('user_event_fixed_origin_required')
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment):
        raise ValueError('user_event_fixed_origin_required')
    return value


@dataclass(frozen=True)
class UserActionBinding:
    source: str
    audience: str
    realm: str
    tenant_id: str
    account_id: str
    key: bytes = field(repr=False)

    def __post_init__(self):
        if (_origin(self.source) == _origin(self.audience) or
                not all(_text(value, 220) for value in (self.realm, self.tenant_id, self.account_id))
                or not isinstance(self.key, bytes) or len(self.key) < 32):
            raise ValueError('user_event_invalid_binding')


class UserActionEvents:
    def __init__(self, binding, *, clock=time.time):
        self.binding = binding
        self._clock = clock

    def account(self, actor):
        if (not isinstance(actor, dict)
                or (actor.get('tenant_id'), actor.get('account_id')) != (self.binding.tenant_id, self.binding.account_id)
                or actor.get('_client_access') is not None
                or not {'platform:admin', 'task:manage'} <= set(actor.get('permissions', ()))):
            raise PermissionError('user_event_approved_actor_required')
        return actor

    def _sign(self, domain, claims):
        return {'claims': claims, 'mac': hmac.digest(self.binding.key,
                b'DSH_USER_ACTION_V1\x00' + domain.encode() + b'\x00' + _canonical(claims), 'sha256').hex()}

    def _claims(self, command, bearer, *, event_id=None):
        return {'source': self.binding.source, 'audience': self.binding.audience,
                'realm': self.binding.realm, 'purpose': PURPOSE, 'tenant_id': self.binding.tenant_id,
                'account_id': self.binding.account_id, 'command_digest': _digest(command),
                'session_digest': sha256(bearer.encode()).hexdigest(),
                'event_id': event_id or uuid4().hex, 'occurred_at': int(self._clock())}

    def _open(self, domain, command, proof, *, max_age):
        fields = {'source', 'audience', 'realm', 'purpose', 'tenant_id', 'account_id',
                  'command_digest', 'session_digest', 'event_id', 'occurred_at'}
        if (type(proof) is not dict or set(proof) != {'claims', 'mac'}
                or type(proof['claims']) is not dict or set(proof['claims']) != fields
                or not isinstance(proof['mac'], str) or not _HEX.fullmatch(proof['mac'])):
            raise PermissionError('user_event_proof_required')
        claims = proof['claims']
        if not hmac.compare_digest(self._sign(domain, claims)['mac'], proof['mac']):
            raise PermissionError('user_event_proof_invalid')
        expected = (self.binding.source, self.binding.audience, self.binding.realm, PURPOSE,
                    self.binding.tenant_id, self.binding.account_id, _digest(command))
        received = tuple(claims[key] for key in ('source', 'audience', 'realm', 'purpose',
                                                'tenant_id', 'account_id', 'command_digest'))
        if (received != expected or not _text(claims['event_id'], 100)
                or not isinstance(claims['session_digest'], str) or not _HEX.fullmatch(claims['session_digest'])
                or type(claims['occurred_at']) is not int
                or not 0 <= int(self._clock()) - claims['occurred_at'] < max_age):
            raise PermissionError('user_event_binding_changed')
        return claims

    def challenge(self, command, actor, bearer):
        self.account(actor)
        _command(command, _WRITE)
        return self._sign('browser-challenge', self._claims(command, bearer))

    def issue(self, command, actor, bearer, challenge):
        self.account(actor)
        _command(command, _WRITE)
        shown = self._open('browser-challenge', command, challenge, max_age=90)
        claims = self._claims(command, bearer, event_id=shown['event_id'])
        if claims['session_digest'] != shown['session_digest']:
            raise PermissionError('user_event_session_changed')
        return self._sign('central-write', claims)

    def issue_read(self, command, actor, bearer):
        self.account(actor)
        _command(command, _READ)
        return self._sign('central-read', self._claims(command, bearer))

    def protect(self, command, proof, facts):
        """Seal server facts to one exact event for the same fixed central host."""
        reading = type(command) is dict and isinstance(command.get('action'), str) and command['action'] in _READ
        self._open('central-read' if reading else 'central-write', command, proof, max_age=60)
        if type(facts) is not dict:
            raise PermissionError('user_event_platform_facts_invalid')
        signed = self._sign('central-protection', {'event_mac': proof['mac'], 'facts': facts})
        return {'facts': facts, 'mac': signed['mac']}

    def protected_facts(self, command, proof, sealed):
        if (type(sealed) is not dict or set(sealed) != {'facts', 'mac'}
                or not isinstance(sealed['mac'], str) or not _HEX.fullmatch(sealed['mac'])):
            raise PermissionError('user_event_platform_facts_required')
        expected = self.protect(command, proof, sealed['facts'])
        if not hmac.compare_digest(sealed['mac'], expected['mac']):
            raise PermissionError('user_event_platform_facts_changed')
        return sealed['facts']

    def verify(self, command, proof, *, verify_session):
        reading = isinstance(command, dict) and isinstance(command.get('action'), str) and command['action'] in _READ
        _command(command, _READ if reading else _WRITE)
        claims = self._open('central-read' if reading else 'central-write', command, proof, max_age=60)
        if verify_session(self.binding.account_id, claims['session_digest']) is not True:
            raise PermissionError('user_event_session_changed')
        if reading:
            return None
        return {key: claims[key] for key in ('tenant_id', 'account_id', 'event_id', 'command_digest', 'occurred_at')}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class UserActionSource:
    def __init__(self, events, transport=None, *, coordinator=None, tls_context=None):
        self.events = events
        self.coordinator = coordinator
        self.tls_context = tls_context
        self.transport = self._send if transport is None else transport

    def _send(self, value):
        request = URLRequest(self.events.binding.audience + CENTRAL_PATH, data=_canonical(value),
                             headers={'Content-Type': 'application/json'}, method='POST')
        try:
            from urllib.request import HTTPSHandler
            with build_opener(ProxyHandler({}), _NoRedirect(), HTTPSHandler(context=self.tls_context)).open(request, timeout=12) as response:
                raw = response.read(16385)
                if len(raw) > 16384:
                    raise ValueError('user_event_response_too_large')
                result = json.loads(raw)
                if not isinstance(result, dict):
                    raise ValueError('user_event_response_invalid')
                return result
        except HTTPError as error:
            if error.code in (400, 403, 404, 409):
                if error.code == 403:
                    raise PermissionError('central_user_event_rejected') from None
                raise ValueError('central_user_event_rejected') from None
            raise RuntimeError('central_user_event_unavailable') from None
        except (OSError, ValueError, URLError):
            raise RuntimeError('central_user_event_unknown_read_back') from None

    def dispatch(self, command, proof, *, actor=None, bearer=None):
        if self.coordinator is not None:
            return self.coordinator.dispatch(self.forward, command, proof, actor, bearer)
        return self.forward(command, proof)

    def forward(self, command, proof, facts=None):
        body = {'purpose': PURPOSE, 'command': command, 'proof': proof}
        if facts is not None:
            body['protection'] = self.events.protect(command, proof, facts)
        return self.transport(body)

    def read(self, command, actor, authorization):
        bearer = normal_session(authorization)
        proof = self.events.issue_read(command, actor, bearer)
        return self.dispatch(command, proof, actor=actor, bearer=bearer)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('user_event_invalid_request')
    return result


async def _body(request, fields, *, optional=()):
    if request.headers.get('content-type', '').split(';')[0].lower() != 'application/json':
        raise HTTPException(400, 'user_event_json_required')
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > _MAX_BYTES:
            raise HTTPException(413, 'user_event_request_too_large')
        data.extend(chunk)
    try:
        value = json.loads(data, object_pairs_hook=_unique,
                           parse_constant=lambda value: _reject_constant(value))
        if type(value) is not dict or not fields <= set(value) <= fields | set(optional) or value['purpose'] != PURPOSE:
            raise ValueError('user_event_invalid_request')
        return value
    except (UnicodeError, ValueError, RecursionError):
        raise HTTPException(400, 'user_event_invalid_request') from None


def _reject_constant(_):
    raise ValueError('user_event_invalid_request')


async def _boundary(fn, *args):
    try:
        return await run_in_threadpool(fn, *args)
    except PermissionError:
        raise HTTPException(403, 'user_event_not_authorized') from None
    except (ValueError, TypeError, KeyError):
        raise HTTPException(400, 'user_event_invalid_request') from None
    except (OSError, RuntimeError):
        raise HTTPException(503, 'user_event_unavailable_read_back') from None


def mount_source_actions(app, source, authenticate):
    """Same-origin normal page routes; no browser proof can name a different audience."""
    def actor(request):
        if (request.headers.get('origin') != source.events.binding.source
                or request.headers.get('sec-fetch-site') not in (None, 'same-origin')
                or len(request.headers.getlist('authorization')) != 1):
            raise HTTPException(403, 'user_event_origin_required')
        authorization = request.headers['authorization']
        try:
            bearer = normal_session(authorization)
        except PermissionError:
            raise HTTPException(401, 'user_event_session_required') from None
        return authenticate(authorization), bearer

    @app.post(PAGE_PATH + '/challenge')
    async def challenge(request: Request):
        account, bearer = await _boundary(actor, request)
        data = await _body(request, {'purpose', 'command'})
        proof = await _boundary(source.events.challenge, data['command'], account, bearer)
        return {'challenge': proof}

    @app.post(PAGE_PATH)
    async def submit(request: Request):
        account, bearer = await _boundary(actor, request)
        data = await _body(request, {'purpose', 'command', 'challenge'})
        proof = await _boundary(source.events.issue, data['command'], account, bearer, data['challenge'])
        return await _boundary(lambda: source.dispatch(data['command'], proof, actor=account, bearer=bearer))

    @app.post(PAGE_PATH + '/read')
    async def read(request: Request):
        account, _ = await _boundary(actor, request)
        data = await _body(request, {'purpose', 'command'})
        return await _boundary(source.read, data['command'], account, request.headers['authorization'])


def event_binding(config, identity_path):
    """Load a fixed installation binding. The configured key never enters a request or log."""
    if type(config) is not dict or set(config) != {
            'source', 'audience', 'realm', 'tenant_id', 'account_id', 'key_file'}:
        raise ValueError('user_event_invalid_config')
    key = Path(config['key_file'])
    if not key.is_absolute() or any(path.is_symlink() for path in (key, *key.parents)):
        raise ValueError('user_event_invalid_key_file')
    mode = key.lstat().st_mode
    if not stat.S_ISREG(mode) or mode & 0o077 or key.stat().st_size != 32:
        raise ValueError('user_event_invalid_key_file')
    approved = Path(identity_path).resolve(strict=True).stat()
    realm = _digest([config['realm'], approved.st_dev, approved.st_ino])
    return UserActionBinding(config['source'], config['audience'], realm, config['tenant_id'],
                             config['account_id'], key.read_bytes())


def isolated_action_config(config, identity_path, *state_paths):
    """The execution extension can only be enabled in a private loopback pair."""
    if type(config) is not dict:
        raise ValueError('user_event_invalid_config')
    binding = event_binding({k: v for k, v in config.items() if k != 'isolated_execution'}, identity_path)
    options = config.get('isolated_execution')
    if options is None:
        return binding, None
    if (type(options) is not dict or set(options) != {'root', 'target_instance', 'plans_file', 'ca_file'}
            or not _text(options['target_instance'], 160)):
        raise ValueError('user_event_invalid_isolation')
    root = Path(options['root'])
    if (not root.is_absolute() or not root.is_dir() or stat.S_IMODE(root.stat().st_mode) & 0o077
            or any(p.is_symlink() for p in (root, *root.parents))):
        raise ValueError('user_event_invalid_isolation_root')
    for origin in (binding.source, binding.audience):
        parsed = urlsplit(origin)
        if parsed.hostname not in {'127.0.0.1', '::1'} or parsed.port is None or parsed.port < 1024 or parsed.port in {8000, 8443}:
            raise ValueError('user_event_fixed_isolation_origin_required')
    for raw in (identity_path, config['key_file'], options['plans_file'], options['ca_file'], *state_paths):
        path = Path(raw)
        if (not path.is_absolute() or not path.resolve().is_relative_to(root) or path.resolve() == root
                or any(p.is_symlink() for p in (path, *path.parents))):
            raise ValueError('user_event_isolation_source_outside_root')
    return binding, {**options, 'root': root, 'plans_file': Path(options['plans_file']),
                     'tls_context': ssl.create_default_context(cafile=options['ca_file'])}


def live_session_for(identity_path):
    """The owning platform checks a session on its fixed identity authority, never a plugin database."""
    path = Path(identity_path).resolve(strict=True)
    identity = path.stat()

    def verify(account_id, session_digest):
        try:
            current = path.stat()
            if (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino):
                return False
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=.25)) as db:
                db.create_function('session_proof', 1, lambda token: sha256(token.encode()).hexdigest(),
                                   deterministic=True)
                row = db.execute('SELECT expires_at FROM session WHERE account_id=? AND session_proof(token)=?',
                                 (account_id, session_digest)).fetchone()
            if row is None:
                return False
            expiry = datetime.fromisoformat(row[0])
            return expiry.tzinfo is not None and expiry.timestamp() > time.time()
        except (OSError, sqlite3.Error, TypeError, AttributeError, ValueError):
            return False

    return verify


class IsolatedCordisChanges:
    """Platform-only bridge for this installed pair's preapproved catalogs."""

    def __init__(self, settings, events, runtime_provider, account_context, verify_session):
        self.settings, self.events = settings, events
        self.runtime_provider, self.account_context = runtime_provider, account_context
        self.verify_session = verify_session
        self.instance = settings['target_instance']
        self._serial = threading.Lock()

    def _principal(self, command, proof):
        from dsh_plugin_runtime.adapters import principal_from_account

        self.events.verify(command, proof, verify_session=self.verify_session)
        account = self.events.account(self.account_context(self.events.binding.account_id))
        return principal_from_account(account)

    def _path(self, path):
        path = Path(path)
        if (not path.is_absolute() or not path.resolve().is_relative_to(self.settings['root'])
                or any(p.is_symlink() for p in (path, *path.parents))):
            raise PermissionError('user_event_isolation_material_outside_root')
        return path

    def _row(self, intent):
        source = self._path(self.settings['plans_file'])
        with source.open('rb') as stream:
            data = stream.read(65537)
        if len(data) > 65536:
            raise ValueError('user_event_invalid_isolation_plan')
        plans = json.loads(data, object_pairs_hook=_unique)
        if type(plans) is not list or len(plans) > 8 or any(type(row) is not dict for row in plans):
            raise ValueError('user_event_invalid_isolation_plan')
        rows = [row for row in plans if row.get('intent') == intent]
        if len(rows) != 1:
            return None
        row = rows[0]
        required = {'intent', 'baseline_version', 'baseline_fingerprint', 'base_catalog_sha256',
                    'target_catalog_sha256', 'evidence', 'consumer'}
        if intent['operation'] == 'replace':
            required |= {'candidate_version', 'candidate_fingerprint', 'required_checks'}
        if (set(row) != required or intent['plugin_id'] not in _ISOLATED_TARGETS
                or any(not isinstance(row[k], str) or not _HEX.fullmatch(row[k]) for k in
                       {'baseline_fingerprint', 'base_catalog_sha256', 'target_catalog_sha256'} |
                       ({'candidate_fingerprint'} if intent['operation'] == 'replace' else set()))):
            raise ValueError('user_event_invalid_isolation_plan')
        return row

    def _target(self, principal):
        managed = self.runtime_provider()
        if managed is None or self._path(managed.root) == self.settings['root']:
            raise PermissionError('user_event_isolation_material_outside_root')
        for path in (managed.data_dir, managed.sdk.home, managed.market_catalog_root):
            self._path(path)
        snapshot = managed.governance.snapshot(principal)
        if snapshot['runtime_id'] != self.instance:
            raise PermissionError('user_event_target_instance_changed')
        return managed, snapshot

    @staticmethod
    def _loaded(managed, plugin_id):
        manifest = managed.host.get_manifest(plugin_id)
        source = managed.host.ui_asset_source(plugin_id, manifest)
        if source is None:
            raise RuntimeError('user_event_loaded_consumer_unavailable')
        source.validate()
        return {'version': manifest.version, 'fingerprint': _digest(dict(source.files))}

    def _candidate(self, managed, catalog, row, fingerprint, version):
        from dsh_plugin_runtime.background_snapshot import freeze_background_package
        from dsh_plugin_runtime.manifest_catalog import read_manifest_catalog

        path = self._path(managed.market_catalog_root / (catalog + '.json'))
        manifests = read_manifest_catalog(path, catalog, plugin_root=managed.root/'plugins',
                                          managed_root=managed.market_import_root)
        manifest = manifests[row['intent']['plugin_id']]
        directory = self._path(manifest.plugin_dir)
        frozen = freeze_background_package(directory, self.settings['root']/'verified-packages', manifest.metadata)
        if manifest.version != version or frozen['digest'] != fingerprint:
            raise ValueError('user_event_candidate_fingerprint_changed')

    def _preview(self, managed, snapshot, principal, row, *, rollback=False):
        intent = row['intent']
        plugin = intent['plugin_id']
        old, new = (row[key] for key in ('base_catalog_sha256', 'target_catalog_sha256'))
        if rollback:
            old, new = new, old
        if managed.catalog_sha256 != old:
            raise ValueError('user_event_catalog_changed')
        if intent['operation'] == 'unlock':
            node, = (item for item in snapshot['nodes'] if item.get('registration_id') == plugin)
            preview = managed.governance.preview({'operation': 'enable', 'entry_id': node['entry_id'],
                'expected_revision': snapshot['config_revision'], 'cascade': False}, principal)
        else:
            prefix = 'baseline' if rollback else 'candidate'
            self._candidate(managed, new, row, row[prefix+'_fingerprint'], row[prefix+'_version'])
            preview = managed.governance.catalog_preview({'expected_catalog_sha256': old,
                'target_catalog_sha256': new, 'existing_package_source': 'changed_workspace'}, principal)
            if (preview['changed'] != [plugin] or set(preview['affected']) != {plugin}
                    or preview['old_catalog_sha256'] != old or preview['new_catalog_sha256'] != new):
                raise PermissionError('user_event_catalog_outside_fixed_target')
        revision = preview.get('config_revision', preview.get('expected_revision'))
        if revision != snapshot['config_revision'] or preview['runtime_id'] != self.instance:
            raise ValueError('user_event_target_instance_changed')
        return {'preview_id': preview['preview_id'], 'config_revision': revision, 'runtime_id': self.instance}

    def _plan(self, invoke, row, principal, *, initial):
        from dsh_plugin_runtime.host import HostError

        intent = row['intent']
        plugin = intent['plugin_id']
        try:
            managed, snapshot = self._target(principal)
            loaded = self._loaded(managed, plugin)
            if loaded != {'version': row['baseline_version'], 'fingerprint': row['baseline_fingerprint']}:
                return None, None
            lock_command = {'action': 'plugin_change_lock_get', 'plugin_id': plugin}
            if initial:
                lock_command = {**lock_command, 'action': 'plugin_change_lock_init', 'target_instance': self.instance,
                    'baseline_version': loaded['version'], 'baseline_fingerprint': loaded['fingerprint']}
            lock = invoke(lock_command)
            if not lock or lock['target_instance'] != self.instance or lock.get('active_record_id'):
                return None, None
            evidence = self._evidence(row)
            if intent['operation'] == 'replace' and (not set(row['required_checks']) <= {e['check_id'] for e in evidence}
                    or any(e['result'] != 'passed' for e in evidence)):
                return None, None
            node, = (item for item in snapshot['nodes'] if item.get('registration_id') == plugin)
            dependencies = node['dependencies']
            if any(item['required'] and item['status'] != 'bound' for item in dependencies):
                return None, None
            preview = self._preview(managed, snapshot, principal, row)
            plan = {**intent, 'lock_revision': lock['lock_revision'], 'baseline_version': loaded['version'],
                    'baseline_fingerprint': loaded['fingerprint'], 'evidence': evidence,
                    'dependencies_digest': _digest([dependencies, snapshot['config_revision'], self.instance,
                        row['base_catalog_sha256'], row['target_catalog_sha256']])}
            if intent['operation'] == 'replace':
                plan.update({key: row[key] for key in ('candidate_version', 'candidate_fingerprint', 'required_checks')})
            return plan, preview
        except (HostError, KeyError, TypeError, ValueError, OSError, RuntimeError):
            return None, None

    def _evidence(self, row):
        evidence = []
        if type(row['evidence']) is not list or len(row['evidence']) > 12:
            raise ValueError('user_event_invalid_isolation_evidence')
        for item in row['evidence']:
            reference = self._path(item['path'])
            with reference.open('rb') as stream:
                data = stream.read(4*1024*1024+1)
            if len(data) > 4*1024*1024 or sha256(data).hexdigest() != item['sha256']:
                raise ValueError('user_event_validation_evidence_changed')
            evidence.append({**{k: item[k] for k in ('check_id', 'label', 'result')},
                             'reference': 'sha256:'+item['sha256']})
        return evidence

    @staticmethod
    def _intent(record):
        keys = ('plugin_id', 'operation', 'scope', 'candidate_ref')
        return {k: record[k] for k in keys if k in record}

    @staticmethod
    def _result(reply):
        if type(reply) is dict and reply.get('ok') is True and type(reply.get('result')) is dict:
            return reply['result']
        return None

    @staticmethod
    def _probe(managed, row, principal):
        consumer = row['consumer']
        if (type(consumer) is not dict or set(consumer) != {'operation', 'payload'}
                or consumer['operation'] not in {'query', 'invoke'} or type(consumer['payload']) is not dict
                or len(_canonical(consumer['payload'])) > 4096):
            raise ValueError('user_event_invalid_consumer_probe')
        reply = managed.host.call(row['intent']['plugin_id'], consumer['operation'], consumer['payload'],
                                  principal, origin='professional_ui')
        if type(reply) is not dict or reply.get('ok') is not True:
            raise RuntimeError('user_event_consumer_rejected')
        return 'cordis-consumer:sha256:' + _digest(reply)

    @staticmethod
    def _catalog_apply(managed, principal, binding):
        return managed.governance.catalog_apply({'preview_id': binding['preview_id'],
            'expected_revision': binding['config_revision']}, principal)

    @staticmethod
    def _status(managed, principal, binding, catalog):
        return managed.governance.submission_status({'preview_id': binding['preview_id'],
            'original_revision': binding['config_revision'], 'operation': 'catalog',
            'catalog_sha256': catalog}, principal)

    def _observe(self, row, principal, binding, *, dispatch, authorize, reserve_rollback, existing_rollback):
        from dsh_plugin_runtime.cordis_governance_client import CordisControlError
        from dsh_plugin_runtime.host import HostError

        baseline = row['baseline_fingerprint']
        plugin = row['intent']['plugin_id']
        replacement = row['intent']['operation'] == 'replace'
        receipt = {'result': 'unknown', 'before_fingerprint': baseline, 'after_fingerprint': None,
                   'rollback_from_fingerprint': None, 'receipt_ref': 'cordis:'+binding['preview_id'],
                   'consumer_ref': None}
        try:
            managed, snapshot = self._target(principal)
            if existing_rollback is not None:
                return self._restored(managed, row, principal, existing_rollback, receipt)
            if not replacement:
                if binding['config_revision'] != snapshot['config_revision'] or self._loaded(managed, plugin)['fingerprint'] != baseline:
                    return receipt
                return {**receipt, 'result': 'succeeded', 'after_fingerprint': baseline,
                        'consumer_ref': self._probe(managed, row, principal)}
            if dispatch:
                authorize()
                if binding['config_revision'] != snapshot['config_revision']:
                    return receipt
                try:
                    self._catalog_apply(managed, principal, binding)
                except (CordisControlError, OSError, RuntimeError, ValueError):
                    # The dispatch may already be durable. Use its existing ID.
                    pass
            state = self._status(managed, principal, binding, row['target_catalog_sha256'])
            loaded = self._loaded(managed, plugin)['fingerprint']
            if state['historical_outcome'] == 'failed' and loaded == baseline and managed.catalog_sha256 == row['base_catalog_sha256']:
                return {**receipt, 'result': 'failed', 'after_fingerprint': loaded,
                        'consumer_ref': self._probe(managed, row, principal)}
            candidate = row['candidate_fingerprint']
            if (state['status'] != 'applied' or state['historical_outcome'] != 'success' or loaded != candidate
                    or managed.catalog_sha256 != row['target_catalog_sha256']):
                return receipt
            try:
                consumer = self._probe(managed, row, principal)
            except (HostError, PermissionError, RuntimeError, ValueError):
                if not dispatch:
                    return receipt
                authorize()
                managed, snapshot = self._target(principal)
                restore = self._preview(managed, snapshot, principal, row, rollback=True)
                if not reserve_rollback(restore):
                    return receipt
                authorize()
                try:
                    self._catalog_apply(managed, principal, restore)
                except (CordisControlError, OSError, RuntimeError, ValueError):
                    pass
                return self._restored(managed, row, principal, restore, receipt)
            return {**receipt, 'result': 'succeeded', 'after_fingerprint': loaded, 'consumer_ref': consumer}
        except (CordisControlError, HostError, OSError, ValueError, RuntimeError, KeyError, TypeError):
            return receipt

    def _restored(self, managed, row, principal, restore, receipt):
        restored = self._status(managed, principal, restore, row['base_catalog_sha256'])
        if (restored['status'] != 'applied' or restored['historical_outcome'] != 'success'
                or managed.catalog_sha256 != row['base_catalog_sha256']
                or self._loaded(managed, row['intent']['plugin_id'])['fingerprint'] != row['baseline_fingerprint']):
            return receipt
        return {**receipt, 'result': 'rolled_back', 'after_fingerprint': row['baseline_fingerprint'],
                'rollback_from_fingerprint': row['candidate_fingerprint'],
                'receipt_ref': receipt['receipt_ref']+'/rollback:'+restore['preview_id'],
                'consumer_ref': self._probe(managed, row, principal)}

    def dispatch(self, forward, command, proof, actor, bearer):
        # Reserve and consume a dispatch while the same local target owns the
        # window. Mere observation can never consume a second dispatch permit.
        if not self._serial.acquire(blocking=False):
            raise RuntimeError('user_event_target_busy_read_back')
        try:
            return self._dispatch(forward, command, proof, actor, bearer)
        finally:
            self._serial.release()

    def _dispatch(self, forward, command, proof, actor, bearer):
        action = command['action']
        principal = self._principal(command, proof)
        target = {'target_instance': self.instance}

        def platform(internal):
            return self._result(forward(command, proof, {**target, 'command': internal}))

        if action == 'plugin_change_request':
            row = self._row(self._intent(command))
            if row is None:
                return forward(command, proof)
            plan, _ = self._plan(platform, row, principal, initial=True)
            return forward(command, proof, {**target, 'plan': plan})
        if action == 'plugin_change_confirm':
            read = {'action': 'plugin_change_get', 'id': command['id']}
            record = self._result(forward(read, self.events.issue_read(read, actor, bearer)))
            if record is None or not record.get('can_confirm'):
                return forward(command, proof)
            row = self._row(self._intent(record))
            plan, binding = self._plan(platform, row, principal, initial=False) if row else (None, None)
            facts = {**target, 'plan': plan}
            if binding is not None:
                facts['execution'] = binding
            confirmed = forward(command, proof, facts)
            result = self._result(confirmed)
            if result is None or result.get('execution_dispatch') is not True:
                return confirmed
            result.pop('execution_dispatch')
            return self._settle(platform, row, result, binding, command, proof, principal, dispatch=True)
        reply = forward(command, proof)
        if action == 'plugin_change_get' and command.get('mutation_request_id'):
            record = self._result(reply)
            if record and record.get('state') in {'executing', 'execution_unknown'}:
                current = platform({'action': 'plugin_change_execution_get', 'id': command['id'],
                                    'mutation_request_id': command['mutation_request_id']})
                if current:
                    row = self._row(self._intent(current))
                    if row is not None:
                        binding = current['execution']['reservation']
                        return self._settle(platform, row, record, binding, command, proof, principal, dispatch=False,
                                            existing_rollback=current['execution'].get('rollback_reservation'))
        return reply

    def _settle(self, platform, row, record, binding, command, proof, principal, *, dispatch, existing_rollback=None):
        if row['baseline_fingerprint'] != record.get('baseline_fingerprint') or (
                row.get('candidate_fingerprint') != record.get('candidate_fingerprint')):
            return {'ok': True, 'result': record, 'error': ''}
        if not dispatch and record['execution']['result'] not in {'pending', 'unknown'}:
            return {'ok': True, 'result': record, 'error': ''}

        def authorize():
            self._principal(command, proof)
            if self._row(self._intent(record)) != row or self._evidence(row) != record['evidence']:
                raise PermissionError('user_event_validation_evidence_changed')

        anchor = {'id': record['id'], 'mutation_request_id': record['execution']['mutation_request_id'],
                  'plan_digest': record['plan_digest'], 'execution_id': record['execution']['id']}

        def reserve_rollback(reservation):
            result = platform({'action': 'plugin_change_rollback_reserve', **anchor, 'reservation': reservation})
            return result is not None and result.get('rollback_dispatch') is True

        outcome = self._observe(row, principal, binding, dispatch=dispatch, authorize=authorize,
                                reserve_rollback=reserve_rollback, existing_rollback=existing_rollback)
        if not dispatch and outcome['result'] == 'unknown':
            return {'ok': True, 'result': record, 'error': ''}
        receipt = platform({'action': 'plugin_change_execution_receipt', 'id': record['id'],
            'mutation_request_id': record['execution']['mutation_request_id'], 'plan_digest': record['plan_digest'],
            'execution_id': record['execution']['id'], **outcome})
        if receipt is None:
            raise RuntimeError('user_event_execution_receipt_unknown')
        return {'ok': True, 'result': receipt, 'error': ''}


class CentralUserActionIngress:
    """Verify across hosts, then reuse Cordis's request-bound process proof."""
    def __init__(self, events, account_context, verify_session, *, target_instance=None):
        from dsh_plugin_runtime.host_authorization import HostActionAuthority

        self.events = events
        self.account_context = account_context
        self.verify_session = verify_session
        self.target_instance = target_instance
        self._pending = {}
        self._lock = threading.Lock()
        self.authority = HostActionAuthority(authorize_action=self._authorize_call)

    def _authorize_call(self, principal, registration, operation, payload):
        if registration != REGISTRATION or operation != 'invoke':
            return False
        with self._lock:
            signed = self._pending.get(_digest(payload))
        if signed is None:
            return False
        command, proof, protection = signed
        try:
            account = self.events.account(self.account_context(principal.account_id))
            if (account['tenant_id'], account['account_id']) != (principal.tenant_id, principal.account_id):
                return False
            checked = self.events.verify(command, proof, verify_session=self.verify_session)
            return self._payload(command, checked, proof, protection) == payload
        except (PermissionError, ValueError, KeyError, TypeError):
            return False

    def _payload(self, command, verified, proof, protection):
        payload = {'operation': 'trusted_user_event', 'action': 'plugin_change_dispatch',
                   'command': command, 'event': verified, 'plan': None}
        if protection is None:
            return payload
        if self.target_instance is None:
            raise PermissionError('user_event_isolation_required')
        facts = self.events.protected_facts(command, proof, protection)
        if facts.get('target_instance') != self.target_instance:
            raise PermissionError('user_event_target_instance_changed')
        action = command['action']
        if set(facts) == {'target_instance', 'command'}:
            internal = facts['command']
            if type(internal) is not dict or not isinstance(internal.get('action'), str) or internal['action'] not in _PLATFORM:
                raise PermissionError('user_event_platform_operation_required')
            if (internal['action'] == 'plugin_change_lock_init' and action != 'plugin_change_request'
                    or internal['action'] == 'plugin_change_rollback_reserve' and action != 'plugin_change_confirm'
                    or internal['action'] == 'plugin_change_execution_receipt' and action not in {'plugin_change_confirm', 'plugin_change_get'}):
                raise PermissionError('user_event_platform_command_outside_event')
            if internal['action'] in {'plugin_change_execution_get', 'plugin_change_execution_receipt', 'plugin_change_rollback_reserve'}:
                request_id = command.get('request_id') if verified is not None else command.get('mutation_request_id')
                if (internal.get('id') != command.get('id') or internal.get('mutation_request_id') != request_id
                        or internal['action'] != 'plugin_change_execution_get' and verified is not None
                        and internal.get('plan_digest') != command.get('plan_digest')):
                    raise PermissionError('user_event_platform_receipt_changed')
            return {**payload, 'operation': 'trusted_platform_operation', 'command': internal, 'event': None}
        if set(facts) not in ({'target_instance', 'plan'}, {'target_instance', 'plan', 'execution'}) or action not in {
                'plugin_change_request', 'plugin_change_confirm'}:
            raise PermissionError('user_event_platform_plan_required')
        execution = facts.get('execution')
        if execution is not None and (action != 'plugin_change_confirm' or type(execution) is not dict
                or set(execution) != {'preview_id', 'config_revision', 'runtime_id'}
                or execution['runtime_id'] != self.target_instance):
            raise PermissionError('user_event_platform_execution_changed')
        payload['plan'] = facts['plan']
        if execution is not None:
            payload['execution'] = execution
        return payload

    def dispatch(self, host, command, proof, protection=None):
        from dsh_plugin_runtime.adapters import principal_from_account

        verified = self.events.verify(command, proof, verify_session=self.verify_session)
        account = self.events.account(self.account_context(self.events.binding.account_id))
        principal = principal_from_account(account)
        facts = host.describe_call(REGISTRATION, 'invoke', principal, include_execution=True)
        instance = (facts.get('execution') or {}).get('instance_id')
        if (not instance or facts.get('runtime', {}).get('status') != 'ACTIVE'
                or facts.get('permission', {}).get('status') != 'allowed'):
            raise RuntimeError('central_user_event_ledger_unavailable')
        payload = self._payload(command, verified, proof, protection)
        config = {'approved_actor': {'tenant_id': self.events.binding.tenant_id,
                                     'account_id': self.events.binding.account_id}}
        if self.target_instance is not None:
            config['protection_profile'] = {'target_instance': self.target_instance}
        digest = _digest(payload)
        with self._lock:
            if digest in self._pending or len(self._pending) >= 32:
                raise RuntimeError('central_user_event_busy_read_back')
            self._pending[digest] = command, proof, protection
        call_id, cancel = uuid4().hex, threading.Event()
        try:
            grant = self.authority.issue(registration_id=REGISTRATION, instance_id=instance, operation='invoke',
                                         payload=payload, principal=principal, call_id=call_id,
                                         deadline=time.monotonic() + 8, cancel_event=cancel, config=config)
            return host.call(REGISTRATION, 'invoke', payload, principal, config, expected_instance_id=instance,
                             cancel_event=cancel, call_id=call_id, host_grant=grant)
        finally:
            cancel.set()
            with self._lock:
                self._pending.pop(digest, None)


def mount_central_actions(app, ingress, host_provider):
    @app.post(CENTRAL_PATH)
    async def submit(request: Request):
        data = await _body(request, {'purpose', 'command', 'proof'}, optional=('protection',))
        return await _boundary(lambda: ingress.dispatch(host_provider(), data['command'], data['proof'], data.get('protection')))
