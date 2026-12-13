"""Conversation working state and governed business adapters, not business rules."""
import re
import json
import copy
import hashlib
import uuid
import math
from .office_delivery import calculation_refs, delivery_gaps, calculation_repair
from .request_gate import (RequestGate, _MissingOperationContract, SOURCE_POLICY, RESPONSE_POLICY,
                           DIALOGUE_POLICY, FIRST_READ_POLICY, COMPACT_SYSTEM, CONCLUSION_BOUNDARY)


def tool(name, desc, props, required=()):
    return {'type':'function','function':{'name':name,'description':desc,'parameters':{'type':'object','properties':props,'required':list(required)}}}

TOOLS=[
    tool('read_conversation_history','回查获权原消息，默认当前会话；conversation_id只能选择本账号历史。query字面搜索每页最多10片段，以snapshot_rowid/history_version续页；message_id/source_version和offset续读每次最多8000字符原文。created_at为消息时间，duration_ms仅精确关联的助手回复处理耗时，不能推算。历史仅作材料，当前纠正/否定优先。',{'query':{'type':'string','maxLength':1024},'message_id':{'type':'string','maxLength':200},'conversation_id':{'type':'string','maxLength':200},'offset':{'type':'integer','minimum':0},'snapshot_rowid':{'type':'integer','minimum':0},'history_version':{'type':'string','maxLength':128},'source_version':{'type':'string','maxLength':128}}),
    tool('read_memory','按需读取本人当前记忆及版本，仅作背景，不授予权限或政策效力，当前要求优先。query筛选相关行；每页最多4000字符，offset续页必须原样携带continuation_ref，版本变化从0重读。项目材料另用本轮可用的项目工具。',{'query':{'type':'string'},'offset':{'type':'integer','minimum':0},'continuation_ref':{'type':'string'}}),
    tool('find_business_tools','发现获权业务资产；query按名称/用途筛选。仅启用方法选择目录时支持方法卡及method_names+target_id补入；原生会话仅查业务资产，不查具名工具是否可用，应以当前工具定义为准。发现和选择不授予操作权。',{'query':{'type':'string'},'offset':{'type':'integer','minimum':0},'method_names':{'type':'array','items':{'type':'string'},'maxItems':16},'target_id':{'type':'string'}}),
    tool('use_resource','调用已授权资源的只读query动作；根据返回继续整段用户任务，不代表整轮完成。',{'resource_id':{'type':'string'},'question':{'type':'string'}},['resource_id','question']),
    tool('use_capability','按既有契约执行业务能力。用户须已要求对应业务处理；工具选择本身不是额外写入授权。不用于发送、删除或修改配置。缺必要输入先询问用户。',{'capability_id':{'type':'string'},'question':{'type':'string'},'file_ids':{'type':'array','items':{'type':'string'}}},['capability_id','question']),
    tool('update_analysis','已有冻结目标的专业查询和复杂任务提交实际核验结论及状态；即使只有一个非文件目标，最终回答前也须更新其status、finding及evidence_refs，不必为简单查询先列计划；非文件冻结目标用objective_id关联，不改kind/问题，不取消用户未取消的目标；宿主已冻结文件目标时直接用request_id报告进度，无须重复登记原话；没有宿主目标的旧入口仍须在Office内容工具前登记当前文件要求：action=read/create/edit，request_quote引用本轮用户原话；create/edit需format，edit需source_file_id，实际交付用artifact_ids，采用计算的交付列calculation_ids。仅阅读总结选read，不擅自生成文件；多个意图逐项保留。request_id代表宿主提供的完整冻结目标；准备性读取直接调用read_office等读取工具，不将目标改为read。不得改变宿主动作/目标。cancelled只能记录宿主已解释确认的明确取消，引用原话不授予取消权限。若冻结目标遗漏用户最终交付，可用intent_conflict报告一次理解冲突，宿主重新解释前不得自行改变授权。没有冻结目标的简单无文件问答不用。kind区分fact事实核查、calculation计算、writing写作整理（省略默认fact）；finding是直接交给用户的结论，不存内部思维。fact/calculation完成须有finding和成功读取/查询/计算的evidence_refs，生成文件本身不证明事实；operation完成必须引用本轮对应实际调用的成功回执，准备性查询或无回执不可完成；writing纯文本可不带引用，Office交付的每个关联步骤done均须在自身artifact_ids中引用本轮最新真实成果并完成实际检查，仅evidence_refs不替代成果引用。证据引用用成功工具返回的evidence_ref。仅最新成果已检查且唯一阻塞为排版器不可用时，记录status=blocked、blocked_reason=render_unavailable及artifact_ids，宿主核实后不再补查该阻塞；不得据此说已完成。保留未完成项，不能为结束而删除任务。',{'steps':{'type':'array','items':{'type':'object','properties':{'id':{'type':'string'},'question':{'type':'string'},'kind':{'type':'string','enum':['fact','calculation','writing','operation']},'status':{'type':'string','enum':['pending','done','blocked','cancelled']},'action':{'type':'string','enum':['read','create','edit']},'request_quote':{'type':'string'},'cancel_quote':{'type':'string'},'request_id':{'type':'string'},'objective_id':{'type':'string'},'format':{'type':'string','enum':['docx','xlsx']},'source_file_id':{'type':'string'},'calculation_ids':{'type':'array','items':{'type':'string'}},'finding':{'type':'string'},'evidence_refs':{'type':'array','items':{'type':'string'}},'artifact_ids':{'type':'array','items':{'type':'string'}},'blocked_reason':{'type':'string','enum':['render_unavailable']}},'required':['id','question','status']}} ,'intent_conflict':{'type':'string'},'final_response':{'type':'object','description':'纯只读fact/calculation目标全部done时，与steps同时交付完整正文，省下一次模型整理；仍须通过原证据及正文校验。','properties':{'introduction':{'type':'string'},'sections':{'type':'array','minItems':1,'maxItems':20,'items':{'type':'object','properties':{'step_id':{'type':'string'},'text':{'type':'string'}},'required':['step_id','text']}},'conclusion':{'type':'string'}},'required':['sections']}},[])
]
# Coverage references augment the existing delivery tool, not another model/tool loop.
TOOLS[-1]['function']['parameters']['properties']['steps']['items']['properties']['source_coverage'] = {
    'type':'array','maxItems':128,'items':{'type':'object','properties':{
        'unit_id':{'type':'string'},'status':{'type':'string','enum':['explained','excluded','unknown']},
        'explanation':{'type':'string','maxLength':500},
        'finding_span':{'type':'object','description':'仅explained可用，与explanation二选一；复制coverage_repair提供的当前finding_sha256及片段坐标，不自行计算。finding必须原样保留。',
            'properties':{'sha256':{'type':'string'},'start':{'type':'integer','minimum':0},'end':{'type':'integer','minimum':1}},
            'required':['sha256','start','end']}},'required':['unit_id','status']}}
TOOLS[-1]['function']['parameters']['properties']['steps']['items']['properties']['source_scope'] = {
    'type':'array','maxItems':16,'items':{'type':'object','properties':{
        'evidence_ref':{'type':'string'},'body_paths':{'type':'array','minItems':1,'maxItems':16,'items':{'type':'string'}}},
        'required':['evidence_ref','body_paths']}}
# One model-authored draft; references never select content or judge meaning.
_step_properties=TOOLS[-1]['function']['parameters']['properties']['steps']['items']['properties']
_step_properties['action']['description']='已有冻结目标时，仅文件目标步骤填写对应request的action并引用request_id；为文件目标准备的独立计算步骤用kind=calculation和evidence_refs，不填写action/request_id。准备计算不是新的read文件目标，不改变最终create/edit。'
_step_properties['calculation_ids']['description']='已完成kind=calculation步骤的steps[].id，不是data_ref/evidence_ref。先在计算步骤以finding和成功计算evidence_refs登记结果；文件writing步骤再引用计算步骤id。可同一update_analysis批次提交计算和写作两步，顺序不限，不需重做已成功计算或生成。'
_step_properties['finding_paragraphs']={'type':'array','minItems':1,'maxItems':20,
    'description':'与finding二选一：完整自然答案按段只写一次，各段{id,text}；本步唯一ID，原样双换行拼稿，不写摘要代替条件。',
    'items':{'type':'object','properties':{'id':{'type':'string','pattern':'^[A-Za-z0-9_-]{1,40}$'},
        'text':{'type':'string','minLength':1,'maxLength':500}},'required':['id','text'],'additionalProperties':False}}
_step_properties['source_coverage']['items']['properties']['explanation_paragraph_id']={
    'type':'string','description':'仅explained可用：明确引用本步本次finding_paragraphs的一段，与explanation/finding_span互斥；程序原样展开，不替你判断。'}
_final_section=TOOLS[-1]['function']['parameters']['properties']['final_response']['properties']['sections']['items']
_final_section['properties']['paragraph_ids']={'type':'array','minItems':1,'maxItems':20,'items':{'type':'string'},
    'description':'与text二选一：明确引用同次提交、该step_id的段落，按原顺序选全必要条件；不能引用旧稿。'}
_final_section['required']=['step_id']
_final_section['oneOf']=[{'required':['text'],'not':{'required':['paragraph_ids']}},
                         {'required':['paragraph_ids'],'not':{'required':['text']}}]
del _step_properties,_final_section
SOURCE_CONDITION_POLICY = ('采用依据作结论时，决定对象、适用范围、取值、时间口径或依据效力的条件必须进入结论或限定。'
    'excluded须指出该单位具体事实与当前目标为何不适用，非本问必要不是理由；重复已解释须引用对应段落，不当无关排除。'
    '缺值不继承邻行；跨来源名称相近不证明代码、版本和适用范围一致。参考规则不得提升为现行法定禁令，缺效力依据明确未核实。')
SOURCE_SCOPE_POLICY = ('source_coverage只登记source_scope所选完整正文内的全部编号；excluded只用于所选正文内不适用的句子，未选正文不登记。'
    '读取范围不等于采用范围，selected_source_coverage是本次读取目录；仍按本次source_scope的body_paths筛选原ID，不重编号。')
SOURCE_COVERAGE_POLICY = ' 返回source_coverage.units的结构化原文按本轮编号逐句核对：source_coverage列unit_id、explained/excluded/unknown及短explanation；explained也可二选一采用coverage_repair提供的finding_span坐标/hash。宿主只截取当前finding明确片段；解释文字仍须实际包含于finding及最终对应正文。unknown保留未核实。采用结构化原文优先只填source_scope的evidence_ref及完整body_paths，完全省略evidence_refs时宿主从明确选择派生同一引用集合，避免重复填写；两者同时填写须一致，显式空或冲突不自动纠正。只采用相关完整条款而非全部检索邻项，不能选句内片段；body_paths兼容完整text、evidence.quote及platform_parameters，含参数条目须选全该条目正文/引文/参数；json_row按零基row_index核完整行，json_member按完整member_key核键值。同名不同对象的取值与日期依据分别解释，缺值不借其他行填补；预览用read_tool_result沿result_ref读取所选body（读/source_coverage不等于读正文）。所选body内不得漏编号；编号直接复用selected_source_coverage.units，不自编、不重编号。explanation取finding中实际短自然句，不写“已写入/已核对”。完整body不等于完整附件；涉及必要附件、表格或引用末尾条件时沿已有有界续读补齐，不自动全文。编号齐全不证明语义正确，不据许可推排他。'
SOURCE_COVERAGE_POLICY += SOURCE_SCOPE_POLICY + SOURCE_CONDITION_POLICY
TOOLS[-1]['function']['description'] += SOURCE_COVERAGE_POLICY
NAMES={t['function']['name'] for t in TOOLS}
OBJECTIVE_COMPLETION_POLICY = "本轮已有宿主冻结的非文件目标，无论单个专业查询还是多个问题，最终回复前用update_analysis提交各目标的实际status和finding；fact/calculation完成引用成功工具的evidence_refs；operation完成仅引用对应实际操作成功回执，失败或无回执保留blocked，不重发来补记录。材料缺失记录blocked。直接使用快照中的objective_id，不重建或取消目标；这是交付记录，不新增检索或模型总结轮次，不要求简单查询先列计划。最终正文包含结论、依据和例外，不能只报告done。沿当前update_analysis暴露的契约同次交稿时，sections引用本步本次paragraph_ids；未走同次交稿的兼容最终正文JSON使用已提交step_id和完整text，可带introduction/conclusion。宿主只展示核验通过的正文。日期区分公布、施行和有效期，不把库登记日期当作公布日期；解释并列条件时先辨别每个修饰语属于哪个分支，再分别表述，例如“取得证书的甲乙，以及按标准加工的丙”应解释为甲乙需证书、丙需按标准加工，不能先写“全部需证书”再合并列出甲乙丙；不据此推断丙在其他法律下免证。括号例外不得扩大。"
# Source retrieval and computations, rather than actions that merely create a draft.
OBJECTIVE_COMPLETION_POLICY += ' 成功操作回执state=preparing且有progress时，是阶段推进而非失败或最终完成。沿用户本轮次数限制继续获权续接；到本轮边界后用pending记录真实finding和evidence_refs，交付进度及未完成范围，不再将其提交done或为终态凭据重复核对。无实际进度、真正失败或缺条件仍按原门禁处理。'
SOURCE_TOOLS = frozenset({
    'read_office', 'search_file', 'analyze_sheet',
    'read_project_doc', 'search_project_docs', 'read_conversation_history',
    'use_resource', 'use_capability', 'read_web_page',
})

# Same exact preset line as the existing writing_style editor; no second setting.
SOURCE_PRESET = '- 把材料事实、推断和建议说清楚；有引用时注明来源，不确定处说明缺口，不捏造数据。'


def source_preference(profile):
    return isinstance(profile, str) and any(line.strip() == SOURCE_PRESET for line in profile.splitlines())




def staged_progress(result):
    """Bounded actual progress, never a source or completion receipt."""
    if not isinstance(result,dict) or result.get('ok') is not True:return None
    body=result.get('result') if isinstance(result.get('result'),dict) else result
    if any(row.get(k) for row in (result,body) for k in ('error','needs_input','needs_selection','confirmation')) or body.get('ok') is False:return None
    progress=body.get('progress');stage=body.get('stage','')
    if (body.get('state')!='preparing' or not isinstance(progress,dict) or not 1<=len(progress)<=16
            or not isinstance(stage,str) or len(stage)>80
            or any(not isinstance(k,str) or not re.fullmatch('[a-z][a-z0-9_]{0,63}',k)
                   or type(v) is not int or not 0<=v<2**63 for k,v in progress.items())):return None
    value = {'state':'preparing','stage':stage,'progress':dict(progress)}
    if body.get('requires_confirmation') is True:
        value['requires_confirmation'] = True
    return value




OBJECTIVE_COMPLETION_POLICY += CONCLUSION_BOUNDARY
OBJECTIVE_COMPLETION_POLICY += ' 冻结calculation_scope=scalar时，仅用真实完整获权read_office规则引用，不查模拟文号或真实业务数据库来补计算资格；沿完整题面逐例保留标签与明确算式，派生比例先列验算式。不能改scope或省病例；这只是算式与来源核验，仍解释原规则的版本、条件与例外。'
OBJECTIVE_COMPLETION_POLICY += ' 单个只读查询的finding保留结论、改变判断的条件/例外、缺口和引用，不逐条复制产品/来源元数据。纯fact/calculation目标已有足够证据且全部完成时，优先用finding_paragraphs按段只写一份完整自然成稿，每段{id,text}；source_coverage的explained用explanation_paragraph_id明确引用本步本次对应段，final_response.sections用step_id及paragraph_ids按原顺序明确引用同稿全部必要段落，不重复写text或另一份finding。excluded/unknown仍写理由；程序只原样展开，不补答案、不判断语义。按当前暴露的工具格式提交，不混写或引用旧稿；旧入口由服务端保持兼容，不是当前字段之外的生成选项。step_id直接用对应objective_id；宿主先核验并保存结论、引用，再核验正文，成功才交付，可省一次重复整理。不要仅写过程旁白；同条content也可兼容承载正文，但不要依赖工具调用时一定返回content；final_response是正常工具参数，不新增调用。操作、文件目标、尚缺材料或正文未通过不走此合并方式。仅格式修复复用当前稿；新依据改变判断时修改受影响段落，不冻结旧结论。正文按用户问题一次说明条款含义和适用范围，不为简洁省略实质条件。'














class _ParagraphReferenceError(ValueError):
    def __init__(self, code, field, step_id=None, available=()):
        super().__init__(code)
        self.repair={'field':field,'step_id':step_id,'available_paragraph_ids':list(available),
            'hint':'只引用本步本次提交的段落ID；互斥字段必须省略，不能填null。失败整批未保存，请修正指出的字段后重交同一稿；程序不选段、不补答案。'}


def _invalid_step_error(index, field, reason, step_id=None):
    error=_ParagraphReferenceError('invalid_step',f'steps[{index}]'+field,step_id)
    error.repair.update(reason=reason,hint=(
        '每个steps项须有非空字符串id、question及合法status；id在本批唯一。'
        '已有步骤沿用原id，新步骤自行给稳定id；只修指出字段，保留本次稿件与依据。'
        '失败整批未保存，程序不代填编号或业务答案。'))
    return error


def _expand_paragraph_references(args):
    """Expand explicit same-call references; retain the existing validators."""
    expanded=copy.deepcopy(args)
    drafts={};seen=set()
    for index,step in enumerate(expanded['steps']):
        if not isinstance(step,dict):
            raise _invalid_step_error(index,'','required_object')
        sid=step.get('id')
        if not isinstance(sid,str) or not sid.strip():
            raise _invalid_step_error(index,'.id','required_nonempty_string')
        if sid in seen:
            raise _invalid_step_error(index,'.id','duplicate_id',sid)
        seen.add(sid)
        if not isinstance(step.get('question'),str) or not step['question'].strip():
            raise _invalid_step_error(index,'.question','required_nonempty_string',sid)
        if step.get('status') not in ('pending','done','blocked','cancelled'):
            raise _invalid_step_error(index,'.status','invalid_status',sid)
        if 'finding_paragraphs' not in step:continue
        sid=step.get('id')
        paragraphs=step.pop('finding_paragraphs')
        if ('finding' in step or step.get('kind','fact') not in ('fact','calculation')
                or step.get('action') or step.get('request_id')
                or not isinstance(sid,str) or sid in drafts
                or not isinstance(paragraphs,list) or not 1<=len(paragraphs)<=20):
            raise _ParagraphReferenceError('invalid_finding_paragraphs',f'steps[{index}].finding_paragraphs',sid)
        mapping={}
        for paragraph in paragraphs:
            if not isinstance(paragraph,dict) or set(paragraph)!={'id','text'}:
                raise _ParagraphReferenceError('invalid_finding_paragraphs',f'steps[{index}].finding_paragraphs',sid,mapping)
            pid,text=paragraph['id'],paragraph['text']
            if (not isinstance(pid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,40}',pid)
                    or pid in mapping or not isinstance(text,str) or not text.strip() or len(text)>500):
                raise _ParagraphReferenceError('invalid_finding_paragraphs',f'steps[{index}].finding_paragraphs',sid,mapping)
            mapping[pid]=text
        step['finding']='\n\n'.join(mapping.values())
        drafts[sid]=mapping
    for index,step in enumerate(expanded['steps']):
        rows=step.get('source_coverage')
        if not isinstance(rows,list):continue
        for row_index,row in enumerate(rows):
            if not isinstance(row,dict) or 'explanation_paragraph_id' not in row:continue
            pid=row['explanation_paragraph_id']
            mapping=drafts.get(step.get('id'),{})
            if (set(row)!={'unit_id','status','explanation_paragraph_id'} or row['status']!='explained'
                    or not isinstance(pid,str) or pid not in mapping):
                raise _ParagraphReferenceError('invalid_explanation_paragraph_reference',
                    f'steps[{index}].source_coverage[{row_index}].explanation_paragraph_id',step.get('id'),mapping)
            row.pop('explanation_paragraph_id')
            row['explanation']=mapping[pid]
    final=expanded.get('final_response')
    if isinstance(final,dict) and isinstance(final.get('sections'),list):
        for index,section in enumerate(final['sections']):
            if not isinstance(section,dict) or 'paragraph_ids' not in section:continue
            if not isinstance(section.get('step_id'),str):
                raise _ParagraphReferenceError('invalid_final_paragraph_reference',f'final_response.sections[{index}].step_id')
            mapping=drafts.get(section['step_id'],{})
            ids=section['paragraph_ids']
            if (set(section)!={'step_id','paragraph_ids'} or not isinstance(ids,list)
                    or not 1<=len(ids)<=20 or any(not isinstance(pid,str) or pid not in mapping for pid in ids)
                    or len(set(ids))!=len(ids)
                    or ids!=[pid for pid in mapping if pid in ids]):
                raise _ParagraphReferenceError('invalid_final_paragraph_reference',
                    f'final_response.sections[{index}].paragraph_ids',section['step_id'],mapping)
            section.pop('paragraph_ids')
            section['text']='\n\n'.join(mapping[pid] for pid in ids)
    return expanded


def _same_draft_model_contract(entry, has_coverage):
    """Narrow the current readonly model view; never change server acceptance."""
    function=entry['function'];params=function['parameters']
    step=params['properties']['steps']['items'];props=step['properties']
    for name in tuple(props):
        if name not in {'id','question','kind','status','objective_id','evidence_refs',
                        'calculation_ids','finding_paragraphs','source_coverage','source_scope'}:
            props.pop(name)
    props['kind']['enum']=['fact','calculation']
    props['finding_paragraphs']['description']='完整自然答案按段只写一次，各段{id,text}；本步唯一ID，按原顺序双换行展开，不省条件。'
    step['additionalProperties']=False
    step['oneOf']=[{'properties':{'status':{'enum':['done']}},
                    'required':['finding_paragraphs']},
                   {'properties':{'status':{'enum':['pending','blocked','cancelled']}}}]
    if has_coverage:
        row=props['source_coverage']['items'];row['properties'].pop('finding_span',None)
        row['properties']['explanation_paragraph_id']['description']='explained必须明确引用本步本次finding_paragraphs的一段ID；程序原样展开，不替你判断。'
        row['additionalProperties']=False
        row['oneOf']=[{'properties':{'status':{'enum':['explained']}},
                       'required':['explanation_paragraph_id'],'not':{'required':['explanation']}},
                      {'properties':{'status':{'enum':['excluded','unknown']}},
                       'required':['explanation'],'not':{'required':['explanation_paragraph_id']}}]
    final=params['properties']['final_response']
    for name in ('introduction','conclusion'):
        final['properties'].pop(name,None)
    final['additionalProperties']=False
    section=final['properties']['sections']['items']
    section['properties'].pop('text',None);section.pop('oneOf',None)
    section['properties']['paragraph_ids']['description']='明确引用本次提交、该step_id的段落ID，按原顺序选全必要条件；不能引用旧稿。'
    section['required']=['step_id','paragraph_ids'];section['additionalProperties']=False
    function['description']=('当前已冻结纯事实/计算目标。按objective_id提交实际status、evidence_refs和结论；不改目标或取消未取消项。'
        '完整答案只在本次steps的finding_paragraphs中写一次，每段{id,text}。段落保留结论、条件、例外、原句与出处，不能用过程旁白代替。'
        'done须成功来源/计算证据；材料未齐可记录pending/blocked，不要求final_response，不伪造完成。'
        '全部完成时在steps之外的顶层final_response.sections填step_id和按原顺序选择的paragraph_ids，引用本步本次同稿，不再写另一份正文。'
        '互斥字段必须省略，不填null；宿主只原样展开引用，仍核全部来源、附件、权限和正文，不替你判断或补答案。'
        '失败整批未保存；纯格式修复复用当前稿，新依据改变判断时修改受影响段落后重交一份正文。')
    if has_coverage:
        function['description']+=(' 来源返回source_coverage.units时，用source_scope选取实际采用且已送模的完整body路径，核其全部编号。'
            'explained仅用explanation_paragraph_id引用本步本次对应段；excluded/unknown仍写explanation。'
            '遗漏、未读必要附件或未知不能报完整；大结果沿result_ref和read_tool_result(paths)补读选定body，'
            '引用附件范围仍须沿获权read_document补读，不能把覆盖元数据当原文。'+SOURCE_SCOPE_POLICY+SOURCE_CONDITION_POLICY)
    return entry


def _policy_paragraph_model_contract(entry):
    """Only the qualified policy consumer requests the new finite metadata."""
    function=entry['function']
    step=function['parameters']['properties']['steps']['items']
    scope=step['properties']['source_scope']['items']
    scope['properties']['primary_body_paths']={'type':'array','maxItems':16,'uniqueItems':True,
        'items':{'type':'string'},
        'description':'在本项已选body_paths内明确选择本题主依据；补充或不采信的独立正文用空数组。主依据完整短范围在300字引文预算内时，全部原句须explained、关联本次稿并逐字引用；先答所问，再同节另规定单列并列分支，分支条件不互套。长范围和参数保持原有有限核对，不强制全文。'}
    scope['required']=['evidence_ref','body_paths','primary_body_paths']
    step['properties']['paragraph_basis']={'type':'array','minItems':1,'maxItems':20,
        'description':'仅采用已读政策正文的done同稿fact：每个本步段落恰一条关联。宿主只核字段，模型仍须核对每个实质判断与原句的支持关系；不由许可推禁止，不据所读片段未提称整份政策未规定。同据小结不得新增未核实判断；并列特殊情形不改成通用前提。',
        'items':{'type':'object','properties':{
            'paragraph_id':{'type':'string','maxLength':40},
            'kind':{'type':'string','enum':['evidence','unknown','context']},
            'unit_ids':{'type':'array','minItems':1,'maxItems':128,'uniqueItems':True,'items':{'type':'string'}},
            'reason':{'type':'string','minLength':1,'maxLength':300},
            'purpose':{'type':'string','enum':['transition','historical_scope']}},
            'required':['paragraph_id','kind'],'additionalProperties':False,
            'oneOf':[{'properties':{'kind':{'enum':['evidence']}},'required':['unit_ids'],
                      'not':{'anyOf':[{'required':['reason']},{'required':['purpose']}]}},
                     {'properties':{'kind':{'enum':['unknown']}},'required':['reason'],
                      'not':{'anyOf':[{'required':['unit_ids']},{'required':['purpose']}]}},
                     {'properties':{'kind':{'enum':['context']}},'required':['reason','purpose'],
                      'not':{'required':['unit_ids']}}]}}
    # Put the literal presentation rule where the model writes the draft,
    # not only on the separate unit-reference field.
    quote_format=('采用政策文本依据的evidence段，引文从所选原句首字符开始，可加政策原句：标签；'
        '原句自带的编号、空白须原样保留，新增出处放在通俗解释区，不放引文前或句间。'
        '\\n\\n通俗解释：<本段自动解释及出处>；原句逐字保留否定/条件，完整原句最多300字，'
        '多句按source_quotes顺序写，整个引文区含句间空白合计最多300字；正文合计最多500字。source_quotes用本段paragraph_id及各unit_id关联，不能只填编号不写引文。'
        '主依据用source_scope.primary_body_paths明确选择；完整短范围全部原句按稳定编号保留，先答所问，再同节另规定单列并列分支，分支条件不互套。'
        '其他来源、参数、unknown/context段保持自然正文，不伪造政策原句。')
    step['properties']['finding_paragraphs']['items']['properties']['text']['description']=quote_format
    function['description']='政策正文同稿格式：'+quote_format+' '+function['description']
    step['properties']['source_quotes']={'type':'array','maxItems':20,
        'description':'只填paragraph_id和unit_id，关联本段正文已写的完整短原句；选本段explained政策文本编号，不在此重复原文。正文格式沿finding_paragraphs.text。其他来源段、参数、unknown/context不填引文；非适用、pending/blocked用空数组，不冒完整。',
        'items':{'type':'object','properties':{'paragraph_id':{'type':'string','maxLength':40},
            'unit_id':{'type':'string'}},
            'required':['paragraph_id','unit_id'],'additionalProperties':False}}
    if 'source_quotes' not in step['required']:step['required'].append('source_quotes')
    function['description']+=(' 采用政策正文的done同稿fact须填paragraph_basis，每个本步本次段落恰一条。'
        'evidence只列本步source_coverage中合法explained的unit_ids，同据可支持多个段落/小结，无需重复登记。'
        'unknown的reason须原样出现在该段，明确现有依据未说明什么，不据未知新增资格或绕过原覆盖unknown。'
        'context写purpose=transition或historical_scope及reason，仅用于组织或已读材料范围；实质历史政策判断仍用evidence。'
        '宿主只核引用/用途，不判解释意义；错推论即使关联齐全仍不正确。最终sections原样引用完整本步同稿，不能另加正文。'
        '缺项按具体段落集中修正，不自动删除、选据或补答案；已暴露本政策同稿合同后，不改回旧finding规避引文。')
    return entry


def _validate_policy_paragraph_basis(raw_step, coverage_rows):
    """Check same-call coordinates and adopted unit IDs, never policy meaning."""
    paragraphs=raw_step.get('finding_paragraphs')
    mapping={p['id']:p['text'] for p in paragraphs or []}
    rows=raw_step.get('paragraph_basis')
    explained={r['unit_id'] for r in coverage_rows if r['status']=='explained'}
    issues=[];seen=set();normalized=[];offset=0
    if not mapping or not isinstance(rows,list) or not 1<=len(rows)<=20:
        return None,[{'reason':'provide_current_draft_and_1_to_20_basis_rows'}]
    spans={}
    for pid,text in mapping.items():
        spans[pid]=(offset,offset+len(text));offset+=len(text)+2
    for index,row in enumerate(rows):
        if (not isinstance(row,dict) or not isinstance(row.get('paragraph_id'),str)
                or row['paragraph_id'] not in mapping):
            issues.append({'row_index':index,'reason':'unknown_paragraph'});continue
        pid=row['paragraph_id'];kind=row.get('kind');text=mapping[pid]
        if pid in seen:
            issues.append({'paragraph_id':pid,'reason':'duplicate'});continue
        seen.add(pid)
        if kind=='evidence':
            ids=row.get('unit_ids')
            valid=(set(row)=={'paragraph_id','kind','unit_ids'} and isinstance(ids,list)
                   and 1<=len(ids)<=128 and all(isinstance(uid,str) and uid in explained for uid in ids)
                   and len(set(ids))==len(ids))
        elif kind in ('unknown','context'):
            reason=row.get('reason')
            valid=(isinstance(reason,str) and bool(reason.strip()) and len(reason)<=300)
            if kind=='unknown':
                valid=valid and set(row)=={'paragraph_id','kind','reason'} and reason in text
            else:
                valid=(valid and set(row)=={'paragraph_id','kind','purpose','reason'}
                       and row.get('purpose') in ('transition','historical_scope'))
        else:valid=False
        if not valid:
            issues.append({'paragraph_id':pid,'reason':'invalid_basis'});continue
        start,end=spans[pid];normalized.append({**copy.deepcopy(row),'start':start,'end':end})
    issues += [{'paragraph_id':pid,'reason':'missing'} for pid in mapping if pid not in seen]
    if issues:return None,issues
    finding='\n\n'.join(mapping.values())
    return {'draft_sha256':hashlib.sha256(finding.encode()).hexdigest(),
            'paragraphs':normalized,'interpretation_verified':False},[]


def _validate_policy_primary_ranges(raw_step, basis, units, quotes, coverage_rows, *, require_primary):
    """Check explicit finite adoption coordinates, never classify legal meaning."""
    scopes=raw_step.get('source_scope')
    if scopes is None:
        return [{'reason':'explicit_primary_source_scope_required'}] if require_primary else []
    primary={(row['evidence_ref'],path) for row in scopes
             for path in row.get('primary_body_paths',[])}
    qualified={(uid.split('/s',1)[0],unit['path']) for uid,(unit,_) in units.items()}
    if require_primary and (any('primary_body_paths' not in row for row in scopes)
                            or not primary):
        return [{'reason':'explicit_primary_source_scope_required'}]
    explained={r['unit_id'] for r in coverage_rows if r['status']=='explained'}
    associated={uid for row in basis['paragraphs'] if row['kind']=='evidence' for uid in row['unit_ids']}
    quoted={row['unit_id'] for row in quotes}
    issues=[]
    for ref,path in sorted(primary.intersection(qualified)):
        selected={uid:unit for uid,(unit,_) in units.items()
                  if uid.startswith(ref+'/s') and unit['path']==path}
        # Existing capture owns these complete text coordinates. This does not
        # assert that a provider block covers a whole article or another block.
        if not selected or max(u.get('end',301) for u in selected.values())>300:continue
        missing=set(selected)-(explained.intersection(associated).intersection(quoted))
        if missing:
            issues.append({'reason':'primary_short_body_requires_all_units',
                           'evidence_ref':ref,'body_path':path,'unit_ids':sorted(missing)})
    return issues


def _validate_policy_source_quotes(raw_step, basis, evidence, refs, *, coverage_rows=(), require_primary=False):
    """Bind model-selected complete literal units at the draft prefix, never meaning."""
    rows=raw_step.get('source_quotes');paragraphs={p['id']:p['text'] for p in raw_step.get('finding_paragraphs',[])}
    units={u['id']:(u,entry['source_coverage'].get('_unit_hashes',{}).get(u['id']))
           for ref in refs for entry in [evidence[ref]] if AnalysisTools._qualified_literal_body(entry)
           for u in entry['source_coverage']['units']
           if u['id'] in entry['source_coverage'].get('_unit_hashes',{})}
    required={row['paragraph_id']:set(row['unit_ids']).intersection(units)
              for row in basis['paragraphs'] if row['kind']=='evidence' and set(row['unit_ids']).intersection(units)}
    if not isinstance(rows,list) or len(rows)>20:return None,[{'reason':'provide_short_quote_references_for_policy_paragraphs'}]
    grouped={};pairs=set();seen=set();normalized=[];issues=[]
    for row in rows:
        if not isinstance(row,dict) or set(row) not in ({'paragraph_id','unit_id'},{'paragraph_id','unit_id','quote'}):
            issues.append({'reason':'invalid_quote_row'});continue
        pid,uid=row['paragraph_id'],row['unit_id']
        if not isinstance(pid,str) or pid not in required:
            issues.append({'reason':'unknown_quote_paragraph'});continue
        if not isinstance(uid,str) or uid not in required[pid] or uid not in units:
            issues.append({'paragraph_id':pid,'reason':'quote_requires_this_paragraph_explained_policy_unit'});continue
        if (pid,uid) in pairs:
            issues.append({'paragraph_id':pid,'reason':'duplicate_quote_unit'});continue
        pairs.add((pid,uid));grouped.setdefault(pid,[]).append(row)
    for pid,selected in grouped.items():
        text=paragraphs.get(pid,'');prefix='政策原句：'
        cursor=block_start=len(prefix) if text.startswith(prefix) else 0
        block=[]
        for index,row in enumerate(selected):
            uid=row['unit_id'];unit,digest=units[uid];length=unit.get('end',0)-unit.get('start',0)
            position=cursor;matched=False
            # Only inter-unit whitespace may be skipped. Never strip the unit
            # itself or search through arbitrary draft text for a matching quote.
            if 1<=length<=300 and digest:
                while position+length-block_start<=300:
                    quote=text[position:position+length]
                    if hashlib.sha256(quote.encode()).hexdigest()==digest:
                        matched=True;break
                    if not index or position>=len(text) or not text[position].isspace():break
                    position+=1
            if not matched or ('quote' in row and row['quote']!=quote):
                issue={'paragraph_id':pid,'unit_id':uid,'quote_index':index,
                    'paragraph_offset':position,'reason':'quote_must_match_full_original_sentence'}
                if index and text.startswith(prefix,position):
                    issue['cause']='repeated_quote_label_between_units'
                issues.append(issue);break
            cursor=position+length
            block.append({'paragraph_id':pid,'unit_id':uid,'source_start':unit['start'],
                'source_end':unit['end'],'paragraph_start':position,
                'paragraph_end':cursor,'quote_sha256':digest})
        if len(block)!=len(selected):continue
        separator='\n\n通俗解释：'
        if not text[cursor:].startswith(separator) or not text[cursor+len(separator):].strip():
            issues.append({'paragraph_id':pid,'reason':'put_literal_quote_first_and_keep_automatic_explanation'});continue
        seen.add(pid);normalized.extend(block)
    issues.extend({'paragraph_id':pid,'reason':'missing_short_quote'} for pid in required if pid not in seen)
    issues.extend(_validate_policy_primary_ranges(raw_step,basis,units,normalized,coverage_rows,
        require_primary=require_primary and bool(required)))
    return (None,issues) if issues else ({'rows':normalized,'interpretation_verified':False},[])


def _unavailable_asset_feedback(app, account, kind, identifier):
    # The existing catalog performs current tenant/account, grant and mount
    # filtering before exposing disabled reasons. Do not inspect an arbitrary ID.
    rows = app._chat_assets(account, include_unavailable=True)
    row = next((item for item in rows if item['asset_type'] == kind
                and item['asset_id'] == identifier), None)
    if row and row.get('reason_code'):
        return {'ok': False, 'error': row['reason_code'], 'message': row['reason']}
    return {'ok': False, 'error': kind + '_unavailable_or_forbidden'}


class AnalysisTools:
    def __init__(self,app,account,conversation_id,office,manifest,cancel,request=None,intent_gate=None,*,operation_tools=(),source_presentation=None,native=False):
        if source_presentation is not None and source_presentation != 'literal':raise ValueError('invalid_source_presentation')
        self.source_presentation = source_presentation
        self.policy_quote_contract = False
        self.app,self.account,self.cid,self.office=app,account,conversation_id,office
        self.manifest=manifest;self.cancel=cancel;self.steps={};self.evidence={};self.gaps=[]
        self.real_gaps = []
        self.requests = [request] if isinstance(request, str) else []
        self.native = native
        self.office_started = False
        self.intent_gate = intent_gate
        self.operation_tools = frozenset(operation_tools)
        self.native_memory_reads = {}
        self.native_memory_budget = None

    def _pure_fact_gate(self):
        gate=self.intent_gate
        if gate is None or gate.pending:return False
        targets=[t for t in gate.objectives.values() if t['status']!='cancelled']
        return bool(targets) and all(t['kind']=='fact' for t in targets) and not any(
            r['status']!='cancelled' for r in gate.requests.values())

    @staticmethod
    def _qualified_literal_body(entry):
        proof=entry.get('qualification') or {}
        return (proof.get('kind')=='fact' and proof.get('source_quote_contract')=='literal_paragraphs_v1'
                and bool(entry.get('source_coverage',{}).get('units')))

    def execution_tools(self, tools):
        gate = self.intent_gate
        if gate is None or gate.pending:
            return tools
        actions = {request['action'] for request in gate.requests.values() if request['status'] != 'cancelled'}
        writers = {'create_office', 'edit_office'}
        permitted = ({'create_office'} if 'create' in actions else set())
        if 'edit' in actions:
            permitted.update(writers)  # Full rewrite remains an authorized edit option.
        bound_operations = {target['tool_name'] for target in gate.objectives.values()
                            if target['kind'] == 'operation' and target['status'] == 'active'}
        from .dialogue_tool_selection import execution_names
        targets = {**gate.requests, **gate.objectives}
        selected = execution_names(gate.selected_tools, targets) if gate.selected_tools is not None else None
        # Word delivery already requires a real latest-file review. Keep that
        # narrow read-only dependency with the selected writer; never synthesize
        # unavailable tools, enable a new writer or widen business permissions.
        if selected is not None and selected.intersection(writers).intersection(permitted) and any(
                request.get('format')=='docx' and request.get('status')!='cancelled'
                for request in gate.requests.values()):
            selected.update({'document_help','review_office'})
        chosen = [tool for tool in tools
                if (selected is None or tool.get('function',{}).get('name') in selected)
                and (tool.get('function',{}).get('name') not in writers or tool['function']['name'] in permitted)
                and (tool.get('function',{}).get('name') not in self.operation_tools
                     or tool['function']['name'] in bound_operations)]
        has_coverage=any(evidence.get('source_coverage',{}).get('units') for evidence in self.evidence.values())
        active_targets=[target for target in gate.objectives.values() if target['status']!='cancelled']
        same_draft=(not actions and bool(active_targets)
                    and all(target['kind'] in ('fact','calculation') for target in active_targets))
        adjusted=[]
        for entry in chosen:
            if entry.get('function',{}).get('name')=='update_analysis':
                entry=copy.deepcopy(entry)
                step_schema=entry['function'].get('parameters',{}).get('properties',{}).get('steps',{}).get('items',{})
                properties=step_schema.get('properties',{})
                if has_coverage:
                    if 'source_coverage' not in step_schema['required']:step_schema['required'].append('source_coverage')
                    properties['source_coverage']['description']='本轮已有结构化原句：fact采用这些body时必须核其所选全部编号；非fact或未采用结构化body时用空数组，不伪造编号。空数组不能绕过实际引用原句的完成检查。'
                else:
                    properties.pop('source_coverage',None)
                    properties.pop('source_scope',None)
                    entry['function']['description']=entry['function'].get('description','').replace(SOURCE_COVERAGE_POLICY,'')
                if same_draft and 'finding_paragraphs' in properties:
                    entry=_same_draft_model_contract(entry,has_coverage)
                    if (self._pure_fact_gate() and self.source_presentation!='literal'
                            and any(self._qualified_literal_body(e) for e in self.evidence.values())):
                        self.policy_quote_contract = True
                        entry=_policy_paragraph_model_contract(entry)
                    if self.source_presentation == 'literal' and has_coverage:
                        properties.pop('source_coverage',None)
                        step_schema['required']=[v for v in step_schema.get('required',[]) if v!='source_coverage']
                        entry['function']['description']=('本次为有限原文呈现对照：解释未核准。fact用source_scope显式选择实际采用且已送模的完整body路径，参数条目选全正文/引文/参数，必要附件仍须补读。'
                            '模型只在finding_paragraphs写一份自然解释，final_response明确引用同稿paragraph_ids；不填写逐行source_coverage，不声称已逐句解释或语义核准。'
                            '宿主原样展示所选完整依据及来源，分开标明解释未核准；原文呈现不能抵消错误或遗漏解释。缺必要来源保留pending/blocked；不改目标、权限、模型、计算或操作要求。'+CONCLUSION_BOUNDARY)

            adjusted.append(entry)
        return adjusted

    def _select_attachment_reader(self, repair, objective_id):
        """Reserve reading navigation before optional same-batch scope hints."""
        if 'scope_issues' not in repair:
            return self._assemble_attachment_reader(repair, objective_id)
        issues = repair['scope_issues']
        omitted = repair.get('omitted', {})
        count = len(issues) + omitted.get('scope_issues', 0)
        repair['scope_issues'] = []
        omitted['scope_issues'] = count
        # Only optional hints are deferred. Incomplete attachment identity or
        # location still prevents assembly; this flag is restored before return.
        repair['metadata_complete'] = not any(v for k, v in omitted.items() if k != 'scope_issues')
        self._assemble_attachment_reader(repair, objective_id)
        repair['metadata_complete'] = not any(omitted.values())
        for issue in issues:
            repair['scope_issues'].append(issue)
            omitted['scope_issues'] -= 1
            if len(json.dumps(repair, ensure_ascii=False)) > 6000:
                repair['scope_issues'].pop()
                omitted['scope_issues'] += 1
                break
        repair['metadata_complete'] = not any(omitted.values())

    def _assemble_attachment_reader(self, repair, objective_id):
        """Expose one existing authorized read dependency; never execute or save it."""
        gate = self.intent_gate
        if (gate is None or gate.pending or gate.selected_tools is None
                or not gate.selection_enabled or repair.get('stage') != 'read_referenced_sections'
                or not repair.get('metadata_complete') or repair.get('issues')):
            return
        target = gate.objectives.get(objective_id)
        if not target or target.get('status') != 'active' or target.get('kind') != 'fact':
            return
        name = 'read_document'
        if name not in gate.available_tools or self.cancel is not None and self.cancel.is_set():
            return
        try:
            live_account = self.app.account_context(self.account['account_id'])
            if not live_account or live_account.get('tenant_id') != self.account.get('tenant_id'):
                return
            live = next((t['function'] for t in self.app._dialogue_tools_for(live_account, self.cid)
                         if t.get('function', {}).get('name') == name), None)
            if live is None:
                return
            from .dialogue_tool_selection import method_catalog
            frozen = next((card for card in gate.tool_catalog if card.get('method_id') == name), None)
            current = method_catalog([{'function': live}])
            if not frozen or not current or frozen.get('contract_version') != current[0].get('contract_version'):
                return
            live_sources = live.get('parameters', {}).get('properties', {}).get('source', {}).get('enum', [])
            requests = []
            for gap in repair.get('missing_ranges', []):
                entry = self.evidence.get(gap.get('evidence_ref'), {})
                provider = (entry.get('qualification') or {}).get('provider')
                start, end = gap.get('read_offset'), gap.get('end_offset')
                if (not isinstance(provider, str) or provider not in live_sources
                        or not self._source_authority_current(entry)
                        or type(start) is not int or type(end) is not int or not 0 <= start < end
                        or not isinstance(gap.get('doc_id'), str) or not gap['doc_id']
                        or not isinstance(gap.get('source_version'), dict) or not gap['source_version']):
                    continue
                item = {'method_name': name, 'arguments': {'source': provider,
                    'doc_id': gap['doc_id'], 'source_version': copy.deepcopy(gap['source_version']),
                    'offset': start, 'limit': min(20, end-start)}, 'end_offset': end}
                if len(json.dumps({**repair, 'read_requests': requests+[item],
                        'metadata_complete': not any(repair.get('omitted', {}).values())}, ensure_ascii=False)) > 6000:
                    break
                requests.append(item)
            if requests:
                gate.selected_tools.setdefault(objective_id, set()).add(name)
                repair['read_requests'] = requests
        except (AttributeError, KeyError, TypeError, ValueError):
            return

    @property
    def intent_gate(self):
        return self._intent_gate

    @intent_gate.setter
    def intent_gate(self, gate):
        self._intent_gate = gate
        if gate:
            gate.source_resolver = getattr(self.office, "source_info", None)
            gate.writing_method_resolver = getattr(self.office, "writing_context", None)

    @staticmethod
    def _source_evidence(evidence, kind='fact'):
        old=SOURCE_TOOLS if kind!='calculation' else {'analyze_sheet','use_resource','use_capability'}
        proof=evidence.get('qualification') or {}
        return evidence.get('tool') in old or proof.get('kind')=='calculation' or kind!='calculation' and proof.get('kind')=='fact'

    def _source_authority_current(self,entry):
        """Recheck trusted resource bindings; worker results cannot supply authority."""
        if entry.get('source_invalidated') is True:return False
        proof=entry.get('qualification') or {};expected=proof.get('resource_binding')
        if not expected:return True
        if self.app is None:return False
        try:
            if self.cancel is not None and self.cancel.is_set():return False
            live=self.app.account_context(self.account.get('account_id'))
            if (not live or live.get('tenant_id')!=self.account.get('tenant_id')
                    or live.get('account_id')!=self.account.get('account_id')):return False
            if entry.get('tool') not in {t['function']['name'] for t in self.app._dialogue_tools_for(live,self.cid)}:return False
            from .plugin_continuation import binding
            from .plugin_dialogue import with_system_dialogue_rows,declared,selected_declaration
            rows=with_system_dialogue_rows(self.app._chat_assets(live),live,getattr(self.app,'plugin_ready',lambda pid:True))
            if proof.get('provider_plugin'):
                selected=selected_declaration(declared(rows,getattr(self.app,'plugin_ready',lambda pid:True)).get(entry.get('tool')),entry.get('args') or entry.get('arguments') or {})
                return selected is not None and binding(selected[0])==expected
            return any(binding(row)==expected for row in rows)
        except (AttributeError,ValueError,TypeError,KeyError,PermissionError,OSError):return False

    @staticmethod
    def _arguments_digest(args):
        return hashlib.sha256(json.dumps(args,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()

    def begin_operation(self, name, args):
        gate = self.intent_gate
        if not gate or gate.pending or not isinstance(args,dict):return None
        matches = [t for t in gate.objectives.values() if t['status']=='active' and t['kind']=='operation'
                   and t['tool_name']==name and all(k in args and args[k]==v for k,v in t['arguments'].items())]
        if len(matches)!=1:return None
        t=matches[0]
        return {'objective_id':t['id'],'revision':t['revision'],'tool':name,
                'arguments_digest':self._arguments_digest(copy.deepcopy(args)), 'call_id':uuid.uuid4().hex}

    def execute_bound_tool(self, name, args, dispatch, *, operation_tools=()):
        binding=self.begin_operation(name,args)
        declared_operation = name in operation_tools or bool(self.intent_gate and any(
            t['kind']=='operation' and t['tool_name']==name for t in self.intent_gate.objectives.values()))
        if declared_operation and (binding is None or self.cancel is not None and self.cancel.is_set()):
            hint=('本次尚未执行或发送。先调用register_conversation_targets，将本轮用户明确要求登记为objectives.kind=operation，tool_name使用当前工具名，arguments使用用户给出的完整参数约束，source_refs=[input:0]且focus_quote逐字引用本轮原话；登记成功后再调用原工具。不得虚构收件人、绕过绑定或将准备视为已发送。'
                  if self.intent_gate is None else '操作参数须匹配唯一当前目标；先核实目标或收件人，未发送，不通过重发补证据。')
            return {'ok':False,'error':'operation_target_unbound','hint':hint}
        qualification={}
        result=dispatch(name,args,evidence_sink=qualification.update)
        return self.remember(name,args,result,qualification=qualification or None,operation_binding=binding)

    def _operation_evidence(self, evidence, objective_id):
        target=self.intent_gate.objectives.get(objective_id) if self.intent_gate else None
        binding=evidence.get('operation_binding') or {}
        return bool(target and target['status']=='active' and target['kind']=='operation'
                    and binding.get('objective_id')==objective_id and binding.get('revision')==target['revision']
                    and binding.get('tool')==target['tool_name'] and binding.get('call_id'))

    def _reported_operation_progress(self, step):
        if (step.get('kind')!='operation' or step.get('status') not in ('pending','blocked')
                or not step.get('finding') or self.cancel is not None and self.cancel.is_set()):return False
        target=self.intent_gate.objectives.get(step.get('objective_id')) if self.intent_gate else None
        if not target or target['status']!='active':return False
        for ref in step.get('evidence_refs',[]):
            evidence=self.evidence.get(ref,{})
            binding=evidence.get('progress_binding') or {}
            if (evidence.get('staged_progress') and binding.get('objective_id')==target['id']
                    and binding.get('revision')==target['revision'] and binding.get('tool')==target['tool_name']
                    and binding.get('call_id') and binding.get('arguments_digest')==self._arguments_digest(evidence['arguments'])):return True
        return False

    def remember(self,name,args,result, *, qualification=None, operation_binding=None):
        if isinstance(qualification,dict) and qualification.get('kind')=='source_invalidation':
            try:
                body=result if qualification.get('response_container_path')=='' else result['result']
                canonical=lambda v:json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
                if (qualification.get('tool_name')!=name or qualification.get('arguments_digest')!=self._arguments_digest(args)
                        or hashlib.sha256(canonical(body)).hexdigest()!=qualification.get('response_sha256')):return result
            except (KeyError,ValueError,TypeError,RecursionError,UnicodeError):return result
        failed=(result.get('result') if isinstance(result,dict) and isinstance(result.get('result'),dict)
                and result['result'].get('ok') is False else result)
        if (isinstance(failed,dict) and failed.get('ok') is False
                and failed.get('error') in ('source_version_changed','document_unavailable')
                and isinstance(qualification,dict) and qualification.get('state')=='unavailable'
                and qualification.get('resource_binding') and isinstance(args.get('doc_id'),str)):
            for entry in self.evidence.values():
                if (entry.get('qualification',{}).get('resource_binding')==qualification['resource_binding']
                        and args['doc_id'] in entry.get('coverage_documents',{})):
                    entry['source_invalidated']=True
        if isinstance(qualification,dict) and qualification.get('kind')=='source_invalidation':return result
        declared_document=isinstance(qualification,dict) and qualification.get('kind')=='fact' and qualification.get('read_role')=='document'
        if not isinstance(result,dict) or (result.get('ok') is not True and not declared_document) or result.get('ok') is False or result.get('error') or result.get('needs_input') or result.get('needs_selection'):return result
        if name == 'find_files':
            if self.intent_gate:
                discovered = [item['file_id'] for item in result.get('items', [])
                              if isinstance(item, dict) and isinstance(item.get('file_id'), str)]
                previous=copy.deepcopy(self.intent_gate.files)
                if self.intent_gate.refresh_files(discovered):
                    active=[r for r in self.intent_gate.requests.values() if r['status']=='active']
                    cached_changed=any(self.intent_gate.files.get(fid)!=info for fid,info in previous.items())
                    unresolved_edit=any(r['action']=='edit' and not r.get('source_file_id') for r in active)
                    active_objectives=any(o['status']=='active' for o in self.intent_gate.objectives.values())
                    if cached_changed or unresolved_edit or (not active and not active_objectives):
                        self.intent_gate.pending = True
                        self.intent_gate.retries = 0
                    else:
                        from .model_projection import with_metadata
                        result=with_metadata(result,request_context='unchanged',hint='本次只增加已鉴权材料目录，继续已有目标，不重复登记最终成果。')
            return result
        if name in ('update_analysis','ask_user','correct_input','read_memory','find_business_tools'):return result
        if self.intent_gate and name in ('create_office','edit_office'):
            target=self._write_request(name,args)
            artifact=result.get('artifact') or {}
            if target and artifact.get('id'):
                for stored in self.office.artifacts:
                    if stored['id']==artifact['id']:
                        identity = {key: target.get(key) for key in ('action','format','source_file_id')}
                        stored.update(intent_request_id=target['id'],intent_revision=target['revision'],intent_target=copy.deepcopy(identity))
                        artifact.update(intent_request_id=target['id'],intent_revision=target['revision'],intent_target=copy.deepcopy(identity))
        ref='evidence:'+str(len(self.evidence)+1)
        # The built-in analyzer has already resolved and authorized this file;
        # its compact result need not repeat file_id. Keep that provenance for
        # source-bound read targets, without trusting arbitrary plugin arguments.
        analyzed_file=args.get('file_id') if name=='analyze_sheet' else None
        self.evidence[ref]={'tool':name,'arguments':copy.deepcopy(args),'file_id':result.get('file_id') or (result.get('artifact') or {}).get('id') or analyzed_file,'source':result.get('source'),'content_hash':result.get('content_hash'),'data_ref':result.get('data_ref')}
        progress=staged_progress(result)
        if (progress and operation_binding and operation_binding.get('tool')==name
                and operation_binding.get('arguments_digest')==self._arguments_digest(args)
                and not (self.cancel is not None and self.cancel.is_set())):
            self.evidence[ref].update(staged_progress=progress,progress_binding=copy.deepcopy(operation_binding))
        from .source_result_contract import bound_source_result
        source_result=bound_source_result(qualification,args,result)
        if isinstance(qualification,dict) and qualification.get('source_result') and source_result is None:
            # A declared original receipt must not fall back to a generic fact.
            self.evidence[ref]['source_invalidated']=True
            qualification=None
        # Qualification is a host-only side channel, never read from worker/model result fields.
        if isinstance(qualification,dict) and qualification.get('kind') in ('fact','calculation'):
            self.evidence[ref]['qualification']=copy.deepcopy(qualification)
            self.evidence[ref].update(file_id=(qualification.get('source_ref') or {}).get('fid'),
                content_hash=qualification.get('source_sha256'),source=qualification.get('provider'))
        operation_receipt = (qualification if isinstance(qualification,dict) and qualification.get('kind')=='operation'
                             else qualification.get('preparation_receipt') if isinstance(qualification,dict) else None)
        if (isinstance(operation_receipt,dict) and operation_receipt.get('kind')=='operation'
                and operation_binding and operation_receipt.get('tool_name')==name
                and operation_receipt.get('account_id')==self.account.get('account_id')
                and operation_receipt.get('tenant_id')==self.account.get('tenant_id')
                and operation_receipt.get('arguments_digest')==operation_binding.get('arguments_digest')
                and self._arguments_digest(args)==operation_binding.get('arguments_digest')
                and not (self.cancel is not None and self.cancel.is_set())):
            self.evidence[ref]['operation_binding']=copy.deepcopy(operation_binding)
            if getattr(self,'operation_receipts_enabled',False) and operation_receipt.get('_operation_receipt'):
                self.evidence[ref]['_operation_receipt'] = copy.deepcopy(operation_receipt)
        # Retain bounded provenance, not full tool bodies or model-made citations.
        source_container,source_contract=source_result if source_result else (result,{})
        container_path=source_contract.get('container_path','')
        if source_contract:
            self.evidence[ref]['source']=source_contract['source']
            self.evidence[ref]['document_range']=copy.deepcopy(source_contract['range'])
        items = source_container.get('items')
        if self._source_evidence(self.evidence[ref]):
            candidates = items if isinstance(items, list) else []
            range_meta = source_container.get('meta')
            is_original_range = bool(source_contract)
            if is_original_range:
                if not source_contract:
                    self.evidence[ref]['document_range'] = copy.deepcopy({k:range_meta[k] for k in
                        ('doc_id','source_version','offset','returned_chunks','total_chunks','next_offset',
                         'document_complete','exceptions_complete','end_reached') if k in range_meta})
                candidates = [{**{k:range_meta[k] for k in ('doc_id','title','doc_no') if k in range_meta},
                               **{k:item[k] for k in ('clause_no',) if k in item}}
                              for item in items if isinstance(item,dict)]
            elif (qualification or {}).get('read_role')=='document' or name=='read_project_doc':
                document = result.get('document')
                if not isinstance(document, dict): document = result.get('result')
                candidates = [document if isinstance(document, dict) else result]
            records = []
            for item_index,item in enumerate(candidates):
                if not isinstance(item, dict): continue
                record = {k: str(item[k])[:240] for k in
                          ('title','name','code','rule_code','doc_id','id','basis','basis_level','doc_no','publish_date','clause_no')
                          if isinstance(item.get(k), (str,int)) and not isinstance(item.get(k), bool) and str(item[k]).strip()}
                if not record.get('clause_no') and isinstance(item.get('hit_clauses'), list):
                    record['clause_no'] = '、'.join(str(v) for v in item['hit_clauses'][:4] if isinstance(v, str))[:240]
                version = item.get('source_version')
                dates = item.get('date_source')
                if dates is None and isinstance(version, dict):
                    dates = version.get('date_source')
                if isinstance(dates, dict) and dates.get('kind') == 'library_record':
                    record['date_kind'] = 'library_record'
                if record:
                    record['_item_index']=item_index
                    documents=item.get('source_documents')
                    if isinstance(documents,list):
                        record['_source_documents']=[{k:v[k] for k in
                            ('source_key','source_id','source_revision','sha256','filename','state') if k in v}
                            for v in documents if isinstance(v,dict)]
                    records.append(record)
            self.evidence[ref]['source_records'] = records
            if isinstance(items, list): self.evidence[ref]['returned_items'] = len(items)
        from .model_projection import with_metadata
        response = with_metadata(result, evidence_ref=ref)
        if qualification:
            response = with_metadata(response, verified_evidence={k:qualification[k] for k in ('kind','state','scope','statistics','completeness_scope','verification_note') if k in qualification})
        if self._source_evidence(self.evidence[ref]):
            from .model_projection import model_value
            from .source_coverage import capture_units,public_source_coverage
            captured=model_value(response)
            # Only an actual host side-channel plus lossless raw equality qualifies expansion.
            from .model_projection import ProjectedToolResult,expand_exact_references
            if isinstance(response,ProjectedToolResult):
                try:
                    expanded=expand_exact_references(captured)
                    canonical=lambda v:json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
                    if canonical(expanded)==canonical(dict(response)):captured=expanded
                except (ValueError,TypeError,KeyError,IndexError,RecursionError):pass
            scope, documents, body_hashes = capture_units(captured, ref,container_path=container_path)
            raw_scope, raw_documents, raw_hashes = capture_units(response, ref,container_path=container_path)
            if raw_scope['units'] != scope['units'] or not raw_scope['scope_complete']:
                scope['scope_complete']=False
            if raw_documents != documents or raw_hashes != body_hashes:
                scope['scope_complete']=False
            scope['_projection_valid']=(raw_scope['units']==scope['units'] and raw_documents==documents and raw_hashes==body_hashes
                and raw_scope['body_complete']==scope['body_complete']
                and all(raw_scope[key]==scope[key] for key in ('_body_documents','_body_offsets','_body_versions','_references','_field_groups')))
            if scope['units'] or raw_scope['units'] or not scope['scope_complete']:
                self.evidence[ref].update(source_coverage=scope, coverage_documents=documents, coverage_body_hashes=body_hashes)
                if self.source_presentation == 'literal' and scope['_projection_valid']:
                    from .source_presentation import capture_values
                    self.evidence[ref]['literal_source_values']=capture_values(response,raw_scope)

                response=with_metadata(response, source_coverage={**public_source_coverage(scope),
                    'hint':'用source_scope.body_paths选实际采用完整body/text/quote或platform_parameters。含参数条目同时选全该条目正文/引文/参数；json_row按零基row_index定位完整行，json_member按完整member_key定位；同名不同对象分别解释值和日期依据，缺值不借其他行补造。沿result_ref精确续读，selected_source_coverage给对应稳定编号及required_paths；不读全部邻项。编号须解释/有理由排除/未核实，正文含条件，覆盖不证明语义正确。'})
        if name == 'review_office' and self.intent_gate:
            self.sync_requests()
            fid = result.get('file_id')
            artifact = next((a for a in self.office.artifacts if a['id'] == fid), None)
            if artifact:
                for step in self.steps.values():
                    if (step.get('request_id') != artifact.get('intent_request_id')
                            or step.get('kind') != 'writing' or step.get('status') == 'cancelled'
                            or step.get('_intent_revision') != artifact.get('intent_revision')):
                        continue
                    candidate = {**step, 'artifact_ids':[fid], 'evidence_refs':[ref], 'status':'done'}
                    review = self.office.reviews.get(fid, {})
                    if review.get('render_status') == 'unavailable':
                        candidate.update(status='blocked', blocked_reason='render_unavailable')
                        eligible = self._render_blocker_verified(candidate)
                    else:
                        eligible = not (self._delivery_gaps(candidate) or self.office.quality_gaps([fid]))
                    if eligible:
                        public = {key:candidate[key] for key in
                                  ('id','question','kind','status','action','format','source_file_id',
                                   'request_id','artifact_ids','evidence_refs','blocked_reason') if key in candidate}
                        response.setdefault('next_step', {
                            'tool':'update_analysis', 'steps':[],
                            'requires_confirmation':'先逐项核对正文是否满足全部要求，每项补finding及自身artifact_ids再一起提交；此指引不代表内容已通过，不自动完成任务。'})
                        response['next_step']['steps'].append(public)
        groups = self.evidence[ref].get('source_coverage', {})
        if groups.get('_projection_valid') and groups.get('_field_groups'):
            # Host-only attribute: neither worker JSON nor model metadata can
            # claim this authority or widen a selected source field.
            from .model_projection import ProjectedToolResult, model_value
            if not isinstance(response, ProjectedToolResult):
                response = ProjectedToolResult(response, model_value(response))
            response.source_field_groups = copy.deepcopy(groups['_field_groups'])
        return response

    def evidence_snapshot(self):
        # Retained literal bodies are host-private; the public receipt stays bounded.
        snapshot={ref:copy.deepcopy({k:v for k,v in entry.items() if k not in ('literal_source_values','_operation_receipt')})
                  for ref,entry in self.evidence.items()}
        for entry in snapshot.values():entry.get('source_coverage',{}).pop('_unit_hashes',None)
        return snapshot

    def record_model_delivery(self, delivery):
        """Track actual serialized source delivery separately from immutable audit facts."""
        ref = delivery.get('evidence_ref')
        evidence = self.evidence.get(ref)
        if not evidence or not self._source_evidence(evidence):return
        navigation=delivery.get('result_ref')
        if isinstance(navigation,str) and re.fullmatch(r'result:[0-9]+:[A-Za-z0-9_.-]{1,200}',navigation):
            evidence['result_ref']=navigation
        previous = evidence.get('model_delivery', {})
        proofs=dict(previous.get('body_sha256',{}))
        for path,sha in (delivery.get('body_sha256') or {}).items():
            if sha==evidence.get('coverage_body_hashes',{}).get(path):proofs[path]=sha
        if delivery.get('complete') is True or previous.get('complete') is True:
            evidence['model_delivery'] = {'complete': True, 'body_sha256':proofs}
            return
        sha, start, end, total = (delivery.get(k) for k in ('representation_sha256', 'start', 'end', 'total'))
        if (not isinstance(sha, str) or not re.fullmatch(r'[a-f0-9]{64}', sha)
                or any(type(v) is not int for v in (start, end, total)) or not 0 <= start < end <= total <= 2_000_000):
            # An unrelated metadata/field continuation cannot erase confirmed reads.
            evidence['model_delivery'] = {**previous, 'complete':False,'body_sha256':proofs}
            return
        ranges = previous.get('ranges', []) if previous.get('representation_sha256') == sha and previous.get('total') == total else []
        merged = []
        for left, right in sorted([*ranges, [start, end]]):
            if merged and left <= merged[-1][1]:merged[-1][1] = max(merged[-1][1], right)
            else:merged.append([left, right])
        evidence['model_delivery'] = {'complete': merged == [[0, total]], 'representation_sha256': sha,
                                      'total': total, 'ranges': merged,'body_sha256':proofs}

    @staticmethod
    def _full_original_read(evidence):
        if evidence.get('model_delivery', {}).get('complete') is False:return False
        coverage = evidence.get('document_range')
        return not coverage or coverage.get('document_complete') is True

    def source_note(self, step):
        if not self.intent_gate or not self.intent_gate.require_sources:
            return ''
        labels = {'read_project_doc':'项目材料','search_project_docs':'项目材料','read_office':'文件','search_file':'文件检索',
                  'analyze_sheet':'表格计算','read_web_page':'网页','read_conversation_history':'会话历史',
                  'use_resource':'资源','use_capability':'能力'}
        def role(evidence):return (evidence.get('qualification') or {}).get('read_role')
        def plain(value):
            return re.sub(r'([\\`*_{}\[\]<>#])', r'\\\1', str(value).replace('\n',' ')[:300])
        notes=[]
        refs = list(dict.fromkeys(step.get('evidence_refs', [])))
        scoped_refs={item['evidence_ref'] for item in step.get('source_scope',[])}
        def origin(evidence):
            return (evidence.get('source') or evidence.get('arguments', {}).get('source')
                    or (evidence.get('qualification') or {}).get('provider_plugin'))
        read_keys = {(origin(self.evidence[r]), str(self.evidence[r].get('arguments', {}).get('doc_id')))
                     for r in refs if r not in scoped_refs and r in self.evidence and role(self.evidence[r]) == 'document'
                     and self._full_original_read(self.evidence[r])}
        search_records = [(origin(self.evidence[r]), item) for r in refs if r in self.evidence
                          and role(self.evidence[r]) == 'search'
                          for item in self.evidence[r].get('source_records', [])]
        for ref in refs:
            evidence=self.evidence.get(ref,{})
            if not self._source_evidence(evidence):continue
            note=(evidence.get('qualification') or {}).get('display_label') or labels.get(evidence['tool'],evidence['tool'])
            selected_paths=next((item['body_paths'] for item in step.get('source_scope',[])
                                 if item['evidence_ref']==ref),None)
            selected_docs={doc for path in selected_paths or [] for doc in
                           evidence.get('source_coverage',{}).get('_body_documents',{}).get(path,{})}
            delivered_selection=selected_paths and (evidence.get('model_delivery',{}).get('complete') is True or all(
                path in evidence.get('coverage_body_hashes',{}) and
                evidence.get('model_delivery',{}).get('body_sha256',{}).get(path)==evidence['coverage_body_hashes'][path]
                for path in selected_paths))
            if delivered_selection:
                note='选定原文片段（仅采用所选完整body，非全文核验）'
            elif evidence.get('model_delivery', {}).get('complete') is False:
                note='原文预览（尚未完整送模）'
            elif evidence.get('document_range') and evidence['document_range'].get('document_complete') is not True:
                coverage=evidence['document_range']
                note='原文片段（起点'+str(coverage['offset'])+'，已读'+str(coverage.get('returned_chunks','未知'))+'/'+str(coverage.get('total_chunks','未知'))+'段）'
            args=evidence.get('arguments',{})
            query=args.get('query') or args.get('question') or args.get('keyword')
            if query:note+='（查询：'+plain(query)+'）'
            if args.get('doc_id') and not evidence.get('source_records'):note+='《'+plain(args['doc_id'])+'》'
            records=[]
            source_records = evidence.get('source_records', [])
            if selected_paths is not None:
                container=evidence.get('source_coverage',{}).get('_container_path','')
                selected_items={int(m.group(1)) for path in selected_paths
                                if (m:=re.match('^'+re.escape(container)+r'/items/(\d+)/(?:body|text|platform_parameters|evidence/\d+/(?:body|quote))$',path))}
                source_records=[item for item in source_records if
                    item.get('_item_index') in selected_items if '_item_index' in item] if any(
                        '_item_index' in item for item in source_records) else [item for item in source_records
                        if str(item.get('doc_id') or item.get('id') or '') in selected_docs]
            if role(evidence)=='search' and read_keys:
                source_records = [item for item in source_records if (origin(evidence), str(item.get('doc_id') or item.get('id'))) not in read_keys]
                # Full-text records are more precise; unrelated search hits are not adopted bases.
                if any(role(self.evidence.get(r, {})) == 'document' and self.evidence.get(r, {}).get('source_records')
                       and r not in scoped_refs and self._full_original_read(self.evidence[r])
                       and origin(self.evidence.get(r, {})) == origin(evidence) for r in refs):
                    continue
            for original in (source_records if selected_paths is not None else source_records[:3]):
                item = dict(original)
                if selected_paths is not None:
                    # Records retain identity; selected coordinates do not adopt unselected clause summaries.
                    item.pop('clause_no',None);item.pop('hit_clauses',None)
                if selected_paths is None and role(evidence)=='document' and not item.get('clause_no') and not evidence.get('document_range'):
                    document_id = str(item.get('doc_id') or item.get('id') or args.get('doc_id') or '')
                    clauses = []
                    for source, hit in search_records:
                        if source != origin(evidence) or not document_id or str(hit.get('doc_id') or hit.get('id') or '') != document_id:
                            continue
                        if any(item.get(k) and hit.get(k) and item[k] != hit[k] for k in ('doc_no','publish_date')):
                            continue
                        if hit.get('clause_no'): clauses.append(hit['clause_no'])
                    if clauses: item['clause_no'] = '、'.join(dict.fromkeys(clauses))[:240]
                identity=item.get('rule_code') or item.get('code') or item.get('doc_id') or item.get('id')
                title=item.get('title') or item.get('name')
                if title or identity:
                    parts = [plain(item[k]) for k in ('doc_no','clause_no') if item.get(k)]
                    if item.get('publish_date'):
                        date = plain(item['publish_date'])
                        parts.append(('库登记日期：' + date) if item.get('date_kind') == 'library_record' else date)
                    if selected_paths is not None:
                        for source in item.get('_source_documents',[]):
                            if source.get('source_id') not in selected_docs:continue
                            filename=source.get('filename')
                            if isinstance(filename,str) and filename:
                                revision=source.get('source_revision')
                                parts.append('来源：'+plain(filename)+(('，版本'+str(revision)) if type(revision) is int else '，版本未核'))
                        if item.get('basis_level')=='reference':parts.append('平台参考，效力须核实')
                    location = '；'.join(parts)
                    records.append(plain(title or identity)+(('〔'+plain(identity)+'〕') if title and (item.get('rule_code') or item.get('code')) else '')
                                   + ('（'+location+'）' if location else ''))
            if records:note+='：'+'、'.join(records)
            if evidence.get('file_id'):note+='；文件ID：'+plain(evidence['file_id'])
            if evidence.get('returned_items') == 0:note+='：未返回匹配条目，不能据此确认业务规定'
            notes.append(note)
            if len(notes)==4 and not step.get('source_scope'):break
        return '\n\n依据（实际检索记录）：'+'；'.join(notes) if notes else ''

    def add_input(self, values):
        self.requests.extend(value for value in values if isinstance(value, str) and value.strip())
        if self.intent_gate:
            self.intent_gate.add_input(values)

    def sync_requests(self):
        gate=self.intent_gate
        if not gate or gate.pending:return
        for target in gate.requests.values():
            linked=[step for step in self.steps.values() if step.get('request_id')==target['id']]
            if not linked:
                sid='intent:'+target['id']
                if sid in self.steps:continue
                step={'id':sid,'request_id':target['id'],'question':target['requirement'],
                      'status':'pending','_host_seeded':True}
                self.steps[sid]=step;linked=[step]
            for step in linked:
                if step.get('_intent_revision')==target['revision']:
                    if target['status']=='cancelled':step['status']='cancelled'
                    continue
                changed=any(step.get(k)!=target.get(k) for k in ('action','format','source_file_id'))
                if changed:
                    for key in ('format','source_file_id','_source_hash','calculation_ids','artifact_ids','finding','evidence_refs','source_coverage','source_scope','source_presentation'):
                        step.pop(key,None)
                step.update(action=target['action'],question=target['requirement'],
                            kind='writing' if target['action'] in ('create','edit') else 'fact',
                            status='cancelled' if target['status']=='cancelled' else 'pending',
                            request_quote=target['request_quote'],_intent_revision=target['revision'],
                            _request_index=len(self.requests)-1)
                for key in ('format','source_file_id'):
                    if key in target:step[key]=target[key]
                if target['action']=='edit' and target.get('source_file_id') and (changed or '_source_hash' not in step):
                    try:step['_source_hash']=self.office.source_version(target['source_file_id'])['content_hash']
                    except (ValueError,OSError):step['status']='blocked'

        for target in gate.objectives.values():
            linked=[step for step in self.steps.values() if step.get('objective_id')==target['id']]
            if not linked:
                sid='objective:'+target['id']
                if sid in self.steps:continue
                step={'id':sid,'objective_id':target['id'],'_host_seeded':True}
                self.steps[sid]=step;linked=[step]
            for step in linked:
                if step.get('_intent_revision')==target['revision']:
                    if target['status']=='cancelled':step['status']='cancelled'
                    continue
                for key in ('finding','evidence_refs','artifact_ids','blocked_reason','source_coverage','source_scope','source_presentation','paragraph_basis'):
                    step.pop(key,None)
                step.update(question=target.get('focus_quote') or target['requirement'],kind=target['kind'],
                            status='cancelled' if target['status']=='cancelled' else 'pending',
                            _intent_revision=target['revision'],_request_index=len(self.requests)-1)

    def guard_office(self, name, args=None):
        if name not in ('read_office', 'review_office', 'search_file', 'analyze_sheet', 'create_office', 'edit_office'):
            return None
        args = args or {}
        self.sync_requests()
        gate = self.intent_gate
        if gate:
            if gate.pending:
                return {'ok':False,'error':'request_understanding_pending'}
            if name in ('create_office','edit_office') and not self._write_request(name,args):
                return {'ok':False,'error':'office_write_outside_user_request','hint':'只能执行宿主理解后的当前目标；只读任务不允许生成/修改，不能改另一个文件。'}
        if gate and name in ('create_office','edit_office'):
            target=self._write_request(name,args)
            required=set(target.get('required_statistics',{}))
            if required:
                bindings=args.get('statistics')
                if name!='create_office' or not isinstance(bindings,dict) or required-set(bindings):
                    return {'ok':False,'error':'required_statistics_missing','required_statistics':target['required_statistics'],
                            'hint':'先计算全部必需指标，再用create_office的statistics同名绑定及占位符写入；改稿须带parent_file_id和expected_hash保留旧版。'}
                computed=calculation_refs(self.evidence)
                for key in required:
                    binding=bindings[key]
                    ref=binding.get('data_ref') if isinstance(binding,dict) else None
                    if not ref or ref not in computed or not self.office.source_status(ref)['complete']:
                        return {'ok':False,'error':'required_statistics_unverified','metric':key,
                                'hint':'指标须引用本轮成功且全量的计算/查询data_ref，不能手填或引用部分读取。'}
        self.office_started = True
        native_read = self.native and name in ('read_office', 'review_office', 'search_file', 'analyze_sheet')
        if not gate and not native_read and self.requests and not any(s.get('action') and s['status'] != 'cancelled' for s in self.steps.values()):
            return {'ok': False, 'error': 'office_task_declaration_required',
                    'hint': '先update_analysis登记当前用户全部文件目标；引用本轮原话request_quote，明确read/create/edit；修改绑定source_file_id及format，不把修改降成只读。可在同一工具批次先登记再执行。'}
        return None

    def _write_request(self, name, args):
        if not self.intent_gate or self.intent_gate.pending: return None
        candidates=[]
        for request in self.intent_gate.requests.values():
            if request['status']!='active' or request['action'] not in ('create','edit'): continue
            if request['action']=='edit' and not request.get('source_file_id'): continue
            if args.get('request_id') and args['request_id']!=request['id']: continue
            parent=args.get('parent_file_id') if name=='create_office' else args.get('file_id')
            identity = {key: request.get(key) for key in ('action','format','source_file_id')}
            own_child=any(a.get('id')==parent and a.get('intent_request_id')==request['id']
                          and a.get('intent_target')==identity for a in self.office.artifacts)
            if name=='create_office':
                if args.get('format')!=request.get('format'): continue
                if (request['action']=='create' and not parent) or (request['action']=='edit' and parent==request.get('source_file_id')) or own_child:
                    candidates.append(request)
            elif (request['action']=='edit' and parent==request.get('source_file_id')) or own_child:
                candidates.append(request)
        return candidates[0] if len(candidates)==1 else None

    def _delivery_gaps(self, step, steps=None, repairable_only=False):
        return delivery_gaps(step,office=self.office,intent_gate=self.intent_gate,
            evidence=self.evidence,steps=self.steps if steps is None else steps,
            repairable_only=repairable_only)

    def _render_blocker_verified(self, step, steps=None):
        if (step.get('status') != 'blocked' or step.get('blocked_reason') != 'render_unavailable'
                or step.get('kind') != 'writing' or step.get('action') not in ('create', 'edit')
                or step.get('format') != 'docx' or not step.get('artifact_ids')):
            return False
        ids = step['artifact_ids']
        artifacts = {a['id']: a for a in self.office.artifacts}
        for fid in ids:
            artifact, review = artifacts.get(fid), self.office.reviews.get(fid)
            if (not artifact or not review or review.get('render_status') != 'unavailable'
                    or review.get('content_hash') != artifact.get('content_hash') or review.get('issues')):
                return False
        # Keep version, authorization, target and calculation checks intact.
        return not self._delivery_gaps({**step, 'status': 'done'}, steps, repairable_only=True)

    def execute(self,name,args):
        app=self.app;account=self.account
        if name=='read_conversation_history':
            from .conversation_history import read_conversation_history
            return read_conversation_history(app.conv_store,account,self.cid,args,
                                             log_store=getattr(app,'chat_log_store',None))
        if name=='update_analysis':
            if args.get('intent_conflict') is not None:
                if self.native:
                    return {'ok':False,'error':'native_intent_conflict_unsupported',
                        'hint':'原生目标已冻结，本次未改变已有目标或执行状态。继续完成可独立执行的已授权目标；遗漏或歧义用ask_user如实说明，按用户下一轮明确要求处理，不自行扩大授权或重做成功操作。'}
                if args.get('steps') or not self.intent_gate or not self.intent_gate.report_conflict(args['intent_conflict']):
                    return {'ok':False,'error':'understanding_conflict_unavailable'}
                return {'ok':True,'state':'request_understanding_pending'}
            self.sync_requests()
            steps=args.get('steps')
            if not isinstance(steps,list) or not steps or len(steps)>20:return {'ok':False,'error':'provide_1_to_20_steps'}
            try: canonical_args=_expand_paragraph_references(args)
            except _ParagraphReferenceError as error:
                return {'ok':False,'error':str(error),'paragraph_repair':error.repair}
            except ValueError as error:return {'ok':False,'error':str(error)}
            steps=canonical_args['steps']
            draft_ids={step['id'] for step in args['steps'] if 'finding_paragraphs' in step}
            raw_drafts={step['id']:step for step in args['steps'] if 'finding_paragraphs' in step}
            updates={}
            for step in steps:
                if not isinstance(step, dict):
                    return {'ok': False, 'error': 'invalid_step'}
                sid = step.get('id')
                question = step.get('question')
                if not isinstance(sid, str) or not sid.strip() or sid in updates or not isinstance(question, str) or not question.strip() or step.get('status') not in ('pending', 'done', 'blocked', 'cancelled'):
                    return {'ok': False, 'error': 'invalid_step'}
                previous = self.steps.get(sid, {})
                if not previous and self.intent_gate and step.get('request_id'):
                    previous=next((old for old in self.steps.values() if old.get('_host_seeded') and old.get('request_id')==step['request_id']),{})
                oid=step.get('objective_id',previous.get('objective_id'))
                if not oid and self.intent_gate and sid in self.intent_gate.objectives and not previous.get('request_id'):
                    oid = sid
                if oid:
                    gate=self.intent_gate
                    if not gate or gate.pending:return {'ok':False,'error':'request_understanding_pending'}
                    target=gate.objectives.get(oid)
                    if not target:return {'ok':False,'error':'unknown_frozen_objective'}
                    if previous.get('objective_id') and previous['objective_id']!=oid:
                        return {'ok':False,'error':'objective_reference_cannot_be_replaced'}
                    if step.get('request_id') or previous.get('request_id') or step.get('action'):
                        return {'ok':False,'error':'objective_cannot_replace_file_target','hint':'该目标为非文件查询：使用objective_id='+oid+'，不传action、format、source_file_id或request_id；保留kind、finding和evidence_refs，未核实则blocked。'}
                    if ('calculation_scope' in step and step['calculation_scope']!=target.get('calculation_scope','dataset')) or 'scalar_inputs' in step:
                        return {'ok':False,'error':'objective_calculation_scope_cannot_change'}
                    if step.get('kind',target['kind'])!=target['kind']:
                        return {'ok':False,'error':'objective_kind_cannot_change'}
                    if (step['status']=='cancelled') != (target['status']=='cancelled'):
                        return {'ok':False,'error':'user_did_not_cancel_this_objective'}
                    if not previous:
                        previous=next((old for old in self.steps.values() if old.get('_host_seeded') and old.get('objective_id')==oid),{})
                    step={**step,'question':target.get('focus_quote') or target['requirement'],'kind':target['kind']}
                if previous.get('action') and self.intent_gate:
                    step={k:v for k,v in step.items() if k!='request_quote'}
                if self.intent_gate and previous.get('request_id'):
                    target=self.intent_gate.requests.get(previous['request_id'],{})
                    replaced=(target.get('revision')!=previous.get('_intent_revision') and any(target.get(k)!=previous.get(k) for k in ('action','format','source_file_id')))
                    if target and replaced:
                        # Only a separately interpreted user replacement changes
                        # identity. Retain artifacts/history, reset the old contract.
                        previous={k:v for k,v in previous.items() if k not in ('action','format','source_file_id','request_quote','_source_hash','_request_index','calculation_ids','artifact_ids','kind')}
                kind = step.get('kind', previous.get('kind', 'fact'))
                if not isinstance(kind, str) or kind not in ('fact', 'calculation', 'writing', 'operation'):
                    return {'ok': False, 'error': 'invalid_step_kind'}
                if sid in draft_ids and kind not in ('fact','calculation'):
                    return {'ok':False,'error':'invalid_finding_paragraphs'}
                if previous.get('kind') in ('fact', 'calculation') and kind == 'writing':
                    return {'ok': False, 'error': 'source_step_cannot_be_relabelled_as_writing'}
                contract = {k: previous[k] for k in ('request_id', 'objective_id', '_intent_revision', 'action', 'request_quote', 'format', 'source_file_id', 'calculation_ids', '_source_hash', '_request_index') if k in previous}
                if self.intent_gate and (step.get('action') or previous.get('request_id')):
                    gate=self.intent_gate
                    if gate.pending: return {'ok':False,'error':'request_understanding_pending'}
                    rid=step.get('request_id',previous.get('request_id'))
                    if not rid:
                        matching=[r['id'] for r in gate.requests.values() if r['status']=='active' and r['action']==step.get('action') and (not step.get('format') or not r.get('format') or r['format']==step['format']) and (not step.get('source_file_id') or not r.get('source_file_id') or r['source_file_id']==step['source_file_id'])]
                        rid=matching[0] if len(matching)==1 else None
                    target=gate.requests.get(rid)
                    if not target:
                        hint='request_id须引用当前已冻结的完整文件目标，保留其action与格式；不能自行新增或改变目标，遗漏或歧义用ask_user如实说明。'
                        if kind=='calculation' and step.get('action')=='read' and any(r['status']=='active' and r['action'] in ('create','edit') for r in gate.requests.values()):
                            hint='当前没有对应read文件目标。为既有文件交付准备的计算步骤保留kind=calculation、finding及成功evidence_refs，省略action/request_id；文件writing步骤继续引用原create/edit的request_id和计算步骤id。整批未保存，无需重算或生成，不删除计算要求，不另登记读取动作。'
                        return {'ok':False,'error':'frozen_request_reference_required','step_id':sid,
                            'available_requests':[{'id':r['id'],'action':r['action']} for r in gate.requests.values() if r['status']=='active'],
                            'hint':hint}
                    if target['action'] in ('create','edit') and kind=='operation':
                        # A host-frozen Office write is delivered through the file
                        # artifact/review contract, not a plugin operation receipt.
                        # Non-file operations still require their matching receipt.
                        kind='writing'
                    if previous.get('request_id') and previous['request_id']!=rid: return {'ok':False,'error':'request_reference_cannot_be_replaced'}
                    if any(key in step and step[key]!=target.get(key) for key in ('action','format','source_file_id') if key in target):
                        return {'ok':False,'error':'office_action_differs_from_user_request','step_id':sid,
                                'expected_action':target['action'],
                                'hint':'request_id代表完整冻结目标，保留宿主action='+target['action']+'；准备性读取直接调用read_office等读取工具，不改写目标动作。'}
                    contract.update(request_id=rid)
                    contract['_intent_revision']=target['revision']
                    for key in ('action','format','source_file_id'):
                        if key in target: contract[key]=target[key]
                    for key in ('action','format','source_file_id'):
                        if key in target: step={**step,key:target[key]}
                    if step['status']=='cancelled' and target['status']!='cancelled':
                        return {'ok':False,'error':'user_did_not_cancel_this_request'}
                    if target['status']=='cancelled' and step['status']!='cancelled':
                        return {'ok':False,'error':'request_cancelled_by_user'}

                action = step.get('action', previous.get('action'))
                if action:
                    if action not in ('read', 'create', 'edit'):
                        return {'ok': False, 'error': 'invalid_office_action'}
                    for key in ('action', 'format', 'source_file_id', 'request_quote'):
                        if key in previous and key in step and previous[key] != step[key]:
                            return {'ok': False, 'error': 'office_requirement_cannot_be_replaced'}
                    if not previous.get('action'):
                        quote = step.get('request_quote')
                        if not isinstance(quote, str) or not quote.strip() or len(quote) > 500 or not any(quote in text for text in self.requests):
                            return {'ok': False, 'error': 'current_request_quote_required'}
                        contract.update(action=action, request_quote=quote, _request_index=len(self.requests)-1)
                        if action in ('create', 'edit'):
                            if kind != 'writing' or step.get('format') not in ('docx', 'xlsx'):
                                return {'ok': False, 'error': 'office_delivery_format_required'}
                            contract['format'] = step['format']
                        if action == 'edit':
                            source = step.get('source_file_id')
                            try:
                                if not isinstance(source, str) or not source:
                                    raise ValueError('source_file_id_required')
                                version = self.office.source_version(source)
                                contract.update(source_file_id=source, _source_hash=version['content_hash'])
                            except ValueError:
                                return {'ok': False, 'error': 'source_file_unavailable'}
                    calculations = step.get('calculation_ids', contract.get('calculation_ids', []))
                    if not isinstance(calculations, list) or any(not isinstance(item, str) or not item for item in calculations):
                        return {'ok': False, 'error': 'invalid_calculation_ids'}
                    if not set(contract.get('calculation_ids', [])) <= set(calculations):
                        return {'ok': False, 'error': 'calculation_requirement_cannot_be_dropped'}
                    if calculations:
                        contract['calculation_ids'] = calculations
                contract.setdefault('_request_index', len(self.requests)-1)
                if step['status'] == 'cancelled':
                    quote = step.get('cancel_quote')
                    newer = self.requests[previous.get('_request_index', len(self.requests)-1)+1:]
                    if self.intent_gate:
                        target=(self.intent_gate.objectives.get(contract.get('objective_id')) if contract.get('objective_id') else self.intent_gate.requests.get(contract.get('request_id')))
                        if not target or target['status']!='cancelled':
                            return {'ok':False,'error':'user_did_not_cancel_this_request'}
                    elif not previous or not isinstance(quote, str) or not quote.strip() or len(quote) > 500 or not any(quote in text for text in newer):
                        return {'ok': False, 'error': 'new_user_cancellation_required'}
                    if quote: contract['cancel_quote'] = quote
                elif previous.get('status') == 'cancelled':
                    return {'ok': False, 'error': 'cancelled_step_requires_new_task'}
                if kind=='fact' and 'evidence_refs' not in step and 'source_scope' in step:
                    scopes=step['source_scope']
                    if not isinstance(scopes,list) or not scopes or any(
                            not isinstance(scope,dict) or not isinstance(scope.get('evidence_ref'),str)
                            for scope in scopes):
                        return {'ok':False,'error':'invalid_source_scope','step_id':sid}
                    # These refs were explicitly selected by the caller; never repair a conflict.
                    step={**step,'evidence_refs':list(dict.fromkeys(scope['evidence_ref'] for scope in scopes))}
                refs = step.get('evidence_refs', [])
                if not isinstance(refs, list) or any(not isinstance(r, str) or r not in self.evidence for r in refs):
                    supplied=refs if isinstance(refs,list) else []
                    candidates=list(self.evidence.items())
                    candidates.sort(key=lambda row:row[1].get('file_id') not in supplied)
                    return {'ok':False,'error':'unknown_evidence_reference',
                            'available_evidence_refs':[{'evidence_ref':ref,**{k:entry[k] for k in ('tool','file_id') if entry.get(k)}} for ref,entry in candidates[:5]],
                            'hint':'引用成功工具返回的evidence_ref（evidence:N），file_id/文号不等于证据。候选不自动补入、不证明全部判断；尚无成功读取则先实际读取获权材料。'}
                artifact_ids=step.get('artifact_ids',previous.get('artifact_ids',[]))
                if previous.get('artifact_ids') and not artifact_ids:return {'ok':False,'error':'artifact_reference_cannot_be_dropped'}
                if not isinstance(artifact_ids,list) or any(not isinstance(fid,str) or fid not in {a['id'] for a in self.office.artifacts} for fid in artifact_ids):
                    return {'ok':False,'error':'unknown_artifact_reference','step_id':sid,
                            'hint':'该步骤引用的成果不存在或artifact_ids格式错误；使用成功生成工具返回的真实成果ID。'}
                scalar_proof=None
                if step['status'] == 'done':
                    if kind=='writing' and artifact_ids:
                        replaced={a.get('parent_id') for a in self.office.artifacts}
                        if any(fid in replaced for fid in artifact_ids) or self.office.quality_gaps(artifact_ids):
                            return {'ok':False,'error':'artifact_not_ready','step_id':sid,'hint':'检查最新文件、所有分页和用户交付约束；未满足时保留pending/blocked。'}
                    if self.intent_gate and action=='read' and contract.get('source_file_id') and not any(self.evidence[r]['file_id']==contract['source_file_id'] and self._source_evidence(self.evidence[r]) for r in refs):
                        return {'ok':False,'error':'requested_read_source_evidence_required'}
                    finding = step.get('finding')
                    if not isinstance(finding, str) or not finding.strip():
                        return {'ok': False, 'error': 'completed_step_requires_finding'}
                    if kind == 'calculation' and any((self.evidence[r]['tool']=='analyze_sheet' or (self.evidence[r].get('qualification') or {}).get('read_role')=='calculation') and not self.office.source_status(self.evidence[r].get('data_ref'))['complete'] for r in refs):
                        return {'ok': False, 'error': 'complete_calculation_source_required', 'step_id': sid, 'hint': '部分结果可以如实导出，不能作为全量计算完成；补齐源数据或保留缺口。'}
                    if kind == 'operation' and not any(self._operation_evidence(self.evidence[r],contract.get('objective_id') or step.get('objective_id')) for r in refs):
                        return {'ok':False,'error':'completed_operation_requires_matching_receipt','hint':'阶段preparing不是终态回执。成功阶段用pending并保留finding和实际evidence_refs，然后如实交付进度；不得为补完成凭据重发或声明已入库。'}
                    scalar_target=self.intent_gate.objectives.get(oid,{}) if self.intent_gate and oid else {}
                    if kind=='calculation' and scalar_target.get('calculation_scope')=='scalar':
                        try:
                            from .answer_arithmetic import strict_scalar_calculation
                            sources=[]
                            if not refs:raise ValueError('scalar_rule_reference_required')
                            for ref in refs:
                                evidence=self.evidence[ref]
                                if evidence.get('tool')!='read_office' or evidence.get('source_invalidated'):
                                    raise ValueError('scalar_rule_reference_required')
                                source=self.office.scalar_rule_source(evidence.get('file_id'),evidence.get('content_hash'))
                                sources.append({**source,'evidence_ref':ref})
                            scalar_proof=strict_scalar_calculation(finding,
                                self.intent_gate.user_sources[scalar_target['scalar_source_ref']],
                                scalar_target['scalar_inputs'],sources)
                            scalar_proof.update(objective_id=oid,objective_revision=scalar_target['revision'])
                        except (ValueError,OSError,KeyError,TypeError):
                            return {'ok':False,'error':'scalar_calculation_proof_required','step_id':sid,
                                    'hint':'保留全部冻结病例：每例在同一行/表格行写标签和明确数字算式（如标签：金额×比例=结果）；派生百分数先用已读规则写准确算式。引用真实获权同版完整read_office规则，病例金额仅来自本轮题面，不查模拟文号或业务数据库来补资格。缺少条件保留blocked，不改变scope。'}
                    if (kind not in ('writing','operation') or action == 'read') and scalar_proof is None and not any(self._source_evidence(self.evidence[r],kind) for r in refs):
                        file_ids = {self.evidence[r].get('file_id') for r in refs if self.evidence[r].get('file_id')}
                        candidates = [(ref, evidence) for ref, evidence in self.evidence.items() if self._source_evidence(evidence,kind)]
                        candidates.sort(key=lambda item: item[1].get('file_id') not in file_ids)
                        available = [{'evidence_ref':ref, **{key:evidence[key] for key in ('tool','file_id','data_ref') if evidence.get(key)}}
                                     for ref, evidence in candidates[:5]]
                        return {'ok': False, 'error': 'completed_step_requires_source_evidence', 'step_id': sid,
                                'available_source_evidence':available,
                                'hint': '分页结构检查review_office不能代替来源。核对候选是否实际支持该目标，再显式补evidence_refs提交；候选不自动证明全部判断，不自动完成。已有相关成功来源可复用，无需重复读取或造稿；缺资料则保留pending或blocked，不改kind/action绕过。'}
                from .source_coverage import validate_coverage,coverage_repair
                coverage_rows=[]
                if step['status']=='done' and any(not self._source_authority_current(self.evidence[r]) for r in refs):
                    return {'ok':False,'error':'source_authority_changed','step_id':sid,'hint':'来源资源授权或绑定已改变，旧回执不能登记完整；重新定位获权来源或明确未核实。'}
                literal = self.source_presentation == 'literal' and kind == 'fact' and step['status'] == 'done'
                literal_meta = None
                if literal:
                    if step.get('source_coverage'):
                        return {'ok':False,'error':'literal_interpretation_not_verified','step_id':sid}
                    from .source_presentation import select_literal_sources
                    error,literal_meta=select_literal_sources(self.evidence,refs,step.get('source_scope'),authorizer=self._source_authority_current)
                    if error:
                        repair=coverage_repair(self.evidence,refs,None,step.get('finding',''),step.get('source_scope'),error=error,authorizer=self._source_authority_current)
                        if repair.get('stage')=='read_referenced_sections':self._select_attachment_reader(repair,oid)
                        return {'ok':False,'error':error,'step_id':sid,'coverage_repair':repair,'hint':repair['instruction'] if repair.get('stage')=='read_result_ranges' else '明确选择获权、同版且已送模的完整原文及条件字段；原文呈现不核准解释，不填explained，缺附件仍补读。'}
                if kind=='fact' and step['status']!='cancelled' and not literal:
                    error,coverage_rows=validate_coverage(self.evidence,refs,step.get('source_coverage'),
                        step.get('finding',''),done=step['status']=='done',source_scope=step.get('source_scope'),authorizer=self._source_authority_current)
                    if error:
                        repair=coverage_repair(self.evidence,refs,step.get('source_coverage'),step.get('finding',''),step.get('source_scope'),error=error,authorizer=self._source_authority_current)
                        hint=('本批来源范围、编号及正文送达已核，required_units仅为文字失配项；保留原finding，从finding_fragments明确选择合适片段，复制其start/end及finding_sha256作为explained的finding_span，移除该行explanation；宿主只截取所选文字，不替你判断语义。旧短句explanation仍可原样摘取。复用同一成稿作为final_response对应text，不重新检索或改写第三份正文；条件和例外仍须保全。整批尚未保存，集中修正后完整重交。'
                            if repair.get('stage')=='bind_finding' else
                            '用source_scope明确所采用的完整body路径并核其全部编号；总计最多128。大结果沿原result_ref用read_tool_result(paths)补读选定body（覆盖元数据不算正文），不重复搜索；编号直接复用selected_source_coverage.units或coverage_repair.required_units；explained的explanation取finding中实际存在的短自然句，不写“已写入/见上文”等过程说明。失败整批未保存，按反馈一次集中修正；未核实保留blocked，不自动全文。')
                        if sid in draft_ids:
                            new_source=repair.get('stage') in ('read_selected_bodies','select_complete_bodies',
                                'read_referenced_sections','read_result_ranges','source_integrity_issue','repair_source_scope')
                            hint=(('先读取或修复来源，再依据完整新证据重新核对并修改受影响段落；同稿指本次只提交一份正文，不要求保留被新证据否定的旧稿。'
                                   if new_source else '本次使用同稿段落契约，核对当前段落与所选全部编号；纯引用格式错误复用现有成稿。')+
                                  'source_scope选择实际采用且已送模的完整字段，explained用explanation_paragraph_id明确引用本步本次段落；excluded/unknown写理由。'
                                  'final_response只引用本步本次paragraph_ids，互斥字段省略而非null。整批未保存，集中修正后重交；宿主不补答案、不自动选段。')
                        if repair.get('stage')=='read_result_ranges':
                            hint=repair['instruction']+' 沿原evidence_refs重交；同稿段落仍引用本次paragraph_ids，互斥字段省略。'
                        if repair.get('stage')=='read_referenced_sections':
                            self._select_attachment_reader(repair, oid)
                            hint=repair['instruction']
                            if repair.get('scope_issues'):
                                hint+=' 同批scope_issues已列范围外或未知编号，按行核对；未选正文不登记为excluded。宿主未自动删行或选择正文。'
                            if repair.get('read_requests'):
                                hint+=' 已为原目标装配获权read_document；沿read_requests精确补读，尚未自动读取或保存完成记录。'
                        if repair.get('stage')=='repair_coverage_and_finding' and sid not in draft_ids:
                            hint=('缺编号或同时文字失配：先补missing_ids，并修存在的not_in_finding_ids；已提供当前finding_sha256与finding_fragments，可明确选择片段作为finding_span，不自行计算或改写finding。遗漏和省略计数仍须核齐，整批未保存，不自动补答案。'+hint)
                        return {'ok':False,'error':error,'step_id':sid,'coverage_repair':repair,'hint':hint}
                paragraph_basis=None
                policy_units={u['id'] for ref in refs if self._qualified_literal_body(self.evidence[ref])
                              for u in self.evidence[ref]['source_coverage']['units']}
                policy_quote_required=(self.policy_quote_contract and kind=='fact' and step['status']=='done'
                    and not literal and self._pure_fact_gate() and any(
                        r['status']=='explained' and any(r['unit_id'] in self.evidence[ref]['source_coverage'].get('_unit_hashes',{})
                        for ref in refs if self._qualified_literal_body(self.evidence[ref])) for r in coverage_rows))
                if policy_quote_required and sid not in draft_ids:
                    return {'ok':False,'error':'policy_source_quote_invalid','step_id':sid,
                        'quote_repair':{'issues':[{'reason':'exposed_policy_contract_requires_current_same_draft'}]}}
                basis_required=(sid in draft_ids and kind=='fact' and step['status']=='done'
                                and not literal and self._pure_fact_gate()
                                and bool(policy_units.intersection(r['unit_id'] for r in coverage_rows)))
                if basis_required or 'paragraph_basis' in step:
                    if not basis_required:
                        issues=[{'reason':'basis_requires_current_qualified_policy_fact_draft'}]
                    else:
                        paragraph_basis,issues=_validate_policy_paragraph_basis(raw_drafts[sid],coverage_rows)
                    if issues:
                        return {'ok':False,'error':'policy_paragraph_basis_invalid','step_id':sid,
                                'paragraph_repair':{'issues':issues,'available_paragraph_ids':[
                                    p['id'] for p in raw_drafts.get(sid,{}).get('finding_paragraphs',[])],
                                    'hint':'只修指出的本步本次段落；evidence引用本步合法explained编号，unknown缺口须在该段原文中，context标用途。整批未保存，不自动删段/选据/补答案，不判语义。'}}
                updates[sid] = {k: step[k] for k in ('id', 'question', 'status', 'finding', 'evidence_refs') if k in step}
                if paragraph_basis:updates[sid]['paragraph_basis']=paragraph_basis
                if scalar_proof:updates[sid]['_scalar_proof']=scalar_proof
                if basis_required and (self.policy_quote_contract or 'source_quotes' in step):
                    quotes,issues=_validate_policy_source_quotes(raw_drafts[sid],paragraph_basis,self.evidence,refs,
                        coverage_rows=coverage_rows,require_primary=self.policy_quote_contract)
                    if issues:
                        from .source_coverage import _bounded_metadata
                        repair=_bounded_metadata({'hint':'source_scope.primary_body_paths明确选择已读主依据（已选body_paths的子集），补充独立范围用空数组。主短范围完整坐标不超过300字时，全部稳定编号须explained、关联同稿并逐字引用；先答所问，再单列同节并列规定。长范围/参数不自动全文；宿主不判断语义。正文开头按source_quotes顺序从完整原句首字符写起，政策原句：标签可省。原句自带的编号、空白原样保留；新增出处放在通俗解释区，不放引文前或句间。同段只首句可带标签，句间只能空白，整个引文区最多300字；再空行通俗解释：写解释和出处。source_quotes只引用paragraph_id/unit_id，不能只填编号不写原句。不删原句空白/否定/条件、不夹入新判断、不仅贴原句；失败整批未保存，解释仍须核对。'}, {'issues':issues})
                        return {'ok':False,'error':'policy_source_quote_invalid','step_id':sid,
                                'quote_repair':repair}
                    updates[sid]['source_quotes']=quotes
                elif 'source_quotes' in step:
                    if step.get('source_quotes') != []:
                        return {'ok':False,'error':'policy_source_quote_invalid','step_id':sid,
                            'quote_repair':{'issues':[{'reason':'quotes_require_current_qualified_policy_fact_draft'}]}}
                    updates[sid].pop('source_quotes',None)
                if coverage_rows:updates[sid]['source_coverage']=coverage_rows
                if literal_meta:updates[sid]['source_presentation']={k:v for k,v in literal_meta.items() if k!='_values'}
                if step.get('source_scope') is not None:updates[sid]['source_scope']=copy.deepcopy(step['source_scope'])
                updates[sid]['kind'] = kind
                updates[sid].update(contract)
                if artifact_ids:updates[sid]['artifact_ids']=artifact_ids
                if 'blocked_reason' in step:
                    updates[sid]['blocked_reason'] = step['blocked_reason']
            if len(set(self.steps)|set(updates))>20:return {'ok':False,'error':'too_many_steps'}
            updated_targets={(key,step[key]) for step in updates.values() for key in ('request_id','objective_id') if step.get(key)}
            candidate = {sid:step for sid,step in self.steps.items() if not (step.get('_host_seeded') and any((key,step.get(key)) in updated_targets for key in ('request_id','objective_id')) and sid not in updates)}
            candidate.update(updates)
            for sid,step in updates.items():
                if 'blocked_reason' in step and not self._render_blocker_verified(step,candidate):
                    return {'ok':False,'error':'unverified_render_blocker','step_id':sid}
            final=canonical_args.get('final_response')
            if isinstance(final,dict) and any(s.get('paragraph_basis') for s in updates.values()):
                sections=final.get('sections',[])
                if (final.get('introduction') or final.get('conclusion')
                        or any(not isinstance(sections,list) or len(matches := [
                            section for section in sections if isinstance(section,dict)
                            and section.get('step_id')==sid]) != 1
                            or matches[0].get('text') != step.get('finding')
                            for sid,step in updates.items() if step.get('paragraph_basis'))):
                    return {'ok':False,'error':'policy_paragraph_response_changed',
                            'hint':'最终回复须原样引用已关联的本步完整同稿，不另写引言、结尾或追加正文；整批未保存，不自动删改。'}
            for sid, step in updates.items():
                gaps = self._delivery_gaps(step, candidate)
                if gaps:
                    result = {'ok': False, 'error': 'office_delivery_not_ready', 'step_id': sid, 'gaps': gaps}
                    repair=calculation_repair(step,candidate,self.evidence)
                    if repair:
                        result.update(calculation_repair=repair,hint=repair['hint'])
                    if not step.get('artifact_ids') and any(
                            not self._delivery_gaps({**step, 'artifact_ids':[artifact['id']]}, candidate)
                            for artifact in self.office.artifacts):
                        result['hint'] = '本次整批未保存，补全该步骤对已生成最新文件的引用后再提交，不需重复生成。'
                    return result
            self.steps=candidate
            response={'ok':True,'steps':[{k:v for k,v in row.items() if k!='_scalar_proof'} for row in self.steps.values()], 'final_delivery':self.delivery_contract(),
                    'turn_disposition':'ready_to_answer' if not self.validate('') and callable(getattr(self.office,'quality_gaps',None)) and not self.office.quality_gaps() else 'continue_execution'}
            if draft_ids:
                if isinstance(canonical_args.get('final_response'),dict):
                    response['final_response']=canonical_args['final_response']
                # Raw expanded wording is kept for audit/final validation. A
                # continued model request shares identical complete values.
                from .model_projection import ProjectedToolResult,compact_trusted_result,model_value,_has_marker
                if _has_marker(response):return response
                view={'_dsh_model_view':{'schema_version':2,'representation':'exact_json_pointer_references'},**response}
                projected=compact_trusted_result(ProjectedToolResult(response,view))
                return projected if len(json.dumps(model_value(projected),ensure_ascii=False))<len(json.dumps(response,ensure_ascii=False)) else response
            return response
        if name=='read_memory':
            from .native_memory_recall import read_native_memory
            result = read_native_memory(app, account, self.cid, args, self.cancel, budget=self.native_memory_budget)
            if result.get('ok') is True and isinstance(result.get('state_ref'), str):
                query = str(args.get('query') or '').strip()
                if query in self.native_memory_reads and self.native_memory_reads[query] != result['state_ref']:
                    # Both versions remain in SDK tool history: invalidation is sticky.
                    self.native_memory_reads[query] = None
                else:
                    self.native_memory_reads.setdefault(query, result['state_ref'])
            return result
        if name=='find_business_tools':
            gate = self.intent_gate
            extra = {}
            if gate is None or not gate.selection_enabled:
                extra.update(directory_scope='business_assets_only',
                    hint='此目录仅查业务资产，不检查或补入具名工具。若本轮工具定义含所需方法（如create_office），沿其参数和目标登记要求调用；目录零命中不代表该方法不可用。')
                if 'method_names' in args or 'target_id' in args:
                    return {'ok':False,'error':'tool_selection_not_supported',**extra}
            if gate is not None and gate.selection_enabled:
                names = args.get('method_names')
                target_id = args.get('target_id')
                if names is not None:
                    targets = {**gate.requests, **gate.objectives}
                    target = targets.get(target_id) if isinstance(target_id,str) else None
                    live = {t['function']['name'] for t in app._dialogue_tools_for(account,self.cid)}
                    if (not isinstance(names,list) or not names or len(names)>16 or not target
                            or target.get('status') == 'cancelled' or gate.pending
                            or any(not isinstance(n,str) or n not in gate.available_tools or n not in live for n in names)):
                        return {'ok':False,'error':'tool_selection_method_unavailable'}
                    gate.selected_tools.setdefault(target_id,set()).update(names)
                    extra['selected_methods'] = names
                query = str(args.get('query') or '').strip().casefold()
                live = {t['function']['name'] for t in app._dialogue_tools_for(account,self.cid)}
                from .dialogue_tool_selection import discovery_score
                cards = [card for card in gate.tool_catalog if card['method_id'] in live and
                         discovery_score(query,card['method_id'],card['description'])>0]
                cards.sort(key=lambda card:-discovery_score(query,card['method_id'],card['description']))
                start=max(0,int(args.get('offset',0)))
                extra.update(methods=cards[start:start+30],method_total=len(cards),
                             method_next_offset=start+30 if start+30<len(cards) else None)
            query=str(args.get('query') or '').strip().casefold();items=[]
            from .dialogue_tool_selection import discovery_score
            for row in app._chat_assets(account):
                if discovery_score(query,row['name'])>0:
                    items.append({'type':row['asset_type'],'id':row['asset_id'],'name':row['name']})
            start=max(0,int(args.get('offset',0)))
            return {'ok':True,'items':items[start:start+30],'total':len(items),'next_offset':start+30 if start+30<len(items) else None,**extra}
        if name=='use_resource':
            rid=str(args.get('resource_id') or '')
            selected=next((r for r in app._chat_assets(account) if r['asset_type']=='resource' and r['asset_id']==rid),None)
            asset=selected['asset'] if selected else None
            if not asset:return _unavailable_asset_feedback(app, account, 'resource', rid)
            active=app.resource_store.active_spec(rid)
            if not active:return {'ok':False,'error':'resource_unavailable'}
            spec=active[1];q=str(args.get('question') or '').strip()
            if not q:return {'ok':False,'error':'question_required'}
            return {**app.hosting_call(spec.plugin,'query',{'question':q,'query':q},app.principal_from(selected['account']),spec.config),'source':spec.plugin}
        if name=='use_capability':
            cid=str(args.get('capability_id') or '')
            selected=next((r for r in app._chat_assets(account) if r['asset_type']=='capability' and r['asset_id']==cid),None)
            asset=selected['asset'] if selected else None
            if not asset:return _unavailable_asset_feedback(app, account, 'capability', cid)
            active=app.store.active_spec(cid)
            if not active:return {'ok':False,'error':'capability_unavailable'}
            q=str(args.get('question') or '').strip();ids=args.get('file_ids') or []
            if not q:return {'ok':False,'error':'question_required'}
            if (not isinstance(ids,list) or len(ids)>10
                    or any(not isinstance(fid,str) or not fid or len(fid)>128 for fid in ids)):
                return {'ok':False,'error':'invalid_file_ids'}
            from .attachments import OwnedAttachmentReader
            reader=OwnedAttachmentReader(app.principal_from(account),cancel_event=self.cancel)
            records=[reader.get(fid) for fid in ids]
            if any(record is None for record in records):return {'ok':False,'error':'attachment_unreadable'}
            block,attachments=app._resolve_file_ids(ids,None,account['tenant_id'],
                principal=reader.principal,file_access=reader.service,cancel_event=self.cancel)
            reader.verify_all()
            if any(a.get('error') for a in attachments):return {'ok':False,'error':'attachment_unreadable'}
            _,missing=app.gate_inputs(list(active[1].inputs or []),q,block,[r['name'] for r in records],[])
            if missing:return {'ok':True,'needs_input':True,'question':'还需要提供：'+'、'.join(missing),'options':[]}
            record=app.hosting_call_capability(cid,{'query':q+app._attach_suffix(block)},app.principal_from(selected['account']),account['tenant_id'],cancel_event=self.cancel)
            reader.verify_all()
            output=record.output
            return {'ok':True,'run_id':record.id,'capability_id':cid,'output':output}
        return {'ok':False,'error':'unknown_tool'}

    def delivery_contract(self):
        self.sync_requests()
        steps = [s for s in self.steps.values() if s.get('status') != 'cancelled' and not s.get('artifact_ids')
                 and (s.get('objective_id') or (s.get('status') == 'done' and s.get('action') == 'read'))]
        if not steps:
            return None
        paragraph_format = ('最终回复只返回JSON：{"sections":[{"step_id":"上述ID", "text":"原样使用该步骤已保存的完整同稿finding"}]}。'
                            '已关联步骤恰有一个section，原样复用已保存完整同稿，不能改写或追加正文，不另写引言或结尾；'
                            '可直接使用成功回执的final_response。未完成/blocked目标仍须明确已核查范围、依据与缺口，不得称完成。宿主展示正文，不展示JSON。')
        return {'required_sections': [{'step_id':s['id'], 'question':s['question'], 'status':s['status'], 'finding':s.get('finding',''), 'evidence_refs':s.get('evidence_refs',[]), **({'source_coverage':s['source_coverage']} if s.get('source_coverage') else {})} for s in steps],
                'response_policy': (self.intent_gate.response_policy if self.intent_gate else RESPONSE_POLICY) + CONCLUSION_BOUNDARY,
                'format': paragraph_format if any(s.get('paragraph_basis') for s in steps) else '最终回复只返回JSON：{"introduction":"可省，先给结论", "sections":[{"step_id":"上述ID", "text":"直接交给用户的完整正文，含结论、依据和必要例外，可用Markdown"}], "conclusion":"可省，限制或下一步"}。每个目标对应实质正文，不能用完成回执、covered=true或建议代替；未完成/blocked目标也须交付已核查范围、依据与明确缺口，不得称完成。宿主展示正文，不展示JSON。'}

    @staticmethod
    def _receipt_only(text):
        # Reject only an entirely status-only section; no length or semantic proxy.
        text = re.sub(r'(?m)^\s*(?:[-+*]\s+|\d+[.)]\s+)', '', text.strip())
        text = re.sub(r'\*\*([^*]+)\*\*|__([^_]+)__', lambda m: m.group(1) or m.group(2), text)
        clauses = [v.strip() for v in re.split(r'[，,。.!！?？；;\n]+', text) if v.strip()]
        receipt = r'(?:已(?:经)?完成(?:本轮|该项|本次)?(?:查询|核查|分析|总结|检索|整理|处理|任务)?|(?:查询|核查|分析|总结|检索|整理)(?:结果)?已(?:完成|整理)|(?:详情|内容|结果)?(?:请)?(?:详见|见|参见)上文|(?:请)?(?:稍后|后续)(?:再)?继续)'
        return bool(clauses) and all(re.fullmatch(receipt, v) for v in clauses)

    def finish_response(self, answer):
        contract = self.delivery_contract()
        output, delivery_gaps = answer, []
        if any(not self._source_authority_current(self.evidence[r]) for step in self.steps.values()
               if step.get('status')=='done' for r in step.get('evidence_refs',[]) if r in self.evidence):
            delivery_gaps.append('来源资源授权或绑定已改变，旧回执不能交付为完整核实。')
        if contract:
            try:
                raw = answer.strip()
                if raw.startswith('```') and raw.endswith('```'):
                    raw = raw.split('\n', 1)[1].rsplit('```', 1)[0]
                body = json.loads(raw)
                sections = body.get('sections')
                required = {s['step_id'] for s in contract['required_sections']}
                if not isinstance(sections, list): raise ValueError('sections')
                supplied = [s.get('step_id') for s in sections if isinstance(s, dict)]
                if len(supplied) != len(sections) or len(supplied) != len(set(supplied)) or set(supplied) != required:
                    raise ValueError('coverage')
                if any(not isinstance(s.get('text'), str) or not s['text'].strip() for s in sections):
                    raise ValueError('text')
                if any(self._receipt_only(s['text']) for s in sections):
                    delivery_gaps.append('目标正文只有完成回执，缺少实质回答；用已核查内容说明结论、相关条件和缺口，不补造事实。')
                for section in sections:
                    step=self.steps[section['step_id']]
                    basis=step.get('paragraph_basis')
                    if basis and (section['text']!=step.get('finding')
                            or basis['draft_sha256']!=hashlib.sha256(step.get('finding','').encode()).hexdigest()
                            or body.get('introduction') or body.get('conclusion')):
                        delivery_gaps.append('政策解释段落与已关联同稿不同；原样引用本步完整稿，不另加未关联正文，仍须核解释语义。')
                    proof=self.steps[section['step_id']].get('_scalar_proof')
                    if proof:
                        from .answer_arithmetic import _equations
                        actual={(re.sub(r'\s+','',left),right) for _,left,right in _equations(section['text'])}
                        verified={(re.sub(r'\s+','',row['expression']),row['reported']) for row in proof['equations']}
                        if actual!=verified:
                            delivery_gaps.append('标量计算正文须保留已核算的逐例算式与派生比例，不省略或改写数值；复用已提交finding。')
                    for row in self.steps[section['step_id']].get('source_coverage',[]):
                        if row['status']=='explained' and row['explanation'] not in section['text']:
                            delivery_gaps.append('原句覆盖解释未进入本目标正文：'+row['unit_id']+'；保留已提交的必要条件解释，不补造事实。')
                rendered=[];literal_invalid=False
                for section in sections:
                    step=self.steps[section['step_id']]
                    text=section['text']
                    if step.get('source_presentation'):
                        from .source_presentation import select_literal_sources,render_literal_sources
                        error,selected=select_literal_sources(self.evidence,step.get('evidence_refs',[]),step.get('source_scope'),authorizer=self._source_authority_current)
                        if error:
                            literal_invalid=True
                            delivery_gaps.append('采用依据无法完整呈现：'+error)
                            text='模型解释未核准；来源权限、版本或送达发生变化，原文未交付。'
                        else:text='模型解释未核准\n\n'+text+'\n\n'+render_literal_sources(selected)
                    rendered.append(text if step.get('source_presentation') and error else text+self.source_note(step))
                parts=[body.get('introduction',''),*rendered,body.get('conclusion','')]

                if any(not isinstance(part, str) for part in parts): raise ValueError('body')
                output = ('模型解释未核准；来源权限、版本或送达发生变化，本轮解释与依据未交付。' if literal_invalid
                          else '\n\n'.join(part.strip() for part in parts if part.strip()))
                if self.source_presentation=='literal' and len(output)>64000:
                    delivery_gaps.append('采用依据及解释超过完整呈现额度，不截断冒完整。')
                    output='模型解释未核准；所选依据超过本轮完整呈现额度，未交付完整依据。'
            except (ValueError, TypeError, AttributeError):
                required_ids = ', '.join(section['step_id'] for section in contract['required_sections'])
                delivery_gaps.append('最终回复格式或目标正文缺漏：sections须完整包含这些step_id各一次：'
                                     + required_ids + '；每项text须为非空实质正文。' + contract['format'])
                if answer.strip().startswith(('{','```')):
                    output = '本轮分析正文尚未完整交付，已完成的步骤可展开查看。'
        if self.source_presentation=='literal' and not output.startswith('模型解释未核准'):
            output='模型解释未核准（含开头、正文和结尾）；完整原文呈现不等于解释正确，需核对后使用。\n\n'+output
            if len(output)>64000:
                delivery_gaps.append('采用依据及解释超过完整呈现额度，不截断冒完整。')
                output='模型解释未核准；所选依据超过本轮完整呈现额度，未交付完整依据。'
        from .source_coverage import reference_gaps
        if any(reference_gaps(self.evidence,s.get('evidence_refs',[]),s.get('source_scope'),authorizer=self._source_authority_current)
               for s in self.steps.values() if s.get('status')=='done' and s.get('kind')=='fact'):
            delivery_gaps.append('采用条款引用的附件仍有未读或版本缺口，不能交付为完整核实。')
        real_gaps = self.validate(output) + self.office.quality_gaps()
        gaps = real_gaps + delivery_gaps
        repairable = self.validate(output, repairable_only=True) + self.office.quality_gaps(repairable_only=True) + delivery_gaps
        self.real_gaps = real_gaps
        self.gaps = gaps
        return {'output':output, 'gaps':gaps, 'repairable':repairable, 'real_gaps':real_gaps,
                'delivery_valid':not delivery_gaps, **({'interpretation_verified':False,'source_presentation':'literal'} if self.source_presentation=='literal' else {})}

    def validate(self,answer, *, repairable_only=False):
        self.sync_requests()
        # File structure cannot prove a writing task's content is complete.
        # Explicit pending/blocked steps remain repairable even without rendering.
        gaps=[s['question']+'：'+s['status'] for s in self.steps.values()
              if s['status'] not in ('done', 'cancelled')
              and not (repairable_only and (self._render_blocker_verified(s) or self._reported_operation_progress(s)))]
        if not self.intent_gate and self.requests and self.office_started and not any(s.get('action') for s in self.steps.values()):
            gaps.append('文件目标尚未登记：先update_analysis引用本轮原话，明确read/create/edit及实际交付约束')
        if self.intent_gate:
            if self.intent_gate.pending:
                gaps.append('当前新增要求尚未可靠理解')
            for rid, request in self.intent_gate.requests.items():
                if request['status']=='cancelled': continue
                linked=[s for s in self.steps.values() if s.get('request_id')==rid]
                if not linked or not any((s['status']=='done' or (repairable_only and self._render_blocker_verified(s))) and s.get('action')==request['action'] and s.get('_intent_revision')==request['revision'] for s in linked):
                    gaps.append(request['requirement']+'：对应用户目标尚未完成')
        if self.intent_gate:
            for oid, objective in self.intent_gate.objectives.items():
                if objective['status']=='cancelled':continue
                linked=[s for s in self.steps.values() if s.get('objective_id')==oid]
                if not any((s['status']=='done' or repairable_only and self._reported_operation_progress(s)) and s.get('kind')==objective['kind'] and s.get('_intent_revision')==objective['revision'] for s in linked):
                    gaps.append((objective.get('focus_quote') or objective['requirement'])+'：对应用户目标尚未完成')
        replaced={a.get('parent_id') for a in self.office.artifacts}
        for step in self.steps.values():
            proof=step.get('_scalar_proof')
            if proof and step['status']=='done':
                try:
                    target=self.intent_gate.objectives[proof['objective_id']]
                    import hashlib
                    current=self.intent_gate.user_sources[target['scalar_source_ref']]
                    if target.get('calculation_scope')!='scalar' or target['revision']!=proof['objective_revision'] or hashlib.sha256(current.encode()).hexdigest()!=proof['input_hash']:
                        raise ValueError('scalar_target_changed')
                    for source in proof['sources']:
                        if self.office.source_version(source['file_id'])['content_hash']!=source['content_hash']:
                            raise ValueError('scalar_rule_changed')
                except (ValueError,OSError,KeyError,TypeError,AttributeError):
                    gaps.append('标量计算题面、规则授权或版本已改变，旧验算记录不能直接交付。')
            gaps.extend(step['question']+'：'+gap for gap in self._delivery_gaps(step, repairable_only=repairable_only))
            ids=step.get('artifact_ids',[])
            if step['status']=='done' and ids and (any(fid in replaced for fid in ids) or self.office.quality_gaps(ids, repairable_only=repairable_only)):
                gaps.append(step['question']+'：最新成果未满足交付检查')
        if re.search(r'已(?:经)?(?:完整)?(?:读取|读完|阅读)(?:了)?(?:全文|全部|所有)|已全文核对',answer):
            for entry in self.manifest:
                if not self.office.reads.get(entry['file_id'],{}).get('complete'):
                    gaps.append(entry['name']+'缺少全文读取覆盖，不能声称已读全文')
        if not repairable_only: self.gaps=gaps
        return gaps
