"""Trust and inventory checks for administrator-uploaded market archives."""
import ast
import gzip
import hashlib
import http.client
from io import BytesIO
from importlib.metadata import PackageNotFoundError, version as installed_version
import json
import re
import tarfile
import tomllib
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlencode
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler, Request

from ..business_contract import contract
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version

MAX_ARCHIVE = 20 * 1024 * 1024
MAX_EXPANDED = 60 * 1024 * 1024
MAX_MEMBER = 10 * 1024 * 1024
MAX_FILES = 1200
PLUGIN_ID = re.compile(r"[a-z][a-z0-9_-]{1,63}")
SEMVER = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?")
COMPONENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,95}")
HOSTING_FIELDS = {
    'api_version', 'entrypoint', 'python_path', 'interface', 'dependencies',
    'default_enabled', 'kind', 'host_instance_scope', 'data_scope', 'singleton',
    'version_policy', 'required_permissions', 'execution', 'governance',
    'public_interfaces', 'authorization',
}
MANIFEST_FIELDS = {'name', 'label', 'description', 'plugin_type', 'version', 'kind', 'hosting', 'config_schema', 'business_service'}


class InstallError(ValueError):
    def __init__(self, code, status=422):
        super().__init__(code)
        self.status = status


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def json_object(raw):
    def pairs(items):
        data = {}
        for key, value in items:
            if key in data:
                raise ValueError('duplicate key')
            data[key] = value
        return data
    def constant(_):
        raise ValueError('invalid JSON constant')
    value = json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    if not isinstance(value, dict):
        raise ValueError('expected object')
    return value


def package_files(raw, *, reviewed=False, carried_assets=()):
    if not raw or len(raw) > MAX_ARCHIVE:
        raise InstallError('market_package_size', 413)
    try:
        with gzip.GzipFile(fileobj=BytesIO(raw)) as compressed:
            expanded = compressed.read(MAX_EXPANDED + 1)
        if len(expanded) > MAX_EXPANDED:
            raise InstallError('market_package_size', 413)
        with tarfile.open(fileobj=BytesIO(expanded), mode='r:') as archive:
            return _regular_inventory(archive, reviewed=reviewed, carried_assets=carried_assets)
    except InstallError:
        raise
    except (OSError, EOFError, tarfile.TarError, ValueError):
        raise InstallError('market_package_format') from None


def _regular_inventory(archive, *, reviewed=False, carried_assets=()):
    seen, directories, names = set(), set(), {}
    for index, member in enumerate(archive, 1):
        parts = member.name.split('/')
        path = tuple(parts)
        key = member.name.casefold()
        carried = bool(reviewed and member.isfile() and (
            member.name in carried_assets or '/'.join(parts[1:]) in carried_assets))
        path_valid = all(COMPONENT.fullmatch(part) and not part.endswith('.') for part in parts[:-1])
        leaf_valid = (COMPONENT.fullmatch(parts[-1]) and not parts[-1].endswith('.')
                      or carried and re.fullmatch(r'[\w.-]{1,96}\.xlsx', parts[-1]))
        if (index > MAX_FILES or len(member.name) > 400 or len(parts) > 20 or key in seen
                or not (path_valid and leaf_valid)
                or member.pax_headers or member.sparse is not None
                or not (member.isfile() or member.isdir()) or member.size > MAX_MEMBER):
            raise InstallError('market_package_files')
        seen.add(key)
        if member.isdir():
            directories.add(path)
            continue
        if not (parts[-1].endswith(('.py', '.toml', '.json', '.md', '.txt'))
                or reviewed and parts[-1].endswith('.js') or carried):
            raise InstallError('market_package_files')
        content = archive.extractfile(member).read(member.size + 1)
        if len(content) != member.size:
            raise InstallError('market_package_files')
        names[path] = content
    markers = [path for path in names if path[-1] == 'plugin.json']
    if len(markers) != 1 or len(markers[0]) > 2:
        raise InstallError('market_package_manifest')
    prefix = markers[0][:-1]
    if any(path[:len(prefix)] != prefix for path in (*names, *directories)):
        raise InstallError('market_package_files')
    paths = {tuple(part.casefold() for part in path) for path in names}
    if any(path[:index] in paths for path in paths for index in range(1, len(path))):
        raise InstallError('market_package_files')
    return {'/'.join(path[len(prefix):]): value for path, value in names.items()}


def inspect_package(raw, runtime_version, sdk_version, python_version, *, reviewed=False, equivalent_trial=False):
    # Equivalent trials use the inventory the host already deploys. All binary
    # members still have to match its fixed input before Cordis sees the package.
    assets = equivalent_trial.get('assets', ()) if equivalent_trial else ()
    files = package_files(raw, reviewed=reviewed, carried_assets=assets)
    try:
        manifest = json_object(files['plugin.json'])
        project = tomllib.loads(files['pyproject.toml'].decode())
    except (KeyError, UnicodeError, ValueError, RecursionError):
        raise InstallError('market_package_manifest') from None
    plugin, version = manifest.get('plugin_type'), manifest.get('version')
    if (not isinstance(plugin, str) or not PLUGIN_ID.fullmatch(plugin)
            or not isinstance(version, str) or not SEMVER.fullmatch(version)
            or not isinstance(manifest.get('name'), str) or not 1 <= len(manifest['name'].strip()) <= 120
            or not files.get('DESIGN.md')):
        raise InstallError('market_package_manifest')
    try:
        contract(manifest)
    except ValueError:
        raise InstallError('market_package_business_contract') from None
    hosting = manifest.get('hosting')
    if reviewed:
        # Only the deployment-pinned online artifact can use Cordis' richer process/UI contract.
        if (manifest.get('kind') != 'action' or not isinstance(hosting, dict)
                or hosting.get('api_version') != 1
                or not equivalent_trial and (hosting.get('default_enabled') is not False
                    or hosting.get('governance', {}).get('default_enabled', False) is not False)
                or hosting.get('execution', {}).get('mode') != 'process'
                or hosting['execution'].get('runtime_version') not in {
                    runtime_version, Version(runtime_version).base_version,
                    *({None} if equivalent_trial else set()),
                }):
            raise InstallError('market_package_unsupported')
    else:
        if (set(manifest) - MANIFEST_FIELDS or manifest.get('kind') != 'action'
                or manifest.get('config_schema') not in (None, {}) or not isinstance(hosting, dict)
                or set(hosting) - HOSTING_FIELDS or hosting.get('kind', 'action') != 'action'
                or type(hosting.get('api_version')) is not int or hosting['api_version'] != 1
                or hosting.get('host_instance_scope', 'platform') != 'platform'
                or hosting.get('data_scope', ['account']) != ['account']
                or hosting.get('version_policy', 'single_active') != 'single_active'
                or hosting.get('default_enabled', False) is not False
                or hosting.get('dependencies', []) != [] or hosting.get('required_permissions', []) != []
                or hosting.get('interface') not in ({'mode': 'invoke'}, {'mode': 'query'})
                or hosting.get('public_interfaces', {}) not in ({}, {'provides': [], 'consumes': []})):
            raise InstallError('market_package_unsupported')
        governance = hosting.get('governance', {})
        authorization = hosting.get('authorization', {})
        if (not isinstance(authorization, dict) or set(authorization) - {'direct_plugin', 'registered_resource'}
                or authorization.get('direct_plugin', 'declared_permissions') != 'declared_permissions'
                or authorization.get('registered_resource', 'declared_permissions') not in ('declared_permissions', 'asset_grant')):
            raise InstallError('market_package_unsupported')
        execution = hosting.get('execution')
        if (not isinstance(governance, dict) or set(governance) -
                {'standalone', 'show_to_user', 'has_front', 'has_admin', 'default_enabled', 'callable_by_session'}
                or any(governance.get(key, False) is not False
                       for key in ('has_front', 'has_admin', 'default_enabled', 'callable_by_session'))
                or not isinstance(execution, dict)
                or set(execution) - {'mode', 'runtime_version', 'timeout_seconds', 'max_result_bytes'}
                or execution.get('mode') != 'process' or execution.get('runtime_version') not in
                {runtime_version, Version(runtime_version).base_version}):
            raise InstallError('market_package_unsupported')
    try:
        meta = project['project']
        if meta['version'] != version or python_version not in SpecifierSet(meta['requires-python']):
            raise ValueError
        for value in meta.get('dependencies', []):
            requirement = Requirement(value)
            dependency = requirement.name.lower().replace('_', '-')
            if reviewed and dependency == 'dsh-plugin-runtime' and not requirement.url and not requirement.marker and runtime_version in requirement.specifier:
                continue
            if equivalent_trial and not requirement.url and not requirement.marker and not requirement.extras:
                if installed_version(dependency) in requirement.specifier:
                    continue
            if (dependency != 'dsh-plugin-sdk'
                    or requirement.url or requirement.extras or requirement.marker
                    or sdk_version not in requirement.specifier):
                raise ValueError
        module, factory = hosting['entrypoint'].split(':')
        if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', module) or not re.fullmatch(r'[A-Za-z_]\w*', factory):
            raise ValueError
        python_path = hosting.get('python_path', 'src')
        prefix = '' if python_path == '.' else python_path + '/'
        if prefix and any(not COMPONENT.fullmatch(piece) for piece in python_path.split('/')):
            raise ValueError
        path = prefix + module.replace('.', '/')
        source = files.get(path + '.py') or files[path + '/__init__.py']
        if not any(isinstance(item, ast.FunctionDef) and item.name == factory for item in ast.parse(source).body):
            raise ValueError
    except (ValueError, KeyError, AttributeError, TypeError, SyntaxError, RecursionError, PackageNotFoundError):
        raise InstallError('market_package_incompatible') from None
    return manifest, files


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class TrustedMarket:
    def __init__(self, origin, *, customer_proof=None):
        self.origin = origin.rstrip('/')
        parts = urlsplit(self.origin)
        if (not parts.hostname or parts.username or parts.password or parts.path or parts.query or parts.fragment
                or parts.scheme not in ('http', 'https') or any(c.isspace() or c == '\\' for c in self.origin)
                or parts.scheme == 'http' and parts.hostname not in {'localhost', '127.0.0.1', '::1'}):
            raise ValueError('invalid trusted market origin')
        _ = parts.port
        self.opener = build_opener(ProxyHandler({}), _NoRedirect)
        self.customer_proof = customer_proof

    def _get(self, path, limit, *, tenant=None):
        proof = self.customer_proof(tenant, path) if tenant and self.customer_proof else None
        target = self.origin + path
        if proof:
            target = Request(target, headers={'X-App-Market-Customer': proof})
        try:
            with self.opener.open(target, timeout=6) as response:
                raw = response.read(limit + 1)
                if response.status != 200 or len(raw) > limit:
                    raise InstallError('market_source_unavailable', 503)
                return raw, response.headers
        except HTTPError as error:
            if error.code in (404, 410):
                raise InstallError('market_release_unapproved', 409) from None
            raise InstallError('market_source_unavailable', 503) from None
        except (OSError, URLError, http.client.HTTPException):
            raise InstallError('market_source_unavailable', 503) from None

    def _item(self, path, **context):
        raw, _ = self._get(path, 4 * 1024 * 1024, **context)
        try:
            result = json_object(raw)
            if result.get('ok') is True and isinstance(result.get('result'), dict):
                return result['result']
        except (ValueError, RecursionError):
            pass
        raise InstallError('market_source_unavailable', 503)

    def verify(self, manifest, artifact_sha, artifact_size, aap_version, release_id=None, *, online=False, tenant=None):
        plugin, version = manifest['plugin_type'], manifest['version']
        item_path = '/api/v1/items/' + plugin
        if release_id is None:
            rows = self._item(item_path).get('versions', [])
            if not isinstance(rows, list):
                raise InstallError('market_source_unavailable', 503)
            release_id = next((row.get('id') for row in rows if isinstance(row, dict)
                               and row.get('version') == version and row.get('sha256') == artifact_sha), None)
        if type(release_id) is not int or release_id <= 0:
            raise InstallError('market_release_unapproved', 409)
        context = {'tenant': tenant} if tenant else {}
        approved = self._item(item_path + '?' + urlencode({'version': release_id}), **context)
        if (approved.get('item_id') != plugin or approved.get('version') != version
                or approved.get('kind') != 'plugin' or approved.get('id') != release_id
                or approved.get('state') != 'published' or approved.get('download_available') is not True
                or approved.get('sha256') != artifact_sha or approved.get('size') != artifact_size):
            raise InstallError('market_release_unapproved', 409)
        content = approved.get('content')
        compatibility = content.get('compatibility', '') if isinstance(content, dict) else ''
        try:
            compatible = (aap_version == compatibility if SEMVER.fullmatch(compatibility or '')
                          else bool(compatibility) and aap_version in SpecifierSet(compatibility))
        except (TypeError, ValueError):
            compatible = False
        if online:
            reference = (approved.get('check') or {}).get('reference') or {}
            environment = reference.get('environment') or {}
            tested = (approved.get('check_status') == 'passed' and reference.get('status') == 'passed'
                      and approved['check'].get('artifact_sha256') == artifact_sha
                      and environment.get('runner') == 'aap-isolated-receipt/v1'
                      and environment.get('aap_version') == aap_version)
            if not tested:
                raise InstallError('market_combination_untested', 409)
            # Legacy descriptions use prose. Never override a declared incompatible version range.
            try:
                SpecifierSet(compatibility)
            except (TypeError, ValueError):
                if not SEMVER.fullmatch(compatibility or ''):
                    compatible = True
        if not compatible:
            raise InstallError('market_package_incompatible')
        downloaded, headers = self._get(f'/api/v1/versions/{release_id}/download', artifact_size, **context)
        if len(downloaded) != artifact_size or headers.get('X-Artifact-SHA256') != artifact_sha or digest(downloaded) != artifact_sha:
            raise InstallError('market_release_unapproved', 409)
        return {'release_id': release_id, 'publisher': str(approved.get('author', ''))[:160],
                'publisher_id': str(approved.get('publisher_id') or '')[:128],
                'market_origin': self.origin, 'compatibility': compatibility,
                'customer_exclusive': approved.get('customer_exclusive') is True}

