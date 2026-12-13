"""Exact deltas for already-published UI files, based on a trusted fixed package."""
import hashlib
import json
from pathlib import Path
import tempfile
from copy import deepcopy

from .background_snapshot import _read_source
from .development_sources import manifest_source_snapshot
from .host import HostError
from .process_transport import fixed_package
from .ui_assets import ui_asset_paths


def _digest(value):
    return (isinstance(value, str) and len(value) == 64
            and all(char in '0123456789abcdef' for char in value))


def validate_ui_updates(updates):
    if (not isinstance(updates, dict) or not 1 <= len(updates) <= 32
            or any(not isinstance(key, str) or not 1 <= len(key) <= 240 for key in updates)):
        raise HostError('ui_delta_invalid')
    for update in updates.values():
        if (not isinstance(update, dict) or set(update) != {'base_package_digest', 'files'}
                or not _digest(update['base_package_digest'])
                or not isinstance(update['files'], dict) or not 1 <= len(update['files']) <= 128):
            raise HostError('ui_delta_invalid')
        for path, hashes in update['files'].items():
            if (not isinstance(path, str) or len(path) > 480
                    or not isinstance(hashes, dict) or set(hashes) != {'before_sha256', 'sha256'}
                    or not all(_digest(value) for value in hashes.values())
                    or hashes['before_sha256'] == hashes['sha256']):
                raise HostError('ui_delta_invalid')
    return updates


def prepare_fixed_ui_catalog(context, manifest, binding, old_source, old_instance,
                             *, existing_package, ui_update=None, ui_source_root=None):
    """Read selected UI files; preserve all other original fixed bytes."""
    if not isinstance(existing_package, dict) or set(existing_package) != {'fixed', 'source', 'manifest'}:
        raise HostError('ui_delta_invalid')
    original = existing_package['manifest']; expected = existing_package['fixed']
    if (original.plugin_id != manifest.plugin_id or original.plugin_dir != manifest.plugin_dir
            or original.metadata != manifest.metadata
            or manifest.plugin_id != context.plugin_id or manifest.plugin_dir != context.plugin_dir
            or existing_package['source'] != manifest_source_snapshot(original.metadata)
            or existing_package['source'] != old_source or not _digest(expected.get('digest'))):
        raise HostError('ui_delta_invalid')
    root = (Path(context.artifact_root) / hashlib.sha256(context.plugin_id.encode()).hexdigest()
            / 'loaded-code' / expected['digest'])
    if Path(expected.get('directory', '')) != root:
        raise HostError('ui_delta_invalid')
    from .ui_assets import is_ui_only
    before, artifact_home, _ = fixed_package(context, manifest=original, code_dir=root,
                                            ui_only=is_ui_only(original))
    if before != expected:
        raise HostError('ui_delta_changed')
    files = {}
    fixed = before
    if ui_update is not None:
        validate_ui_updates({context.plugin_id: ui_update})
        allowed = {path.as_posix() for path in ui_asset_paths(original.metadata).values()}
        files = deepcopy(ui_update['files'])
        if (ui_update['base_package_digest'] != before['digest']
                or not set(files) <= allowed or not set(files) <= set(before['files'])):
            raise HostError('ui_delta_invalid')
        replacements = {}; remaining = 30 * 1024 * 1024
        for relative, hashes in files.items():
            if before['files'][relative] != hashes['before_sha256']:
                raise HostError('ui_delta_changed')
            content = _read_source(ui_source_root if ui_source_root is not None else context.plugin_dir,
                                   Path(relative), min(remaining, 4 * 1024 * 1024))
            remaining -= len(content)
            if hashlib.sha256(content).hexdigest() != hashes['sha256']:
                raise HostError('ui_delta_changed')
            replacements[relative] = content
        with tempfile.TemporaryDirectory(prefix='.ui-delta-', dir=artifact_home) as temporary:
            stage = Path(temporary); remaining = 30 * 1024 * 1024
            for relative, digest in before['files'].items():
                content = _read_source(root, Path(relative), remaining); remaining -= len(content)
                if hashlib.sha256(content).hexdigest() != digest:
                    raise HostError('ui_delta_changed')
                target = stage / relative; target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(replacements.get(relative, content))
            fixed, _, _ = fixed_package(context, manifest=manifest, code_dir=stage,
                                         ui_only=is_ui_only(manifest))
        if (set(fixed['files']) != set(before['files'])
                or any(fixed['files'][path] != (files[path]['sha256'] if path in files else digest)
                       for path, digest in before['files'].items())):
            raise HostError('ui_delta_invalid')
    source = existing_package['source']
    receipt = {'version': manifest.version, 'manifest_sha256': source['manifest_sha256'],
               'target_manifest_sha256': source['manifest_sha256'],
               'package_digest': fixed['digest'], 'old_instance_id': old_instance,
               'old_manifest_sha256': source['manifest_sha256'],
               'existing_package_source': 'current_fixed_ui',
               'base_package_digest': before['digest'],
               'base_manifest_sha256': source['manifest_sha256'], 'ui_files': files}
    receipt['fingerprint'] = hashlib.sha256(json.dumps({'binding': binding, 'receipt': receipt},
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {'binding': dict(binding), 'receipt': receipt, 'fixed': fixed,
            'manifest': manifest, 'source': source}
