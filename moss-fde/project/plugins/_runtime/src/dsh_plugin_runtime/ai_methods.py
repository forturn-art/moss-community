"""Thin internal AI execution support; business validation stays with the plugin.

Definitions and schemas are supplied by the business plugin, not a central agent.
Settings must be a trusted, tenant-bound snapshot from the public settings service.
This module never discovers tools, rewrites business records or retries a model.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import marshal
import re
import time

from .configuration import ConfigValidationError, validate_configuration
from .host import require_principal
from .model_service import HostModelFacade, ProcessModelFacade, model_scope

_ID = re.compile(r'[a-z][a-z0-9_-]{0,63}')
_MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,159}')
_PARAMETERS = {'model_id', 'reasoning_effort', 'output_limit', 'temperature'}
_RECEIPT_FIELDS = {'requested_model', 'resolved_model', 'provider', 'source',
                   'configuration_revision', 'connection_revision', 'runtime_confirmed',
                   'provider_reported_model', 'request_parameters', 'effective_parameters'}


def _json(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise ValueError('invalid_ai_definition') from None


@dataclass(frozen=True)
class PreparedAIMethod:
    plugin_id: str
    method_id: str
    method_version: str
    configuration_revision: int
    tenant_id: str
    account_id: str
    prompt: str
    input_limit: int
    output_limit: int
    schema_json: str
    parameters_json: str

    @property
    def parameters(self):
        return json.loads(self.parameters_json)

    @property
    def requested_model(self):
        return self.parameters.get('model_id') or None


class AIMethodError(ValueError):
    """Safe failure code plus completed-call evidence; never a business result."""
    def __init__(self, code, receipt=None):
        super().__init__(code)
        self.receipt = {**receipt, 'status':'failed', 'error':code} if receipt else None


def prepare_ai_method(definition, *, plugin_id, principal, settings, config_key):
    """Freeze plugin-owned definition and trusted settings, without supplier I/O."""
    require_principal(principal)
    if (not isinstance(plugin_id, str) or not _ID.fullmatch(plugin_id)
            or not isinstance(config_key, str) or not _ID.fullmatch(config_key)):
        raise ValueError('invalid_ai_definition')
    if (not isinstance(settings, dict) or settings.get('tenant_id') != principal.tenant_id
            or settings.get('plugin_id') != plugin_id):
        raise ValueError('ai_configuration_identity_conflict')
    revision = settings.get('revision')
    if type(revision) is not int or revision < 0 or not isinstance(settings.get('config'), dict):
        raise ValueError('invalid_ai_configuration')
    fields = {'id', 'label', 'prompt', 'output_schema', 'parameter_schema', 'input_limit', 'output_limit'}
    if (not isinstance(definition, dict) or set(definition) - fields
            or not {'id', 'prompt', 'output_schema', 'parameter_schema'} <= set(definition)
            or not isinstance(definition['id'], str) or not _ID.fullmatch(definition['id'])
            or not isinstance(definition['prompt'], str) or not definition['prompt'].strip()
            or len(definition['prompt']) > 16000):
        raise ValueError('invalid_ai_definition')
    parameter_schema = definition['parameter_schema']
    if not isinstance(parameter_schema, dict) or set(parameter_schema) - _PARAMETERS:
        raise ValueError('invalid_ai_definition')
    defaults = {key: spec['default'] for key, spec in parameter_schema.items()
                if isinstance(spec, dict) and 'default' in spec}
    overrides = settings['config'].get(config_key, {})
    if not isinstance(overrides, dict):
        raise ValueError('invalid_ai_configuration')
    parameters = validate_configuration(parameter_schema, {**defaults, **overrides})
    selected = parameters.get('model_id', '')
    if not isinstance(selected, str) or selected and not _MODEL.fullmatch(selected):
        raise ValueError('invalid_ai_model')
    if parameters.get('reasoning_effort', 'provider_default') not in ('provider_default','off','low','medium','high','max'):
        raise ValueError('invalid_ai_parameter')
    if 'output_limit' in parameters and (type(parameters['output_limit']) is not int or not 1 <= parameters['output_limit'] <= 131072):
        raise ValueError('invalid_ai_parameter')
    if 'temperature' in parameters and (type(parameters['temperature']) not in (int,float)
                                        or not math.isfinite(parameters['temperature'])
                                        or not 0 <= parameters['temperature'] <= 2):
        raise ValueError('invalid_ai_parameter')
    input_limit = definition.get('input_limit', 65536)
    output_limit = definition.get('output_limit', 65536)
    if any(type(value) is not int or not 1 <= value <= 262144 for value in (input_limit,output_limit)):
        raise ValueError('invalid_ai_definition')
    schema = definition['output_schema']
    validation = {'result': {'type':'string','format':'json','maxLength':output_limit,
                              'contentSchema':schema}}
    validate_configuration(validation, {})  # Validate the schema even before a request.
    method_source = {'definition':definition,
                     'support_sha256':hashlib.sha256(b''.join(marshal.dumps(fn.__code__) for fn in (prepare_ai_method,complete_ai_method,execute_ai_method,_usage,_json))).hexdigest()}
    version = hashlib.sha256(_json(method_source).encode()).hexdigest()
    return PreparedAIMethod(plugin_id, definition['id'], version, revision,
                            principal.tenant_id, principal.account_id, definition['prompt'],
                            input_limit, output_limit, _json(schema), _json(parameters))


def _usage(response):
    value = response.get('usage')
    if not isinstance(value, dict):
        return None
    result = {key: value[key] for key in ('prompt_tokens','completion_tokens','total_tokens')
              if type(value.get(key)) is int and value[key] >= 0}
    for group, key in [('prompt_tokens_details','cached_tokens'),
                       ('completion_tokens_details','reasoning_tokens')]:
        item = value.get(group)
        if isinstance(item, dict) and type(item.get(key)) is int and item[key] >= 0:
            result[group] = {key:item[key]}
    return result or None


def complete_ai_method(prepared, models, *, principal, input_value, deadline, cancel_event=None):
    """One bounded request and structural validation, never an adoption decision."""
    require_principal(principal)
    if not isinstance(prepared, PreparedAIMethod):
        raise ValueError('invalid_ai_definition')
    if (principal.tenant_id,principal.account_id) != (prepared.tenant_id,prepared.account_id):
        raise ValueError('ai_method_identity_conflict')
    if type(deadline) not in (int,float) or not math.isfinite(deadline):
        raise ValueError('ai_deadline_expired')
    started = time.monotonic()
    if deadline <= started:
        raise ValueError('ai_deadline_expired')
    if cancel_event is not None and cancel_event.is_set():
        raise ValueError('cancelled')
    if not isinstance(models, (HostModelFacade,ProcessModelFacade)):
        raise ValueError('model_host_unavailable')
    if not isinstance(input_value, dict):
        raise ValueError('ai_input_invalid')
    encoded = _json(input_value)
    if len(encoded.encode('utf-8')) > prepared.input_limit:
        raise ValueError('ai_input_limit')
    parameters = prepared.parameters
    body = {'model':'main','stream':False,'messages':[{'role':'system','content':prepared.prompt+'\n只返回符合以下结构的JSON；结构合法仍需业务校验，不代表已确认或已保存：'+prepared.schema_json},
                        {'role':'user','content':encoded}]}
    if 'output_limit' in parameters:body['max_tokens'] = parameters['output_limit']
    if parameters.get('reasoning_effort','provider_default') != 'provider_default':
        body['reasoning_effort'] = parameters['reasoning_effort']
    if 'temperature' in parameters:body['temperature'] = parameters['temperature']
    consumer = f'plugin:{prepared.plugin_id}:{prepared.method_id}'
    if isinstance(models,ProcessModelFacade):
        response=models.complete_internal(body,method_id=prepared.method_id,requested_model=prepared.requested_model,
                                          timeout_s=max(.001,deadline-time.monotonic()))
    else:
        with model_scope(models, principal.tenant_id, principal.account_id, deadline=deadline,
                         cancel_event=cancel_event, consumer=consumer,
                         isolate_selection=prepared.requested_model not in (None, '', 'main')):
            response = models.complete(body, requested_model=prepared.requested_model,
                                       timeout_s=max(.001,deadline-time.monotonic()),cancel_event=cancel_event)
    if not isinstance(response, dict):
        raise AIMethodError('ai_output_invalid')
    routing = response.get('routing')
    receipt = {'method_id':prepared.method_id,'method_version':prepared.method_version,
               'configuration_revision':prepared.configuration_revision,
               'model_receipt':{k:routing[k] for k in _RECEIPT_FIELDS if k in routing} if isinstance(routing,dict) else None,
               'usage':_usage(response),'elapsed_ms':round((time.monotonic()-started)*1000),
               'quality':'requires_business_validation'}
    if time.monotonic() >= deadline:
        raise AIMethodError('ai_deadline_expired',receipt)
    if cancel_event is not None and cancel_event.is_set():
        raise AIMethodError('cancelled',receipt)
    return {**receipt,'response':response}


def execute_ai_method(prepared,models,*,principal,input_value,deadline,cancel_event=None):
    completed=complete_ai_method(prepared,models,principal=principal,input_value=input_value,deadline=deadline,cancel_event=cancel_event)
    response=completed.pop('response');receipt=completed
    choices = response.get('choices')
    if not isinstance(choices,list) or len(choices) != 1 or not isinstance(choices[0],dict):
        raise AIMethodError('ai_output_invalid',receipt)
    choice = choices[0]
    if choice.get('finish_reason') == 'length':
        raise AIMethodError('ai_output_truncated',receipt)
    message = choice.get('message')
    content = message.get('content') if isinstance(message,dict) else None
    if content is None or isinstance(content,str) and not content.strip():
        raise AIMethodError('ai_output_empty',receipt)
    if not isinstance(content,str):
        raise AIMethodError('ai_output_invalid',receipt)
    try:
        validate_configuration({'result':{'type':'string','format':'json','maxLength':prepared.output_limit,
                                          'contentSchema':json.loads(prepared.schema_json)}},{'result':content})
    except ConfigValidationError:
        raise AIMethodError('ai_output_invalid',receipt) from None
    return {**receipt,'value':json.loads(content)}
