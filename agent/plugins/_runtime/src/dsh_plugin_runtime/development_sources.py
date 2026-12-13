"""Validate provenance only; no fetching, installation or executable instructions."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import PurePosixPath
import re
from urllib.parse import urlsplit


class SourceValidationError(ValueError):
    """Field locations are safe to return; source values may contain secrets."""


def _reject(field: str) -> None:
    raise SourceValidationError(f'invalid_development_sources: {field}')


def _text(value, field: str, limit: int = 2048) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or any(ord(c) < 32 for c in value):
        _reject(field)


def _relative(value, field: str) -> None:
    _text(value, field)
    path = PurePosixPath(value)
    if (path.is_absolute() or '\\' in value or ':' in value or value in ('.', '..')
            or '..' in path.parts or value.startswith('/') or value != str(path)):
        _reject(field)


def _https(value, field: str) -> None:
    _text(value, field)
    try:
        url = urlsplit(value)
        hostname = url.hostname
        # Access .port so malformed ports also fail validation.
        port = url.port
        if (url.scheme != 'https' or not hostname or url.username is not None or url.password is not None
                or any(c.isspace() for c in value) or '\\' in value or '%' in hostname
                or port is not None and not 1 <= port <= 65535):
            _reject(field)
    except ValueError:
        _reject(field)


def _timestamp(value, field: str, nullable: bool = False) -> None:
    if value is None and nullable:
        return
    _text(value, field, 64)
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            _reject(field)
    except ValueError:
        _reject(field)


def validate_development_sources(raw) -> dict | None:
    """Return a detached schema-1 snapshot; None means legacy missing metadata.

    A malformed nonempty record is never downgraded to 'unknown source'. The
    caller must fail registration and preserve its previously saved version.
    File locations are package relative, not links to the developer's machine.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != {'schema_version', 'sources'}:
        _reject('schema')
    if type(raw['schema_version']) is not int or raw['schema_version'] != 1:
        _reject('schema_version')
    sources = raw['sources']
    if not isinstance(sources, list) or len(sources) > 32:
        _reject('sources')
    fields = {'id', 'name', 'author', 'source_kind', 'repository_url', 'source_path', 'revision_url',
              'source_version', 'commit', 'source_sha256', 'license', 'relation', 'usage',
              'reviewed_at', 'adopted_at', 'changes'}
    ids = set()
    for index, source in enumerate(sources):
        prefix = f'sources[{index}]'
        if not isinstance(source, dict) or set(source) != fields:
            _reject(prefix)
        pid = source['id']
        if not isinstance(pid, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', pid) or pid in ids:
            _reject(prefix + '.id')
        ids.add(pid)
        for name in ('name', 'author', 'source_kind', 'license', 'relation', 'usage'):
            _text(source[name], prefix + '.' + name)
        for name in ('repository_url', 'revision_url'):
            _https(source[name], prefix + '.' + name)
        _relative(source['source_path'], prefix + '.source_path')
        if source['source_version'] is not None:
            _text(source['source_version'], prefix + '.source_version', 128)
        for name, pattern in (('commit', r'(?:[0-9a-f]{40}|[0-9a-f]{64})'), ('source_sha256', r'[0-9a-f]{64}')):
            value = source[name]
            if value is not None and (not isinstance(value, str) or not re.fullmatch(pattern, value)):
                _reject(prefix + '.' + name)
        _timestamp(source['reviewed_at'], prefix + '.reviewed_at')
        _timestamp(source['adopted_at'], prefix + '.adopted_at', nullable=True)
        changes = source['changes']
        kinds = ('adopted', 'modified', 'excluded', 'preserved')
        if not isinstance(changes, dict) or set(changes) != set(kinds):
            _reject(prefix + '.changes')
        for kind in kinds:
            entries = changes[kind]
            location = prefix + '.changes.' + kind
            if not isinstance(entries, list) or len(entries) > 32:
                _reject(location)
            for change in entries:
                if not isinstance(change, dict) or set(change) != {'summary', 'reason', 'files'}:
                    _reject(location)
                _text(change['summary'], location + '.summary')
                _text(change['reason'], location + '.reason')
                files = change['files']
                if not isinstance(files, list) or not files or len(files) > 64:
                    _reject(location + '.files')
                for file in files:
                    _relative(file, location + '.files')
    return deepcopy(raw)


def manifest_source_snapshot(metadata: dict) -> dict:
    """Hash the canonical manifest only, never claim a package or memory hash."""
    pid, version = metadata.get('plugin_type'), metadata.get('version')
    if not isinstance(pid, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', pid):
        _reject('plugin_id')
    _text(version, 'plugin_version', 128)
    sources = validate_development_sources(metadata.get('development_sources'))
    encoded = json.dumps(metadata, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return {'schema_version': 1, 'plugin_id': pid, 'plugin_version': version,
            'manifest_sha256': hashlib.sha256(encoded.encode('utf-8')).hexdigest(),
            'development_sources': sources}


def validate_source_snapshot(raw: dict) -> dict:
    fields = {'schema_version', 'plugin_id', 'plugin_version', 'manifest_sha256', 'development_sources'}
    if not isinstance(raw, dict) or set(raw) != fields or type(raw['schema_version']) is not int or raw['schema_version'] != 1:
        _reject('snapshot')
    if not isinstance(raw['plugin_id'], str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', raw['plugin_id']):
        _reject('plugin_id')
    _text(raw['plugin_version'], 'plugin_version', 128)
    if not isinstance(raw['manifest_sha256'], str) or not re.fullmatch(r'[0-9a-f]{64}', raw['manifest_sha256']):
        _reject('manifest_sha256')
    validate_development_sources(raw['development_sources'])
    return deepcopy(raw)
