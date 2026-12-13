"""Trusted material input declaration; never changes output/model budgets."""
import json
from collections.abc import Mapping

from .host import HostError

MIN_REQUEST_BYTES = 1024 * 1024
MAX_REQUEST_BYTES = 64 * MIN_REQUEST_BYTES
MAX_ADMIN_REQUEST_BYTES = 70 * MIN_REQUEST_BYTES
PROTOCOL_BYTES = 64 * 1024
DEFAULT_FRAME_BYTES = 16 * MIN_REQUEST_BYTES


def declared_request_bytes(metadata):
    settings = metadata.get('client_access', {}) if isinstance(metadata, Mapping) else {}
    value = settings.get('max_request_bytes') if isinstance(settings, Mapping) else None
    return value if type(value) is int and MIN_REQUEST_BYTES <= value <= MAX_REQUEST_BYTES else None


def declared_admin_request_bytes(metadata):
    """A bounded uplift for authenticated platform administrators only."""
    settings = metadata.get('client_access', {}) if isinstance(metadata, Mapping) else {}
    if not isinstance(settings, Mapping) or 'admin_max_request_bytes' not in settings:
        return None
    value = settings['admin_max_request_bytes']
    minimum = declared_request_bytes(metadata) or MIN_REQUEST_BYTES
    if type(value) is not int or not minimum <= value <= MAX_ADMIN_REQUEST_BYTES:
        raise HostError('invalid_admin_request_bytes')
    return value


def material_frame_limit(frame, request_bytes, *, direction, admin_request_bytes=None):
    """Check business payload separately, then permit only material invoke frames."""
    if frame.get('type') in ('progress', 'service_cancel'):
        return 1024
    # Only the authenticated parent creates request/principal frames. Peer RPCs
    # and business payload permissions never inherit this administrator uplift.
    if (direction == 'request' and frame.get('type') == 'request'
            and frame.get('operation') == 'invoke' and admin_request_bytes is not None):
        principal = frame.get('principal')
        permissions = principal.get('permissions') if isinstance(principal, dict) else None
        if isinstance(permissions, list) and 'platform:admin' in permissions:
            request_bytes = admin_request_bytes
    if request_bytes is None:
        return DEFAULT_FRAME_BYTES
    payload = None
    if direction == 'request' and frame.get('type') == 'request' and frame.get('operation') == 'invoke':
        payload = frame.get('payload')
    elif direction == 'peer' and frame.get('type') == 'service' and frame.get('service') == 'plugin_calls':
        wrapper = frame.get('payload')
        if isinstance(wrapper, dict) and wrapper.get('operation') == 'invoke':
            payload = wrapper.get('payload')
    if payload is None:
        return DEFAULT_FRAME_BYTES
    if not isinstance(payload, dict):
        raise HostError('invalid_process_frame')
    size = sum(len(chunk.encode('utf-8')) for chunk in
               json.JSONEncoder(ensure_ascii=False,allow_nan=False,separators=(',',':')).iterencode(payload))
    if size > request_bytes:
        raise HostError('process_frame_too_large')
    return size + PROTOCOL_BYTES
