"""Plain translation data from the already-selected UI/program publication only."""
from dataclasses import dataclass
from pathlib import PurePosixPath
import hashlib
import json
import re
from dsh_plugin_sdk.localization import SUPPORTED_LOCALES,BASE_LOCALE,MessageDescriptor

MAX_BUNDLE_BYTES=262144
_RESERVED={'common','platform','app','constructor','prototype','__proto__'}
_PATH=re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*\Z')
_KEY=re.compile(r'[A-Za-z][A-Za-z0-9_.-]{0,127}\Z')
_PARAM=re.compile(r'{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}',re.ASCII)
_PLURAL=re.compile(r'_(zero|one|two|few|many|other)\Z')

class LocalizationResourceError(ValueError):
    def __init__(self):super().__init__('invalid_localization_resource')

@dataclass(frozen=True)
class LocalizationDeclaration:
    namespace: str
    base_locale: str
    files: tuple[tuple[str,str],...]
    schema_version: int = 1

    def package_path(self, metadata, name):
        return (PurePosixPath(metadata['hosting']['ui']['module']).parent/name
                if self.schema_version == 1 else PurePosixPath(name))


def parse_localization(metadata):
    from .localization_metadata import validate_presentation_metadata
    try:validate_presentation_metadata(metadata)
    except (ValueError, TypeError):raise LocalizationResourceError() from None
    hosting=metadata.get('hosting',{})
    # Only the new optional field is validated here. This is not a new general
    # surface parser and does not change legacy mount/ref/capability semantics.
    surface=hosting.get('surface')
    if isinstance(surface,dict) and isinstance(surface.get('panels'),list):
        for panel in surface['panels']:
            if not isinstance(panel,dict) or 'title_descriptor' not in panel:continue
            try:
                descriptor=MessageDescriptor.from_dict(panel['title_descriptor'])
                if descriptor.namespace!=metadata.get('plugin_type') or descriptor.fallback!=panel.get('title'):
                    raise ValueError('invalid_panel_title')
            except (ValueError,TypeError):raise LocalizationResourceError() from None
    if 'localization' not in hosting:return None
    value=hosting['localization'];ui=hosting.get('ui');owner=metadata.get('plugin_type')
    if (type(value) is not dict or set(value)!={'schema_version','namespace','base_locale','locales'}
            or type(value['schema_version']) is not int or value['schema_version'] not in (1,2)
            or type(owner) is not str or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}',owner)
            or owner in _RESERVED or value['namespace']!=owner or value['base_locale']!=BASE_LOCALE
            or type(value['locales']) is not dict or not 1<=len(value['locales'])<=11
            or BASE_LOCALE not in value['locales']):raise LocalizationResourceError()
    if (value['schema_version']==2 and not ui and hosting.get('execution',{}).get('mode')!='process'
            and hosting.get('interface',{}).get('mode')!='config_only'):
        raise LocalizationResourceError()
    if value['schema_version']==1:
        if (type(ui) is not dict or type(ui.get('module')) is not str
                or type(ui.get('asset_files')) is not list):raise LocalizationResourceError()
        module=PurePosixPath(ui['module'])
        if (not _PATH.fullmatch(ui['module']) or module.is_absolute() or '..' in module.parts
                or module.suffix!='.js'):raise LocalizationResourceError()
    files=[];seen=set()
    for locale,name in value['locales'].items():
        if (locale not in SUPPORTED_LOCALES or type(name) is not str or len(name)>240
                or not _PATH.fullmatch(name) or PurePosixPath(name).suffix!='.json'
                or any(part in {'.','..','node_modules','vendor','src','tests','__pycache__'} for part in PurePosixPath(name).parts)
                or value['schema_version']==1 and name not in ui['asset_files']
                or name in seen):raise LocalizationResourceError()
        if value['schema_version']==2 and isinstance(ui,dict) and name in ui.get('asset_files',[]):
            if (PurePosixPath(ui.get('module','')).parent/name).as_posix()!=name:
                raise LocalizationResourceError()
        files.append((locale,name));seen.add(name)
    return LocalizationDeclaration(owner,BASE_LOCALE,tuple(sorted(files)),value['schema_version'])


def _unique(items):
    value={}
    for key,item in items:
        if key in value:raise LocalizationResourceError()
        value[key]=item
    return value


def _message_params(text):
    if (type(text) is not str or not text.strip() or len(text.encode('utf-16-le'))//2>16384
            or re.search(r'</?[A-Za-z][^>]*>|\$t\(|{{\s*-',text)):
        raise LocalizationResourceError()
    names=set(_PARAM.findall(text))
    if '{{' in _PARAM.sub('',text) or names & {'constructor','prototype','__proto__'}:
        raise LocalizationResourceError()
    return tuple(sorted(names))


def _read_bundle(raw,namespace,locale):
    if type(raw) is not bytes or not 0<len(raw)<=MAX_BUNDLE_BYTES:raise LocalizationResourceError()
    try:
        def constant(_):raise LocalizationResourceError()
        value=json.loads(raw.decode('utf-8'),object_pairs_hook=_unique,parse_constant=constant)
        if (type(value) is not dict or set(value)!={'schema_version','namespace','locale','resource_version','messages'}
                or type(value['schema_version']) is not int or value['schema_version']!=1
                or value['namespace']!=namespace or value['locale']!=locale
                or type(value['resource_version']) is not str or not 1<=len(value['resource_version'])<=256
                or type(value['messages']) is not dict or not 1<=len(value['messages'])<=5000):raise LocalizationResourceError()
        contracts={}
        for key,text in value['messages'].items():
            if (type(key) is not str or not _KEY.fullmatch(key)
                    or set(key.split('.')) & {'constructor','prototype','__proto__'}):raise LocalizationResourceError()
            canonical=_PLURAL.sub('',key);params=_message_params(text)
            if canonical in contracts and contracts[canonical]!=params:raise LocalizationResourceError()
            contracts[canonical]=params
        return value,contracts
    except (ValueError,UnicodeError,TypeError,RecursionError):raise LocalizationResourceError() from None


def _missing_keys(reference, translated):
    if any(key not in reference or reference[key] != params for key, params in translated.items()):
        raise LocalizationResourceError()
    return sorted(reference.keys() - translated.keys())


def localization_coverage(declaration, locale, read_asset):
    """Compare only one declared locale against the canonical Chinese key contract."""
    assets = dict(declaration.files)
    base, reference = _read_bundle(read_asset(assets[BASE_LOCALE]), declaration.namespace, BASE_LOCALE)
    if locale == BASE_LOCALE:
        version, translated = base['resource_version'], reference
    elif locale in assets:
        resource, translated = _read_bundle(read_asset(assets[locale]), declaration.namespace, locale)
        version = resource['resource_version']
    else:
        version, translated = None, {}
    return {'resource_version': version, 'base_key_count': len(reference),
            'missing_keys': _missing_keys(reference, translated)}


def validate_localization_values(metadata,values):
    declaration=parse_localization(metadata)
    if declaration is None:return {}
    parsed={};contracts={}
    for locale,name in declaration.files:
        raw=values.get(declaration.package_path(metadata,name).as_posix())
        value,params=_read_bundle(raw,declaration.namespace,locale)
        parsed[locale]={'asset':name,'sha256':hashlib.sha256(raw).hexdigest(),
            'resource_version':value['resource_version']}
        contracts[locale]=params
    reference=contracts[BASE_LOCALE]
    for locale,params in contracts.items():
        parsed[locale]['missing_keys'] = _missing_keys(reference, params)
    return parsed


def public_localization_index(metadata,checked,generation):
    declaration=parse_localization(metadata)
    if declaration is None:return None
    if type(generation) is not str or not re.fullmatch(r'[a-f0-9]{64}',generation):raise LocalizationResourceError()
    return {'schema_version':1,'namespace':declaration.namespace,'base_locale':BASE_LOCALE,
        'generation':generation,'locales':{locale:{key:row[key] for key in ('asset','sha256','resource_version')}
            for locale,row in checked.items()}}
