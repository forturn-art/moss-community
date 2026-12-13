"""Manifest-driven, read-only governance. No business calls or application imports."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import re
import time
from pathlib import PurePosixPath

from .public_services import catalog_for, ServiceContractError, parse_interfaces


class MethodContractError(ValueError):
    pass


class OwnershipContractError(ValueError):
    pass


def ownership_catalog(metadata):
    """Descriptive source inventory only; never grants access or executes locations."""
    governance = metadata.get('hosting', {}).get('governance', {})
    if not isinstance(governance, dict) or 'implementation_ownership' not in governance:
        return None
    raw = governance['implementation_ownership']
    invalid = 'invalid_ownership_contract'
    if (not isinstance(raw, dict)
            or set(raw) != {'schema_version', 'coverage', 'reviewed_at', 'items'}
            or type(raw['schema_version']) is not int or raw['schema_version'] != 1
            or raw['coverage'] not in ('partial', 'complete')
            or not isinstance(raw['reviewed_at'], str)
            or not isinstance(raw['items'], list) or len(raw['items']) > 128):
        raise OwnershipContractError(invalid)
    try:
        reviewed = datetime.fromisoformat(raw['reviewed_at'].replace('Z', '+00:00'))
        if reviewed.tzinfo is None:
            raise ValueError
    except ValueError:
        raise OwnershipContractError(invalid) from None
    ids = set()
    kinds = {'plugin_specific', 'platform_foundation', 'compatibility_bridge',
             'repository_coupling', 'historical_reference'}
    statuses = {'pending_migration', 'pending_decision', 'retained', 'unconnected',
                'removed', 'migrated'}
    fields = {'id', 'label', 'owner', 'locations', 'kind', 'status', 'exit_condition'}
    for item in raw['items']:
        if (not isinstance(item, dict) or set(item) != fields
                or not isinstance(item['id'], str) or not _ID.fullmatch(item['id'])
                or item['id'] in ids
                or any(not isinstance(item[k], str) or not item[k].strip()
                       or len(item[k]) > limit or any(ord(c) < 32 for c in item[k])
                       for k, limit in [('label', 240), ('owner', 120), ('exit_condition', 1600)])
                or not isinstance(item['kind'], str) or item['kind'] not in kinds
                or not isinstance(item['status'], str) or item['status'] not in statuses
                or not isinstance(item['locations'], list) or not 1 <= len(item['locations']) <= 16):
            raise OwnershipContractError(invalid)
        ids.add(item['id'])
        for location in item['locations']:
            if (not isinstance(location, str) or not location or len(location) > 400
                    or any(ord(c) < 32 for c in location) or '\\' in location or ':' in location
                    or location.startswith('/') or any(p in ('', '.', '..') for p in location.split('/'))):
                raise OwnershipContractError(invalid)
    return deepcopy(raw)


_ID = re.compile(r'[a-z][a-z0-9_-]{0,63}')
_EXPORT = re.compile(r'[A-Za-z_$][A-Za-z0-9_$]*')
_SETTING = re.compile(r'[a-z][a-z0-9_]{0,63}')


def internal_ai_catalog(metadata):
    """Safe internal-use inventory, backed by the plugin's existing settings."""
    hosting=metadata.get('hosting',{})
    if 'ai_uses' not in hosting:return None
    raw=hosting['ai_uses'];invalid='invalid_internal_ai_contract'
    if (not isinstance(raw,dict) or set(raw)!={'schema_version','settings','items'}
            or type(raw['schema_version']) is not int or raw['schema_version']!=1
            or raw['settings']!={'service':'platform.plugin.settings.v1'}
            or not isinstance(raw['items'],list) or not 1<=len(raw['items'])<=32):
        raise MethodContractError(invalid)
    interfaces=parse_interfaces(metadata)
    if not {'platform.plugin.settings.v1','platform.models.complete.v1'}<=set((interfaces or {}).get('consumes',[])):
        raise MethodContractError(invalid)
    from .configuration import validate_configuration, is_nonsecret_configuration_field
    schema=hosting.get('tenant_settings',{}).get('schema',{})
    ids=set();keys=set()
    for item in raw['items']:
        if (not isinstance(item,dict) or set(item)!={'id','label','description','config_key','parameter_schema'}
                or not isinstance(item['id'],str) or not _ID.fullmatch(item['id']) or item['id'] in ids
                or not isinstance(item['config_key'],str) or not _SETTING.fullmatch(item['config_key']) or item['config_key'] in keys
                or any(not isinstance(item[k],str) or not item[k].strip() or len(item[k])>limit for k,limit in [('label',160),('description',1600)])
                or not isinstance(item['parameter_schema'],dict)
                or set(item['parameter_schema'])-{'model_id','reasoning_effort','output_limit','temperature'}):
            raise MethodContractError(invalid)
        field=schema.get(item['config_key'],{})
        if (not is_nonsecret_configuration_field(item['config_key'],field) or field.get('type')!='object'
                or field.get('properties')!=item['parameter_schema']):raise MethodContractError(invalid)
        try:validate_configuration(item['parameter_schema'],{})
        except ValueError:raise MethodContractError(invalid) from None
        ids.add(item['id']);keys.add(item['config_key'])
    return deepcopy(raw)


def method_catalog(metadata):
    """Optional v1 contract; missing means legacy, never invent a default method."""
    hosting = metadata.get('hosting', {})
    internal_ai_catalog(metadata)
    if 'methods' not in hosting:
        return {'schema_version': 1, 'mode': 'legacy', 'items': [], 'settings': None}
    raw = hosting['methods']
    if (not isinstance(raw, dict) or raw.keys() - {'schema_version', 'items', 'settings'}
            or type(raw.get('schema_version')) is not int or raw['schema_version'] != 1
            or not isinstance(raw.get('items'), list) or not 1 <= len(raw['items']) <= 32):
        raise MethodContractError('invalid_method_contract')
    settings = raw.get('settings')
    if settings is not None:
        if (not isinstance(settings, dict) or settings.keys() - {'service', 'default_key', 'enabled_key'}
                or settings.get('service') != 'platform.plugin.settings.v1'
                or any(not isinstance(v, str) or not _SETTING.fullmatch(v)
                       for k, v in settings.items() if k != 'service')):
            raise MethodContractError('invalid_method_settings')
        declared = parse_interfaces(metadata)
        if declared is None or settings['service'] not in declared['consumes']:
            raise MethodContractError('invalid_method_settings_interface')
    ui = hosting.get('ui')
    if ui is not None:
        if not isinstance(ui, dict): raise MethodContractError('invalid_method_ui')
        module = ui.get('module')
        if (not isinstance(module, str) or '\\' in module or ':' in module
                or PurePosixPath(module).is_absolute() or '..' in PurePosixPath(module).parts
                or PurePosixPath(module).suffix != '.js'
                or not re.fullmatch(r'[A-Za-z0-9_.-]+\.js', PurePosixPath(module).name)):
            raise MethodContractError('invalid_method_ui_module')
        for view in ('front', 'admin'):
            export = ui.get(view)
            if export is not None and (not isinstance(export, str) or not _EXPORT.fullmatch(export)):
                raise MethodContractError('invalid_method_ui_export')
    from .localization_metadata import validate_method_descriptors
    try: validate_method_descriptors(metadata)
    except (ValueError, TypeError): raise MethodContractError('invalid_method_descriptor') from None
    items, ids = [], set()
    for item in raw['items']:
        if (not isinstance(item, dict) or item.keys() - {'id', 'label', 'description', 'enabled_key', 'views', 'label_descriptor', 'description_descriptor'}
                or not isinstance(item.get('id'), str) or not _ID.fullmatch(item['id'])
                or item['id'] in ids or not isinstance(item.get('label'), str) or not item['label'].strip()
                or not isinstance(item.get('description', ''), str)):
            raise MethodContractError('invalid_method_item')
        ids.add(item['id'])
        enabled = item.get('enabled_key')
        if enabled is not None and (settings is None or not isinstance(enabled, str) or not _SETTING.fullmatch(enabled)):
            raise MethodContractError('invalid_method_setting_reference')
        views = item.get('views', {})
        if not isinstance(views, dict) or views.keys() - {'front', 'admin'}:
            raise MethodContractError('invalid_method_views')
        if any(value is not None for value in views.values()) and ui is None:
            raise MethodContractError('invalid_method_ui_missing')
        if any(value is not None and (not isinstance(value, str) or not _EXPORT.fullmatch(value))
               for value in views.values()):
            raise MethodContractError('invalid_method_ui_export')
        items.append({key: deepcopy(value) for key, value in item.items()
                      if key not in ('label_descriptor', 'description_descriptor')})
    return {'schema_version': 1, 'mode': 'declared', 'items': items, 'settings': deepcopy(settings)}


def method_view(metadata, method_id, view):
    """Missing inherits shared; explicit null removes a view. Never infer admin."""
    if view not in ('front', 'admin'): raise ValueError('invalid_view')
    methods = method_catalog(metadata)
    item = None
    if method_id is not None:
        item = next((m for m in methods['items'] if m['id'] == method_id), None)
        if item is None: raise ValueError('unknown_method')
    ui = metadata.get('hosting', {}).get('ui') or {}
    overrides = item.get('views', {}) if item else {}
    export = overrides[view] if view in overrides else ui.get(view)
    if export is None: return None
    return {'module': 'assets/' + PurePosixPath(ui['module']).name, 'export': export,
            'source': 'method' if view in overrides else 'shared', 'method_id': method_id, 'view': view}


def _snapshot(host, pid):
    native = getattr(host, 'manifest_snapshot', None)
    if callable(native):
        return native(pid)
    # Copy only published manifest facts under the host lock; no service objects escape.
    with host._guard:
        registered = host.manifests.get(pid)
        if registered is None: raise KeyError(pid)
        loaded = host._factory_manifests.get(pid) if pid in host.instances else None
        return registered, loaded, deepcopy(host.states.get(pid, {})), host.development_sources(pid)


def governance_catalog(host, pid):
    registered, loaded, state, sources = _snapshot(host, pid)
    manifest = loaded or registered
    from .localization_metadata import strip_presentation
    metadata = strip_presentation(manifest.metadata)
    result = method_catalog(metadata)
    result['ai_uses']=internal_ai_catalog(metadata)
    background=metadata.get('hosting',{}).get('background_actions',{})
    result['background_actions']=list(background) if isinstance(background,dict) else []
    for item in result['items']:
        item['resolved_views'] = {v: method_view(metadata, item['id'], v) for v in ('front', 'admin')}
    result.update(plugin_id=pid, registered_version=registered.version,
                  loaded_version=loaded.version if loaded else None, state=state.get('state', 'stopped'),
                  registered_sha256=(sources['registered'] or {}).get('manifest_sha256'),
                  loaded_sha256=(sources['loaded'] or {}).get('manifest_sha256'),
                  execution_instance_id=state.get('execution_instance_id') if sources.get('loaded') else None)
    from .localization_metadata import project_presentation
    return project_presentation(result, host, pid, method_catalog=True)


def _binding_reason(host, manifest, row):
    if getattr(host, 'native_lifecycle', False) is True:
        return row.get('reason') or ('native_dependency_bound' if row['status'] == 'bound' else 'native_dependency_unavailable')
    consumes = [row['interface']]
    declared = parse_interfaces(manifest.metadata)
    # Peer process transport is authorized by the complete original declaration.
    # Preserve that prerequisite while still checking this row independently.
    invocation = 'platform.plugins.invoke.v1'
    if invocation not in consumes and invocation in (declared or {}).get('consumes', ()):
        consumes.append(invocation)
    metadata = {'hosting': {'dependencies': list(manifest.dependencies),
                           'public_interfaces': {'consumes': consumes}}}
    try:
        catalog_for(host.services).validate(metadata, host._service_peers(manifest, strict=False),
            mode=manifest.metadata.get('hosting', {}).get('execution', {}).get('mode', 'in_process'))
    except ServiceContractError as exc:
        return str(exc).split(':', 1)[0]
    return row['reason']


def package_metadata_check(manifest):
    """Read only owned build metadata; this cannot prove an independent build."""
    if manifest.interface_mode == 'config_only':
        return 'not_applicable', 'configuration_only', '纯配置对象无独立业务包要求'
    path = manifest.plugin_dir / 'pyproject.toml'
    if not path.exists():
        return 'unverified', 'package_metadata_missing', '尚无独立包清单；不能据此认定已解耦'
    if not path.resolve().is_relative_to(manifest.plugin_dir):
        return 'failed', 'package_metadata_outside_plugin', '包清单必须位于插件自身目录'
    try:
        import tomllib
        from packaging.requirements import Requirement
        from packaging.utils import canonicalize_name
        from . import __version__
        from dsh_plugin_sdk import __version__ as public_sdk_version
        if not path.is_file() or path.stat().st_size > 65536:
            raise ValueError()
        project = tomllib.loads(path.read_text(encoding='utf-8')).get('project')
        if (not isinstance(project, dict) or not isinstance(project.get('name'), str)
                or not project['name'].strip() or not isinstance(project.get('version'), str)):
            raise ValueError()
        if project['version'] != manifest.version:
            return 'failed', 'package_version_mismatch', '构建包版本与插件清单版本不一致'
        requirements = project.get('dependencies', [])
        if not isinstance(requirements, list) or not all(isinstance(value, str) for value in requirements):
            raise ValueError()
        for value in requirements:
            requirement = Requirement(value)
            if requirement.marker and not requirement.marker.evaluate():
                continue
            versions = {'dsh-plugin-runtime': __version__, 'dsh-plugin-sdk': public_sdk_version}
            name = canonicalize_name(requirement.name)
            if name in versions:
                if requirement.url or not requirement.specifier or versions[name] not in requirement.specifier:
                    return 'failed', 'package_runtime_incompatible', '声明的公共SDK与当前宿主不兼容或未限定版本'
        return 'passed', 'package_metadata_consistent', '包清单与当前版本一致；没有执行构建或安装'
    except (OSError, UnicodeError, ValueError, TypeError):
        return 'failed', 'package_metadata_invalid', '独立包清单无法解析或字段不完整'


def baseline_check(host, pid, principal, method_id=None):
    """Automatic baseline facts, not business execution, active probes or saved evidence."""
    from .host import require_principal
    require_principal(principal)
    started = time.monotonic()
    registered, loaded, state, sources = _snapshot(host, pid)
    manifest = loaded or registered
    methods = method_catalog(manifest.metadata)
    if method_id is not None and not any(m['id'] == method_id for m in methods['items']):
        raise ValueError('unknown_method')
    checks = []
    def add(key, label, status, code, summary):
        checks.append({'id': key, 'label': label, 'status': status, 'code': code, 'summary': summary})
    add('declaration', '清单与方法声明', 'passed', 'declaration_valid', '当前宿主已解析公开声明')
    package_status, package_code, package_summary = package_metadata_check(manifest)
    add('package_metadata', '独立包声明与版本', package_status, package_code, package_summary)
    add('independent_build', '干净目录独立构建',
        'not_applicable' if manifest.interface_mode == 'config_only' else 'unverified',
        'configuration_only' if manifest.interface_mode == 'config_only' else 'independent_build_not_checked',
        '纯配置对象无业务构建要求' if manifest.interface_mode == 'config_only' else '须另验固定公共依赖、包内入口与业务；清单一致不等于构建通过')
    permitted = (set(registered.required_permissions) | set(manifest.required_permissions)).issubset(principal.permissions)
    add('permission', '当前账号调用权限', 'passed' if permitted else 'blocked',
        'permission_allowed' if permitted else 'permission_required', '当前登录身份满足权限' if permitted else '缺少插件要求的权限')
    native = getattr(host, 'native_lifecycle', False) is True
    running = loaded is not None and (state.get('state') == 'ACTIVE' and state.get('observation', {}).get('status') == 'fresh'
                                     if native else state.get('state') in ('ready', 'degraded'))
    unavailable_summary = {
        'failed': '插件实例发生故障；需恢复后重新核验，不代表被人工停用',
        'quarantined': '插件实例已隔离；需解除隔离后重新核验',
        'stopped': '插件已停用，业务调用受阻；原数据保留',
    }.get(state.get('state'), '插件尚未装载或未就绪')
    ready = running and (native or state.get('state') == 'ready')
    add('runtime', '原生装配状态' if native else '运行与最近健康采样', 'passed' if ready else 'blocked',
        'runtime_active' if native and ready else 'runtime_ready' if ready else 'plugin_unavailable',
        'Cordis实际已加载；业务可用与账号挂载尚需独立核验' if native and ready else '生命周期健康采样就绪，不代表业务正确' if running else unavailable_summary)
    rs, ls = sources.get('registered') or {}, sources.get('loaded') or {}
    same = bool(loaded and rs.get('manifest_sha256') and rs.get('manifest_sha256') == ls.get('manifest_sha256'))
    source_unknown = native and not (rs.get('manifest_sha256') and ls.get('manifest_sha256'))
    add('loaded_source', '登记与实际装载一致', 'unverified' if source_unknown else 'passed' if same else 'failed' if loaded else 'unverified',
        'source_fingerprint_unverified' if source_unknown else 'loaded_source_current' if same else 'loaded_source_stale' if loaded else 'plugin_not_loaded',
        '原生运行未提供同实例清单指纹，不凭ACTIVE认定来源已验证' if source_unknown else '登记和装载清单指纹一致' if same else '清单已变更，需要装载后重新核验' if loaded else '没有装载版本证据')
    instance = None if native else host.instances.get(pid)
    mode = manifest.interface_mode
    entry = mode == 'config_only' or (host.can_invoke(pid) if native else instance is not None and (callable(getattr(instance, 'call', None))
                                                             or callable(getattr(instance, mode, None))))
    add('entrypoint', '业务入口存在', 'not_applicable' if mode == 'config_only' else 'passed' if entry else 'failed' if running else 'unverified',
        'configuration_only' if mode == 'config_only' else 'entrypoint_present' if entry else 'entrypoint_missing',
        '纯配置插件无业务调用入口' if mode == 'config_only' else '原生公开调用准入就绪，没有执行业务' if native else '仅检查入口存在，没有执行业务')
    native_states = host.status() if native else {}
    from .public_services import parse_optional_dependencies
    optional = parse_optional_dependencies(manifest.metadata)['plugins'] if native else ()
    for dependency in manifest.dependencies:
        dep_state = native_states.get(dependency, {})
        active = (dep_state.get('state') == 'ACTIVE' and dep_state.get('observation', {}).get('status') == 'fresh'
                  if native else dependency in host.instances and host.states.get(dependency, {}).get('state') in ('ready', 'degraded'))
        add('dependency:' + dependency, '依赖 ' + dependency, 'passed' if active else 'unverified' if dependency in optional else 'failed',
            'dependency_ready' if active else 'dependency_unavailable', '依赖已装载' if active else '依赖缺失或停用')
    binding = host.public_services(pid)
    compatibility_services = []
    for row in binding['bindings']:
        explicit = row['interface'] in binding['declared'].get('consumes', [])
        if not explicit:
            compatibility_services.append({'interface':row['interface'],'status':'unverified'})
            continue
        reason = _binding_reason(host, manifest, row) if explicit else row['reason']
        stopped_caller = row['status'] == 'stopped' and reason == 'plugin_not_running'
        status = 'blocked' if stopped_caller else 'passed' if row['status'] == 'bound' else 'unverified' if row['status'] == 'compatibility' else 'unverified' if native and row.get('required') is False else 'failed'
        add('binding:' + row['interface'], '接线 ' + row['interface'], status,
            reason, '调用方状态受阻：'+unavailable_summary+'；不代表目标接口不存在' if stopped_caller else '仅装配检查；业务调用未验证' if status == 'passed' else '兼容接入未声明' if row['status'] == 'compatibility' else '接口未就绪或不受支持')
        if (row.get('kind') == 'plugin' if native else row['scope'] == 'plugin') and row['status'] == 'bound' and row.get('provider'):
            try:
                peer_registered, peer_loaded, _, _ = _snapshot(host, row['provider'])
                requirements = set(peer_registered.required_permissions)
                requirements.update(peer_loaded.required_permissions if peer_loaded else ())
                allowed = requirements.issubset(principal.permissions)
                add('binding_permission:' + row['interface'], '目标调用权限 ' + row['provider'],
                    'passed' if allowed else 'blocked',
                    'permission_allowed' if allowed else 'permission_required',
                    '当前账号满足目标清单权限；业务动作仍未验证' if allowed else '接口已接线，但当前账号缺少目标插件要求的权限')
            except KeyError:
                add('binding_permission:' + row['interface'], '目标调用权限', 'unverified',
                    'permission_not_checked', '目标清单已变化；请重新运行检查')
    ui = manifest.metadata.get('hosting', {}).get('ui')
    if isinstance(ui, dict):
        path = (manifest.plugin_dir / ui.get('module', '')).resolve()
        exists = path.is_relative_to(manifest.plugin_dir) and path.is_file() and path.suffix == '.js'
        add('ui_artifact', '前后台界面产物', 'passed' if exists else 'failed',
            'ui_artifact_present' if exists else 'ui_artifact_missing', '公开界面产物存在' if exists else '界面产物缺失或路径非法')
        add('ui_mount', '界面挂载运行', 'unverified', 'ui_runtime_not_checked', '挂载和交互仍需浏览器验证')
    else:
        legacy = manifest.governance.get('has_front') or manifest.governance.get('has_admin')
        add('ui_artifact', '前后台界面产物', 'unverified' if legacy else 'not_applicable',
            'ui_surface_not_declared' if legacy else 'no_ui', '未声明专用界面；共性治理由平台提供，专业页面归属仍需核验' if legacy else '插件未提供界面')
    config = {'source': 'not_declared', 'revision': None, 'method_id': method_id, 'configured': None}
    settings = methods['settings']
    if settings and permitted:
        try:
            binding_row = next((row for row in binding['bindings'] if row['interface'] == settings['service']), None)
            if not binding_row or binding_row['status'] != 'bound' or _binding_reason(host, manifest, binding_row) != binding_row['reason']:
                raise ValueError('settings_not_bound')
            provider = host.services.get('plugin_settings')
            stored = provider.get_state(pid, principal.tenant_id) if provider is not None else None
            if not stored: raise ValueError('settings_not_supported')
            values = stored['config']
            configured = stored.get('configured') is True
            config.update(source='tenant_settings' if configured else 'platform_defaults', revision=stored['revision'], configured=configured)
            source_text = '租户已保存设置' if configured else '系统默认值（租户未保存覆盖）'
            enabled_key = settings.get('enabled_key')
            if enabled_key:
                value = values.get(enabled_key)
                add('tenant_enabled', '当前租户启用', 'passed' if value is True else 'blocked' if value is False else 'failed',
                    'tenant_enabled' if value is True else 'tenant_disabled' if value is False else 'invalid_setting_type', ('本租户已停用；' + source_text) if value is False else source_text)
            default = values.get(settings.get('default_key')) if settings.get('default_key') else None
            chosen = method_id or default
            config['method_id'] = chosen
            ids = {m['id'] for m in methods['items']}
            if settings.get('default_key'):
                add('default_method', '当前有效默认方法', 'passed' if default in ids else 'failed',
                    'default_method_valid' if default in ids else 'default_method_invalid', source_text + '；默认方法必须指向已声明方法')
            if chosen is None and not settings.get('default_key'):
                candidates = [values.get(item['enabled_key']) for item in methods['items'] if item.get('enabled_key')]
                if candidates:
                    valid = all(type(value) is bool for value in candidates)
                    available = valid and any(candidates)
                    add('method_candidates', '已启用备选方法', 'passed' if available else 'blocked' if valid else 'failed',
                        'method_candidate_available' if available else 'no_method_enabled' if valid else 'invalid_setting_type',
                        '沿插件已有选择策略；本次不指定默认' if available else '没有可用方法或开关类型错误')
            # Check selected/default flags, exposing no unrelated settings or values.
            for item in methods['items']:
                if item['id'] not in {chosen, default} or not item.get('enabled_key'): continue
                value = values.get(item['enabled_key'])
                add('method_enabled:' + item['id'], '方法 ' + item['label'], 'passed' if value is True else 'blocked' if value is False else 'failed',
                    'method_enabled' if value is True else 'method_disabled' if value is False else 'invalid_setting_type', ('本租户未启用此方法；' + source_text) if value is False else source_text)
            add('configuration_read', '可信作用域配置读取', 'passed', 'configuration_read', '配置只读，未提交任何修改')
        except Exception:
            add('configuration_read', '可信作用域配置读取', 'failed', 'configuration_unavailable', '当前配置无法核验，未执行业务')
    elif settings:
        add('configuration_read', '可信作用域配置读取', 'blocked', 'permission_required', '无调用权限，不读取配置')
    else:
        add('configuration_read', '配置读取覆盖', 'unverified', 'configuration_not_declared', '尚未声明配置消费者，不猜测作用域')
    add('consumer_execution', '对话与其他插件实际消费', 'unverified', 'consumer_execution_not_checked', '本次不执行业务，实际消费证据单独验收')
    if config['source'] in ('tenant_settings', 'platform_defaults'):
        try:
            latest_config = provider.get_state(pid, principal.tenant_id)
            if not latest_config or latest_config.get('revision') != config['revision']:
                add('configuration_consistency', '检查期间配置稳定', 'failed', 'configuration_changed', '配置已变化，请重新检查')
        except Exception:
            add('configuration_consistency', '检查期间配置稳定', 'failed', 'configuration_unavailable', '配置无法回读，请重新检查')
    _, latest_loaded, latest_state, latest_sources = _snapshot(host, pid)
    if (latest_sources != sources or latest_loaded is not loaded or latest_state.get('state') != state.get('state')
            or native and (latest_state.get('instance') != state.get('instance')
                or latest_state.get('execution_instance_id') != state.get('execution_instance_id'))):
        add('snapshot_consistency', '检查期间版本稳定', 'failed', 'snapshot_changed', '运行或登记发生变化，请重新检查')
    statuses = {c['status'] for c in checks}
    status = 'blocked' if 'blocked' in statuses else 'failed' if 'failed' in statuses else 'passed'
    return {'schema_version': 1, 'plugin_id': pid, 'status': status, 'baseline_passed': status == 'passed',
            'compatibility_services':compatibility_services, 'business_verified': False, 'complete': not bool(statuses & {'unverified', 'blocked', 'failed'}),
            'checked_at': datetime.now(timezone.utc).isoformat(), 'elapsed_ms': round((time.monotonic() - started) * 1000, 2),
            'registered_version': registered.version, 'loaded_version': loaded.version if loaded else None,
            'registered_sha256': rs.get('manifest_sha256'), 'loaded_sha256': ls.get('manifest_sha256'),
            'runtime_state': state.get('state', 'stopped'), 'configuration': config, 'checks': checks}


def wiring_snapshot(host):
    """One graph/list projection. Structural edges are not actual call tracing."""
    if getattr(host, 'native_lifecycle', False) is True:
        return host.wiring_snapshot()
    with host._guard:
        inventory = host.inventory()
        effective = {pid: (host._factory_manifests.get(pid) if pid in host.instances else None) or host.manifests[pid]
                     for pid in inventory}
        nodes = {pid: {'id': pid, 'kind': 'plugin', 'label': row['label'], 'state': row['state'],
                       'contract_status': 'not_required' if effective[pid].interface_mode == 'config_only' else 'declared' if parse_interfaces(effective[pid].metadata) is not None else 'legacy_undeclared',
                       'registered_version': row['version'], 'loaded_version': host._factory_manifests[pid].version if pid in host.instances and pid in host._factory_manifests else None}
                 for pid, row in inventory.items()}
        nodes['dialogue'] = {'id': 'dialogue', 'kind': 'application', 'label': '对话主程序', 'state': 'unverified'}
        edges = []
        for pid, manifest in host.manifests.items():
            live = host._factory_manifests.get(pid) if pid in host.instances else None
            current = live or manifest
            for target in current.dependencies:
                if target not in nodes:
                    nodes[target] = {'id': target, 'kind': 'missing', 'label': target + '（未登记）', 'state': 'missing'}
                state = nodes[target]['state']
                status = 'available' if state in ('ready', 'degraded') else 'missing' if state == 'missing' else 'stopped' if state == 'stopped' else 'unavailable'
                edges.append({'id': pid + ':dependency:' + target, 'source': pid, 'target': target, 'kind': 'dependency',
                              'status': status, 'evidence': 'declared_dependency', 'business_verified': False})
            from .connections import platform_calls, is_native_model_call, is_native_budget_call
            for row in platform_calls(current.metadata):
                native = is_native_model_call(row)
                budget_read = is_native_budget_call(row)
                if native or budget_read:
                    nodes.setdefault('dsh-runtime', {'id': 'dsh-runtime', 'kind': 'application', 'label': 'DSH 原生运行时', 'state': 'unverified'})
                    target = 'dsh-runtime'
                    status = 'unverified'
                    kind = 'runtime_budget_read' if budget_read else 'native_model_call'
                    reason = ('只读执行时限声明；不调用模型，不代表实际预算消费已验证' if budget_read else '原生 DSH 调用声明；不代表模型选择、调用方式或业务已验证')
                else:
                    target = row['target']
                    if target not in nodes:
                        nodes[target] = {'id': target, 'kind': 'missing', 'label': target + '（未登记）', 'state': 'missing'}
                    state = nodes[target]['state']
                    status = 'target_ready' if state in ('ready', 'degraded') else 'missing' if state == 'missing' else 'stopped' if state == 'stopped' else 'unavailable'
                    kind = 'mediated_call'
                    reason = '平台兼容流程代为调用；目标状态不证明当前身份、配置或业务已验证'
                edge_id = (pid + ':native:' + row['source'] + ':' + row['symbol']) if native or budget_read else (pid + ':mediated:' + row['interface'])
                edges.append({'id': edge_id, 'source': pid, 'target': target,
                              'kind': kind, 'interface': row['interface'], 'via': 'platform',
                              'status': status, 'evidence': 'platform_orchestration_declaration', 'business_verified': False,
                              'usage': row['usage'], 'condition': row['condition'], 'location': row['source'] + ':' + row['symbol'],
                              'reason': reason})
            from .connections import compatibility_hooks
            for row in compatibility_hooks(current.metadata):
                # Equal injection names do not establish a shared provider identity.
                target = 'compatibility-hook:' + pid + ':' + row['key']
                nodes.setdefault(target, {'id': target, 'kind': 'compatibility_hook',
                    'label': row['usage'][:48] + ('…' if len(row['usage']) > 48 else ''), 'state': 'unverified'})
                visibility = host._compatibility_hook_visibility(pid, current, row['key'], row['optional'])
                edges.append({'id': pid + ':hook:' + row['key'], 'source': pid, 'target': target,
                    'kind': row['kind'], 'hook_key': row['key'], 'phase': row['phase'],
                    'optional': row['optional'], **visibility, 'execution': 'unverified',
                    'evidence': 'compatibility_hook_declaration', 'business_verified': False,
                    'usage': row['usage'], 'condition': row['condition'],
                    'location': row['source'] + ':' + row['symbol'],
                    'reason': '兼容钩子声明及可见性；不代表公开接口、已执行或业务验证'})
            report = host.public_services(pid)
            for row in report['bindings']:
                # Compatibility-injected objects are inventory, not asserted consumer edges.
                if row['interface'] not in report['declared'].get('consumes', []): continue
                provider = row['provider']
                target = provider if row['kind'] == 'plugin' and provider in nodes else 'platform:' + (provider or 'unresolved:' + row['interface'])
                # Conflict labels are human-readable, never an object identity.
                # Keep each real provider so graph focus and equivalent lists
                # expose every conflicting connection without picking a winner.
                peer = host._service_peers(current, strict=False).get(row['interface']) if row['kind'] == 'plugin' else None
                if peer and peer.get('state') == 'conflict':
                    for peer_id in peer['providers']:
                        edges.append({'id': pid + ':interface:' + row['interface'] + ':' + peer_id,
                                      'source': pid, 'target': peer_id, 'kind': 'interface',
                                      'interface': row['interface'], 'version': row['version'],
                                      'status': row['status'], 'reason': _binding_reason(host, current, row),
                                      'evidence': 'binding', 'business_verified': False})
                    continue
                if target not in nodes:
                    nodes[target] = {'id': target, 'kind': 'platform_service' if provider else 'missing',
                                     'label': provider or '未定位提供者', 'state': 'binding_only'}
                edges.append({'id': pid + ':interface:' + row['interface'], 'source': pid, 'target': target,
                              'kind': 'interface', 'interface': row['interface'], 'version': row['version'],
                              'status': row['status'], 'reason': _binding_reason(host, current, row), 'evidence': 'binding', 'business_verified': False})
            if current.governance.get('callable_by_session'):
                edges.append({'id': 'dialogue:eligible:' + pid, 'source': 'dialogue', 'target': pid, 'kind': 'eligible_consumer',
                              'status': 'eligible' if nodes[pid]['state'] in ('ready', 'degraded') else 'stopped',
                              'evidence': 'manifest_policy_only', 'business_verified': False})
        # 主程序通用原生辅助：一条 dialogue→dsh-runtime 边，附多个真实调用点。
        import json as _json
        from pathlib import Path as _Path
        try:
            main_native = _json.loads((_Path(__file__).resolve().parent / 'main_program_native_calls.json').read_text(encoding='utf-8'))
            valid_callsites = [r for r in main_native if isinstance(r, dict)
                               and r.get('target') == 'dsh-runtime'
                               and r.get('interface') in ('dsh.runtime.run_llm', 'dsh.runtime.agent')
                               and isinstance(r.get('source'), str) and isinstance(r.get('symbol'), str)]
            if valid_callsites:
                nodes.setdefault('dsh-runtime', {'id': 'dsh-runtime', 'kind': 'application', 'label': 'DSH 原生运行时', 'state': 'unverified'})
                edges.append({'id': 'dialogue:native:dsh-runtime', 'source': 'dialogue', 'target': 'dsh-runtime',
                              'kind': 'native_model_call', 'interface': 'dsh.runtime.native', 'via': 'platform',
                              'status': 'unverified', 'evidence': 'platform_orchestration_declaration', 'business_verified': False,
                              'callsites': [{'source': r['source'], 'symbol': r['symbol'], 'interface': r['interface'], 'usage': r.get('usage', ''), 'condition': r.get('condition', '')}
                                            for r in valid_callsites],
                              'reason': '主程序通用原生 DSH 调用（模型补全与旧 Agent 入口）；不代表模型选择、调用方式或业务已验证'})
        except (OSError, ValueError, TypeError):
            pass
        catalog = catalog_for(host.services)
        interfaces = [{'interface': row.interface, 'provider': row.provider, 'scope': row.scope, 'kind': row.kind}
                      for row in catalog.descriptors.values()]
        return {'schema_version': 1, 'checked_at': datetime.now(timezone.utc).isoformat(),
                'nodes': list(nodes.values()), 'edges': edges, 'platform_interfaces': interfaces,
                'call_tracing': 'not_collected', 'usage_statistics': 'not_collected'}
