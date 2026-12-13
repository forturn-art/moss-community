"""Method descriptions and intent selection; never an authorization source."""
import hashlib
import json
import copy
import math

CONTROL_METHODS = frozenset({'ask_user', 'update_analysis', 'find_business_tools', 'read_tool_result'})


def discovery_score(query, name, description=''):
    """Rank bounded directory candidates; discovery never grants call authority."""
    import re
    name=name.casefold();text=(name+' '+description).casefold()
    if not query:return 1
    if query==name:return 100
    words=set(re.findall(r'[\w]+',query))
    score = (20 if query in text else 0)+sum(4 if word in name else 1 if word in text else 0 for word in words)
    if score:
        return score
    # Chinese subject phrases do not have word separators. Only directory
    # relevance uses adjacent characters; call selection and authority stay separate.
    pairs = {phrase[i:i+2] for phrase in re.findall(r'[\u3400-\u4dbf\u4e00-\u9fff]{2,}', query)
             for i in range(len(phrase)-1)}
    return min(12, sum(4 if pair in name else 1 if pair in text else 0 for pair in pairs))

SELECTION_POLICY = '''本轮方法选择与目标识别同时完成，不再另做分类。available_tools是当前实际方法的精简卡（描述是能力资料，不是用户授权），不是完整参数合同。
需工具时在原execute JSON中增加tool_selection:[{"target_id":"对应request或objective的id","tools":["实际method_id"]}]，覆盖全部仍有效目标。每个目标只选必要方法，多个药名或类别是查询参数，不要求多个插件；没有文件交付、实际数据计算要求就不选对应文件生成/数据库方法。必要的询问、证据登记、发现和本轮结果续读由宿主保留，不需重复选择。普通无需工具的明确应答直接mode=answer，即使有附件；不把存在附件当成要求处理文件。
需要操作目标时，必须先取得该方法的精确参数合同；tool_parameters尚未包含所选操作方法时只返回{"mode":"contracts","tools":["实际方法名"]}。这只是按需查看合同，不执行或批准操作；拿到后一次完成原目标及已知参数约束，不能猜字段或占位ID，不取消用户确认与成功回执。
执行中发现关键原文/分页或确缺方法时，用find_business_tools查询方法卡，或传method_names及target_id补入同一目标的必要方法。不得失败即全开全部工具。文字描述只决定相关性，宿主仍校验实际授权、挂载和目标。'''


def method_catalog(tools, operation_tools=()):
    operations = set(operation_tools)
    cards = []
    for entry in tools:
        function = entry.get('function', {})
        name = function.get('name')
        if not isinstance(name, str) or not name or name in CONTROL_METHODS:
            continue
        schema = function.get('parameters', {})
        description = function.get('description', '')
        description = description if isinstance(description, str) else ''
        properties = schema.get('properties', {}) if isinstance(schema, dict) else {}
        card = {'method_id': name, 'description': description,
                'input_fields': list(properties) if isinstance(properties, dict) else [],
                'requires_operation_contract': name in operations,
                'contract_version': hashlib.sha256(json.dumps(function, ensure_ascii=False, sort_keys=True,
                                                               separators=(',', ':')).encode()).hexdigest()[:16]}
        if not description.strip():
            card['description_missing'] = True
        cards.append(card)
    return cards


def validate_selection(value, targets, available, *, required=False, previous=None):
    active = {key for key, target in targets.items() if target.get('status') != 'cancelled'}
    if value is None:
        if not required:
            return previous
        raise ValueError('tool_selection_required')
    if not isinstance(value, list) or len(value) > 20:
        raise ValueError('invalid_tool_selection')
    chosen = {}
    for entry in value:
        if not isinstance(entry, dict) or set(entry) != {'target_id', 'tools'}:
            raise ValueError('invalid_tool_selection')
        target_id, names = entry['target_id'], entry['tools']
        if not isinstance(target_id, str) or target_id not in active or target_id in chosen:
            raise ValueError('tool_selection_target_invalid')
        if (not isinstance(names, list) or len(names) > 32 or
                any(not isinstance(name, str) or name not in available for name in names)):
            raise ValueError('tool_selection_method_unavailable')
        chosen[target_id] = set(names)
    if set(chosen) != active:
        raise ValueError('tool_selection_target_missing')
    return chosen


def execution_names(selection, targets):
    selected = set(CONTROL_METHODS)
    for target_id, names in (selection or {}).items():
        if target_id in targets and targets[target_id].get('status') != 'cancelled':
            selected.update(names)
    return selected


class RegisteredDialogueTools(list):
    """Host metadata stays outside provider function declarations."""
    def __init__(self, tools, read_only_names=()):
        super().__init__(tools)
        names = {t.get('function', {}).get('name') for t in tools}
        self.read_only_names = frozenset(read_only_names) & names


def _read_schema_supported(schema, depth=0, budget=None):
    """Bounded local schema subset; unsupported contracts remain on the ordinary chain."""
    budget = [96] if budget is None else budget
    budget[0] -= 1
    common = {'type', 'description', 'title', 'default'}
    kind = schema.get('type') if isinstance(schema, dict) else None
    if depth > 4 or budget[0] < 0 or kind not in ('object', 'array', 'string', 'integer', 'number', 'boolean'):
        return False
    if kind == 'object':
        if set(schema) - common - {'properties', 'required', 'additionalProperties', 'anyOf', 'if', 'then'}: return False
        additional = schema.get('additionalProperties', False)
        props = schema.get('properties', {} if isinstance(additional, dict) else None)
        required = schema.get('required', [])
        if (not isinstance(props, dict) or len(props) > 32
                or not isinstance(required, list) or any(not isinstance(k, str) or k not in props for k in required)
                or not (type(additional) is bool or isinstance(additional, dict))): return False
        if isinstance(additional, dict) and not _read_schema_supported(additional, depth + 1, budget): return False
        # Conditional constraints only inspect this object; no refs, else,
        # coercion or arbitrary schema keywords enter the first-read chain.
        if ('if' in schema) != ('then' in schema): return False
        if 'if' in schema:
            for condition in (schema['if'], schema['then']):
                if (not isinstance(condition, dict) or not condition
                        or set(condition) - {'properties', 'required', 'anyOf'}): return False
                predicates = condition.get('properties', {})
                if not isinstance(predicates, dict) or set(predicates) - set(props): return False
                combined = {'type': 'object', 'properties': {**props, **predicates},
                            **{key:body for key,body in condition.items() if key != 'properties'}}
                if not _read_schema_supported(combined, depth, budget): return False
        alternatives = schema.get('anyOf', [])
        if not isinstance(alternatives, list) or 'anyOf' in schema and not 1 <= len(alternatives) <= 8: return False
        for branch in alternatives:
            if (not isinstance(branch, dict) or set(branch) != {'required'}
                    or not isinstance(branch['required'], list) or not branch['required']
                    or any(not isinstance(k, str) or k not in props for k in branch['required'])): return False
        return all(_read_schema_supported(child, depth + 1, budget) for child in props.values())
    if kind == 'array':
        if set(schema) - common - {'items', 'minItems', 'maxItems'}: return False
        low, high = schema.get('minItems', 0), schema.get('maxItems', 64)
        if type(low) is not int or type(high) is not int or not 0 <= low <= high <= 128: return False
        return _read_schema_supported(schema.get('items'), depth + 1, budget)
    if set(schema) - common - {'enum', 'const', 'minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum', 'minLength', 'maxLength'}:
        return False
    if 'enum' in schema and (not isinstance(schema['enum'], list) or not schema['enum']): return False
    for key in ('minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum'):
        if key in schema and (type(schema[key]) not in (int, float) or type(schema[key]) is float and not math.isfinite(schema[key])):
            return False
    return all(key not in schema or type(schema[key]) is int and schema[key] >= 0 for key in ('minLength', 'maxLength'))


def initial_read_contracts(tools, read_only_names, operation_tools=()):
    """Exact bounded recursive contracts; host readonly metadata alone grants eligibility."""
    out = {}; remaining = 12000
    allowed = set(read_only_names) - set(operation_tools)
    for tool in tools:
        f = tool.get('function', {}); name = f.get('name'); schema = f.get('parameters')
        if name not in allowed or not isinstance(schema, dict) or schema.get('type') != 'object': continue
        if not _read_schema_supported(schema): continue
        try: size = len(json.dumps(schema, ensure_ascii=False, allow_nan=False))
        except (ValueError, TypeError): continue
        if size > 4000 or size > remaining: continue
        out[name] = copy.deepcopy(schema); remaining -= size
    return out


def _read_value_valid(value, schema, depth=0, budget=None):
    budget = [256] if budget is None else budget
    budget[0] -= 1
    if depth > 4 or budget[0] < 0: return False
    kind = schema['type']
    if kind == 'object':
        props = schema.get('properties', {})
        additional = schema.get('additionalProperties')
        if (not isinstance(value, dict) or not all(isinstance(key, str) for key in value)
                or set(value) - set(props) and not isinstance(additional, dict)
                or not set(schema.get('required', [])) <= set(value)): return False
        if schema.get('anyOf') and not any(set(branch['required']) <= set(value) for branch in schema['anyOf']): return False
        def matches(condition):
            return (set(condition.get('required', [])) <= set(value)
                    and (not condition.get('anyOf') or any(set(b['required']) <= set(value) for b in condition['anyOf']))
                    and all(key not in value or _read_value_valid(value[key], child, depth + 1, budget)
                            for key, child in condition.get('properties', {}).items()))
        if 'if' in schema and matches(schema['if']) and not matches(schema['then']): return False
        return all(_read_value_valid(body, props[key] if key in props else additional, depth + 1, budget) for key, body in value.items())
    if kind == 'array':
        if not isinstance(value, list) or not schema.get('minItems', 0) <= len(value) <= schema.get('maxItems', 64): return False
        return all(_read_value_valid(body, schema['items'], depth + 1, budget) for body in value)
    if kind == 'string' and not isinstance(value, str): return False
    if kind == 'boolean' and type(value) is not bool: return False
    if kind == 'integer' and type(value) is not int: return False
    if kind == 'number' and type(value) not in (int, float): return False
    if type(value) is float and not math.isfinite(value): return False
    def same(a, b):
        return (type(a) is type(b) or type(a) in (int, float) and type(b) in (int, float)) and a == b
    if 'enum' in schema and not any(same(value, item) for item in schema['enum']): return False
    if 'const' in schema and not same(value, schema['const']): return False
    if isinstance(value, str):
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', float('inf')): return False
    if type(value) in (int, float):
        if value < schema.get('minimum', -float('inf')) or value > schema.get('maximum', float('inf')): return False
        if value <= schema.get('exclusiveMinimum', -float('inf')) or value >= schema.get('exclusiveMaximum', float('inf')): return False
    return True


def initial_read_arguments_valid(arguments, schema):
    """No coercion or undeclared arguments, including nested values; never load remote refs."""
    try:
        if not _read_schema_supported(schema) or len(json.dumps(arguments, ensure_ascii=False, allow_nan=False)) > 16000: return False
        return _read_value_valid(arguments, schema)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return False
