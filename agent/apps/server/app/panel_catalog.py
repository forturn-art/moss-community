"""Public panel display metadata only; never infers execution permission."""
import re
from dsh_plugin_sdk.localization import normalize_message_metadata

_ID = re.compile(r'[a-z][a-z0-9_-]{0,63}\Z')
_FIELDS = ('id', 'type', 'title', 'icon', 'mount', 'ref_schema', 'capabilities')


def panel_owner(row):
    for field in ('hosted_plugin_id', 'front_key', 'plugin_type', 'plugin'):
        value = row.get(field)
        if isinstance(value, str) and _ID.fullmatch(value):
            return value
    value = row.get('id')
    return value if (row.get('kind') in ('system', 'package') and isinstance(value, str)
                     and _ID.fullmatch(value)) else None


def project_surface_panels(surface, owner):
    if (not isinstance(surface, dict) or surface.get('schema_version') != 1
            or not isinstance(surface.get('panels'), list)):
        return []
    result = []
    for panel in surface['panels']:
        if not isinstance(panel, dict):
            continue
        item = {key: panel[key] for key in _FIELDS if key in panel}
        if not isinstance(item.get('id'), str) or not isinstance(item.get('mount'), str):
            continue
        message = normalize_message_metadata({'message_descriptor': panel.get('title_descriptor')}, owner)
        descriptor = message.get('message_descriptor')
        if descriptor and descriptor['fallback'] == item.get('title'):
            item['title_descriptor'] = descriptor
        result.append(item)
    return result
