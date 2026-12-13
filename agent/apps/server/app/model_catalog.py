"""Deployment-declared model catalog for the product model bridge (maintenance).

单一可信来源：可选择哪些模型由版本化目录维护，部署配置仅作无记录兼容种子，密钥只在 credential 表维护。目录只描述
"有哪些模型、属于哪个提供方、上游模型名"，不保存密钥、不改变租户共享或权限边界。
目录为空时行为与以前完全一致（只走产品主模型）。
"""
from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from pathlib import Path
from .platform_paths import workspace_root

_WORKSPACE_ROOT = workspace_root()
MAIN_ALIASES = ("main", "default", "product-main")

def requires_tenant_model_connection():
    return True


def has_direct_comparison(message):
    """Conservative routing hint from the current literal user request."""
    if not isinstance(message, str) or len(message) > 4000:
        return False
    text = re.sub(r'(?ms)^[ \t]*```.*?(?:```|\Z)|^[ \t]*>[^\n]*', ' ', message)
    text = re.sub(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"\n]*"|`[^`\n]*`', ' ', text)
    text = re.split(r'(?:^|\n)\s*(?:引用|附件正文|以下(?:是|为)(?:材料|原文|引用))\s*[:：]', text, maxsplit=1)[0]
    if re.search(r'(?:不要|不需(?:要)?|不必|无需|不用|别|勿)\s*(?:再|进行|给出)?\s*(?:比较|对比|判断|建议|推荐|选)'
                 r"|\b(?:do not|don't|no need to)\s+(?:compare|recommend|choose|decide)\b",text,re.IGNORECASE):
        return False
    comparison = re.search(r'(?:比较|对比|权衡|\bcompare\b|\bweigh\b)', text, re.IGNORECASE)
    judgment = re.search(r'(?:判断(?:哪|是否|优劣)|(?:建议|推荐)(?:选|用|采用|哪|谁|一个|一套)'
                         r'|(?:请(?:你)?|给出|提供|作出|帮我)\s*(?:一个|最终)?\s*(?:建议|推荐|判断)'
                         r'|选哪|哪个更|是否应|\brecommend\b|\bdecide\b|\bchoose\b)',
                         text, re.IGNORECASE)
    basis = re.search(r'(?:根据|结合|依据|基于|考虑)[^。！？\n]{0,56}'
                      r'(?:预算|风险|成本|时间|条件|限制|约束|数据|记录|证据|资料|附件|标准|指标|\d)'
                      r'|\b(?:based on|given|considering)\b[^.!?\n]{0,90}'
                      r'\b(?:budget|risk|cost|evidence|data|constraints?|records?|criteria|deadline)\b',
                      text, re.IGNORECASE)
    return comparison is not None and judgment is not None and basis is not None


def deployment_items(path=None):
    """A new installation starts with an empty catalog."""
    return []


def catalog_store(*,rules=None,principal=None):
    """The saved record is authoritative; deployment entries only seed absence."""
    from .store import DB_PATH
    from .model_catalog_store import ModelCatalogStore
    from .secrets_store import decrypt_secret, is_encrypted

    def decrypt(value):
        return json.loads(decrypt_secret(value) if is_encrypted(value) else value)

    return ModelCatalogStore(DB_PATH, seed=deployment_items, decrypt=decrypt,rules=rules,principal=principal)


def catalog_items(path=None,*,rules=None,principal=None):
    # Explicit paths are isolated deployment readers, not another runtime source.
    if path is not None:
        return deployment_items(path)
    return catalog_store(rules=rules,principal=principal).read()['items']


def bridge_payload(path=None):
    """桥启动环境用的目录载荷；空目录返回空串，桥按缺省主模型行为运行。"""
    items = catalog_items(path)
    return json.dumps(items, ensure_ascii=False) if items else ""


def selection_for(saved, path=None):
    """把平台保存的模型名解析成本次实际调用选择：目录内用它，否则退回主模型。

    返回值就是实际会发给桥的模型名，便于回执核对，不用保存成功冒充真实切换。
    """
    items = catalog_items(path)
    value = saved.strip() if isinstance(saved,str) else ''
    item = next((i for i in items if i['id'] == value), None)
    if item and item.get('enabled', True) is False:
        from .model_catalog_store import ModelCatalogError
        raise ModelCatalogError('model_disabled')
    if item: return value
    if any(i.get('enabled', True) is False for i in items):
        from .model_catalog_store import ModelCatalogError
        raise ModelCatalogError('model_binding_unconfirmed')
    return 'main'




def resolve_model(store, tenant_id, *, requested_model=None, purpose=None,
                  selection_mode=None, consumer=None, native_source_resolver=None,
                  _snapshot=None):
    """Resolve one trusted host call from one detached catalog/credential snapshot.

    Internal only: ``route`` may contain a key and must never reach plugin/UI output.
    ``receipt`` is safe metadata, not evidence of a model call. Mode is an explicit
    host override; otherwise mode/purposes come from the same saved snapshot.
    The historical ``selection_for`` fallback remains unchanged.
    """
    from .model_catalog_store import ModelCatalogError, ModelCatalogStore

    snapshot=store.snapshot(tenant_id) if _snapshot is None else _snapshot
    entry = snapshot['entry']
    purposes = entry.get('purposes')
    effective_mode = entry.get('selection_mode') if selection_mode is None else selection_mode
    if (entry.get('smart_routing') is True and isinstance(purposes, dict) and 'complex' in purposes
            and (requested_model is not None or effective_mode != 'purpose' or purpose != 'complex')):
        # This call cannot consume the optional mapping through ordinary purpose
        # selection. A withdrawn enhancement must not invalidate the base route.
        snapshot = {**snapshot, 'entry': {**entry, 'purposes': {
            key: value for key, value in purposes.items() if key != 'complex'
        }}}
    from .model_catalog_store import _rules_decision
    plan=_rules_decision(getattr(store,'rules',None),getattr(store,'principal',None),'select_model',
        {'requested_model':requested_model,'purpose':purpose,'selection_mode':selection_mode,'consumer':consumer},snapshot)
    if set(plan)!={'item','alias','receipt','tenant_policy','extras','policy_revision'}:raise ModelCatalogError('invalid_model_policy_result')
    item,alias,receipt,tenant_policy,extras,policy_revision=(plan[key] for key in ('item','alias','receipt','tenant_policy','extras','policy_revision'))
    if (not isinstance(receipt,dict) or not isinstance(extras,dict) or set(extras)-{'execution_limits','model_capabilities'}
            or type(policy_revision) is not int or policy_revision!=snapshot['entry'].get('policy_revision',0)
            or receipt.get('runtime_confirmed') is not False):raise ModelCatalogError('invalid_model_policy_result')
    if item is not None and (not isinstance(item,dict) or item not in snapshot['items']):raise ModelCatalogError('invalid_model_policy_result')
    if 'model_capabilities' in extras:ModelCatalogStore.capability_metadata(extras['model_capabilities'])
    if 'execution_limits' in extras:
        from dsh_plugin_runtime.native_process import execution_limits_snapshot, NativeSDKError
        try:execution_limits_snapshot(extras['execution_limits'])
        except NativeSDKError:raise ModelCatalogError('invalid_model_policy_result') from None
    entry=snapshot['entry']
    if requires_tenant_model_connection():
        # Reject product aliases and native-source lookups before consulting the
        # bridge. Only a named connection resolved in this tenant may execute.
        binding = tenant_policy if tenant_policy and tenant_policy['managed'] else item
        if (not item or alias or not binding or not binding.get('connection_id')
                or binding.get('source_ref')):
            raise ModelCatalogError('connection_unavailable')
    if item is None:return {'route':None,'receipt':receipt}
    selected=receipt['requested_model']
    alias_native_source = None
    if alias:
        item = next(row for row in snapshot['items'] if row['id'] == alias['canonical_id'])
        if item.get('enabled', True) is False:
            raise ModelCatalogError('model_disabled')
        alias_snapshot = snapshot
        if native_source_resolver is not None:
            old_item = next(row for row in snapshot['items'] if row['id'] == selected)
            old_source = native_source_resolver(dict(old_item), snapshot['revision'])
            discovered = native_source_resolver(dict(item), snapshot['revision'])
            if (not isinstance(old_source, dict) or not isinstance(discovered, dict) or
                    any(old_source.get(key) != discovered.get(key) for key in
                        ('source_ref', 'source_revision', 'kind', 'provider', 'protocol', 'scope', 'model_aliases'))):
                raise ModelCatalogError('model_alias_source_conflict')
            discovered = {**discovered, 'models': list(dict.fromkeys(
                [*old_source.get('models', []), *discovered.get('models', [])]))}
            alias_snapshot = {**snapshot, 'native_sources': {alias['source_ref']: discovered}}
        alias_native_source = ModelCatalogStore.native_source(alias, item, alias_snapshot)
        declarations=alias_native_source.get('model_aliases',{})
        old_item=next(row for row in snapshot['items'] if row['id']==selected)
        if old_item['model'] not in alias_native_source['models'] or not isinstance(declarations,dict) or declarations.get(old_item['model'])!=item['model']:
            raise ModelCatalogError('model_alias_unconfirmed')
        receipt['model_alias'] = dict(alias)
    identity = {key: item[key] for key in ('id', 'provider', 'model')}
    if tenant_policy and tenant_policy['managed'] and tenant_policy.get('source_ref'):
        source_snapshot = snapshot
        if alias_native_source is not None:
            source_snapshot = {**snapshot, 'native_sources': {tenant_policy['source_ref']: alias_native_source}}
        elif native_source_resolver is not None:
            discovered = native_source_resolver(dict(item), snapshot['revision'])
            source_snapshot = {**snapshot, 'native_sources': {tenant_policy['source_ref']: discovered}}
        native_source = ModelCatalogStore.native_source(tenant_policy, item, source_snapshot)
        facts = native_source.get('capabilities', {}).get(item['model'])
        if isinstance(facts, dict) and facts.get('verified') is True:
            extras['model_capabilities'] = ModelCatalogStore.capability_metadata(facts)
        if item['provider'] != 'deepseek-official':
            raise ModelCatalogError('connection_unavailable')
        # Explicit product binding must not fall through to a legacy tenant key.
        route = {**identity, 'configuration_revision': snapshot['revision'], 'connection_source': 'product'}
        receipt.update(resolved_model=item['model'], provider=item['provider'],
                       connection_source='product', connection_id='product',
                       source_ref=native_source['source_ref'], source_revision=native_source['source_revision'])
        return {'route': {**route, **extras}, 'receipt': receipt, **extras}
    connection_id = tenant_policy['connection_id'] if tenant_policy and tenant_policy['managed'] else item.get('connection_id')
    if tenant_policy and tenant_policy['managed'] and not connection_id:
        raise ModelCatalogError('connection_unavailable')
    if connection_id:
        connection = snapshot.get('connections', {}).get(connection_id)
        if not connection or connection.get('provider') != item['provider'] or 'chat' not in connection.get('capabilities', []):
            raise ModelCatalogError('connection_unavailable')
        base, key = connection.get('api_base'), connection.get('api_key')
        receipt['connection_revision'] = snapshot.get('connection_revision')
        receipt.update(connection_id='central:' + connection_id, provider=item['provider'])
    else:
        if item['provider'] != 'deepseek-official':
            raise ModelCatalogError('connection_unavailable')
        base, key = entry.get('api_base'), entry.get('model_api_key')
        if all(value is None or isinstance(value, str) and not value.strip() for value in (base, key)):
            route = {**identity, 'configuration_revision': snapshot['revision'], 'connection_source': 'product'}
            receipt.update(resolved_model=item['model'], connection_source='product', connection_id='product', provider=item['provider'])
            return {'route': {**route, **extras}, 'receipt': receipt, **extras}
    if not all(isinstance(value, str) and value.strip() for value in (base, key)):
        raise ModelCatalogError('connection_unavailable')
    base, key = base.strip(), key.strip()
    if any(c in base for c in ('\r', '\n')) or any(not 0x21 <= ord(c) <= 0x7e for c in key):
        raise ModelCatalogError('invalid_connection')
    from .central_model_config import validate_base
    transport=connection.get('transport') if connection_id else None
    validate_base(base,transport)
    route = {**identity, 'configuration_revision': snapshot['revision'],
             'api_base': base, 'api_key': key, **({'transport':deepcopy(transport)} if transport is not None else {})}
    receipt.update(resolved_model=item['model'], connection_source='tenant_override',
                   connection_id='central:' + connection_id if connection_id else 'legacy-tenant', provider=item['provider'])
    return {'route': {**route, **extras}, 'receipt': receipt, **extras}
