"""One evidence-backed rubric. A quality score never overrides acceptance gates."""
from copy import deepcopy

VERSION = 'rubric-v1'
LEVELS = {0:'完全不满足或关键内容错误',1:'大部分不满足，无法正常使用',2:'有明显缺口，需较多修改',3:'基本满足，仍有可指明的改进',4:'较好满足，仅少量不足',5:'完整、可靠且适合实际使用'}
RUBRIC_DEFAULTS = [
    {'id':'accuracy','name':'事实与依据','weight':40,'anchors':{**LEVELS,0:'关键事实/数字错误或编造依据',3:'事实基本正确，依据或例外解释有缺口',5:'事实、计算、依据和限制均可核对'}},
    {'id':'completion','name':'需求完成','weight':25,'anchors':{**LEVELS,0:'误解主要目标或未完成',3:'核心目标完成，部分要求未充分展开',5:'明确要求及必要澄清均完成，无多余阻碍'}},
    {'id':'delivery','name':'交付可用','weight':20,'anchors':{**LEVELS,0:'交付不可用或只承诺未交付',3:'结论/产物基本可用，仍需小幅整理',5:'符合用途，可直接使用，产物有相应执行证据'}},
    {'id':'expression','name':'表达与效率','weight':15,'anchors':{**LEVELS,0:'难以理解或答非所问',3:'说明清楚，组织或解释仍可改善',5:'自然、准确且充分，结构有助行动，无空话重复'}},
]


def unknown_quality(reason):
    return {'version':VERSION,'state':'unknown','score':None,'coverage':0,'reason':reason,
            'dimensions':[{**deepcopy(d),'grade':None,'reason':reason,'evidence_refs':[],'evidence':''} for d in RUBRIC_DEFAULTS]}


def parse_quality(raw, ledger, *, requires_artifact=False, artifact_checks_complete=False):
    requires_artifact = requires_artifact or any(record.get('source') in {'artifact','artifact_content'} for record in ledger.values())
    result=unknown_quality('品质证据不完整，未生成总分')
    items=raw.get('dimensions') if isinstance(raw,dict) else None
    if not isinstance(items,list) or len(items)>4:
        return result
    supplied={}
    for item in items:
        if not isinstance(item,dict) or not isinstance(item.get('id'),str) or item.get('id') not in {d['id'] for d in RUBRIC_DEFAULTS} or item['id'] in supplied:
            return result
        supplied[item['id']]=item
    for dimension in result['dimensions']:
        item=supplied.get(dimension['id'],{})
        grade=item.get('grade')
        refs=item.get('evidence_refs')
        reason=item.get('reason')
        if type(grade) is not int or not 0<=grade<=5 or not isinstance(reason,str) or not reason.strip() or len(reason)>2000:
            continue
        if not isinstance(refs,list) or not 1<=len(refs)<=4 or not all(isinstance(ref,str) and ref in ledger for ref in refs) or len(set(refs))!=len(refs):
            continue
        found=[ledger[ref] for ref in refs]
        # File labels cannot establish content correctness or delivery quality.
        if all(record['source']=='artifact' for record in found):
            continue
        if dimension['id']=='delivery' and requires_artifact and grade>0 and (not artifact_checks_complete or not any(record['source']=='artifact_content' for record in found)):
            dimension['reason']='文件交付缺少正文及必要下载/视觉检查证据'
            continue
        evidence='；'.join(record['text'] for record in found)
        if item.get('evidence') not in (None,'',evidence):
            continue
        dimension.update(grade=grade,reason=reason.strip(),evidence_refs=refs,evidence=evidence)
        result['coverage']+=dimension['weight']
    if result['coverage']==100:
        result.update(state='scored',score=round(sum(d['grade']*d['weight']/5 for d in result['dimensions'])),reason='四项品质均有可核对证据；是否通过仍按必需检查和验收判断')
    return result
