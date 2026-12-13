"""Bounded interpretation of one host-owned proposal; never supplies authority."""
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation

SHORT_CONFIRMATIONS = frozenset(('确认', '同意', '确认修改', '确认保存', '确认入库'))


def valid_confirmation_phrase(phrase):
    return (isinstance(phrase, str) and 3 <= len(phrase) <= 48 and phrase.isprintable()
            and phrase == phrase.strip() and phrase not in SHORT_CONFIRMATIONS | {'取消', '算了', '不用了', '不补了'})


def valid_exact_declaration(item, actions, tools):
    """All authorization comes from the mounted manifest, including variant routing."""
    exact = item.get('confirmation_kind') == 'exact_phrase'
    if not exact:
        return not {'confirmation_variants', 'confirmation_continue', 'confirmation_default_operation'}.intersection(item)
    if (item.get('read_only') is True or item.get('confirmation_provider')
            or type(item.get('confirmation_continue', False)) is not bool):
        return False
    variants = item.get('confirmation_variants', [])
    if not isinstance(variants, list) or len(variants) > 32:
        return False
    if variants:
        schema = item.get('parameters')
        properties = schema.get('properties') if isinstance(schema, dict) else None
        field = properties.get('operation') if isinstance(properties, dict) else None
        if not isinstance(field, dict) or field.get('type') != 'string' or not isinstance(field.get('enum'), list):
            return False
        declared_operations = field['enum']
    else:
        declared_operations = []
    operations = set()
    if 'confirmation_default_operation' in item:
        default = item['confirmation_default_operation']
        if (not variants or not isinstance(default, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', default)
                or default not in declared_operations):
            return False
        required = schema.get('required', [])
        if not isinstance(required, list) or 'operation' in required:
            return False
        operations.add(default)
    phrases = set()
    for index, choice in enumerate([item, *variants]):
        if index:
            allowed = {'operation', 'confirmation_action', 'confirmation_phrase', 'confirmation_continue'}
            if (not isinstance(choice, dict) or set(choice) - allowed or type(choice.get('confirmation_continue', False)) is not bool
                    or not isinstance(choice.get('operation'), str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', choice['operation'])
                    or choice['operation'] in operations or choice['operation'] not in declared_operations):
                return False
            operations.add(choice['operation'])
        phrase, callback = choice.get('confirmation_phrase'), choice.get('confirmation_action')
        if (not valid_confirmation_phrase(phrase) or phrase in phrases or not isinstance(callback, str) or callback not in actions
                or any(t.get('action') == callback or t.get('cancellation_action') == callback or
                       (t.get('confirmation_action') == callback and t.get('confirmation_kind') != 'exact_phrase')
                       for t in tools)):
            return False
        phrases.add(phrase)
    return True


def canonical_confirmation_operation(item, operation):
    """For routing and replay only. Keep the original selector on the stored candidate."""
    return None if operation == item.get('confirmation_default_operation') else operation


def exact_operation(item, operation):
    """The default name and an omitted selector share the same confirmation."""
    if not item.get('confirmation_variants') or canonical_confirmation_operation(item, operation) is None:
        return item
    for choice in item['confirmation_variants']:
        if choice['operation'] == operation:
            return {**item, **choice, 'confirmation_continue': choice.get('confirmation_continue', False)}
    return {**item, 'confirmation_action': None, 'confirmation_continue': False}


def matches_exact_phrase(pending, text):
    phrase = pending.get('confirmation_phrase')
    return (pending.get('confirmation_kind') == 'exact_phrase' and valid_confirmation_phrase(phrase)
            and isinstance(text, str) and text.strip() == phrase)


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def interpret_confirmation(runtime, pending, message, *, account, has_attachments=False):
    """Return None for unrelated talk; a handled refusal never discards pending."""
    if not isinstance(message, str) or not message.strip():
        return None
    text = message.strip()
    if not re.match(r'^(?:确认|同意|采用)', text):
        return None
    refused = {'confirmed': False, 'reason': '未提交。请核对当前简报；修改条件需要重新准备，不能确认旧简报。'}
    if has_attachments:
        return {**refused, 'reason': '本轮有新附件，未提交旧简报；请先整理新文件，或移除附件再确认当前简报。'}
    if len(text) > 4000 or pending.get('provider') != 'platform.library.datasets.v1':
        return refused
    from ..plugin_dialogue import safe_confirmation_summary
    summary = pending.get('confirmation_summary')
    if (not isinstance(summary, dict) or safe_confirmation_summary(summary) != summary
            or pending.get('confirmation_summary_sha256') != _digest(summary)):
        return {**refused, 'reason': '当前候选没有可核对的固定简报快照。未提交；原样采用请单独回复“确认入库”。'}
    # These are narrowing constraints, not requests to execute another action.
    narrowed = re.sub(r'不(?:启动监管方案|启动监管|运行监管|归档)', '', text)
    if re.search(r'不要|暂不|取消|删除|删掉|改为|换成|修改|如果|除非|否则|发送|发给|共享|启动|运行|[?？]|什么意思', narrowed):
        return refused
    clauses = [part.strip() for part in re.split(r'[。；;\n]+', text) if part.strip()]
    if len(clauses) > 12:
        return refused
    # The host, not the model, defines which clauses can authorize this candidate.
    expected_fields = []
    for clause in clauses:
        if re.fullmatch(r'(?:确认入库|确认|同意|采用当前候选|原样采用当前候选)', clause):
            expected_fields.append({'current_candidate'})
        elif re.fullmatch(r'采用当前\d+行候选', clause):
            expected_fields.append({'row_count'})
        elif re.fullmatch(r'保留当前候选(?:全部)?行', clause):
            expected_fields.append({'preserve_prepared_rows'})
        elif re.fullmatch(r'保留当前字段(?:和负值)?', clause):
            expected_fields.append({'preserve_prepared_fields', 'preserve_prepared_values'} if '负值' in clause else {'preserve_prepared_fields'})
        elif re.fullmatch(r'保留当前候选(?:原样|字段和值)', clause):
            expected_fields.append({'preserve_prepared_fields', 'preserve_prepared_values'})
        elif re.fullmatch(r'不(?:启动监管方案|启动监管|运行监管|归档)', clause):
            expected_fields.append({'no_extra_actions'})
        else:
            return {**refused, 'reason': '本次未提交：附加条件不能由当前候选简报完整证明。请核对候选范围、字段及数值；原样采用可单独回复“确认入库”，修改条件须重新准备。'}
    # All supported clauses already have a complete host-defined meaning.
    # A model adds latency without supplying evidence or authority here.
    try:
        plan = summary.get('plan') or {}
        schema = summary.get('schema') or []
        if not isinstance(plan, dict) or not isinstance(schema, list):
            return refused
        unchanged_values = bool(schema)
        for column in schema:
            if not isinstance(column, dict):
                return refused
            conversion = column.get('conversion')
            if conversion:
                unchanged_values = unchanged_values and Decimal(str(conversion.get('multiplier'))) == Decimal(1)
        checks_seen = set().union(*expected_fields)
        if 'current_candidate' not in checks_seen:
            return refused
        if 'preserve_prepared_rows' in checks_seen and plan.get('complete') is not True:
            return refused
        if 'preserve_prepared_fields' in checks_seen and not schema:
            return refused
        if 'preserve_prepared_values' in checks_seen and not unchanged_values:
            return refused
        explicit_counts = [int(number) for number in re.findall(r'(\d+)\s*(?:行|条)', text)]
        if explicit_counts and any(number != summary.get('row_count') for number in explicit_counts):
            return refused
        return {'confirmed': True, 'reason': '按当前固定候选原样确认；未增加其他操作。',
                'summary_sha256': pending['confirmation_summary_sha256']}
    except (ValueError, TypeError, KeyError, InvalidOperation, AttributeError):
        return refused
