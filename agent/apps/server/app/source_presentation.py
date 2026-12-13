"""Explicit test-only presentation of adopted complete sources, not semantic approval."""
import copy
import hashlib
import json
import re
from .source_coverage import _source_fields, _field_text, validate_selection, _provider_key


def capture_values(value, scope):
    container=scope.get('_container_path','')
    body=value.get('result',{}) if container else value
    values={};size=0
    for i,item in enumerate(body.get('items') or []):
        if not isinstance(item,dict):continue
        for path,field,_ in _source_fields(item,i,container):
            if path not in scope.get('body_complete',{}) or not scope['body_complete'][path]:continue
            text=_field_text(field);size+=len(text)
            if size>2_000_000:return {}
            values[path]=copy.deepcopy(field)
    return values


def select_literal_sources(evidence, refs, source_scope, *, authorizer):
    if source_scope is None:return 'invalid_source_scope', None
    if not callable(authorizer) or any(not authorizer(evidence[ref]) for ref in refs):
        return 'source_authority_changed', None
    error,_=validate_selection(evidence,refs,done=True,source_scope=source_scope,authorizer=authorizer)
    if error:return error,None
    latest={}
    for observed in evidence.values():
        scope=observed.get('source_coverage') or {};provider=_provider_key(observed)
        if not provider or scope.get('_projection_valid') is False or not authorizer(observed):continue
        for docs in scope.get('_body_documents',{}).values():
            for doc,version in docs.items():latest[(provider,doc)]=version
    fields=[];size=0
    for selection in source_scope:
        entry=evidence[selection['evidence_ref']]
        for path in selection['body_paths']:
            if not entry.get('source_coverage',{}).get('_body_documents',{}).get(path):return 'literal_source_version_required',None
            provider=_provider_key(entry)
            docs=entry['source_coverage']['_body_documents'][path]
            if provider and any(latest.get((provider,doc))!=version for doc,version in docs.items()):
                return 'literal_source_version_changed',None
            values=entry.get('literal_source_values',{})
            if path not in values:return 'literal_source_not_retained',None
            value=values[path];text=_field_text(value)
            sha=hashlib.sha256(text.encode()).hexdigest()
            if sha!=entry.get('coverage_body_hashes',{}).get(path):return 'literal_source_hash_changed',None
            size+=len(text)
            if size>64000:return 'literal_sources_too_large',None
            container=entry.get('source_coverage',{}).get('_container_path','')
            match=re.match('^'+re.escape(container)+r'/items/(\d+)/',path)
            record=next((v for v in entry.get('source_records',[])
                         if match and v.get('_item_index')==int(match.group(1))),{})
            identity={k:copy.deepcopy(v) for k,v in record.items() if not k.startswith('_')}
            origins=[copy.deepcopy(v) for v in record.get('_source_documents',[])
                     if v.get('source_id') in docs or v.get('source_key') in docs]
            fields.append({'evidence_ref':selection['evidence_ref'],'path':path,'value':copy.deepcopy(value),
                           'sha256':sha,'identity':identity,'source_documents':origins,'source_versions':copy.deepcopy(docs)})
    if not fields:return 'literal_source_required',None
    return None,{'state':'literal_sources_complete','interpretation_verified':False,
        'fields':[{'evidence_ref':v['evidence_ref'],'path':v['path'],'sha256':v['sha256']} for v in fields],
        '_values':fields}


def render_literal_sources(selection):
    blocks=['实际采用依据（完整原文与条件；解释尚未核准）']
    for field in selection['_values']:
        value=field['value']
        text=value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)
        fence='`'*max(3,1+max((len(v) for v in re.findall(r'`+',text)),default=0))
        provenance=json.dumps({'依据':field['evidence_ref'],'字段':field['path'],
                               '对象':field.get('identity',{}),'原件':field.get('source_documents',[]),
                               '原件版本':field.get('source_versions',{})},ensure_ascii=False,indent=2,allow_nan=False)
        provenance_fence='`'*max(3,1+max((len(v) for v in re.findall(r'`+',provenance)),default=0))
        blocks.append(provenance_fence+'json\n'+provenance+'\n'+provenance_fence)
        blocks.append(fence+('json' if not isinstance(value,str) else '')+'\n'+text+'\n'+fence)
    return '\n\n'.join(blocks)
