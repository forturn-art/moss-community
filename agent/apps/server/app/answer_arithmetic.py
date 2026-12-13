"""Bounded exact arithmetic consistency check; never evaluates code or changes prose."""
import ast
import hashlib
import re
import unicodedata
from decimal import Decimal, Inexact, InvalidOperation, ROUND_HALF_UP, localcontext

_EQUATION = re.compile(r"(?=(?<![\w.,(])([+\-−]?(?:\d|\()[^\n=＝|]{2,180})[=＝]\s*([+\-−]?\d[\d.,]*%?)(?![\d.,eE%]))")

def evaluate_expression(expression, values=None, decimals=None):
    """Bounded arithmetic only; named operands are supplied by a trusted caller."""
    expression = expression.translate(str.maketrans({'＋':'+','−':'-','×':'*','÷':'/'})).strip()
    pattern = r'[\w.()+*/%\- \t]+' if values is not None else r'[\d.()+*/%\- \t]+'
    if not re.fullmatch(pattern, expression) or len(expression)>180:
        raise ValueError('unsupported')
    expression = re.sub(r'(\d+(?:\.\d+)?)%', r'(\1/100)', expression)
    tree = ast.parse(expression, mode='eval')
    bound_name=isinstance(tree.body,ast.Name) and values is not None and tree.body.id in values
    if len(list(ast.walk(tree)))>64 or not (bound_name or any(isinstance(n,ast.BinOp) for n in ast.walk(tree))):
        raise ValueError('unsupported')
    def visit(node):
        if isinstance(node,ast.Expression): return visit(node.body)
        if isinstance(node, ast.Name) and values is not None and node.id in values:
            return Decimal(values[node.id])
        if isinstance(node,ast.Constant) and type(node.value) in (int,float):
            raw=ast.get_source_segment(expression,node)
            if len(raw)>32: raise ValueError('unsupported')
            return Decimal(raw)
        if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.UAdd,ast.USub)):
            value=visit(node.operand)
            return -value if isinstance(node.op,ast.USub) else value
        if isinstance(node,ast.BinOp):
            a,b=visit(node.left),visit(node.right)
            if isinstance(node.op,ast.Add): return a+b
            if isinstance(node.op,ast.Sub): return a-b
            if isinstance(node.op,ast.Mult): return a*b
            if isinstance(node.op,ast.Div): return a/b
        raise ValueError('unsupported')
    with localcontext() as ctx:
        ctx.prec=80;ctx.traps[Inexact]=decimals is None
        result = visit(tree)
        if decimals is not None:
            if type(decimals) is not int or not 0 <= decimals <= 12:
                raise ValueError('unsupported_rounding')
            result = result.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
        if not result.is_finite(): raise ValueError('non_finite')
        return result


def _value(expression):
    return evaluate_expression(expression)

def _equations(text):
    """Shared bounded equation selection; no substring of unsupported syntax."""
    for line in re.sub(r'(?<!\w)\*\*([^*\n]+)\*\*(?!\w)', r'\1', text).splitlines():
        for fragment in re.split(r'[;；|]', line):
            for match in list(_EQUATION.finditer(fragment))[:64]:
                prefix = fragment[:match.start()].rstrip()
                if prefix and prefix[-1] not in ':：=＝':
                    continue
                suffix = fragment[match.end(2):].lstrip()
                if suffix and suffix[0] in '+-−＋*/×÷^⊕':
                    continue
                yield line, match.group(1).strip(), match.group(2)


_ADDEND = r"[0-9]{1,12}(?:\.[0-9]{1,6})?"
_SUM_EXPRESSIONS = (
    re.compile(rf"(?<![\w.,])({_ADDEND})\s+(?:plus|más|mais|плюс|زائد)\s+({_ADDEND})(?![\w.,])", re.IGNORECASE),
    re.compile(rf"(?<![\d.,])({_ADDEND})\s*加(?:上)?\s*({_ADDEND})(?![\d.,])"),
    re.compile(rf"(?<![\d.,])({_ADDEND})\s*더하기\s*({_ADDEND})(?:의)?(?![\d.,])"),
    re.compile(rf"(?<![.,\w])({_ADDEND})\s*\+\s*({_ADDEND})(?!\w)"),
    re.compile(rf"(?<![\d.,])({_ADDEND})\s*(?:足す|たす)\s*({_ADDEND})(?!\d)"),
    re.compile(rf"\bو?مجموع\s+(?:العددين\s+)?({_ADDEND})\s+و\s*({_ADDEND})(?!\d)"),
    re.compile(rf"\bсумм[ауые]\s+(?:чисел\s+)?({_ADDEND})\s+и\s+({_ADDEND})(?!\w)", re.IGNORECASE),
    re.compile(rf"(?<![\d.,])({_ADDEND})\s*[과와]\s*({_ADDEND})\s*의\s*합(?:계)?(?:[을은이])?(?!\w)"),
)
_NEIGHBOR_OPERATOR = frozenset("+-−*/×÷^=()%‰⊕")


def _decimal_text(text):
    text = unicodedata.normalize("NFKC", text)
    return "".join(str(unicodedata.decimal(char)) if char.isdecimal() else char for char in text)


def explicit_user_sum(text):
    """An exact fact for one explicit sum in the current user message."""
    if not isinstance(text, str) or len(text) > 1024 or (len(text.splitlines()) != 1 or '`' in text):
        return None
    text = _decimal_text(text)
    matches = [m for pattern in _SUM_EXPRESSIONS for m in pattern.finditer(text)]
    if len(matches) != 1:
        return None
    match = matches[0]
    before = text[:match.start()].rstrip()
    before_operand = text[:match.start(1)].rstrip()
    after = text[match.end():].lstrip()
    if (before[-1:] in _NEIGHBOR_OPERATOR or after[:1] in _NEIGHBOR_OPERATOR
            or before_operand[-1:].isdigit() or re.match(r"[.,]?[0-9]", after)):
        return None
    left, right = (format(Decimal(part), "f") for part in match.groups())
    expression = f"{left} + {right}"
    return {"expression": expression, "result": format(_value(expression), "f")}


_RECORD_SUBTRACTIONS = (
    (
        re.compile(rf"(?:(?:記録|管理|登録)番号[はを]?\s*そのまま(?:にして|で)|同じ(?:記録)?番号を保ち)"
                   rf"[、,\s]+(?:先ほど|前回|直前|前)の(?:結果|答え|合計)から\s*({_ADDEND})\s*を引(?:いた|いて|き|く)"
                   rf"(?=値|[、,。\s]|$)"),
        re.compile(r"(?:記録|管理|登録)番号\s*[:：]?\s*(\d{1,32})(?!\d)"),
    ),
    (
        re.compile(rf"(?:保留|沿用)(?:原(?:有|來|来)?|同一)(?:記錄|记录)?(?:編號|编号)[、，,。\s]*"
                   rf"(?:從|从)(?:上(?:一)?輪|上(?:一)?轮|前一回)(?:的)?(?:結果|结果)"
                   rf"\s*(?:減去|减去)\s*({_ADDEND})(?=[、，,。\s]|$)"),
        re.compile(r"(?:編號|编号)\s*[:：]?\s*(\d{1,32})(?!\d)"),
    ),
    (
        re.compile(rf"(?:garde(?:z)?|conserve(?:z)?)\s+le\s+même\s+numéro(?:\s+de\s+dossier)?\s+et\s+"
                   rf"(?:soustrais|soustrayez|retire(?:z)?)\s+({_ADDEND})\s+du\s+résultat\s+(?:précédent|antérieur)"
                   rf"(?=[,.;\s]|$)", re.IGNORECASE),
        re.compile(r"\bnuméro\s+de\s+dossier\s*[:：]?\s*(\d{1,32})(?!\d)", re.IGNORECASE),
    ),
    (
        re.compile(rf"(?:أبقِ?\s+رقم\s+السجل\s+كما\s+هو|احتفظ\s+برقم\s+السجل\s+نفسه)\s+واطرح\s+({_ADDEND})\s+من\s+النتيجة\s+(?:السابقة|الأخيرة)(?=[،,\s]|$)"),
        re.compile(r"\bرقم\s+السجل\s*[:：]?\s*(\d{1,32})(?!\d)"),
    ),

)


def record_subtraction_request(text):
    """Recognize an explicit request for the same record and a scalar adjustment."""
    if not isinstance(text, str) or len(text) > 1024 or len(text.splitlines()) != 1:
        return None
    normalized = _decimal_text(text).lstrip()
    for request, record in _RECORD_SUBTRACTIONS:
        match = request.match(normalized)
        if match:
            return Decimal(match[1]), record
    return None


def continued_record_arithmetic(previous_request, previous_answer, request_match):
    """Use the immediately preceding request only after its answer confirms both values."""
    prior_sum = explicit_user_sum(previous_request)
    if not prior_sum:
        return None
    delta, record = request_match
    identifiers = record.findall(previous_request)
    if len(identifiers) != 1:
        return None
    identifier = identifiers[0]
    id_pattern = re.compile(rf"(?<!\d){re.escape(identifier)}(?!\d)")
    answer_without_id, confirmed = id_pattern.subn("", previous_answer, count=1)
    prior_result = prior_sum["result"]
    if not confirmed or not re.search(rf"(?<![\d.,]){re.escape(prior_result)}(?!\d|[.,]\d)",
                                      _decimal_text(answer_without_id)):
        return None
    expression = f"{prior_result} - {format(delta, 'f')}"
    return {"expression": expression, "result": format(_value(expression), "f"), "record_identifier": identifier}


_JAPANESE_REPLY_LANGUAGE = re.compile(r"日本語(?:だけ)?で[、,\s]*")
_JAPANESE_REPLY_END = (
    r"[、,\s]*(?:(?:日本語の)?一文で(?:答えて|教えて|報告して)"
    r"|値を日本語で一文にまとめて)(?:ください|下さい)[。.]?"
)
_JAPANESE_RECORD_SUM = re.compile(
    rf"記録番号\s*(\d{{1,32}})\s*と\s*{_ADDEND}\s*(?:足す|たす)\s*{_ADDEND}"
    rf"\s*の(?:合計|結果)を{_JAPANESE_REPLY_END}"
)


def exact_japanese_arithmetic_reply(text, arithmetic, default_locale, previous_request=None):
    """Render only an entire, verified one-sentence record and arithmetic request."""
    if not arithmetic or not isinstance(text, str) or len(text) > 1024 or len(text.splitlines()) != 1:
        return None
    text = text.strip()
    language = _JAPANESE_REPLY_LANGUAGE.match(text)
    if language:
        text = text[language.end():]
    elif default_locale != "ja":
        return None
    result = arithmetic.get("result")
    if not isinstance(result, str) or not re.fullmatch(r"-?[0-9]{1,16}(?:\.[0-9]{1,6})?", result):
        return None
    if first := _JAPANESE_RECORD_SUM.fullmatch(text):
        identifier = first[1]
    elif previous_request:
        continued = _RECORD_SUBTRACTIONS[0][0].match(_decimal_text(text))
        if not continued or not re.fullmatch(_JAPANESE_REPLY_END, text[continued.end():]):
            return None
        original = _JAPANESE_RECORD_SUM.fullmatch(_JAPANESE_REPLY_LANGUAGE.sub("", previous_request.strip(), count=1))
        identifier = arithmetic.get("record_identifier")
        if not original or identifier != original[1]:
            return None
    else:
        return None
    return f"記録番号は{identifier}で、計算結果は{result}です。"


_TRADITIONAL_RECORD_SUM = re.compile(
    rf"請?用一句話(?:報告|寫出|列出)(?:記錄)?編號\s*(\d{{1,32}})[、，,\s]+"
    rf"計算\s*{_ADDEND}\s*加(?:上)?\s*{_ADDEND}\s*的(?:結果|總和)[。.]?"
)
_ARABIC_RECORD_SUM = re.compile(
    rf"اذكر\s+رقم\s+السجل\s+(\d{{1,32}})\s+واحسب\s+{_ADDEND}\s+زائد\s+{_ADDEND}"
    rf"\s+في\s+جملة\s+عربية(?:\s+كاملة)?[.]?"
)
_EXACT_RECORD_REPLIES = {
    "zh-Hant": (
        _TRADITIONAL_RECORD_SUM, _RECORD_SUBTRACTIONS[1][0],
        re.compile(r"[、，,\s]*(?:用|以)一句話(?:回覆|回答)[。.]?"),
        "編號為{identifier}，計算結果為{result}。",
    ),
    "ar": (
        _ARABIC_RECORD_SUM, _RECORD_SUBTRACTIONS[3][0],
        re.compile(r"[،,\s]+ثم\s+(?:اذكر\s+الرقم\s+والنتيجة\s+في\s+جملة\s+عربية|أجب\s+بجملة\s+واحدة)[.]?"),
        "رقم السجل هو {identifier}، والنتيجة هي {result}.",
    ),
}


def exact_record_arithmetic_reply(text, arithmetic, locale, previous_request=None):
    """Answer an explicit one-sentence calculation using verified original facts."""
    japanese = exact_japanese_arithmetic_reply(text, arithmetic, locale, previous_request)
    if japanese or locale not in _EXACT_RECORD_REPLIES:
        return japanese
    if not arithmetic or not isinstance(text, str) or len(text) > 1024 or len(text.splitlines()) != 1:
        return None
    result = arithmetic.get("result")
    if not isinstance(result, str) or not re.fullmatch(r"-?[0-9]{1,16}(?:\.[0-9]{1,6})?", result):
        return None
    first_pattern, continued_pattern, reply_end, template = _EXACT_RECORD_REPLIES[locale]
    text = text.strip()
    if first := first_pattern.fullmatch(text):
        identifier = first[1]
    elif previous_request:
        normalized = _decimal_text(text)
        continued = continued_pattern.match(normalized)
        original = first_pattern.fullmatch(previous_request.strip())
        identifier = arithmetic.get("record_identifier")
        if not continued or not reply_end.fullmatch(normalized[continued.end():]):
            return None
        if not original or identifier != original[1]:
            return None
    else:
        return None
    return template.format(identifier=identifier, result=result)


def inconsistent_equations(text):
    if not isinstance(text,str) or len(text)>100000: return []
    errors=[]
    for line,left,right in _equations(text):
        if any(word in line for word in ('约','≈','四舍五入','取整','保留小数')): continue
        try:
            actual=_value(left)
            expected=Decimal(right.rstrip('%').replace('−','-'))/(100 if right.endswith('%') else 1)
            if actual.is_finite() and expected.is_finite() and actual!=expected:
                errors.append({'expression':left,'reported':right,'computed':format(actual,'f')})
        except (ValueError,SyntaxError,InvalidOperation,ArithmeticError,RecursionError):
            continue
    return errors[:64]


def _scalar_literals(text, source_ref, *, percentages_only=False):
    # Dates are conditions, not arithmetic operands. Keep offsets for actual quotes.
    masked=re.sub(r'\d{4}[-/年]\d{1,2}(?:[-/月]\d{1,2}日?)?',
                  lambda m:' '*len(m.group()),text)
    values={}
    for match in re.finditer(r'(?<![\d.,])\d+(?:\.\d+)?(?:%|个百分点)?(?![\d.,])',masked):
        raw=match.group();percent=raw.endswith(('%','个百分点'))
        if percentages_only and not percent:continue
        number=raw.removesuffix('个百分点').removesuffix('%')
        if len(number)>32:raise ValueError('scalar_operand_too_large')
        value=Decimal(number)/(100 if percent else 1)
        values.setdefault(value,[]).append({'source_ref':source_ref,
            'quote':text[max(0,match.start()-40):min(len(text),match.end()+40)],'literal':raw})
        if sum(len(v) for v in values.values())>64:raise ValueError('scalar_operands_exceeded')
    return values


def scalar_input_values(item):
    """One frozen case's numeric operands; dates never qualify as amounts."""
    return _scalar_literals('\n'.join([item['quote'],*item.get('value_quotes',[])]),'user_input')


def strict_scalar_calculation(text, user_text, inputs, policy_sources):
    """Exact, target-local proof. Failure/unsupported never means verified.

    Case operands come from this turn, rule constants only from percentages in
    current complete authorized rule reads. Provenance quotes are retained;
    selecting the correct policy branch remains a semantic acceptance check.
    """
    if (not isinstance(text,str) or len(text)>16000 or not isinstance(user_text,str)
            or len(user_text)>16000 or not inputs or len(inputs)>20):
        raise ValueError('scalar_proof_bounds')
    rule_seeds={}
    for source in policy_sources:
        for value,refs in _scalar_literals(source['text'],source['evidence_ref'],percentages_only=True).items():
            rule_seeds.setdefault(value,[]).extend(refs)
    labels=[item['label'] for item in inputs]
    cases={label:[] for label in labels};equations=[];derived={}
    case_sources={item['label']:scalar_input_values(item) for item in inputs}
    try:
        for line,left,right in _equations(text):
            if len(equations)>=64 or any(word in line for word in ('约','≈','四舍五入','取整','保留小数')):
                raise ValueError('scalar_formula_unsupported')
            matched=[label for label in labels if label in line]
            seeds={value:list(refs) for value,refs in rule_seeds.items()}
            if len(matched)==1:
                for value,refs in case_sources[matched[0]].items():seeds.setdefault(value,[]).extend(refs)
            elif len(matched)>1:
                for value,refs in derived.items():seeds.setdefault(value,[]).extend(refs)
            operands=[]
            for match in re.finditer(r'\d+(?:\.\d+)?%?',left):
                raw=match.group();value=Decimal(raw.rstrip('%'))/(100 if raw.endswith('%') else 1)
                if value not in seeds:raise ValueError('scalar_operand_source_required')
                operands.append({'value':format(value,'f'),'sources':seeds[value]})
            actual=_value(left)
            expected=Decimal(right.rstrip('%'))/(100 if right.endswith('%') else 1)
            if not actual.is_finite() or actual!=expected:raise ValueError('scalar_formula_inconsistent')
            index=len(equations)
            equations.append({'expression':left,'reported':right,'computed':format(actual,'f'),'operands':operands})
            # Pairwise differences never stand in for a missing individual case.
            if len(matched)==1 and any(any(r['source_ref']=='user_input' for r in o['sources']) for o in operands):
                cases[matched[0]].append(index)
            proof_ref={'source_ref':'verified_equation:'+str(index),'literal':right}
            derived.setdefault(actual,[]).append(proof_ref)
            # Only rule-only derived constants may be shared by individual cases.
            if not matched:rule_seeds.setdefault(actual,[]).append(proof_ref)
    except (SyntaxError,InvalidOperation,ArithmeticError,RecursionError) as error:
        raise ValueError('scalar_formula_unsupported') from error
    if not equations or any(not rows for rows in cases.values()):raise ValueError('scalar_case_formula_required')
    return {'scope':'scalar','input_hash':hashlib.sha256(user_text.encode()).hexdigest(),
            'cases':[{'label':i['label'],'input_quote':i['quote'],'equation_indices':cases[i['label']]} for i in inputs],
            'sources':[{k:s[k] for k in ('evidence_ref','file_id','content_hash')} for s in policy_sources],
            'equations':equations}
