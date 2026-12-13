"""Public bounded model metadata DTOs. No host/application dependencies."""
import math
import re
from .native_process import execution_limits_snapshot, model_capabilities_snapshot, NativeSDKError


def public_model_receipt(receipt):
    """Known operational metadata only: never private routes, URLs or prompt text."""
    if not isinstance(receipt, dict):
        return None
    result = {}
    text_keys = {'requested_model', 'resolved_model', 'provider_reported_model',
                 'provider', 'connection_source', 'selection_mode', 'mode_source', 'source'}
    for key in text_keys:
        value = receipt.get(key)
        if value is None:
            if key in receipt: result[key] = None
        elif (isinstance(value, str) and len(value) <= 160 and '://' not in value
              and all(c.isalnum() or c in '._:/-' for c in value)):
            result[key] = value
    connection_id = receipt.get('connection_id')
    if isinstance(connection_id, str) and (connection_id in {'product', 'legacy-tenant'}
            or re.fullmatch(r'central:[A-Za-z0-9_.:-]{1,150}', connection_id)):
        result['connection_id'] = connection_id
    for key in ('configuration_revision', 'connection_revision','policy_revision'):
        revision = receipt.get(key)
        if isinstance(revision, int) and not isinstance(revision, bool) and revision >= 0:
            result[key] = revision
    for key in ('context_window', 'default_max_tokens'):
        value = receipt.get(key)
        if type(value) is int and 0 < value < 2**53:
            result[key] = value
    version=receipt.get('native_source_version')
    if isinstance(version,str) and re.fullmatch(r'native-v1:[a-f0-9]{64}',version):
        result['native_source_version']=version
    if isinstance(receipt.get('runtime_confirmed'), bool):
        result['runtime_confirmed'] = receipt['runtime_confirmed']
    parameters = receipt.get('request_parameters')
    if isinstance(parameters, dict):
        result['request_parameters'] = {}
        for key in ('temperature', 'max_tokens', 'max_completion_tokens'):
            value = parameters.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                result['request_parameters'][key] = value
        effort = parameters.get('reasoning_effort')
        if effort in ('off', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
            result['request_parameters']['reasoning_effort'] = effort
    estimate=receipt.get('budget_estimate')
    if (isinstance(estimate,dict) and estimate.get('basis') in {'dsh-fixed-density-heuristic','dsh-native-usage','dsh-native-estimated'}
        and all(type(estimate.get(k)) is int and 0<=estimate[k]<2**53 for k in ('input_tokens','output_reserve','total_tokens'))):
        result['budget_estimate']={k:estimate[k] for k in ('basis','input_tokens','output_reserve','total_tokens')}
    policy_hash=receipt.get('policy_hash')
    if isinstance(policy_hash,str) and re.fullmatch(r'[a-f0-9]{64}',policy_hash):result['policy_hash']=policy_hash
    for key,normalize in [('execution_limits',execution_limits_snapshot),('model_capabilities',model_capabilities_snapshot)]:
        try:
            value=normalize(receipt.get(key))
            if value is not None:result[key]=value
        except NativeSDKError:pass
    result['provider_reported_model'] = result.get('provider_reported_model')
    result['effective_parameters'] = None  # A submitted parameter is not supplier proof.
    return result


def public_model_usage(usage):
    """Keep bounded counts and an idempotent anomaly flag; never raw invalid values."""
    if not isinstance(usage, dict): return None
    valid = lambda value: type(value) is int and 0 <= value <= 10**12
    counts = {'prompt_tokens', 'completion_tokens', 'total_tokens', 'input_tokens', 'output_tokens',
              'prompt_cache_hit_tokens', 'prompt_cache_miss_tokens', 'cached_tokens', 'reasoning_tokens',
              'cache_creation_input_tokens'}
    invalid = usage.get('invalid_counts') is True
    result = {}
    for key in counts:
        value = usage.get(key)
        if valid(value): result[key] = value
        elif value is not None: invalid = True
    for key in ('prompt_tokens_details', 'completion_tokens_details', 'input_tokens_details', 'output_tokens_details', 'details'):
        details = usage.get(key)
        if details is None: continue
        if not isinstance(details, dict):
            invalid = True
            continue
        accepted = {'cache_write_tokens'} if key == 'details' else {'cached_tokens', 'reasoning_tokens', 'cache_write_tokens'}
        result[key] = {}
        for name in accepted:
            value = details.get(name)
            if valid(value): result[key][name] = value
            elif value is not None: invalid = True
    if invalid: result['invalid_counts'] = True
    return result
