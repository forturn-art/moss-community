"""Fixed product model/embedding policy; only bounded nonsecret JSON facts."""
import hashlib
import json
from dsh_plugin_runtime.public_services import validate_rule_dto

class PolicyError(ValueError):
    def __init__(self,code):self.code=code;super().__init__(code)

MAIN_ALIASES=('main','default','product-main')

class ModelPolicy:
    @staticmethod
    def _validate(items, *, require_supported=True):
        if not isinstance(items, list):
            raise PolicyError('invalid_catalog')
        result, seen = [], set()
        for item in items:
            required = {'id', 'provider', 'model'}
            optional = {'connection_id', 'display_name', 'description', 'capabilities', 'enabled', 'capability_metadata'}
            if not isinstance(item, dict) or not required <= set(item) or set(item) - required - optional:
                raise PolicyError('invalid_catalog')
            if any(not isinstance(item[k], str) or not item[k].strip() for k in required):
                raise PolicyError('invalid_catalog')
            entry = {}
            for key, value in item.items():
                if key == 'enabled':
                    if type(value) is not bool: raise PolicyError('invalid_catalog')
                    entry[key] = value
                elif key == 'capability_metadata':
                    entry[key] = ModelPolicy.capability_metadata(value)
                elif key == 'capabilities':
                    if value not in (['chat'], ['asr']): raise PolicyError('invalid_catalog')
                    entry[key] = list(value)
                else:
                    if not isinstance(value, str): raise PolicyError('invalid_catalog')
                    entry[key] = value.strip()
            if len(entry.get('display_name', '')) > 80 or len(entry.get('description', '')) > 240:
                raise PolicyError('invalid_catalog')
            if entry.get('connection_id') == '': raise PolicyError('invalid_catalog')
            if entry['provider'] == 'aliyun-nls' and entry.get('capabilities') != ['asr']:
                raise PolicyError('invalid_catalog')
            if entry['id'] in seen or entry['id'] in {'main', 'default', 'product-main'}:
                raise PolicyError('invalid_catalog')
            if require_supported and entry['provider'] not in {'deepseek-official', 'glm-official', 'openai-compatible', 'aliyun-nls'}:
                raise PolicyError('unsupported_provider')
            seen.add(entry['id'])
            result.append(entry)
        return result

    @staticmethod
    def capability_metadata(value):
        """Validated capability facts, populated only by the trusted capability resolver."""
        fields = {'verified', 'source', 'source_version', 'context_window', 'max_output_tokens',
                  'input_modalities', 'reasoning_efforts', 'adapter_default_output_guard'}
        if not isinstance(value, dict) or set(value) - fields:
            raise PolicyError('invalid_model_capabilities')
        if type(value.get('verified')) is not bool or not isinstance(value.get('source'), str) or not value['source'].strip():
            raise PolicyError('invalid_model_capabilities')
        result = dict(value)
        for key in ('context_window', 'max_output_tokens', 'adapter_default_output_guard'):
            if key in value and (type(value[key]) is not int or value[key] <= 0):
                raise PolicyError('invalid_model_capabilities')
        for key in ('input_modalities', 'reasoning_efforts'):
            if key in value and (not isinstance(value[key], list) or any(not isinstance(v, str) or not v for v in value[key])
                                 or len(value[key]) != len(set(value[key]))):
                raise PolicyError('invalid_model_capabilities')
        if 'input_modalities' in value and set(value['input_modalities']) - {'text', 'image', 'audio', 'video'}:
            raise PolicyError('invalid_model_capabilities')
        if 'source_version' in value and (not isinstance(value['source_version'], str) or not value['source_version']):
            raise PolicyError('invalid_model_capabilities')
        return result

    @staticmethod
    def native_source(policy, item, snapshot):
        """Resolve only a host-supplied nonsecret source projection, never a client route."""
        reference = policy.get('source_ref')
        source = snapshot.get('native_sources', {}).get(reference)
        if (not isinstance(source, dict) or source.get('source_ref') != reference or
                source.get('kind') != 'product' or source.get('provider') != item['provider'] or
                source.get('available') is not True or source.get('configured') is not True or
                not isinstance(source.get('models'), list) or item['model'] not in source['models']):
            raise PolicyError('model_source_unavailable')
        revision = source.get('source_revision')
        if not isinstance(revision, str) or not revision or policy.get('source_revision') != revision:
            raise PolicyError('source_revision_conflict')
        return source

    @staticmethod
    def model_aliases(entry, snapshot, *, validate_sources=False):
        """Resolve only versioned, tenant-owned native aliases; no name heuristics."""
        raw = entry.get('model_aliases', {})
        if not isinstance(raw, dict) or len(raw) > 64:
            raise PolicyError('invalid_model_alias')
        items = {item['id']: item for item in snapshot['items']}
        result = {}
        policies = entry.get('model_policies', {})
        if not isinstance(policies, dict):
            raise PolicyError('invalid_model_policy')
        fields = {'canonical_id', 'source_ref', 'source_revision', 'version'}
        for identifier, binding in raw.items():
            if (not isinstance(identifier, str) or identifier not in items or
                    not isinstance(binding, dict) or set(binding) != fields or
                    type(binding['version']) is not int or binding['version'] != 1 or
                    any(not isinstance(binding[key], str) or not 1 <= len(binding[key]) <= 160 or
                        binding[key] != binding[key].strip() or
                        any(ord(c) < 33 or ord(c) == 127 for c in binding[key])
                        for key in ('canonical_id', 'source_ref', 'source_revision'))):
                raise PolicyError('invalid_model_alias')
            target = binding['canonical_id']
            if target not in items or target == identifier or target in raw:
                raise PolicyError('invalid_model_alias')
            old, current = items[identifier], items[target]
            if (old['provider'] != current['provider'] or old.get('connection_id') or
                    current.get('connection_id') or entry.get('legacy_key_present') or entry.get('legacy_base_present')):
                raise PolicyError('model_alias_source_conflict')
            for key in (identifier, target):
                policy = policies.get(key, {})
                if not isinstance(policy, dict):
                    raise PolicyError('invalid_model_policy')
                if (policy.get('connection_id') or policy.get('source_ref') not in (None, '', binding['source_ref']) or
                        policy.get('source_revision') not in (None, '', binding['source_revision'])):
                    raise PolicyError('model_alias_source_conflict')
            if validate_sources:
                source = ModelPolicy.native_source(binding, current, snapshot)
                declarations = source.get('model_aliases', {})
                if (old['model'] not in source['models'] or not isinstance(declarations, dict) or
                        declarations.get(old['model']) != current['model']):
                    raise PolicyError('model_alias_unconfirmed')
            result[identifier] = dict(binding)
        return result

    @staticmethod
    def model_policies(entry, snapshot, *, validate_capabilities=True, validate_connections=True):
        """Normalize exact-id tenant policies; budgets remain separate from capacity facts."""
        raw = entry.get('model_policies', {})
        if not isinstance(raw, dict):
            raise PolicyError('invalid_model_policy')
        fields = {'connection_id', 'source_ref', 'source_revision', 'tenant_enabled', 'allow_text', 'allow_images',
                  'context_budget', 'max_output', 'reasoning_effort', 'managed'}
        items = {item['id']: item for item in snapshot['items']}
        aliases = ModelPolicy.model_aliases(entry, snapshot)
        result = {}
        for identifier, policy in raw.items():
            if not isinstance(identifier, str) or identifier not in items:
                raise PolicyError('unknown_model')
            if not isinstance(policy, dict) or set(policy) - fields:
                raise PolicyError('invalid_model_policy')
            value = {'connection_id': '', 'tenant_enabled': True, 'allow_text': True,
                     'allow_images': False, 'managed': False, **policy}
            if not isinstance(value['connection_id'], str) or value['connection_id'] != value['connection_id'].strip():
                raise PolicyError('invalid_model_policy')
            source_ref = value.get('source_ref', '')
            source_revision = value.get('source_revision', '')
            if (not isinstance(source_ref, str) or source_ref != source_ref.strip() or
                    not isinstance(source_revision, str) or source_revision != source_revision.strip() or
                    bool(source_ref) != bool(source_revision)):
                raise PolicyError('invalid_model_policy')
            if source_ref and value['connection_id']:
                raise PolicyError('model_source_conflict')
            if source_ref and not value['managed']:
                raise PolicyError('managed_policy_required')
            if any(type(value[key]) is not bool for key in ('tenant_enabled', 'allow_text', 'allow_images', 'managed')):
                raise PolicyError('invalid_model_policy')
            for key in ('context_budget', 'max_output'):
                if value.get(key) is not None and (type(value[key]) is not int or value[key] <= 0):
                    raise PolicyError('invalid_model_policy')
            effort = value.get('reasoning_effort')
            if effort is not None and (not isinstance(effort, str) or not effort):
                raise PolicyError('invalid_model_policy')
            context, output = value.get('context_budget'), value.get('max_output')
            if context is not None and output is not None and output >= context:
                raise PolicyError('invalid_model_budget')
            identifier = aliases.get(identifier, {}).get('canonical_id', identifier)
            item = items[identifier]
            if value['managed'] and 'chat' not in item.get('capabilities', ['chat']):
                raise PolicyError('model_capability_unavailable')
            # A managed binding is always explicit, including while disabled.
            if validate_connections and value['managed'] and not (value['connection_id'] or source_ref):
                raise PolicyError('connection_unavailable')
            if validate_connections and source_ref:
                ModelPolicy.native_source(value, item, snapshot)
            if validate_connections and value['connection_id']:
                connection = snapshot.get('connection_facts', {}).get(value['connection_id'])
                if not isinstance(connection, dict) or connection.get('provider') != item['provider'] or 'chat' not in connection.get('capabilities', []):
                    raise PolicyError('connection_unavailable')
                if value['tenant_enabled'] and value['managed']:
                    if connection.get('credential_valid') is not True:
                        raise PolicyError('connection_unavailable')
                    if connection.get('base_valid') is not True:raise PolicyError('invalid_connection')
            if value['managed'] and value['tenant_enabled'] and validate_capabilities:
                facts = snapshot.get('trusted_capabilities', {}).get(identifier, item.get('capability_metadata', {}))
                if (context is not None or output is not None or value['allow_images'] or effort not in (None, 'auto')):
                    if not facts or facts.get('verified') is not True:
                        raise PolicyError('model_capability_unavailable')
                    facts = ModelPolicy.capability_metadata(facts)
                    if context is not None and type(facts.get('context_window')) is not int:
                        raise PolicyError('model_capability_unavailable')
                    # Adapter default is an explicit conservative product guard, not an upstream hard maximum.
                    output_guard = facts.get('max_output_tokens', facts.get('adapter_default_output_guard'))
                    if output is not None and type(output_guard) is not int:
                        raise PolicyError('model_capability_unavailable')
                    if context is not None and context > facts['context_window'] or output is not None and output > output_guard:
                        raise PolicyError('model_budget_exceeds_capacity')
                    if value['allow_images'] and 'image' not in facts.get('input_modalities', []):
                        raise PolicyError('model_capability_unavailable')
                    if effort not in (None, 'auto') and effort not in facts.get('reasoning_efforts', []):
                        raise PolicyError('model_capability_unavailable')
                    effective_context = context or facts.get('context_window')
                    if output is not None and effective_context is not None and output >= effective_context:
                        raise PolicyError('invalid_model_budget')
            if identifier in result and result[identifier] != value:
                raise PolicyError('model_alias_policy_conflict')
            result[identifier] = value
        return result

    @staticmethod
    def validate_references(entry, snapshot):
        """Reject disabling text/default bindings, including retained hidden defaults."""
        policies = ModelPolicy.model_policies(entry, snapshot, validate_capabilities=False, validate_connections=False)
        disabled = {key for key, value in policies.items() if not value['tenant_enabled'] or not value['allow_text']}
        references = [entry.get('model'), entry.get('plugin_model'),
                      *entry.get('chat_models', {}).values(), *entry.get('purposes', {}).values()]
        binding = snapshot.get('central_main_model_id')
        if any(value in (None, '', 'main', 'default', 'product-main') for value in references[:1]):
            references.append(binding)
        aliases = ModelPolicy.model_aliases(entry, snapshot)
        if any(isinstance(ref, str) and aliases.get(ref.strip(), {}).get('canonical_id', ref.strip()) in disabled for ref in references):
            raise PolicyError('model_in_use')

    @staticmethod
    def policy(entry, catalog):
        """Validate saved strategy without classifying a task or exposing secrets."""
        mode = entry.get('selection_mode', 'default')
        if mode not in ('default', 'purpose'):
            raise PolicyError('invalid_selection_mode')
        purposes = entry.get('purposes', {})
        if not isinstance(purposes, dict):
            raise PolicyError('invalid_purpose_mapping')
        allowed = {'main', 'default', 'product-main'} | {item['id'] for item in catalog['items']}
        disabled = {item['id'] for item in catalog['items'] if item.get('enabled', True) is False}
        normalized = {}
        for key, value in purposes.items():
            if not isinstance(key, str) or not key.strip() or not isinstance(value, str) or not value.strip():
                raise PolicyError('invalid_purpose_mapping')
            key, value = key.strip(), value.strip()
            if key in normalized:
                raise PolicyError('invalid_purpose_mapping')
            if value not in allowed:
                raise PolicyError('unknown_model')
            if value in disabled: raise PolicyError('model_disabled')
            normalized[key] = value
        return {'selection_mode': mode, 'purposes': normalized}

    @staticmethod
    def defaults(entry, catalog):
        devices = entry.get('chat_models', {})
        plugin = entry.get('plugin_model', '')
        if not isinstance(devices, dict) or set(devices) - {'desktop', 'mobile'} or not isinstance(plugin, str):
            raise PolicyError('invalid_model_defaults')
        normalized = {}
        for device, value in devices.items():
            if not isinstance(value, str): raise PolicyError('invalid_model_defaults')
            if value.strip(): normalized[device] = value.strip()
        plugin = plugin.strip()
        for value in [*normalized.values(), plugin]:
            if not value: continue
            item = next((i for i in catalog['items'] if i['id'] == value), None)
            if item is None: raise PolicyError('unknown_model')
            if item.get('enabled', True) is False: raise PolicyError('model_disabled')
            if 'chat' not in item.get('capabilities', ['chat']): raise PolicyError('model_capability_unavailable')
        return {'chat_models': normalized, 'plugin_model': plugin}

def _execution_policy(item, policy, snapshot, policy_revision):
    """Private immutable execution projection; tenant budgets never overwrite facts."""
    if not policy or not policy['managed']:
        return {}
    canonical = {'model_id': item['id'], 'catalog_revision': snapshot['revision'],
                 'connection_revision': snapshot.get('connection_revision', 0),
                 'policy_revision': policy_revision, 'policy': policy}
    aliases = {key: value for key, value in snapshot.get('entry', {}).get('model_aliases', {}).items()
               if value.get('canonical_id') == item['id']}
    if aliases:
        canonical['model_aliases'] = aliases
    policy_hash = hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    limits = {key: policy[key] for key in ('allow_text', 'allow_images')}
    limits.update({key: policy[key] for key in ('context_budget', 'max_output', 'reasoning_effort')
                   if policy.get(key) is not None and policy.get(key) != 'auto'})
    limits.update(policy_revision=policy_revision, policy_hash=policy_hash)
    extras = {'execution_limits': limits}
    facts = item.get('capability_metadata')
    if facts and facts.get('verified') is True:
        extras['model_capabilities'] = ModelPolicy.capability_metadata(facts)
    return extras

def select_model(snapshot, *, requested_model=None,purpose=None,selection_mode=None,consumer=None):
    if selection_mode is not None and selection_mode not in ('default', 'purpose'):
        raise PolicyError('invalid_selection_mode')
    if requested_model is not None and (not isinstance(requested_model, str)
                                       or not requested_model.strip()):
        raise PolicyError('invalid_model_selection')
    if purpose is not None and (not isinstance(purpose, str) or not purpose.strip()):
        raise PolicyError('invalid_purpose')
    entry = snapshot['entry']
    policy = ModelPolicy.policy(entry, snapshot)
    model_policies = ModelPolicy.model_policies(entry, snapshot, validate_capabilities=False, validate_connections=False)
    policy_revision = entry.get('policy_revision', 0)
    if type(policy_revision) is not int or policy_revision < 0:
        raise PolicyError('configuration_unreadable')
    mode_source = 'saved_configuration' if selection_mode is None else 'host_argument'
    if selection_mode is None:
        selection_mode = policy['selection_mode']
    purposes = policy['purposes']
    defaults = ModelPolicy.defaults(entry, snapshot)
    if requested_model is not None:
        selected, source = requested_model.strip(), 'explicit'
    elif consumer == 'main-conversation' and purpose in ('chat.desktop', 'chat.mobile') and defaults['chat_models'].get(purpose.split('.')[1]):
        selected, source = defaults['chat_models'][purpose.split('.')[1]], purpose.split('.')[1] + '_default'
    elif consumer == 'plugin:task-dialogue' and defaults['plugin_model']:
        selected, source = defaults['plugin_model'], 'plugin_default'
    elif selection_mode == 'purpose' and purpose is not None and purpose in purposes:
        selected, source = purposes[purpose].strip(), 'purpose'
    else:
        selected, source = entry.get('model') or 'main', 'tenant_default'
        if not isinstance(selected, str):
            raise PolicyError('invalid_model_selection')
        selected = selected.strip() or 'main'
        if selected in MAIN_ALIASES:
            source = 'product_main'
    receipt = {'configuration_revision': snapshot['revision'],
               'catalog_revision': snapshot['revision'], 'policy_revision': policy_revision,
               'connection_revision': snapshot.get('connection_revision'),
               'requested_model': selected, 'resolved_model': 'main',
               'provider_reported_model': None, 'source': source,
               'selection_mode': selection_mode, 'mode_source': mode_source,
               'runtime_confirmed': False}
    if selected in MAIN_ALIASES and snapshot.get('central_main_present') is True:
        selected = snapshot.get('central_main_model_id')
        if not isinstance(selected, str) or not selected or selected in MAIN_ALIASES:
            raise PolicyError('connection_unavailable')
        receipt.update(requested_model=selected, source='central_main_binding')
    if selected in MAIN_ALIASES:
        if any(item.get('enabled', True) is False for item in snapshot['items']) or any(
                p['managed'] or not p['tenant_enabled'] or not p['allow_text'] for p in model_policies.values()):
            raise PolicyError('model_binding_unconfirmed')
        receipt['connection_source'] = 'legacy_product'
        receipt['connection_id'] = 'product'
        return {'item':None,'alias':None,'receipt':receipt,'tenant_policy':None,'extras':{},'policy_revision':policy_revision}
    item = next((item for item in snapshot['items'] if item['id'] == selected), None)
    if item is None:
        raise PolicyError('unknown_model')
    if item.get('enabled', True) is False: raise PolicyError('model_disabled')
    alias = ModelPolicy.model_aliases(entry, snapshot).get(selected)
    if alias:
        item=next(row for row in snapshot['items'] if row['id']==alias['canonical_id'])
        if item.get('enabled',True) is False:raise PolicyError('model_disabled')
        receipt['model_alias']=dict(alias)
    if 'chat' not in item.get('capabilities',['chat']):raise PolicyError('model_capability_unavailable')
    if item['provider'] not in {'deepseek-official','glm-official','openai-compatible'}:raise PolicyError('unsupported_provider')
    tenant_policy=model_policies.get(item['id'])
    if tenant_policy and not tenant_policy['tenant_enabled']:raise PolicyError('model_disabled')
    if tenant_policy and not tenant_policy['allow_text']:raise PolicyError('model_text_unavailable')
    extras=_execution_policy(item,tenant_policy,snapshot,policy_revision)
    if extras:receipt['policy_hash']=extras['execution_limits']['policy_hash']
    return {'item':item,'alias':alias,'receipt':receipt,'tenant_policy':tenant_policy,'extras':extras,'policy_revision':policy_revision}


def decide(body):
    body=validate_rule_dto(body)
    action=body['action'];request=body['request'];facts=body['facts']
    if action=='embedding_profile':raise PolicyError('embedding_not_configured')
    try:
        if action=='select_model' and set(request)=={'requested_model','purpose','selection_mode','consumer'} and set(facts)=={'snapshot'}:
            result=select_model(facts['snapshot'],**request)
        elif action=='validate_catalog' and set(request)=={'items','require_supported'} and facts=={}:
            result={'items':ModelPolicy._validate(**request)}
        elif action in ('policy','defaults','model_aliases','model_policies','validate_references') and set(request).issubset({'entry','validate_sources','validate_capabilities','validate_connections'}) and 'entry' in request and set(facts)=={'snapshot'}:
            entry=request['entry'];snapshot=facts['snapshot']
            if action=='policy' and set(request)=={'entry'}:result=ModelPolicy.policy(entry,snapshot)
            elif action=='defaults' and set(request)=={'entry'}:result=ModelPolicy.defaults(entry,snapshot)
            elif action=='model_aliases' and set(request)=={'entry','validate_sources'}:result=ModelPolicy.model_aliases(entry,snapshot,validate_sources=request['validate_sources'])
            elif action=='model_policies' and set(request)=={'entry','validate_capabilities','validate_connections'}:result=ModelPolicy.model_policies(entry,snapshot,validate_capabilities=request['validate_capabilities'],validate_connections=request['validate_connections'])
            elif action=='validate_references' and set(request)=={'entry'}:ModelPolicy.validate_references(entry,snapshot);result={'valid':True}
            else:raise ValueError('invalid_model_policy_request')
        else:raise ValueError('invalid_model_policy_request')
    except PolicyError as error:result={'error_code':error.code}
    return validate_rule_dto({'schema_version':1,'action':action,'result':result},response=True,expected_action=action)
