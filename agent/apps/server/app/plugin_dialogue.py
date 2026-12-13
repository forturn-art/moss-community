"""Manifest-declared plugin tools. Confirmation methods are never model tools."""
from collections.abc import Mapping
from copy import deepcopy
import hashlib
import json
import re
import sqlite3
from .hosting import get_host


DATASET_CONFIRMATION_PROVIDER = 'platform.library.datasets.v1'


def external_send_preview(text):
    """Literal full snapshot: CommonMark fences require at least three ticks."""
    fence='`'*max(3,max((len(part) for part in re.findall(r'`+',text)),default=0)+1)
    return fence+'text\n'+text+'\n'+fence




def safe_confirmation_summary(raw):
    """Copy bounded public metadata only; never recover a snapshot from prose.

    Limits reject the whole retained snapshot rather than presenting truncation
    as a complete plan. Dynamic maps accept only column keys, not arbitrary keys.
    """
    scope = dict.fromkeys(('sheet', 'range', 'data_start_row'), 'scalar')
    scope.update({k: ['scalar'] for k in ('header_rows', 'excluded_rows', 'blank_rows', 'unselected_sheets')})
    column = dict.fromkeys(('key', 'name', 'source_column', 'role', 'type', 'unit',
                           'precision_policy', 'date_policy', 'date_conversion_status',
                           'duplicate_policy'), 'scalar')
    column['conversion'] = ('nullable', dict.fromkeys(('target_unit', 'multiplier'), 'scalar'))
    accuracy = dict.fromkeys(('record_count', 'formula_count', 'selected_cell_count'), 'number')
    accuracy.update(numeric_sums=('map', 'numeric'), normalized_amount_sums_yuan=('map', 'numeric'))
    source_metadata = {
        'source_id': 'scalar', 'source_ref': {'kind': ('enum', ('library_file',)), 'fid': 'scalar'},
        'source_sha256': 'scalar', 'source_version': 'scalar', 'sheet': 'scalar',
        'range': 'scalar', 'record_count': 'number', 'row_spans': ('list', ('pair',), 4096),
    }
    manifest_metadata = {'kind': ('enum', ('source_set',)), 'schema_version': 'number',
                         'sources': ('list', source_metadata, 64)}
    contract = {
        'source_kind': ('enum', ('source_set', 'library_file')),
        'source_version': 'scalar', 'source_manifest': manifest_metadata,
        'source_ref': dict.fromkeys(('fid', 'version', 'sheet', 'range'), 'scalar'),
        'source_sha256': 'scalar', 'row_count': 'number', 'schema': [column],
        'plan': {'complete': 'scalar', 'metadata_complete': 'scalar', 'scope': scope,
                 'units': ('map', 'scalar'), 'columns': ('map', column),
                 'duplicate_policy': 'scalar', 'source_sha256': 'scalar'},
        'summary': {'row_count': 'number', 'record_count': 'number',
                    'selected_scope': scope, 'accuracy': accuracy},
        'save_plan': {'visibility': ('enum', ('private',))},
    }
    count = 0
    def copy(value, rule, depth=0):
        nonlocal count
        count += 1
        if depth > 8 or count > 4096:
            raise ValueError('summary_limit')
        if isinstance(rule, tuple) and rule[0] == 'nullable':
            return None if value is None else copy(value, rule[1], depth+1)
        if isinstance(rule, dict):
            if not isinstance(value, dict): raise ValueError('summary_shape')
            return {k: copy(value[k], sub, depth+1) for k, sub in rule.items() if k in value}
        if isinstance(rule, list):
            if not isinstance(value, list) or len(value) > 256: raise ValueError('summary_limit')
            return [copy(v, rule[0], depth+1) for v in value]
        if isinstance(rule, tuple) and rule[0] == 'list':
            if not isinstance(value, list) or len(value) > rule[2]: raise ValueError('summary_limit')
            return [copy(v, rule[1], depth+1) for v in value]
        if isinstance(rule, tuple) and rule[0] == 'pair':
            if not isinstance(value, list) or len(value) != 2 or any(type(v) is not int or v < 1 for v in value):
                raise ValueError('summary_shape')
            return [copy(v, 'number', depth+1) for v in value]
        if isinstance(rule, tuple) and rule[0] == 'enum':
            if value not in rule[1]: raise ValueError('summary_shape')
            return value
        if isinstance(rule, tuple):
            if not isinstance(value, dict) or len(value) > 256: raise ValueError('summary_limit')
            return {k: copy(v, rule[1], depth+1) for k, v in value.items()
                    if isinstance(k, str) and re.fullmatch(r'c[1-9][0-9]{0,4}', k)}
        if value is None or type(value) in (bool, int, float, str):
            if isinstance(value, str) and len(value) > 512: raise ValueError('summary_limit')
            if rule == 'number' and type(value) not in (int, float): raise ValueError('summary_shape')
            if rule == 'numeric' and (type(value) not in (int, float, str)
                    or isinstance(value, str) and not re.fullmatch(r'-?[0-9]+(?:\.[0-9]+)?', value)):
                raise ValueError('summary_shape')
            return value
        raise ValueError('summary_shape')
    try:
        result = copy(raw, contract)
        if isinstance(raw, dict) and (raw.get('source_kind') in ('source_set', 'source_manifest') or 'source_manifest' in raw):
            manifest = result.get('source_manifest')
            if (result.get('source_kind') != 'source_set' or not isinstance(manifest, dict)
                    or set(manifest) != set(manifest_metadata) or type(manifest['schema_version']) is not int
                    or manifest['schema_version'] != 1 or not 2 <= len(manifest['sources']) <= 64):
                raise ValueError('summary_shape')
            ids = set(); span_count = 0; row_count = 0
            for source in manifest['sources']:
                if (set(source) != set(source_metadata) or set(source['source_ref']) != {'kind', 'fid'}
                        or not isinstance(source['source_ref']['fid'], str) or not source['source_ref']['fid']
                        or not isinstance(source['source_id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', source['source_id'])
                        or source['source_id'] in ids or not isinstance(source['source_sha256'], str)
                        or not re.fullmatch(r'[0-9a-f]{64}', source['source_sha256'])
                        or type(source['source_version']) not in (str, int) or not str(source['source_version'])
                        or not isinstance(source['sheet'], str) or not source['sheet']
                        or not isinstance(source['range'], str) or not re.fullmatch(r'[A-Z]+[1-9][0-9]*:[A-Z]+[1-9][0-9]*', source['range'])
                        or type(source['record_count']) is not int or source['record_count'] < 0):
                    raise ValueError('summary_shape')
                ids.add(source['source_id']); last = 0; total = 0
                for first, end in source['row_spans']:
                    if first <= last or end < first: raise ValueError('summary_shape')
                    last = end; total += end - first + 1
                span_count += len(source['row_spans']); row_count += total
                if span_count > 4096 or total != source['record_count']: raise ValueError('summary_shape')
            manifest_sha = hashlib.sha256(json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()
            if result.get('source_sha256') != manifest_sha or result.get('source_version') != manifest_sha:
                raise ValueError('summary_shape')
            if 'row_count' in result and result['row_count'] != row_count: raise ValueError('summary_shape')
        encoded = json.dumps(result, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode('utf-8')
        return result if result and len(encoded) <= 32768 else None
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None


def _binding(row):
    spec = row['spec']
    value = spec.model_dump(mode='json') if hasattr(spec, 'model_dump') else vars(spec)
    account = row['account']
    asset = row.get('asset')
    manifest_version = None
    try:
        host = get_host()
        manifest = host.manifests.get(row.get('plugin')) if isinstance(getattr(host, 'manifests', None), Mapping) else None
        if manifest is not None:
            metadata = getattr(manifest, 'metadata', None)
            manifest_version = metadata.get('version') if isinstance(metadata, dict) else None
    except (RuntimeError, AttributeError, KeyError, TypeError):
        pass
    frozen = {'asset_id':row.get('asset_id'),'account':account.get('account_id'),
              'tenant':account.get('tenant_id'),'spec':value,
              'version':getattr(asset,'active_version_no',None),
              'plugin_version':manifest_version,'mount_epoch':row.get('_mount_epoch')}
    return hashlib.sha256(json.dumps(frozen,sort_keys=True,default=str).encode()).hexdigest()


def _dataset_reference(token):
    if not isinstance(token,str) or len(token)>4096:
        raise ValueError('confirmation_contract_invalid')
    value=json.loads(token)
    if (not isinstance(value,dict) or set(value)!={'transaction_ref','digest'}
            or not isinstance(value['transaction_ref'],str) or not 1<=len(value['transaction_ref'])<=128
            or not isinstance(value['digest'],str) or not re.fullmatch('[0-9a-f]{64}',value['digest'])):
        raise ValueError('confirmation_contract_invalid')
    return value


def system_dialogue_rows(account, ready):
    import copy
    from types import SimpleNamespace
    from .plugin_governance_display import state as display_state
    from .hosting import principal_from
    if not isinstance(account, dict):
        return []
    account_id = account.get('account_id')
    tenant_id = account.get('tenant_id')
    if not account_id or not tenant_id:
        return []
    try:
        host = get_host()
    except RuntimeError:
        return []
    if host is None:
        return []
    manifests = host.manifests
    if not isinstance(manifests, Mapping):
        return []
    factory = getattr(host, '_factory_manifests', None)
    if not isinstance(factory, Mapping):
        factory = {}
    perms = account.get('permissions')
    if isinstance(perms, (list, tuple, set, frozenset)):
        account_perms = set(perms)
    else:
        account_perms = set()
    native = getattr(host, 'native_lifecycle', False) is True
    rows = []
    for pid, manifest in manifests.items():
        if manifest is None:
            continue
        if manifest.kind != 'system':
            continue
        governance = manifest.governance
        if not isinstance(governance, dict):
            continue
        if governance.get('callable_by_session') is not True:
            continue
        metadata = manifest.metadata
        if not isinstance(metadata, dict):
            continue
        hosting = metadata.get('hosting')
        if not isinstance(hosting, dict):
            continue
        if hosting.get('dialogue_tools_always_available') is not True:
            continue
        tools = hosting.get('dialogue_tools')
        if not isinstance(tools, (list, tuple)) or not tools:
            continue
        try:
            if not ready(pid):
                continue
            if native:
                permission = host.describe_call(pid, 'invoke', principal_from(account))['permission']
                if permission.get('status') != 'allowed':
                    continue
        except Exception:
            continue
        required = set()
        cur = manifest.required_permissions
        if isinstance(cur, (list, tuple, set, frozenset)):
            required.update(cur)
        inst = factory.get(pid)
        if inst is not None:
            ip = getattr(inst, 'required_permissions', None)
            if isinstance(ip, (list, tuple, set, frozenset)):
                required.update(ip)
        if required and (not required.issubset(account_perms)):
            continue
        name = metadata.get('label') or metadata.get('name') or pid
        rows.append({'asset_type': 'plugin', 'asset_id': pid, 'plugin': pid, 'name': name, 'account': copy.deepcopy(account), 'spec': SimpleNamespace(config=None)})
    if not rows:
        return []
    try:
        services = getattr(host, 'services', None)
        settings = services.get('plugin_settings') if isinstance(services, Mapping) else None
        store = getattr(settings, 'store', None)
        if store is None:
            return [] if native else rows
        return [row for row in rows
                if display_state(store, tenant_id, row['asset_id'])['flags']['conversation']]
    except Exception:
        return []


def with_system_dialogue_rows(rows, account, ready):
    """Use explicit system declarations; keep existing mounted rows authoritative."""
    rows = list(rows)
    existing = {row.get('plugin') for row in rows}
    return rows + [row for row in system_dialogue_rows(account, ready) if row['plugin'] not in existing]


def selected_declaration(chosen, arguments):
    if chosen is None:return None
    row,item=chosen
    routes=item.get('_selector_routes')
    if routes is None:return chosen
    value=arguments.get('source') if isinstance(arguments,dict) else None
    return routes.get(value) if isinstance(value,str) else None


def valid_tool_adapter(item, actions):
    adapter=item.get('tool_adapter')
    if adapter is None:return True
    if not isinstance(adapter,dict) or adapter.get('kind')!='bounded_source_v1' or item.get('read_only') is not True:return False
    role=adapter.get('role')
    expected={'kind','role'} if role=='search' else {'kind','role','validate_action'}
    return (role in ('search','read') and set(adapter)==expected
            and (role!='read' or isinstance(adapter['validate_action'],str) and adapter['validate_action'] in actions))


def bounded_source_binding(rows, ready):
    """Select exactly one complete, currently visible bounded source provider."""
    candidates={}
    for name,(row,item) in declared(rows,ready).items():
        adapter=item.get('tool_adapter')
        if not isinstance(adapter,dict) or adapter.get('kind')!='bounded_source_v1':continue
        permissions=set(row.get('account',{}).get('permissions') or [])
        if not ({'resource:query','platform:admin'} & permissions):continue
        entry=candidates.setdefault(row['plugin'],{'plugin_id':row['plugin'],'binding':_binding(row),'tools':{},'roles':set()})
        if adapter['role'] in entry['roles'] or entry['binding']!=_binding(row):return None
        entry['tools'][name]=deepcopy(item);entry['roles'].add(adapter['role'])
    if len(candidates)!=1:return None
    value=next(iter(candidates.values()))
    if value.pop('roles')!={'search','read'}:return None
    return value


def declared(rows, ready, reserved=()):
    groups={}
    try:host=get_host()
    except RuntimeError:return {}
    for row in rows:
        if row.get('asset_type') not in ('resource','plugin') or not ready(row['plugin']):continue
        manifest=host.manifests.get(row['plugin'])
        if not manifest:continue
        actions=manifest.metadata.get('actions') or []
        tools=manifest.metadata.get('hosting',{}).get('dialogue_tools',[])
        callbacks = set()
        for declaration in tools:
            if declaration.get('confirmation_kind') != 'exact_phrase':
                continue
            variants = declaration.get('confirmation_variants', [])
            choices = [declaration, *variants] if isinstance(variants, list) else [declaration]
            callbacks.update(choice['confirmation_action'] for choice in choices
                             if isinstance(choice, dict) and isinstance(choice.get('confirmation_action'), str))
        for item in tools:
            if item.get('action') in callbacks:
                continue
            from .services.pending_confirmation import valid_exact_declaration
            if not valid_exact_declaration(item, actions, tools):
                continue
            from .plugin_continuation import valid_contract
            from .model_projection import valid_projection
            from .source_result_contract import valid_contract as valid_source_result
            if not valid_contract(item) or not valid_projection(item) or not valid_source_result(item):continue
            if not valid_tool_adapter(item,actions):continue
            name=item.get('name');action=item.get('action')
            if set(item.get('parameters',{}).get('properties',{})) & {'action','principal','tenant','account','tenant_id','account_id','permissions'}:continue
            if name in reserved:continue
            if not isinstance(name,str) or action not in actions or not isinstance(item.get('parameters'),dict):continue
            if item.get('result_shape') not in (None,'raw_body_v1'):continue
            groups.setdefault(name,[]).append((row,deepcopy(item)))
    result={}
    for name,choices in groups.items():
        if len(choices)>1 and all(item.get('tool_adapter',{}).get('kind')=='bounded_source_v1' for _,item in choices):
            # Multiple mounts of the same provider are aliases, not a second
            # source authority. Bind the full mount set in stable order.
            if len({row['plugin'] for row,_ in choices})==1 and all(item==choices[0][1] for _,item in choices):
                ordered=sorted(choices,key=lambda pair:_binding(pair[0]))
                row=dict(ordered[0][0]);row['_mount_epoch']=hashlib.sha256(json.dumps([_binding(r) for r,_ in ordered]).encode()).hexdigest()
                choices=[(row,ordered[0][1])]
        if not any('selector' in item for _,item in choices):
            if len(choices)==1:result[name]=choices[0]
            continue
        routes={};common=None;invalid=False
        for row,item in choices:
            selector=item.get('selector');schema=item['parameters'];prop=schema.get('properties',{}).get('source')
            if (not isinstance(selector,dict) or set(selector)!={'parameter','value'}
                or selector['parameter']!='source' or selector['value']!=row['plugin']
                or selector['value'] in routes or not isinstance(prop,dict) or prop.get('type')!='string'
                or selector['value'] not in prop.get('enum',[]) or 'source' not in schema.get('required',[])):
                invalid=True;break
            signature={'description':item.get('description',''),'parameters':schema}
            if common is not None and signature!=common:invalid=True;break
            common=deepcopy(signature);routes[selector['value']]=(row,item)
        if invalid or not routes:continue
        row,item=choices[0];merged=deepcopy(item)
        merged['parameters']['properties']['source']['enum']=list(routes)
        merged['_selector_routes']=routes
        result[name]=(row,merged)
    return result


def tool_description(item):
    text=item.get('description','');guidance=item.get('guidance')
    return text+'\n'+guidance if isinstance(guidance,str) and 0<len(guidance)<=16000 else text


def tool_specs(rows, ready, reserved=()):
    return [{'type':'function','function':{'name':name,'description':tool_description(item),'parameters':item['parameters']}} for name,(row,item) in declared(rows,ready,reserved).items()]


def supports_preparation_receipt(item):
    """Declared data preparation is an operation, never a commit tool."""
    return (item.get('confirmation_kind') == 'exact_phrase' and bool(item.get('confirmation_action'))) or (item.get('confirmation_kind') == 'external_send'
            and item.get('confirmation_action') == 'confirm_send'
            and item.get('cancellation_action') == 'cancel_send') or (item.get('confirmation_provider') == DATASET_CONFIRMATION_PROVIDER
            and item.get('confirmation_action') == 'commit'
            and item.get('evidence_provider') == DATASET_CONFIRMATION_PROVIDER
            and item.get('evidence_mode') == 'sealed_dataset')


def _readonly_arguments(item, args):
    # Reuse the host's existing JSON shape checker; do not coerce enums or types.
    from .analysis_tools import RequestGate
    schema=item.get('parameters') or {}
    return (isinstance(args,dict) and not set(schema.get('required',[]))-set(args)
            and RequestGate._operation_argument_shape(args,schema,execution=True))


def _readonly_evidence(row, item, args, result):
    """Qualify only an actual currently declared read response, never full data."""
    if (item.get('evidence_mode')!='readonly_result' or item.get('read_only') is not True
            or any(key in item for key in ('completion_receipt','confirmation_action','confirmation_provider'))
            or not _readonly_arguments(item,args)):
        return None
    from .source_result_contract import valid_contract as valid_source_result, qualified_range
    if not valid_source_result(item):return None
    try:
        metadata=get_host().manifests[row['plugin']].metadata
        if (item not in metadata.get('hosting',{}).get('dialogue_tools',[])
                or item.get('action') not in metadata.get('actions',[])
                or row.get('_execution_binding')!=_binding(row)):
            return None
        canonical=lambda value:json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')
        args_hash=hashlib.sha256(canonical(args)).hexdigest()
        if row.get('_execution_arguments_digest')!=args_hash:return None
        original=row.get('_original_arguments',args)
        original_hash=hashlib.sha256(canonical(original)).hexdigest()
        success=isinstance(result,dict) and (result.get('ok') is True or item.get('result_shape')=='raw_body_v1' and item.get('evidence_role')=='document' and result and result.get('ok') is not False and not result.get('error'))
        body=result if item.get('result_shape')=='raw_body_v1' and isinstance(result,dict) else result.get('result') if success else None
        declaration=item.get('evidence_result')
        if (declaration and isinstance(body,dict) and body.get('ok') is False
                and body.get('error') in ('source_version_changed','document_unavailable')
                and isinstance(args.get('doc_id'),str)):
            return {'kind':'source_invalidation','state':'unavailable','resource_binding':row['_execution_binding'],
                'tool_name':item['name'],'response_container_path':'' if item.get('result_shape')=='raw_body_v1' else '/result','arguments_digest':original_hash,'response_sha256':hashlib.sha256(canonical(body)).hexdigest()}
        if (not isinstance(body,dict) or not body or body.get('ok') is False or body.get('error')
                or any(body.get(key) for key in ('needs_input','needs_selection','confirmation'))
                or any(result.get(key) for key in ('error','needs_input','needs_selection','confirmation'))):
            return None
        raw=canonical(body)
        if len(raw)>1024*1024:return None
        proof={'kind':'fact','provider':'platform.plugins.invoke.v1','tool_name':item['name'],
                'action':item['action'],'provider_plugin':row['plugin'],'response_container_path':'' if item.get('result_shape')=='raw_body_v1' else '/result','arguments_digest':original_hash,'response_sha256':hashlib.sha256(raw).hexdigest(),
                'resource_binding':row['_execution_binding'],'completeness_scope':'returned_tool_response_only'}
        if item.get('result_shape')=='raw_body_v1':
            proof.update(provider=row['plugin'],asset_id=row.get('asset_id'),public_provider='platform.plugins.invoke.v1')
        if declaration:
            original=body if declaration['container_path']=='/result' else result
            range_proof=qualified_range(declaration,args,original)
            if range_proof is None:return None
            proof['source_result']={'declaration':deepcopy(declaration),'container_path':declaration['container_path'],
                'range':range_proof,'source':row['plugin']}
            proof['response_sha256']=hashlib.sha256(canonical(original)).hexdigest()
            if item.get('result_shape')=='raw_body_v1':
                resolved={key:deepcopy(args[key]) for key in ('doc_id','source_version','offset','limit','max_chars') if key in args}
                resolved.setdefault('offset',0)
                proof['source_result']['resolved_arguments']=resolved
                proof['source_result']['resolved_arguments_digest']=hashlib.sha256(canonical({**args,**resolved})).hexdigest()
        if item.get('source_quote_contract')=='literal_paragraphs_v1':proof['source_quote_contract']='literal_paragraphs_v1'
        if item.get('evidence_role') in ('search','document','calculation'):
            proof['read_role']=item['evidence_role']
            if item['evidence_role']=='calculation':proof['kind']='calculation'
        if isinstance(item.get('evidence_label'),str) and 0<len(item['evidence_label'])<=80:
            proof['display_label']=item['evidence_label']
        return proof
    except (RuntimeError,AttributeError,KeyError,ValueError,TypeError,UnicodeError,RecursionError,OverflowError):
        return None


def qualify_evidence(row, item, args, result, providers):
    """Only the host calls provider callbacks selected from an authorized manifest."""
    if item.get('evidence_provider')=='platform.plugins.invoke.v1':
        return _readonly_evidence(row,item,args,result)
    if item.get('confirmation_kind') in ('external_send','exact_phrase') and supports_preparation_receipt(item):
        body=result.get('result') if isinstance(result,dict) and result.get('ok') is True else None
        if (isinstance(body,dict) and body.get('state')=='prepared'
                and isinstance(body.get('display_text'),str) and body['display_text']
                and (body.get('confirmation') or {}).get('requires_user_confirmation') is True):
            return {'kind':'operation','tool_name':item['name'],'account_id':row['account']['account_id'],
                    'tenant_id':row['account']['tenant_id'],'resource_binding':_binding(row),
                    'arguments_digest':hashlib.sha256(json.dumps(args,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()}
        return None
    receipt=item.get('completion_receipt')
    draft_receipt = (isinstance(receipt,dict) and set(receipt)=={'id_field','state','revision_field'}
                     and receipt.get('state')=='prepared')
    if isinstance(receipt,dict) and (set(receipt)=={'id_field'} or draft_receipt):
        body=(result.get('result') if isinstance(result.get('result'),dict) else result) if isinstance(result,dict) and result.get('ok') is True else None
        field=receipt.get('id_field')
        if (not isinstance(field,str) or not re.fullmatch('[A-Za-z_][A-Za-z0-9_]{0,63}',field)
                or not isinstance(body,dict)
                or (body.get('ok') is False if draft_receipt else body.get('ok') is not True)
                or body.get('error')
                or any(body.get(k) for k in ('needs_input','needs_selection','confirmation'))
                or (body.get('state')!='prepared' if draft_receipt else body.get('state') in ('cancelled','expired','pending','prepared','accepted'))
                or not isinstance(body.get(field),str) or not body[field]):return None
        if draft_receipt:
            revision_field=receipt.get('revision_field')
            if (not isinstance(revision_field,str) or not re.fullmatch('[A-Za-z_][A-Za-z0-9_]{0,63}',revision_field)
                    or type(body.get(revision_field)) is not int or body[revision_field]<1):return None
        qualified = {'kind':'operation','tool_name':item['name'],'account_id':row['account']['account_id'],
                'tenant_id':row['account']['tenant_id'],'resource_binding':row.get('_execution_binding') or _binding(row),
                'arguments_digest':hashlib.sha256(json.dumps(args,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()}
        # Never export a raw business identifier or a preparation/confirmation receipt.
        provider, tool = row.get('plugin'), item.get('name')
        terminal = body.get('state') in (None, 'ok', 'done', 'completed', 'success', 'succeeded', 'sent', 'delivered')
        if (not draft_receipt and terminal and not result.get('error')
                and not any(result.get(k) for k in ('needs_input','needs_selection','confirmation'))
                and all(isinstance(v,str) and 0 < len(v) <= 128 for v in (provider,tool))):
            label = item.get('description')
            if (not isinstance(label,str) or not label.strip() or len(label)>80
                    or any(ord(c)<32 for c in label)):
                label = tool
            if len(label)>80:return qualified
            qualified['_operation_receipt'] = {'provider_id':provider,'tool_name':tool,
                'receipt_sha256':hashlib.sha256(json.dumps(body[field],ensure_ascii=False,
                    separators=(',',':')).encode('utf-8')).hexdigest(), 'label':label}
        return qualified
    provider=item.get('evidence_provider')
    if provider not in ('platform.files.source.v1','platform.library.datasets.v1'):
        return None
    mode=item.get('evidence_mode')
    if provider=='platform.library.datasets.v1' and mode not in ('sealed_dataset','dataset_page'):return None
    handler=providers.get(provider)
    if not callable(handler) or not isinstance(result,dict) or result.get('ok') is not True:return None
    body=result.get('result')
    if not isinstance(body,dict):return None
    try:
        verified=handler(args,body,mode)
        if provider=='platform.files.source.v1':
            if (body.get('source_ref')!=args.get('source_ref') or body.get('source_sha256')!=verified['source_sha256']
                    or body.get('source_version')!=verified['version']):return None
            verified={'kind':'fact','source_ref':verified['source_ref'],'source_sha256':verified['source_sha256'],
                      'source_version':verified['version']}
        if (not isinstance(verified,dict) or verified.get('kind') not in ('fact','calculation')
                or args.get('source_ref',verified.get('source_ref'))!=verified.get('source_ref')):return None
        qualified = {**verified,'provider':provider,'resource_binding':row.get('_execution_binding') or _binding(row),'asset_id':row.get('asset_id')}
        # This proves preparation only. The separately governed commit remains pending.
        if (supports_preparation_receipt(item)
                and verified.get('complete_dataset') is True and verified.get('state') == 'prepared'
                and body.get('state') == 'prepared' and body.get('transaction_ref') == verified.get('transaction_ref')
                and body.get('digest') == verified.get('digest')
                and isinstance(body.get('confirmation'),dict) and body['confirmation'].get('requires_user_confirmation') is True):
            qualified['preparation_receipt'] = {'kind':'operation','tool_name':item['name'],
                'account_id':row['account']['account_id'],'tenant_id':row['account']['tenant_id'],
                'arguments_digest':hashlib.sha256(json.dumps(args,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()}
        return qualified
    except (ValueError,TypeError,KeyError,PermissionError,OSError,ArithmeticError,sqlite3.Error):
        return None


def invoke(name, args, rows, ready, call, principal_from, conv_store, conversation_id, reserved=(), cancel_event=None, evidence_sink=None, continuation=None):
    available=declared(rows,ready,reserved).get(name)
    if not available:return None
    chosen=selected_declaration(available,args)
    if chosen is None:return {'ok':False,'error':available[1].get('selector_error','plugin_tool_argument_invalid') if available[1].get('selector_error') in ('document_source_required',) else 'plugin_tool_argument_invalid'}
    row,item=chosen
    execution_binding=_binding(row)
    original_arguments=deepcopy(args)
    if item.get('argument_projection')=='declared' and isinstance(args,dict):args={k:v for k,v in args.items() if k in item['parameters'].get('properties',{})}
    if continuation is not None and isinstance(args,dict):
        try:args=continuation.resolve(row,item,args)
        except ValueError as exc:return {'ok':False,'error':str(exc)}
    elif isinstance(args,dict) and 'continuation_ref' in args:
        return {'ok':False,'error':'continuation_unavailable'}
    from .plugin_continuation import prepare_original_range,finish_original_range
    args,range_adjustment=prepare_original_range(row,item,args,continuation)
    if (not isinstance(args,dict) or set(args)-set(item['parameters'].get('properties',{}))
            or not _readonly_arguments(item,args)):
        code=item.get('argument_error')
        if code not in ('tool_arguments_invalid_shape','invalid_database_request'):code='plugin_tool_argument_invalid'
        missing=set(item['parameters'].get('required',[]))-set(args) if isinstance(args,dict) else set()
        if missing and item.get('required_error')=='registered_query_required':code='registered_query_required'
        return {'ok':False,'error':code}
    from .services.professional_context import scope_dialogue_profile_arguments
    scoped_args, scope_error = scope_dialogue_profile_arguments(
        row, item, args, conv_store, conversation_id, host=get_host())
    if scope_error:
        return {'ok':False,'error':scope_error}
    args = scoped_args
    from .services.pending_confirmation import canonical_confirmation_operation, exact_operation
    item = exact_operation(item, args.get('operation'))
    execution_arguments_digest=None
    if item.get('evidence_provider')=='platform.plugins.invoke.v1':
        if not _readonly_arguments(item,args):return {'ok':False,'error':'plugin_tool_argument_invalid'}
        try:
            execution_arguments_digest=hashlib.sha256(json.dumps(args,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')).hexdigest()
        except (ValueError,TypeError,UnicodeError,RecursionError,OverflowError):
            return {'ok':False,'error':'plugin_tool_argument_invalid'}
    existing=getattr(conv_store,'get_pending',lambda _:None)(conversation_id)
    last_receipt = existing if (existing or {}).get('kind') == 'exact_confirmation_receipt' else None
    if (last_receipt and item.get('confirmation_variants') and not item.get('confirmation_action')):
        return {'ok': False, 'error': 'explicit_user_request_required'}
    if (last_receipt and item.get('confirmation_action') == last_receipt.get('callback') and name == last_receipt.get('tool_name')
            and canonical_confirmation_operation(item, args.get('operation')) == canonical_confirmation_operation(item, last_receipt.get('operation'))):
        return {'ok': False, 'error': 'action_already_confirmed', 'message': '本轮已有该操作的真实回执，请继续原请求。'}
    if item.get('confirmation_action') and existing and not last_receipt:
        return {'ok':False,'error':'another_confirmation_pending','message':'当前简报尚待确认或取消，请先处理，不覆盖其他待决动作。'}
    if cancel_event is not None and cancel_event.is_set():
        return {'ok':False,'error':'cancelled'}
    call_options={'cancel_event':cancel_event} if cancel_event is not None else {}
    from contextlib import nullcontext
    from dsh_plugin_runtime.call_source import _dialogue_source_scope
    from dsh_plugin_runtime.host import Principal
    principal=principal_from(row['account'])
    send_locale = None
    if item.get('confirmation_kind') == 'external_send' and isinstance(principal, Principal):
        from dsh_plugin_runtime.localization_context import _locale_frame
        frame = _locale_frame(principal)
        if frame is not None:
            send_locale = frame['response_locale']
    source_scope=_dialogue_source_scope(principal,conversation_id) if conversation_id and isinstance(principal,Principal) else nullcontext()
    with source_scope:
        result=call(row['plugin'],'invoke',{'action':item['action'],**args},principal,row['spec'].config,**call_options)
    from .model_projection import mark_public_result
    result=mark_public_result(result,row['plugin'])
    if item.get('result_shape')=='raw_body_v1':
        body=(result.get('result') or {}).get('body') if isinstance(result,dict) and result.get('ok') is True else None
        if not isinstance(body,dict):return {'ok':False,'error':'plugin_tool_result_invalid'}
        result=deepcopy(body)
        result=finish_original_range(row,item,args,result,range_adjustment,continuation)
        if item.get('result_source') is True:result={**result,'source':row['plugin']}
    confirmation=(result.get('result') or {}).get('confirmation') if isinstance(result,dict) and result.get('ok') else None
    expected=item.get('confirmation_action')
    # A trusted terminal reply clears only its own pending transaction, never another proposal.
    terminal=(result.get('result') or {}) if isinstance(result,dict) and result.get('ok') else {}
    if (existing and existing.get('provider')==DATASET_CONFIRMATION_PROVIDER
            and existing.get('plugin_id')==row['plugin'] and existing.get('binding')==_binding(row)
            and terminal.get('state') in ('cancelled','expired','committed')):
        try:reference=_dataset_reference(existing['token'])
        except (ValueError,TypeError,KeyError):reference={}
        if reference.get('transaction_ref')==terminal.get('transaction_ref'):
            conv_store.set_pending(conversation_id,None)
    if confirmation:
        if not conversation_id or not expected or confirmation.get('action')!=expected or not isinstance(confirmation.get('token'),str):
            return {'ok':False,'error':'confirmation_contract_invalid'}
        # Only the next actual user message can confirm; the token is not a model tool.
        pending={'kind':'plugin_confirmation','plugin_id':row['plugin'],'action':expected,'token':confirmation['token']}
        if item.get('confirmation_kind') == 'exact_phrase':
            display = terminal.get('display_text')
            if (terminal.get('state') != 'prepared' or not isinstance(display, str) or not display.strip()
                    or len(display) > 12000 or not 1 <= len(confirmation['token']) <= 512):
                return {'ok':False,'error':'confirmation_summary_invalid'}
            pending.update(confirmation_kind='exact_phrase', confirmation_phrase=item['confirmation_phrase'],
                           display_text=display, conversation_id=conversation_id, tool_name=name,
                           asset_id=row.get('asset_id'), binding=_binding(row))
            if item.get('confirmation_variants') and args.get('operation') is not None:
                pending['operation'] = args['operation']
            if item.get('completion_watch'):
                pending['watch_arguments'] = {k: args[k] for k in ('operation','source') if k in args}
            if last_receipt:
                pending['previous_receipt'] = last_receipt
            if item.get('confirmation_continue') is True:
                origin = (last_receipt or {}).get('origin_message_id')
                message = conv_store.confirmation_user_message(conversation_id, origin)
                if not message:
                    return {'ok': False, 'error': 'confirmation_origin_unavailable'}
                pending.update(confirmation_continue=True, origin_message_id=message['id'])
        if item.get('confirmation_kind') == 'external_send':
            display=terminal.get('display_text')
            if not isinstance(display,str) or not display or len(display)>24000:
                return {'ok':False,'error':'confirmation_summary_invalid'}
            pending.update(confirmation_kind='external_send',asset_id=row.get('asset_id'),
                           binding=_binding(row),display_text=display)
            if send_locale is not None:
                pending['response_locale'] = send_locale
        provider=item.get('confirmation_provider')
        if provider:
            if provider!=DATASET_CONFIRMATION_PROVIDER:return {'ok':False,'error':'confirmation_provider_unavailable'}
            try:_dataset_reference(confirmation['token'])
            except (ValueError,TypeError):return {'ok':False,'error':'confirmation_contract_invalid'}
            pending.update(provider=provider,asset_id=row.get('asset_id'),binding=_binding(row))
            raw_summary = confirmation.get('summary')
            summary = safe_confirmation_summary(raw_summary)
            multi_source = any(isinstance(value, dict) and (
                value.get('source_kind') in ('source_set', 'source_manifest') or
                'source_manifest' in value or 'sources' in value)
                for value in (raw_summary, terminal, args))
            if multi_source and (summary is None or 'source_manifest' not in summary):
                return {'ok': False, 'error': 'confirmation_contract_invalid'}
            if summary is not None:
                pending['confirmation_summary'] = summary
                pending['confirmation_summary_sha256'] = hashlib.sha256(
                    json.dumps(summary, ensure_ascii=False, sort_keys=True,
                               separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()
        if item.get('confirmation_kind') in ('external_send', 'exact_phrase'):
            if not conv_store.replace_pending_if_current(conversation_id,last_receipt,pending):
                if item.get('confirmation_kind') == 'external_send':
                    cancel_confirmation(pending,rows,ready,call,principal_from,conversation_id=conversation_id)
                return {'ok':False,'error':'another_confirmation_pending'}
        else:
            conv_store.set_pending(conversation_id,pending)
        result=deepcopy(result);result['result']['confirmation'].pop('token',None)
        result['result']['confirmation']['requires_user_confirmation']=True
    native_projection=item.get('native_projection')
    if isinstance(native_projection,dict) and set(native_projection)=={'method','defaults'} and native_projection['method'] in ('query','invoke') and isinstance(native_projection['defaults'],dict) and set(native_projection['defaults'])<=set(item['parameters'].get('properties',{})):
        from .model_projection import project_native_result
        result=project_native_result(row['plugin'],native_projection['method'],{**native_projection['defaults'],**args},result)
    if callable(evidence_sink):
        evidence_sink({**row,'_execution_binding':execution_binding,'_execution_arguments_digest':execution_arguments_digest,'_original_arguments':original_arguments},item,deepcopy(args),result)
    if continuation is not None:
        try:
            reference = continuation.capture(name,row,item,args,result)
            from .model_projection import project_captured
            result = project_captured(result,item,reference)
        except ValueError as exc:return {'ok':False,'error':str(exc)}
    return result


def confirm(pending, rows, ready, call, principal_from, *, confirmation_providers=None, conversation_id=None,
            user_message_id=None, user_text=None, has_attachments=False):
    from .services.pending_confirmation import exact_operation
    choices = ((row, exact_operation(item, pending.get('operation'))) for row,item in declared(rows,ready).values())
    matching=[(row,item) for row,item in choices if row['plugin']==pending['plugin_id']
              and item.get('confirmation_action')==pending['action']
              and (item.get('confirmation_kind') == 'exact_phrase') == (pending.get('confirmation_kind') == 'exact_phrase')]
    if not matching:return {'ok':False,'error':'插件未挂载、未就绪或确认方法已撤销'}
    if pending.get('confirmation_kind') == 'exact_phrase':
        from .services.pending_confirmation import matches_exact_phrase
        from dsh_plugin_runtime.call_source import _user_conversation_source_scope
        from dsh_plugin_runtime.governance_usage import caller_origin
        matching = [(row,item) for row,item in matching if item.get('confirmation_kind') == 'exact_phrase'
                    and item.get('confirmation_action') and bool(item.get('confirmation_continue')) == bool(pending.get('confirmation_continue'))
                    and item['name'] == pending.get('tool_name') and item['confirmation_phrase'] == pending.get('confirmation_phrase')
                    and row.get('asset_id') == pending.get('asset_id') and _binding(row) == pending.get('binding')]
        if (len(matching) != 1 or not conversation_id or pending.get('conversation_id') != conversation_id
                or not pending.get('presented_message_id') or not user_message_id or has_attachments
                or not matches_exact_phrase(pending, user_text)):
            return {'ok':False,'error':'confirmation_context_changed'}
        row,_ = matching[0]
        principal = principal_from(row['account'])
        origin = caller_origin.set('professional_ui')
        try:
            with _user_conversation_source_scope(principal, conversation_id, label='dialogue_exact_confirmation.v1'):
                return call(row['plugin'],'invoke',{'action':pending['action'],'confirmation_token':pending['token'],
                            'confirmation_message_id':user_message_id},principal,row['spec'].config)
        finally:
            caller_origin.reset(origin)
    provider=pending.get('provider')
    if provider:
        matching=[(row,item) for row,item in matching if item.get('confirmation_provider')==provider
                  and row.get('asset_id')==pending.get('asset_id') and _binding(row)==pending.get('binding')]
        handler=(confirmation_providers or {}).get(provider)
        if provider!=DATASET_CONFIRMATION_PROVIDER or not matching or not callable(handler):
            return {'ok':False,'error':'confirmation_provider_unavailable_or_changed'}
        row,_=matching[0]
        try:
            reference=_dataset_reference(pending['token'])
            receipt=handler(reference['transaction_ref'],reference['digest'],principal_from(row['account']))
            # The receipt remains between the trusted provider and worker; never a model tool argument.
            result=call(row['plugin'],'invoke',{'action':pending['action'],
                        'transaction_ref':reference['transaction_ref'],'confirmation_ref':receipt['confirmation_ref']},
                        principal_from(row['account']),row['spec'].config)
            return {**result,'confirmation_provider':provider}
        except (ValueError,TypeError,KeyError,PermissionError,OSError) as exc:
            return {'ok':False,'error':str(exc),'confirmation_provider':provider}
    if pending.get('confirmation_kind') == 'external_send':
        matching=[(row,item) for row,item in matching if item.get('confirmation_kind')=='external_send'
                  and row.get('asset_id')==pending.get('asset_id') and _binding(row)==pending.get('binding')]
        if not matching or not conversation_id:
            return {'ok':False,'error':'发送候选的资源、配置或会话已变化，请重新准备'}
        from dsh_plugin_runtime.call_source import _dialogue_source_scope
        row,_=matching[0]
        principal=principal_from(row['account'])
        with _dialogue_source_scope(principal,conversation_id):
            return call(row['plugin'],'invoke',{'action':pending['action'],'confirmation_token':pending['token']},principal,row['spec'].config)
    row,_=matching[0]
    return call(row['plugin'],'invoke',{'action':pending['action'],'confirmation_token':pending['token']},principal_from(row['account']),row['spec'].config)


def cancel_confirmation(pending, rows, ready, call, principal_from, *, conversation_id):
    if pending.get('confirmation_kind') != 'external_send':
        return {'ok':False,'error':'unsupported_cancellation'}
    matching=[(row,item) for row,item in declared(rows,ready).values()
              if row['plugin']==pending['plugin_id'] and row.get('asset_id')==pending.get('asset_id')
              and _binding(row)==pending.get('binding') and item.get('cancellation_action')=='cancel_send']
    if not matching:
        # Removed/config-changed drafts cannot be sent through the consumer anymore.
        return {'ok':True,'result':{'state':'invalidated'}}
    row,_=matching[0]
    from dsh_plugin_runtime.call_source import _dialogue_source_scope
    principal=principal_from(row['account'])
    with _dialogue_source_scope(principal,conversation_id):
        return call(row['plugin'],'invoke',{'action':'cancel_send','confirmation_token':pending['token']},principal,row['spec'].config)


def dataset_confirmation_reference(pending):
    if pending.get('provider') != DATASET_CONFIRMATION_PROVIDER:
        raise ValueError('confirmation_provider_unavailable')
    return _dataset_reference(pending.get('token'))


def mark_pending(result, pending):
    """A completed response can still be waiting for a real user business action.

    Only a run that genuinely completed the prepare objective (the runtime set
    per-result ``terminal_complete`` at its normal final-text path, with no
    unresolved/finalization_error/real gap) waits for confirmation. Timeout,
    finalizing, truncated, budget-exhausted, failed and cancelled runs never
    carry that evidence, so they keep their true status.
    """
    if pending and pending.get('kind') == 'plugin_confirmation':
        status = getattr(result, 'status', None)
        if status in ('ok', 'done'):
            waiting = True
        elif status == 'partial' and getattr(result, 'ok', False):
            waiting = bool(getattr(result, 'terminal_complete', False))
        else:
            waiting = False
        if waiting:
            result.status = 'needs_input'
            if pending.get('provider') == DATASET_CONFIRMATION_PROVIDER:
                result.output = (result.output or '') + '\n\n待确认入库：当前只准备了导入简报，尚未入库。核对后回复“确认入库”；不采用则回复“取消”。'


PERSONAL_MEMORY_PENDING = 'dialogue_personal_memory'
_PERSONAL_MEMORY_LABEL = 'dialogue_personal_memory.v1'


def declared_personal_memory(metadata):
    """Resolve an opted-in public action outside the model tool surface."""
    hosting = metadata.get('hosting') or {}
    value = hosting.get('dialogue_personal_memory')
    if (type(value) is not dict or set(value) != {'schema_version', 'purpose', 'interface', 'action'}
            or type(value['schema_version']) is not int or value['schema_version'] != 1):
        return None
    action, purpose, interface = (value[k] for k in ('action', 'purpose', 'interface'))
    if (not isinstance(purpose, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', purpose)
            or not isinstance(action, str) or not action or action not in (metadata.get('actions') or ())
            or not isinstance(interface, str) or not interface.endswith('.invoke.v1')
            or interface not in (hosting.get('public_interfaces') or {}).get('provides', ())):
        return None
    for tool in hosting.get('dialogue_tools', ()):
        if isinstance(tool, dict) and action in (tool.get('action'), tool.get('confirmation_action'),
                                                 tool.get('cancellation_action')):
            return None
    return dict(value)


def dialog_memory_text(message):
    """Return literal specialised text while preserving explicitly named general targets."""
    match = re.fullmatch(r'\s*(?:请)?(?:在这个工具中|在这个工具里)?记住\s*[：:]\s*(.{1,1500})\s*',
                         message, re.DOTALL)
    if not match:
        return None
    text = match[1].strip()
    from .native_memory_write import TARGETS, _withdrawn
    if re.match(r'(' + '|'.join(TARGETS) + r')\s*[：:]', text) or _withdrawn(text):
        return None
    return text or None


class DialoguePersonalMemory:
    """Resolve the current authorised use anew on each operation."""

    def __init__(self, account, cid, selection, *, account_context, store, assets,
                 principal_from, enabled, cancel=None):
        self.account = account
        self.cid = cid
        self.selection = selection
        self.account_context = account_context
        self.store = store
        self.assets = assets
        self.principal_from = principal_from
        self.enabled = enabled
        self.cancel = cancel

    def _target(self, *, allow_disabled=False):
        from .dialogue_profiles import (
            binding_matches_profile, declared_profile, professional_provider_readiness, validate_binding,
        )

        if self.cancel is not None and self.cancel.is_set():
            return None
        live = self.account_context(self.account['account_id'])
        if not isinstance(live, dict) or any(live.get(k) != self.account[k] for k in ('account_id', 'tenant_id')):
            return None
        if 'memory:read' not in live.get('permissions', ()) or (not allow_disabled and not self.enabled(live)):
            return None
        conversation = self.store.get(self.cid)
        if (not conversation or conversation.get('archived') or conversation.get('tenant') != live['tenant_id']
                or conversation.get('owner_account_id') != live['account_id']):
            return None
        profile = conversation.get('professional_profile')
        if not profile and not self.selection:
            return None
        host = get_host()
        rows = self.assets(live)
        row = None
        if self.selection:
            matches = [asset for asset in rows
                       if (asset.get('asset_type'), asset.get('asset_id')) == self.selection]
            if len(matches) != 1:
                return None
            row = matches[0]
        binding = validate_binding(profile) if profile else None
        plugin = binding['provider'] if binding else row.get('plugin')
        if binding and (binding['platform_project_id'] != conversation.get('project')
                        or row is not None and row.get('plugin') != plugin):
            return None
        manifest = host.manifests.get(plugin)
        if manifest is None:
            return None
        metadata = manifest.metadata
        contract = declared_personal_memory(metadata)
        if contract is None:
            return None
        if binding:
            if not any(asset.get('plugin') == plugin for asset in rows):
                return None
            if not binding_matches_profile(binding, declared_profile(plugin, metadata, host.manifests)):
                return None
            if professional_provider_readiness(host, plugin, binding['interface'])[0] is not None:
                return None
        principal = self.principal_from(live)
        facts = host.describe_call(plugin, 'invoke', principal, include_execution=True)
        execution = facts.get('execution') or {}
        instance = execution.get('instance_id')
        if (facts.get('runtime', {}).get('status') != 'ACTIVE'
                or facts.get('permission', {}).get('status') != 'allowed'
                or not instance or execution.get('worker_exited') is True):
            return None
        config_for = host.services.get('plugin_config')
        config = row['spec'].config if row is not None else config_for(plugin, principal) if callable(config_for) else None
        fingerprint = hashlib.sha256(json.dumps(
            [plugin, instance, execution.get('loaded_artifact_digest'), contract, binding,
             _binding(row) if row is not None else None], sort_keys=True,
            default=str, separators=(',', ':')).encode()).hexdigest()
        return host, plugin, principal, contract, config, instance, fingerprint

    def request(self, operation, fields=None, *, expected=None):
        from dsh_plugin_runtime.call_source import _user_conversation_source_scope
        from dsh_plugin_runtime.governance_usage import caller_origin
        from dsh_plugin_runtime.host import HostError

        try:
            target = self._target(allow_disabled=operation == 'cancel')
            if target is None:
                return None
            host, plugin, principal, contract, config, instance, fingerprint = target
            if expected is not None and fingerprint != expected:
                return None
            payload = {'action': contract['action'], 'purpose': contract['purpose'], 'op': operation, **(fields or {})}
            token = caller_origin.set('professional_ui')
            try:
                with _user_conversation_source_scope(principal, self.cid, label=_PERSONAL_MEMORY_LABEL):
                    reply = host.call(plugin, 'invoke', payload, principal, config, cancel_event=self.cancel,
                                      origin='professional_ui', expected_instance_id=instance)
            finally:
                caller_origin.reset(token)
            if not isinstance(reply, dict) or reply.get('ok') is not True or type(reply.get('result')) is not dict:
                return None
            if operation in ('read', 'check', 'prepare'):
                current = self._target()
                if current is None or current[-1] != fingerprint:
                    return None
            return reply['result'], fingerprint, contract['purpose'], plugin
        except (HostError, OSError, PermissionError, RuntimeError, TypeError, ValueError, KeyError, AttributeError):
            return None


def personal_memory_versions(result):
    revision, generation = result.get('revision'), result.get('generation')
    if ((type(revision) is int and revision >= 0 or isinstance(revision, str) and 0 < len(revision) <= 128)
            and type(generation) is int and generation >= 0):
        return {'revision': revision, 'generation': generation}
    return None


def personal_memory_source(user_message, *, text=None):
    source = {'message_id': user_message['id'],
              'sha256': hashlib.sha256(user_message['content'].encode()).hexdigest()}
    if text is not None:
        source['text'] = text
    return source


def prepare_personal_memory(channel, user_message, text):
    import time

    source = personal_memory_source(user_message, text=text)
    value = channel.request('prepare', {'source': source})
    if not value:
        return None
    result, binding, purpose, plugin = value
    versions = personal_memory_versions(result)
    expires_at, candidate, preview = (result.get(k) for k in ('expires_at', 'candidate_id', 'preview'))
    if (versions is None or type(expires_at) is not int or not 0 < expires_at - int(time.time()) <= 600
            or not isinstance(candidate, str) or not 0 < len(candidate) <= 160
            or not isinstance(preview, str) or not 0 < len(preview) <= 3000):
        return None
    source.pop('text')
    return ({'kind': PERSONAL_MEMORY_PENDING, 'source': source, 'binding': binding,
             'purpose': purpose, 'provider_plugin': plugin, 'selection': list(channel.selection or ()),
             'expires_at': expires_at, 'candidate_id': candidate, **versions}, preview)
