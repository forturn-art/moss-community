"""Bounded sentence coordinates for received evidence, never semantic adjudication."""
import hashlib
import json
import re


def _source_fields(item, index, container_path=""):
    """Only public evidence fields, never arbitrary metadata text or partial values."""
    base=container_path+'/items/'+str(index)
    fields=[]
    chunks=item.get('evidence')
    if not isinstance(chunks,list):
        chunks=[item]
        prefixes=[base]
    else:prefixes=[base+'/evidence/'+str(j) for j in range(len(chunks))]
    for chunk,path in zip(chunks,prefixes):
        if not isinstance(chunk,dict):continue
        for key in ('body','quote'):
            value=chunk.get(key)
            if isinstance(value,str) and value.strip():fields.append((path+'/'+key,value,chunk))
    text=item.get('text')
    if isinstance(text,str) and text.strip():fields.append((base+'/text',text,item))
    parameters=item.get('platform_parameters')
    if isinstance(parameters,(list,dict)) and parameters:
        fields.append((base+'/platform_parameters',parameters,item))
    return fields


def _field_text(value):
    if isinstance(value,str):return value
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def _field_spans(value, text):
    if isinstance(value,str):
        return [(m.start(),m.end()) for m in re.finditer(r'.+?(?:[。！？][”’」』]?|\n|$)',text,re.S) if m.group().strip()]
    rows=value if isinstance(value,list) else [{k:value[k]} for k in sorted(value)]
    cursor=1;spans=[]
    for row in rows:
        # Object members retain their key and value; coordinates use canonical JSON.
        piece=_field_text(row) if isinstance(value,list) else _field_text(row)[1:-1]
        spans.append((cursor,cursor+len(piece)));cursor+=len(piece)+1
    return spans


def _source_documents(item, fallback_doc, version, chunk):
    """Bind actual declared source revisions; result/item IDs are not revisions."""
    if isinstance(version,dict):
        identity={k:v for k,v in version.items() if k not in ('date_source','conflicting_doc_ids')}
        encoded=_field_text(identity)
        valid=bool(identity) and len(encoded)<=4000
        return ({str(fallback_doc):hashlib.sha256(encoded.encode()).hexdigest()} if fallback_doc and valid else {}),identity,valid
    sources=item.get('source_documents')
    if sources is None:return {},None,True
    if not isinstance(sources,list) or not 1<=len(sources)<=32:return {},None,False
    key=chunk.get('source_key')
    if key is not None:
        sources=[v for v in sources if isinstance(v,dict) and v.get('source_key')==key]
        if len(sources)!=1:return {},None,False
    docs={};identities=[]
    for source in sources:
        if not isinstance(source,dict):return {},None,False
        sid,revision,sha=(source.get(k) for k in ('source_id','source_revision','sha256'))
        if (not isinstance(sid,str) or not sid or type(revision) is not int or revision<0
                or not isinstance(sha,str) or not re.fullmatch(r'[a-f0-9]{64}',sha)):
            return {},None,False
        identity={'source_id':sid,'source_revision':revision,'sha256':sha}
        digest=hashlib.sha256(_field_text(identity).encode()).hexdigest()
        if sid in docs and docs[sid]!=digest:return {},None,False
        docs[sid]=digest;identities.append(identity)
    return docs,{'source_documents':identities},True


def capture_units(value, ref, *, container_path=""):
    """Keep finite field coordinates internally; bound public/selected units separately."""
    units,documents,body_hashes,unit_hashes=[],{},{},{}
    body_complete,body_documents,body_offsets,body_versions,references,groups={},{},{},{},{},{}
    if container_path not in ('','/result'):raise ValueError('source_container_invalid')
    container=value.get('result',{}) if container_path else value
    complete=True;meta=container.get('meta') or {};items=container.get('items') or []
    for i,item in enumerate(items):
        if not isinstance(item,dict):continue
        fields=_source_fields(item,i,container_path)
        paths=[p for p,_,_ in fields]
        if any(p.endswith('/platform_parameters') for p in paths):
            for path in paths:groups[path]=paths
        doc=item.get('doc_id') or meta.get('doc_id') or item.get('id')
        version=item.get('source_version',meta.get('source_version'))
        for path,body,chunk in fields:
            try:docs,identity,valid_version=_source_documents(item,doc,version,chunk)
            except (TypeError,ValueError,RecursionError):docs,identity,valid_version={},None,False
            body_complete[path]=valid_version;body_documents[path]=docs
            for source,digest in docs.items():
                if source in documents and documents[source]!=digest:complete=False
                documents[source]=digest
            if identity is not None:body_versions[path]=identity
            if path.endswith('/body'):
                offset=chunk.get('read_offset')
                if not isinstance(item.get('evidence'),list):
                    start,count,total=(meta.get(k) for k in ('offset','returned_chunks','total_chunks'))
                    if (all(type(v) is int for v in (start,count,total)) and start>=0
                            and count==len(items) and 0<=start+count<=total):offset=start+i
                    elif 'offset' in meta:offset=None
                if type(offset) is int and offset>=0:body_offsets[path]=offset
                if 'referenced_sections' in chunk:
                    sections=chunk['referenced_sections']
                    references[path]=sections if isinstance(sections,list) and len(sections)<=8 else [None]
            try:
                text=_field_text(body);spans=_field_spans(body,text)
            except (TypeError,ValueError,RecursionError):
                complete=False;body_complete[path]=False;continue
            # Unselected neighbours cannot consume a later field's capture allowance.
            oversized_key=isinstance(body,dict) and any(len(json.dumps({'member_key':key},ensure_ascii=False))>4000 for key in body)
            if len(text)>10000 or len(spans)>128 or not valid_version or oversized_key:
                complete=False;body_complete[path]=False;continue
            body_hashes[path]=hashlib.sha256(text.encode()).hexdigest()
            member_keys=sorted(body) if isinstance(body,dict) else []
            for index,(left,right) in enumerate(spans):
                unit={'id':ref+'/s'+str(len(units)),'path':path}
                if isinstance(body,str):
                    unit.update(start=left,end=right)
                    unit_hashes[unit['id']]=hashlib.sha256(text[left:right].encode()).hexdigest()
                elif isinstance(body,list):unit.update(format='json_row',row_index=index)
                else:unit.update(format='json_member',member_key=member_keys[index])
                units.append(unit)
    if len(units)>128:complete=False
    return {'units':units,'scope_complete':complete,'body_complete':body_complete,'_container_path':container_path,
            '_body_documents':body_documents,'_body_offsets':body_offsets,
            '_body_versions':body_versions,'_references':references,'_field_groups':groups,
            '_unit_hashes':unit_hashes},documents,body_hashes


def public_source_coverage(scope):
    """Reserve directory and coordinate space; exact reads recover omitted details."""
    fields=[{'path':p,'complete':complete,'required_paths':scope.get('_field_groups',{}).get(p,[p])}
            for p,complete in scope.get('body_complete',{}).items()]
    result={'scope_complete':scope.get('scope_complete',False),'source_fields':[],
            'body_complete':{},'units':[],'omitted':{'source_fields':len(fields),'units':len(scope.get('units',[]))},
            'metadata_complete':False}
    if scope.get('_container_path'):result['container_path']=scope['_container_path']
    for row in fields:
        result['source_fields'].append(row);result['body_complete'][row['path']]=row['complete']
        if len(json.dumps(result,ensure_ascii=False))>4000:
            result['source_fields'].pop();result['body_complete'].pop(row['path']);break
        result['omitted']['source_fields']-=1
    for unit in scope.get('units',[])[:128]:
        result['units'].append(unit)
        if len(json.dumps(result,ensure_ascii=False))>6000:result['units'].pop();break
        result['omitted']['units']-=1
    result['metadata_complete']=not any(result['omitted'].values())
    return result


def _provider_key(entry):
    proof=entry.get('qualification') or {}
    return proof.get('resource_binding')


def _body_delivered(entry,path):
    scope=entry.get('source_coverage') or {}
    delivery=entry.get('model_delivery') or {}
    sha=entry.get('coverage_body_hashes',{}).get(path)
    return (scope.get('_projection_valid') is not False and scope.get('body_complete',{}).get(path) is True
            and bool(sha) and (delivery.get('complete') is True or delivery.get('body_sha256',{}).get(path)==sha))


def reference_gaps(evidence,refs,source_scope=None,*,authorizer=None):
    """Only selected direct references; ordinals require exact delivered bodies."""
    selected={row['evidence_ref']:row['body_paths'] for row in (source_scope or [])}
    latest,read={},{}
    for entry in evidence.values():
        scope=entry.get('source_coverage') or {};provider=_provider_key(entry)
        if not provider or scope.get('_projection_valid') is False or not callable(authorizer) or not authorizer(entry):continue
        for path,docs in scope.get('_body_documents',{}).items():
            for doc,version in docs.items():
                latest[(provider,doc)]=version
                offset=scope.get('_body_offsets',{}).get(path)
                if type(offset) is int and _body_delivered(entry,path):
                    read.setdefault((provider,doc,version),set()).add(offset)
    gaps=[];seen=set()
    for ref in dict.fromkeys(refs):
        entry=evidence[ref];scope=entry.get('source_coverage') or {};provider=_provider_key(entry)
        paths=selected.get(ref,[]) if source_scope is not None else scope.get('body_complete',{})
        for path in paths:
            docs=scope.get('_body_documents',{}).get(path,{})
            for section in scope.get('_references',{}).get(path,[]):
                base={'evidence_ref':ref,'body_path':path}
                if isinstance(section,dict) and isinstance(section.get('label'),str):base['label']=section['label'][:100]
                if len(docs)!=1 or not provider or not callable(authorizer) or not authorizer(entry):
                    gaps.append({**base,'reason':'reference_source_identity_unverified'});continue
                doc,version=next(iter(docs.items()))
                raw_version=scope.get('_body_versions',{}).get(path)
                base.update(doc_id=doc,source_version=raw_version)
                if latest.get((provider,doc))!=version:
                    gaps.append({**base,'reason':'reference_source_version_changed'});continue
                if not isinstance(section,dict) or section.get('status')!='located':
                    gaps.append({**base,'reason':'reference_not_located'});continue
                start,end=section.get('read_offset'),section.get('end_offset')
                if type(start) is not int or type(end) is not int or not 0<=start<end:
                    gaps.append({**base,'reason':'reference_range_invalid'});continue
                identity=(provider,doc,version,start,end)
                if identity in seen:continue
                seen.add(identity)
                cursor=start
                for offset in sorted(v for v in read.get((provider,doc,version),()) if start<=v<end):
                    if offset>cursor:gaps.append({**base,'read_offset':cursor,'end_offset':offset})
                    cursor=offset+1
                if cursor<end:gaps.append({**base,'read_offset':cursor,'end_offset':end})
    return gaps


def _row_explanation(row, finding):
    """Resolve only an explicitly selected range of this exact finding."""
    if set(row)=={'unit_id','status','explanation'}:
        return row['explanation']
    if set(row)!={'unit_id','status','finding_span'} or row['status']!='explained':return None
    span=row['finding_span']
    if not isinstance(span,dict) or set(span)!={'sha256','start','end'}:return None
    start,end=span['start'],span['end']
    if (not isinstance(finding,str) or type(start) is not int or type(end) is not int
            or not 0<=start<end<=len(finding) or end-start>500
            or span['sha256']!=hashlib.sha256(finding.encode()).hexdigest()):return None
    return finding[start:end]


def _finding_fragments(finding):
    """Pack adjacent natural sentences into bounded exact ranges, without mapping."""
    ranges,has_more=[],False
    matches=list(re.finditer(r'[^。；\n]+(?:[。；][”’"）)\]】]*)?',finding))
    for match in matches:
        text=match.group()
        if not any(character.isalnum() for character in text):continue
        if len(text)>500:
            has_more=True
            continue
        if len(matches)>20 and ranges and match.end()-ranges[-1][0]<=500:
            ranges[-1]=(ranges[-1][0],match.end())
        else:ranges.append((match.start(),match.end()))
    if len(ranges)>20:has_more=True
    return [{'start':start,'end':end,'preview':finding[start:end][:100],
             'preview_truncated':end-start>100} for start,end in ranges[:20]],has_more


def validate_selection(evidence, refs, *, done, source_scope=None, authorizer=None):
    """Source integrity and delivery only; never certify model interpretation."""
    expected, versions, selected = {}, {}, {}
    if source_scope is not None:
        if not isinstance(source_scope,list) or not 1<=len(source_scope)<=16:
            return 'invalid_source_scope', []
        for selection in source_scope:
            if (not isinstance(selection,dict) or set(selection) not in (
                    {'evidence_ref','body_paths'}, {'evidence_ref','body_paths','primary_body_paths'})):
                return 'invalid_source_scope', []
            ref,paths=selection['evidence_ref'],selection['body_paths']
            if (not isinstance(ref,str) or ref not in refs or ref in selected
                    or not isinstance(paths,list) or not 1<=len(paths)<=16
                    or any(not isinstance(p,str) for p in paths) or len(paths)!=len(set(paths))):
                return 'invalid_source_scope', []
            primary=selection.get('primary_body_paths',[])
            if (not isinstance(primary,list) or len(primary)>16
                    or any(not isinstance(p,str) or p not in paths for p in primary)
                    or len(primary)!=len(set(primary))):
                return 'invalid_source_scope', []
            scope=evidence[ref].get('source_coverage',{})
            if (any(p not in scope.get('body_complete',{}) for p in paths)
                    or any(set(scope.get('_field_groups',{}).get(p,[]))-set(paths) for p in paths)):
                return 'invalid_source_scope', []
            selected[ref]=paths
        if set(selected)!={r for r in refs if evidence[r].get('source_coverage')}:
            return 'invalid_source_scope', []
    for ref in dict.fromkeys(refs):
        entry=evidence[ref]
        scope=entry.get('source_coverage')
        if not scope:
            if done and entry.get('model_delivery',{}).get('complete') is False:
                return 'source_coverage_not_delivered', []
            continue
        paths=selected.get(ref)
        delivery=entry.get('model_delivery',{})
        if paths is not None:
            if done and (scope.get('_projection_valid') is False
                    or any(not scope['body_complete'][p] for p in paths)
                    or (delivery.get('complete') is not True and any(
                        delivery.get('body_sha256',{}).get(p)!=entry.get('coverage_body_hashes',{}).get(p)
                        or p not in entry.get('coverage_body_hashes',{}) for p in paths))):
                return 'source_coverage_not_delivered', []
            documents=[scope['_body_documents'][p] for p in paths]
        else:
            if done and (not scope['scope_complete'] or delivery.get('complete') is not True):
                return 'source_coverage_not_delivered', []
            documents=[entry.get('coverage_documents',{})]
        for document in documents:
            for doc,version in document.items():
                if doc in versions and versions[doc]!=version:return 'source_coverage_version_conflict', []
                versions[doc]=version
        expected.update({u['id']:u for u in scope['units'] if paths is None or u['path'] in paths})
    if len(expected)>128:return 'source_coverage_scope_too_large', []
    if done and reference_gaps(evidence,refs,source_scope,authorizer=authorizer):return 'referenced_source_not_delivered', []
    return None, expected


def validate_coverage(evidence, refs, rows, finding, *, done, source_scope=None, authorizer=None):
    """Check finite ranges and wording; IDs do not prove meaning."""
    error, expected = validate_selection(evidence, refs, done=done, source_scope=source_scope, authorizer=authorizer)
    if error:return error, []
    if not expected:
        return (('unknown_source_coverage' if rows else None), [])
    if rows is None:return ('source_coverage_required' if done else None), []
    if not isinstance(rows,list) or len(rows)>128:return 'invalid_source_coverage', []
    normalized, seen = [], set()
    for row in rows:
        if not isinstance(row,dict) or not {'unit_id','status'}<=set(row):return 'invalid_source_coverage', []
        uid, status, explanation = row['unit_id'],row['status'],_row_explanation(row,finding)
        if not isinstance(uid,str) or uid not in expected or uid in seen:return 'invalid_source_coverage_reference', []
        if status not in ('explained','excluded','unknown') or not isinstance(explanation,str) or not explanation.strip() or len(explanation)>500:
            return 'invalid_source_coverage', []
        explanation=explanation.strip()
        if done and status=='unknown':return 'source_coverage_unverified', []
        if status=='explained' and explanation not in finding:return 'source_coverage_not_in_finding', []
        normalized.append({'unit_id':uid,'status':status,'explanation':explanation})
        seen.add(uid)
    if done and seen!=set(expected):return 'source_coverage_missing', []
    return None,normalized


def delivered_body_hashes(values):
    """Exact complete public source fields only; no slices, preview or metadata."""
    hashes={}
    def visit(value,path):
        string_source=isinstance(value,str) and re.fullmatch(r'(?:/result)?/items/\d+/(?:body|text|evidence/\d+/(?:body|quote))',path)
        structured_source=isinstance(value,(list,dict)) and re.fullmatch(r'(?:/result)?/items/\d+/platform_parameters',path)
        if string_source or structured_source:
            try:hashes[path]=hashlib.sha256(_field_text(value).encode()).hexdigest()
            except (TypeError,ValueError,RecursionError):pass
        elif isinstance(value,dict):
            for key,child in value.items():visit(child,path+'/'+str(key).replace('~','~0').replace('/','~1'))
        elif isinstance(value,list):
            for i,child in enumerate(value):visit(child,path+'/'+str(i))
    for field in values:
        if isinstance(field,dict) and isinstance(field.get('path'),str):visit(field.get('value'),field['path'])
    return hashes


def selected_body_coverage(original, values):
    """Existing coordinates beside exact selected bodies; not delivery/semantic proof."""
    scope=original.get('source_coverage') or {}
    ref=original.get('evidence_ref')
    if not ref or not scope:return None
    scope,_,_=capture_units(original,ref,container_path=scope.get('container_path',''))
    originals=delivered_body_hashes([{'path':'','value':original}])
    received=delivered_body_hashes(values)
    paths=[p for p,h in received.items() if h==originals.get(p) and scope.get('body_complete',{}).get(p) is True]
    if not paths:return None
    units=[u for u in scope.get('units',[]) if u['path'] in paths]
    result=_bounded_metadata({'evidence_ref':ref,'units_complete':False},
                             {'body_paths':paths,'units':units,'required_paths':list(dict.fromkeys(
                                 q for p in paths for q in scope.get('_field_groups',{}).get(p,[p])))})
    result['units_complete']=result['omitted']['units']==0
    return result


def _bounded_metadata(payload, lists):
    """Bound the entire public metadata object, preserving exact canonical IDs."""
    result={**payload,**{k:[] for k in lists},
            'omitted':{k:len(v) for k,v in lists.items()},'metadata_complete':False}
    for key,values in lists.items():
        for value in values:
            result[key].append(value);result['omitted'][key]-=1
            if len(json.dumps(result,ensure_ascii=False))>6000:
                result[key].pop();result['omitted'][key]+=1
                break
    result['metadata_complete']=not any(result['omitted'].values())
    return result


def _submitted_scope_issues(evidence, refs, rows, source_scope):
    """Report caller rows outside its selection without selecting or deleting any."""
    if not isinstance(rows, list) or len(rows) > 128:
        return []
    selected = {row['evidence_ref']: set(row['body_paths']) for row in source_scope or []}
    known = {unit['id']: (ref, unit['path']) for ref in dict.fromkeys(refs)
             for unit in (evidence[ref].get('source_coverage') or {}).get('units', [])}
    issues = []
    for index, row in enumerate(rows):
        uid = row.get('unit_id') if isinstance(row, dict) else None
        if not isinstance(uid, str) or uid not in known:
            issues.append({'row_index': index, 'reason': 'unknown_unit'})
        elif source_scope is not None:
            ref, path = known[uid]
            if path not in selected.get(ref, set()):
                issues.append({'row_index': index, 'reason': 'outside_selected_body',
                               'unit_id': uid, 'evidence_ref': ref, 'body_path': path})
    return issues


def coverage_repair(evidence, refs, rows, finding, source_scope=None, *, error=None, authorizer=None):
    """One bounded failure report; no finding echo, synthesized explanation or save."""
    if error=='referenced_source_not_delivered':
        gaps=reference_gaps(evidence,refs,source_scope,authorizer=authorizer)
        scope_error, _ = validate_selection(evidence, refs, done=True,
            source_scope=source_scope, authorizer=authorizer)
        # Only supplement a validated selection with its already-known row errors.
        # The attachment error remains primary and the entire batch stays unsaved.
        scope_issues = (_submitted_scope_issues(evidence, refs, rows, source_scope)
                        if scope_error == 'referenced_source_not_delivered' else [])
        return _bounded_metadata({'stage':'read_referenced_sections',
            'instruction':'仅补读采用正文明确引用的附件缺口：使用同doc_id/source_version按read_offset起读，limit最多20；核到end_offset（右端不含）。不读其他命中、不自动全文；读到新依据后重新核对并修改受影响段落，再登记覆盖；定位或版本不明、预算不足保留blocked并明示未核实。'},
            {'issues':[g for g in gaps if 'reason' in g],
             'missing_ranges':[g for g in gaps if 'reason' not in g],
             'scope_issues':scope_issues})
    if error=='invalid_source_scope':
        return _source_scope_repair(evidence,refs,source_scope)
    selected={}
    if isinstance(source_scope,list):
        for selection in source_scope:
            if isinstance(selection,dict) and isinstance(selection.get('evidence_ref'),str) and isinstance(selection.get('body_paths'),list):
                selected[selection['evidence_ref']]=selection['body_paths']
    if error=='source_coverage_not_delivered':
        return _body_read_repair(evidence,refs,selected,source_scope is not None)
    units=[]
    for ref in dict.fromkeys(refs):
        scope=evidence[ref].get('source_coverage') or {}
        units.extend(u for u in scope.get('units',[]) if source_scope is None or u['path'] in selected.get(ref,[]))
    expected={u['id'] for u in units}
    invalid,invalid_rows,duplicates,not_in_finding,seen=[],[],[],[],set()
    for index,row in enumerate(rows[:128] if isinstance(rows,list) else []):
        if not isinstance(row,dict) or not isinstance(row.get('unit_id'),str):
            invalid_rows.append(index)
            continue
        uid=row['unit_id']
        if uid not in expected:
            invalid_rows.append(index)
            if len(uid)<=80:invalid.append(uid)
            continue
        if uid in seen:duplicates.append(uid)
        if row.get('status')=='explained' and isinstance(row.get('explanation'),str) and row['explanation'].strip() not in finding:not_in_finding.append(uid)
        seen.add(uid)
    def unique(ids):return list(dict.fromkeys(ids))
    missing=unique(u['id'] for u in units if u['id'] not in seen)
    binding_locatable=(error=='source_coverage_not_in_finding' and bool(not_in_finding)
        and not invalid_rows and not duplicates
        and isinstance(rows,list) and 0<len(rows)<=128
        and all(isinstance(row,dict)
            and isinstance(row.get('unit_id'),str)
            and row.get('status') in ('explained','excluded')
            and isinstance(_row_explanation(row,finding),str)
            and bool(_row_explanation(row,finding).strip())
            and len(_row_explanation(row,finding))<=500 for row in rows))
    missing_locatable=(error=='source_coverage_missing' and bool(missing)
        and isinstance(rows,list) and len(rows)<=128
        and isinstance(finding,str) and bool(finding.strip())
        and not invalid_rows and not duplicates and not not_in_finding
        and all(isinstance(row,dict)
            and row.get('status') in ('explained','excluded')
            and isinstance(_row_explanation(row,finding),str)
            and bool(_row_explanation(row,finding).strip())
            and len(_row_explanation(row,finding))<=500 for row in rows))
    locations_available=binding_locatable or missing_locatable
    text_binding_only=binding_locatable and not missing
    payload={'required_units_complete':False}
    required=units
    fragments,has_more=[],False
    if text_binding_only:
        fragments,has_more=_finding_fragments(finding)
        payload.update(stage='bind_finding',required_units_scope='failed_text_bindings',
            finding_sha256=hashlib.sha256(finding.encode()).hexdigest(),
            finding_fragments_complete=False,finding_fragments_has_more=has_more)
        required=[u for u in units if u['id'] in set(not_in_finding)]
    if locations_available and missing:
        fragments,has_more=_finding_fragments(finding)
        payload.update(stage='repair_coverage_and_finding',required_units_scope='all_selected_units',
            finding_sha256=hashlib.sha256(finding.encode()).hexdigest(),
            finding_fragments_complete=False,finding_fragments_has_more=has_more)
    lists={'invalid_rows':invalid_rows,'invalid_ids':unique(invalid),'duplicate_ids':unique(duplicates),
         'not_in_finding_ids':unique(not_in_finding),
         'missing_ids':missing,
         'required_units':required}
    if error=='invalid_source_coverage_reference':
        # Locate only actual IDs from the caller's cited evidence. Never add a
        # body to its selected scope, or guess where a foreign ID might live.
        known={u['id']:(ref,u['path']) for ref in dict.fromkeys(refs)
               for u in (evidence[ref].get('source_coverage') or {}).get('units',[])}
        outside=[{'unit_id':uid,'evidence_ref':known[uid][0],'body_path':known[uid][1]}
                 for uid in unique(invalid) if uid in known]
        payload.update(stage='repair_unit_scope',unselected_units_complete=False,
            instruction='当前范围外编号不得登记。核对采用范围：确需采用该body时由你明确调整source_scope并核其全部编号，否则保持范围并移除范围外登记。未知编号不能猜造；宿主不自动选正文、补答案或保存失败批次。')
        required_list=lists.pop('required_units')
        lists.update(unselected_units=outside,unknown_ids=[uid for uid in unique(invalid) if uid not in known],
                     required_units=required_list)
    if locations_available:
        # Mixed failures need usable text locations before a large unit list.
        # Missing/invalid counts and the final validation remain unchanged.
        required_list=lists.pop('required_units') if missing else None
        lists['finding_fragments']=fragments
        if required_list is not None:lists['required_units']=required_list
    result=_bounded_metadata(payload,lists)
    result['required_units_complete']=result['omitted']['required_units']==0
    if error=='invalid_source_coverage_reference':
        result['unselected_units_complete']=result['omitted']['unselected_units']==0
    if locations_available:
        result['finding_fragments_complete']=not has_more and result['omitted']['finding_fragments']==0
    return result


def _source_scope_repair(evidence, refs, source_scope):
    """Locate scope failures before suggesting changes to IDs or natural text."""
    selected,invalid_rows,invalid_paths,required_paths=set(),[],[],[]
    shape_invalid=not isinstance(source_scope,list) or not 1<=len(source_scope)<=16
    for index,row in enumerate(source_scope[:16] if isinstance(source_scope,list) else []):
        if (not isinstance(row,dict) or set(row) not in (
                {'evidence_ref','body_paths'}, {'evidence_ref','body_paths','primary_body_paths'})):
            invalid_rows.append(index);continue
        ref,paths=row['evidence_ref'],row['body_paths']
        if not isinstance(ref,str) or ref not in refs or ref in selected:
            invalid_rows.append(index);continue
        selected.add(ref)
        if (not isinstance(paths,list) or not 1<=len(paths)<=16
                or any(not isinstance(p,str) for p in paths)
                or len(paths)!=len(set(paths))):
            invalid_rows.append(index);continue
        primary=row.get('primary_body_paths',[])
        if (not isinstance(primary,list) or len(primary)>16
                or any(not isinstance(p,str) or p not in paths for p in primary)
                or len(primary)!=len(set(primary))):
            invalid_rows.append(index)
        known=evidence[ref].get('source_coverage',{}).get('body_complete',{})
        invalid_paths.extend({'scope_row':index,'path_row':j} for j,path in enumerate(paths) if path not in known)
        groups=evidence[ref].get('source_coverage',{}).get('_field_groups',{})
        missing=list(dict.fromkeys(q for p in paths for q in groups.get(p,[]) if q not in paths))
        if missing:required_paths.append({'evidence_ref':ref,'body_paths':missing})
    missing=[ref for ref in dict.fromkeys(refs) if evidence[ref].get('source_coverage') and ref not in selected]
    return _bounded_metadata({'stage':'repair_source_scope','invalid_scope_shape':shape_invalid,
        'instruction':'先修引用与范围：evidence_refs只列本结论实际采用的依据，其他查询仍留审计；每个采用的结构化依据均须选有效完整body_paths。missing_scope_refs是引用却未选范围的依据，非法行/路径按行号定位。此阶段修编号或解释无效；宿主不会自动删引用或补选。'},
        {'missing_scope_refs':missing,'invalid_scope_rows':invalid_rows,'invalid_body_paths':invalid_paths,'missing_condition_fields':required_paths})


def _body_read_repair(evidence, refs, selected, scoped):
    choices,requests,issues,missing_ranges=[],[],[],[]
    for ref in dict.fromkeys(refs):
        entry=evidence[ref];scope=entry.get('source_coverage') or {}
        if not scope:
            delivery=entry.get('model_delivery',{})
            if delivery.get('complete') is not False:continue
            navigation=entry.get('result_ref')
            if not isinstance(navigation,str) or not re.fullmatch(r'result:[0-9]+:[A-Za-z0-9_.-]{1,200}',navigation):
                issues.append({'evidence_ref':ref,'reason':'source_navigation_unavailable'});continue
            total=delivery.get('total');ranges=delivery.get('ranges')
            if (type(total) is not int or not 0<total<=2_000_000 or not isinstance(ranges,list)
                    or len(ranges)>128 or any(not isinstance(row,list) or len(row)!=2
                        or any(type(v) is not int for v in row) or not 0<=row[0]<row[1]<=total for row in ranges)):
                issues.append({'evidence_ref':ref,'reason':'source_delivery_range_unavailable'});continue
            cursor=0;gaps=[]
            for left,right in sorted(ranges):
                if left>cursor:gaps.append((cursor,left))
                cursor=max(cursor,right)
            if cursor<total:gaps.append((cursor,total))
            if not gaps:
                issues.append({'evidence_ref':ref,'reason':'source_delivery_range_unavailable'});continue
            missing_ranges.extend({'evidence_ref':ref,'start':left,'end':right} for left,right in gaps)
            requests.append({'tool':'read_tool_result','arguments':{'result_ref':navigation,'offset':gaps[0][0]}})
            continue
        paths=selected.get(ref,[]) if scoped else [p for p,complete in scope.get('body_complete',{}).items() if complete]
        if scope.get('_projection_valid') is False:
            issues.append({'evidence_ref':ref,'reason':'source_projection_mismatch'});continue
        if scoped and any(not scope.get('body_complete',{}).get(p) for p in paths):
            issues.append({'evidence_ref':ref,'reason':'source_capture_incomplete_or_invalid_version'});continue
        if not paths:
            issues.append({'evidence_ref':ref,'reason':'no_complete_captured_body'});continue
        navigation=entry.get('result_ref')
        if not scoped:
            choices.append({'evidence_ref':ref,'result_ref':navigation,'body_paths':paths[:16],
                            'additional_body_paths':max(0,len(paths)-16)})
        elif entry.get('model_delivery',{}).get('complete') is not True:
            unread=[p for p in paths if not entry.get('coverage_body_hashes',{}).get(p) or
                    entry.get('model_delivery',{}).get('body_sha256',{}).get(p)!=entry['coverage_body_hashes'][p]]
            if unread:
                if navigation:requests.append({'tool':'read_tool_result','arguments':{'result_ref':navigation,'paths':unread}})
                else:issues.append({'evidence_ref':ref,'reason':'source_navigation_unavailable'})
    stage='source_integrity_issue' if issues else 'read_result_ranges' if missing_ranges else 'read_selected_bodies' if scoped else 'select_complete_bodies'
    instruction=('核对原源/版本与公开投影；改登记文字或重复续读不能解除该源问题。' if issues else
                 '只续读已采用的本轮有限结果缺口，按read_requests的原result_ref/offset及next_offset接续；不重查、不读整库。成功送模后重新核对条件与来源限定，再登记；读齐不证明政策现行有效。' if missing_ranges else
                 '先按read_requests读正文，成功送模后再登记；改编号/解释不能解除未读正文。' if scoped else
                 '先选择本题所需完整body写入source_scope，再沿对应result_ref及paths读取正文；候选与编号不算正文已读。')
    return _bounded_metadata({'stage':stage,'instruction':instruction},
                             {'issues':issues,'read_requests':requests,'available_bodies':choices,
                              **({'missing_ranges':missing_ranges} if missing_ranges else {})})
