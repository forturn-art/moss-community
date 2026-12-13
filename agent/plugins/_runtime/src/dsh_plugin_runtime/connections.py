"""Declared platform-mediated relationships; never injected peer permissions.

Business plugins own these declarations while legacy orchestration is migrated.
They express a conditional use, not a direct dependency or execution proof.
"""
from copy import deepcopy
from pathlib import PurePosixPath
import re


class ConnectionContractError(ValueError):
    pass


NATIVE_MODEL_TARGET = 'dsh-runtime'
NATIVE_MODEL_INTERFACE = 'dsh.runtime.run_llm'
NATIVE_AGENT_INTERFACE = 'dsh.runtime.agent'
NATIVE_BUDGET_INTERFACE = 'dsh.runtime.model_execution_budget'


def is_native_budget_call(row: dict) -> bool:
    return row.get('target') == NATIVE_MODEL_TARGET and row.get('interface') == NATIVE_BUDGET_INTERFACE


def is_native_model_call(row: dict) -> bool:
    """原生 DSH 运行时调用（run_llm 模型补全 / run 旧 DSH Agent 入口），非插件/公共服务代调。"""
    return row.get('target') == NATIVE_MODEL_TARGET and row.get('interface') in (NATIVE_MODEL_INTERFACE, NATIVE_AGENT_INTERFACE)


def platform_calls(metadata):
    governance = metadata.get('hosting', {}).get('governance', {})
    items = governance.get('platform_calls', []) if isinstance(governance, dict) else []
    if not isinstance(items, list) or len(items) > 64:
        raise ConnectionContractError('invalid_platform_call')
    result = []
    seen = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {'target', 'interface', 'usage', 'condition', 'source', 'symbol'}:
            raise ConnectionContractError('invalid_platform_call')
        target, interface = item['target'], item['interface']
        source = item['source']
        is_native = is_native_model_call(item) or is_native_budget_call(item)
        is_plugin = (isinstance(target, str) and isinstance(interface, str)
                     and bool(re.fullmatch(re.escape(target) + r'\.(query|invoke)\.v[1-9][0-9]*', interface)))
        if (not isinstance(target, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', target)
                or target == metadata.get('plugin_type')
                or not (is_native or is_plugin)
                or not isinstance(source, str) or '\\' in source
                or PurePosixPath(source).is_absolute() or '..' in PurePosixPath(source).parts
                or not source.endswith('.py')
                or not isinstance(item['symbol'], str) or not re.fullmatch(r'\w+(?:\.\w+)*', item['symbol'])
                or any(not isinstance(item[key], str) or not item[key].strip() or len(item[key]) > 500
                       for key in ('usage', 'condition', 'source', 'symbol'))
                or ((interface, item['source'], item['symbol']) if is_native else (target, interface)) in seen):
            raise ConnectionContractError('invalid_platform_call')
        seen.add((interface, item['source'], item['symbol']) if is_native else (target, interface))
        result.append(deepcopy(item))
    return result


def compatibility_hooks(metadata):
    """Descriptive legacy hooks only; never register or grant a capability."""
    governance = metadata.get('hosting', {}).get('governance', {})
    items = governance.get('compatibility_hooks', []) if isinstance(governance, dict) else []
    if not isinstance(items, list) or len(items) > 64:
        raise ConnectionContractError('invalid_compatibility_hook')
    result, seen = [], set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {
                'key', 'kind', 'phase', 'optional', 'usage', 'condition', 'source', 'symbol'}:
            raise ConnectionContractError('invalid_compatibility_hook')
        key, source = item['key'], item['source']
        if (not isinstance(key, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', key)
                or key in seen
                or not isinstance(item['kind'], str)
                or item['kind'] not in ('compatibility_initialization', 'optional_hook')
                or not isinstance(item['phase'], str)
                or item['phase'] not in ('startup', 'utility', 'background')
                or type(item['optional']) is not bool
                or item['kind'] == 'optional_hook' and not item['optional']
                or item['kind'] == 'compatibility_initialization' and item['phase'] != 'startup'
                or not isinstance(source, str)
                or not re.fullmatch(r'[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*\.py', source)
                or not isinstance(item['symbol'], str)
                or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*', item['symbol'])
                or any(not isinstance(item[k], str) or not item[k].strip() or len(item[k]) > 500
                       or any(ord(c) < 32 for c in item[k])
                       for k in ('usage', 'condition', 'source', 'symbol'))):
            raise ConnectionContractError('invalid_compatibility_hook')
        seen.add(key)
        result.append(deepcopy(item))
    return result
