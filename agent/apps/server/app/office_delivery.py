"""Office delivery verification over actual artifacts and governed calculation evidence."""


def calculation_refs(evidence, refs=None):
    selected=evidence if refs is None else refs
    result=set()
    for ref in selected:
        entry=evidence.get(ref)
        if not isinstance(entry,dict) or entry.get('source_invalidated') is True:
            continue
        qualification=entry.get('qualification')
        qualification=qualification if isinstance(qualification,dict) else {}
        data_ref=entry.get('data_ref')
        if (entry.get('tool')=='analyze_sheet' or qualification.get('read_role')=='calculation') and isinstance(data_ref,str) and data_ref:
            result.add(data_ref)
    return result


def calculation_repair(step, steps, evidence):
    invalid=[sid for sid in step.get('calculation_ids',[])
        if steps.get(sid,{}).get('kind')!='calculation' or steps.get(sid,{}).get('status')!='done']
    if not invalid:return None
    candidates=[{'step_id':sid,'status':row.get('status')} for sid,row in steps.items()
        if row.get('kind')=='calculation']
    sources=[{'evidence_ref':ref,'data_ref':entry['data_ref']} for ref,entry in evidence.items()
        if calculation_refs(evidence,[ref])]
    return {'invalid_step_ids':invalid[:8],'available_steps':candidates[:8],
        'available_evidence':sources[:8],
        'hint':'calculation_ids填写已完成kind=calculation步骤的id，不是data_ref或evidence_ref。计算步骤用finding说明真实结果并引用成功计算的evidence_refs；写作步骤再引用该计算步骤id。可以同批提交两步，顺序不限。本次整批未保存，无需重复analyze_sheet或生成文件；不得删除原计算要求来绕过核验。'}


def delivery_gaps(step, *, office, intent_gate, evidence, steps, repairable_only=False):
    if step['status'] != 'done' or step.get('action') not in ('create', 'edit'):
        return []
    if step['action']=='edit' and (not step.get('source_file_id') or not step.get('_source_hash')):
        return ['最终修改目标的原文件尚未可靠定位']
    artifacts = {a['id']: a for a in office.artifacts}
    ids = step.get('artifact_ids', [])
    if not ids:
        return ['该步骤未引用实际成果artifact_ids；检查证据evidence_refs不能替代成果引用']
    if any(fid not in artifacts for fid in ids):
        return ['该步骤引用的成果不存在；须引用本轮真实成果artifact_ids']
    replaced = {a.get('parent_id') for a in artifacts.values()}
    gaps = []
    for fid in ids:
        artifact = artifacts[fid]
        if intent_gate:
            target=intent_gate.requests.get(step.get('request_id'),{})
            required=set(target.get('required_statistics',{}))
            bindings=artifact.get('statistics_bindings',{})
            computed=calculation_refs(evidence)
            if required-set(bindings):
                gaps.append('必需统计指标尚未绑定进入实际成果')
            for key in required.intersection(bindings):
                ref=bindings[key].get('data_ref')
                if ref not in computed or not office.source_status(ref)['complete']:
                    gaps.append('成果统计指标缺少本轮有效全量计算：'+key)
            if artifact.get('intent_request_id')!=target.get('id') or artifact.get('intent_revision')!=target.get('revision'):
                gaps.append('实际成果未对应当前版本的用户目标')
        if fid in replaced or artifact.get('format') != step['format']:
            gaps.append('交付须为本轮对应格式的最新版本')
        if step['action'] == 'edit':
            parent = artifact.get('parent_id')
            visited = set()
            while parent in artifacts and parent not in visited and parent != step['source_file_id']:
                visited.add(parent)
                parent = artifacts[parent].get('parent_id')
            if parent != step['source_file_id'] or artifact.get('content_hash') == step['_source_hash']:
                gaps.append('未完成指定原文件的实际修改')
            try:
                version = office.source_version(step['source_file_id'])
                if version['content_hash'] != step['_source_hash']:
                    gaps.append('原文件版本已变化，须重新核实修改目标')
            except (ValueError, OSError):
                gaps.append('原文件已不可用')
    gaps.extend(office.quality_gaps(ids, repairable_only=repairable_only))
    refs = set()
    for sid in step.get('calculation_ids', []):
        calculation = steps.get(sid, {})
        named=calculation.get('evidence_refs', [])
        computed=calculation_refs(evidence,named)
        if (calculation.get('kind')!='calculation' or calculation.get('status')!='done'
                or any(not isinstance(evidence.get(r),dict) or evidence[r].get('source_invalidated') is True for r in named)
                or not computed
                or any(not office.source_status(ref)['complete'] for ref in computed)):
            gaps.append('交付采用的计算尚无成功全量计算结果：' + sid)
        refs.update(computed)
    consumed = set()
    for fid in ids:
        artifact = artifacts[fid]
        consumed.update(artifact.get('consumed_data_refs', []))
    if refs - consumed:
        gaps.append('已声明采用的计算结果尚未通过data_ref/statistics绑定进入实际新成果')
    return gaps

