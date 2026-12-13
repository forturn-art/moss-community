"""Read-only Web selection and immutable resource snapshots.

The reader must be supplied by the trusted installation/journal adapter. This
module neither authenticates caller JSON nor writes installation facts. Until
that adapter is bound, the original instance-specific directory remains in use.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import mimetypes
from pathlib import Path, PurePosixPath
import re
from threading import RLock
from types import MappingProxyType

from starlette.responses import Response

_BUILD_ID = re.compile(r'[a-zA-Z0-9_-]{1,128}')
_SHA = re.compile(r'[a-f0-9]{64}')
_COMPATIBILITY = {'api': 1, 'drafts': 1}
_PUBLIC_PREFIXES = {'assets', 'brand', 'shared-file-preview', 'pwa'}


class WebSelectionUnavailable(ValueError):
    """No validated current build, or a published file has changed."""


def _relative(name):
    if (not isinstance(name, str) or not name or '\\' in name or '%' in name
            or '\x00' in name or name.startswith('/')
            or any(p in ('', '.', '..') for p in name.split('/'))):
        raise ValueError('web_path_invalid')
    return PurePosixPath(name)


@dataclass(frozen=True)
class WebBuild:
    path: Path
    build_id: str | None = None
    files: object = None

    def read(self, name: str) -> bytes:
        """Return the exact checked bytes, never a path to reopen after checking."""
        relative = _relative(name)
        if self.files is not None and name not in self.files:
            raise FileNotFoundError(name)
        target = self.path.joinpath(*relative.parts)
        if any(p.is_symlink() for p in (target, *target.parents)):
            raise WebSelectionUnavailable('web_file_symlink')
        try:
            raw = target.read_bytes()
        except OSError as error:
            raise WebSelectionUnavailable('web_file_unavailable') from error
        if self.files is not None and hashlib.sha256(raw).hexdigest() != self.files[name]:
            raise WebSelectionUnavailable('web_file_changed')
        return raw


class WebSelection:
    """Validate an injected trusted projection; retain no second persistent state.

    backend/sdk are the startup-verified references, not values learned from the
    candidate. build_root is the operator-approved immutable build directory.
    Only a future confirmed journal adapter may supply read_selection in main.
    """

    def __init__(self, *, get_legacy_dist, read_selection=None, backend=None,
                 sdk=None, build_root=None, get_runtime=None):
        if get_runtime is not None and (not callable(get_runtime) or any(
                item is not None for item in (read_selection, backend, sdk, build_root))):
            raise ValueError('web_runtime_binding_conflict')
        if read_selection is not None and (backend is None or sdk is None or build_root is None):
            raise ValueError('web_trusted_binding_required')
        self.get_legacy_dist = get_legacy_dist
        self.get_runtime = get_runtime
        self._bound_runtime = None
        self.read_selection = read_selection
        self.backend = json.loads(json.dumps(backend))
        self.sdk = json.loads(json.dumps(sdk))
        self.build_root = Path(build_root).resolve() if build_root is not None else None
        self.last_error = None
        self._accepted = None
        self._lock = RLock()

    def _bind_runtime(self):
        """Use only the existing startup-attached runtime's public contract."""
        runtime = self.get_runtime()
        if self._bound_runtime is not None:
            if runtime is not self._bound_runtime:
                raise ValueError('web_runtime_binding_changed')
            return
        if runtime is None:
            return  # Standalone/non-native application keeps its original directory.
        binding_for = getattr(runtime, 'platform_selection_binding', None)
        reader = getattr(runtime, 'read_platform_selection', None)
        if not callable(binding_for) or not callable(reader):
            raise ValueError('web_runtime_contract_required')
        binding = json.loads(json.dumps(binding_for(), allow_nan=False))
        if type(binding) is not dict or set(binding) != {'backend', 'sdk', 'build_root'}:
            raise ValueError('web_runtime_binding_invalid')
        for name in ('backend', 'sdk'):
            ref = binding[name]
            if (type(ref) is not dict or set(ref) != {'path', 'sha256'}
                    or type(ref['path']) is not str or not Path(ref['path']).is_absolute()
                    or '..' in Path(ref['path']).parts or type(ref['sha256']) is not str
                    or not _SHA.fullmatch(ref['sha256'])):
                raise ValueError('web_runtime_reference_invalid')
        if type(binding['build_root']) is not str:
            raise ValueError('web_runtime_root_invalid')
        root = Path(binding['build_root'])
        if (not root.is_absolute() or '..' in root.parts or not root.is_dir()
                or any(part.is_symlink() for part in (root, *root.parents))):
            raise ValueError('web_runtime_root_invalid')
        def read():
            receipt = reader()
            if (type(receipt) is not dict or set(receipt) != {'owner_sha256', 'selection'}
                    or type(receipt['owner_sha256']) is not str
                    or not _SHA.fullmatch(receipt['owner_sha256'])):
                raise ValueError('web_runtime_receipt_invalid')
            return receipt['selection']
        self.backend, self.sdk = binding['backend'], binding['sdk']
        self.build_root = root.resolve()
        self.read_selection = read
        self._bound_runtime = runtime

    def _build(self, item):
        if type(item) is not dict or set(item) != {'build_id', 'frontend', 'compatibility'}:
            raise ValueError('web_build_shape_invalid')
        identity = item['build_id']
        if type(identity) is not str or not _BUILD_ID.fullmatch(identity):
            raise ValueError('web_build_id_invalid')
        if item['compatibility'] != _COMPATIBILITY:
            raise ValueError('web_incompatible')
        if any(type(item['compatibility'].get(key)) is not int for key in _COMPATIBILITY):
            raise ValueError('web_compatibility_type_invalid')
        receipt = item['frontend']
        if type(receipt) is not dict or set(receipt) != {'path', 'files', 'index_sha256'}:
            raise ValueError('web_frontend_receipt_invalid')
        path = Path(receipt['path'])
        if (not path.is_absolute() or '..' in path.parts or not path.is_relative_to(self.build_root)
                or path == self.build_root or not path.is_dir()
                or any(p.is_symlink() for p in (path, *path.parents))):
            raise ValueError('web_build_path_invalid')
        files = receipt['files']
        if type(files) is not dict or not 1 <= len(files) <= 10000:
            raise ValueError('web_inventory_invalid')
        for name, digest in files.items():
            _relative(name)
            if type(digest) is not str or not _SHA.fullmatch(digest):
                raise ValueError('web_inventory_digest_invalid')
        actual = {}
        for file in path.rglob('*'):
            if file.is_symlink() or not (file.is_dir() or file.is_file()):
                raise ValueError('web_inventory_nonordinary')
            if file.is_file():
                actual[file.relative_to(path).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
        if actual != files or files.get('index.html') != receipt['index_sha256']:
            raise ValueError('web_inventory_changed')
        build = WebBuild(path, identity, MappingProxyType(dict(files)))
        manifest = json.loads(build.read('build-manifest.json'))
        if (manifest.get('schemaVersion') != 1 or manifest.get('buildId') != identity
                or manifest.get('compatibility', _COMPATIBILITY) != _COMPATIBILITY
                or 'assetBase' in manifest and 'compatibility' not in manifest):
            raise ValueError('web_manifest_mismatch')
        entry = manifest.get('entryAsset', '')
        if _relative(entry).parts[0] != 'assets' or not entry.endswith('.js') or entry not in files:
            raise ValueError('web_entry_invalid')
        base = manifest.get('assetBase', '/')
        if base not in ('/', f'/web-builds/{identity}/'):
            raise ValueError('web_asset_base_invalid')
        if f'{base}{entry}' not in build.read('index.html').decode('utf-8'):
            raise ValueError('web_index_entry_mismatch')
        return build

    def _validate(self, document):
        if (type(document) is not dict or set(document) != {
                'schema', 'revision', 'backend', 'sdk', 'current', 'retained'}
                or document['schema'] != 'dsh-web-selection/v1'
                or type(document['revision']) is not int or document['revision'] < 1):
            raise ValueError('web_selection_shape_invalid')
        if document['backend'] != self.backend or document['sdk'] != self.sdk:
            raise ValueError('web_runtime_binding_changed')
        if document['retained'] != []:
            raise ValueError('web_current_only_required')
        current = self._build(document['current'])
        if self._accepted:
            previous = self._accepted[2]
            if previous.build_id == current.build_id and previous.files != current.files:
                raise ValueError('web_build_id_reused')
            if any(name.startswith('assets/') and name in previous.files and previous.files[name] != digest
                   for name, digest in current.files.items()):
                raise ValueError('web_legacy_url_collision')
        return current

    def _snapshot(self):
        if self.read_selection is None and self.get_runtime is None:
            return WebBuild(Path(self.get_legacy_dist()))
        with self._lock:
            try:
                if self.get_runtime is not None:
                    self._bind_runtime()
                if self.read_selection is None:
                    return WebBuild(Path(self.get_legacy_dist()))
                # Compare the full projection, even if the provider reuses a mutable object.
                encoded = json.dumps(self.read_selection(), sort_keys=True, allow_nan=False)
                if len(encoded) > 8 * 1024 * 1024:
                    raise ValueError('web_selection_too_large')
                if self._accepted and encoded == self._accepted[0]:
                    return self._accepted[2]
                document = json.loads(encoded)
                if type(document) is not dict:
                    raise ValueError('web_selection_shape_invalid')
                if self._accepted and document.get('revision', 0) <= self._accepted[1]:
                    raise ValueError('web_revision_not_increasing')
                state = self._validate(document)
                self._accepted = (encoded, document['revision'], state)
                self.last_error = None
            except (ValueError, TypeError, KeyError, OSError) as error:
                self.last_error = type(error).__name__
                if self._accepted is None:
                    raise WebSelectionUnavailable('web_selection_unavailable') from error
            return self._accepted[2]

    def current(self) -> WebBuild:
        return self._snapshot()

    def resource(self, name: str, *, build_id=None) -> Response:
        try:
            relative = _relative(name)
        except ValueError:
            return Response(status_code=404)
        try:
            if relative.parts[0] not in _PUBLIC_PREFIXES and name != 'logo.png':
                return Response(status_code=404)
            build = self._snapshot()
            if build_id is not None:
                identity = build.build_id
                if identity is None:
                    try:
                        identity = json.loads(build.read('build-manifest.json')).get('buildId')
                    except (ValueError, OSError):
                        return Response(status_code=404)
                if identity != build_id:
                    return Response(status_code=404)
            if build.files is not None and name not in build.files:
                return Response(status_code=404)
            if build.files is None and not build.path.joinpath(*relative.parts).is_file():
                return Response(status_code=404)
            raw = build.read(name)
            # read() has already checked these bytes against the immutable inventory.
            digest = build.files[name] if build.files is not None else hashlib.sha256(raw).hexdigest()
            cache = 'public, max-age=604800, immutable' if build_id else 'public, no-cache'
            return Response(raw, media_type=mimetypes.guess_type(name)[0], headers={
                'Cache-Control': cache, 'ETag': f'W/"{digest}"',
                'Vary': 'Accept-Encoding',
                'X-Content-Type-Options': 'nosniff'})
        except (ValueError, OSError):
            return Response(status_code=503, headers={'Cache-Control': 'no-store'})
