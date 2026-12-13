"""Administrator-only coverage of registered, fixed translation resources."""
from hashlib import sha256
import json

from fastapi import Depends, HTTPException, Query, Response

from dsh_plugin_runtime.host import HostError
from dsh_plugin_runtime.localization_resources import LocalizationResourceError, SUPPORTED_LOCALES, parse_localization
from dsh_plugin_runtime.ui_assets import UiAssetError, fixed_localization_coverage


def _snapshot(get_host, locale, owner):
    try:
        revision, rows = get_host().localization_coverage_catalog()
    except HostError as exc:
        if str(exc) == 'localization_coverage_changed':
            raise HTTPException(409, 'localization_coverage_changed') from exc
        raise HTTPException(503, 'localization_coverage_unavailable') from exc
    except (RuntimeError, AttributeError, ValueError, PermissionError) as exc:
        raise HTTPException(503, 'localization_coverage_unavailable') from exc
    sources = [(key, manifest.version, source.generation if source else None)
               for key, (manifest, source) in sorted(rows.items())]
    encoded = json.dumps([revision, sources, locale, owner], separators=(',', ':')).encode()
    return sha256(encoded).hexdigest(), rows


def _keys(manifest, source, locale):
    try:
        return fixed_localization_coverage(manifest, source, locale)
    except (UiAssetError, LocalizationResourceError, HostError):
        return None


def _summary(owner, manifest, source, locale):
    declaration = parse_localization(manifest.metadata)
    row = {'owner': owner, 'namespace': declaration.namespace if declaration else None,
           'status': 'not_declared', 'resource_version': None,
           'base_key_count': None, 'missing_count': None, 'source': None}
    if declaration is None:
        return row
    checked = _keys(manifest, source, locale) if source else None
    if checked is None:
        row['status'] = 'unavailable'
        return row
    row.update(status='missing' if checked['missing_keys'] else 'complete',
               resource_version=checked['resource_version'], base_key_count=checked['base_key_count'],
               missing_count=len(checked['missing_keys']), source='fixed')
    return row


def create_handler(get_host, require_permission):
    def coverage(response: Response, locale: str = 'en',
                 owner: str | None = Query(None, pattern=r'^[a-z][a-z0-9_-]{0,63}$'),
                 limit: int = Query(10, ge=1, le=100),
                 cursor: str | None = Query(None, pattern=r'^[0-9a-f]{64}\.[0-9]{1,5}$'),
                 _account=Depends(require_permission('platform:admin'))):
        if locale not in SUPPORTED_LOCALES:
            raise HTTPException(422, 'unsupported_locale')
        revision, rows = _snapshot(get_host, locale, owner)
        offset = 0
        if cursor:
            previous, position = cursor.split('.')
            if previous != revision:
                raise HTTPException(409, 'localization_coverage_changed')
            offset = int(position)
        result = {'locale': locale}
        if owner is None:
            owners = sorted(rows)
            result['items'] = [_summary(key, *rows[key], locale) for key in owners[offset:offset + limit]]
            size = len(owners)
        else:
            pair = rows.get(owner)
            if pair is None or parse_localization(pair[0].metadata) is None:
                raise HTTPException(404, 'localization_coverage_owner_not_found')
            manifest, source = pair
            checked = _keys(manifest, source, locale) if source else None
            if checked is None:
                if cursor:
                    raise HTTPException(409, 'localization_coverage_changed')
                raise HTTPException(503, 'localization_coverage_unavailable')
            missing = checked['missing_keys']
            result.update(owner=owner, items=missing[offset:offset + limit])
            size = len(missing)
        if _snapshot(get_host, locale, owner)[0] != revision:
            raise HTTPException(409, 'localization_coverage_changed')
        following = offset + limit
        result['next_cursor'] = f'{revision}.{following}' if following < size else None
        response.headers['Cache-Control'] = 'private, no-store'
        return result

    return coverage
