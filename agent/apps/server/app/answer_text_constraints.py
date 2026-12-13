"""Small explicit Chinese prose constraints, never an instruction parser for materials."""
import re

_NUMBERS = dict(zip('一二三四五六七八九十', range(1, 11)))


def explicit_text_constraints(request):
    """Project only unambiguous positive limits before quoted or introduced material."""
    if not isinstance(request, str) or len(request) > 100000:
        return {}
    prefix = re.split(r'[:：]|\n\s*\n', request, maxsplit=1)[0]
    if len(prefix) > 4000:
        return {}
    prefix = re.sub(r'''“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|"[^"\n]*"|'[^'\n]*'|`[^`\n]*`''', '', prefix)
    if any(mark in prefix for mark in ('“','”','「','」','『','』','‘','’',chr(34),chr(39),'`')):
        return {}
    if any(word in prefix for word in ('不要', '不必', '不用', '无需', '不限制', '不要求', '不限', '至少', '最多', '至多', '大约', '左右', '比如', '例如', '还是', '改成', '改为', '英文', '英语')):
        return {}
    chars = {int(n) for n in re.findall(r'(?<!\d)([1-9]\d{0,3})\s*字(?:符)?\s*(?:以内|以下)', prefix)}
    words = re.findall(r'(?:就|只(?:要|写|用)?|写(?:成)?|压(?:缩)?成|用)\s*([一二三四五六七八九十]|[1-9]\d?)\s*句(?:话)?', prefix)
    sentences = {_NUMBERS[n] if n in _NUMBERS else int(n) for n in words}
    if len(chars) > 1 or len(sentences) > 1 or any(n > 4000 for n in chars) or any(n > 20 for n in sentences):
        return {}
    result = {}
    if chars:
        result['max_characters'] = next(iter(chars))
    if sentences:
        result['sentences'] = next(iter(sentences))
    return result


def text_constraint_violation(answer, constraints):
    """Count complete prose: punctuation counts as characters, whitespace does not."""
    violations = {}
    if 'max_characters' in constraints:
        actual = len(''.join(answer.split()))
        if actual > constraints['max_characters']:
            violations['max_characters'] = {'required': constraints['max_characters'], 'actual': actual}
    if 'sentences' in constraints:
        actual = len(re.findall(r'[。！？!?]+', answer))
        tail = re.split(r'[。！？!?]+', answer)[-1].strip()
        if tail and not re.fullmatch(r'''[”’」』"')）\]}*_]+''', tail):
            actual += 1
        if actual != constraints['sentences']:
            violations['sentences'] = {'required': constraints['sentences'], 'actual': actual}
    return violations or None
