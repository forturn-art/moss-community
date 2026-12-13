"""Finite original ranges declared by the provider and qualified by the host."""
from copy import deepcopy
import hashlib
import json
import re


def valid_contract(item):
    value=item.get('evidence_result')
    return value is None or (isinstance(value,dict)
        and set(value)=={'schema_version','container_path','document_range'}
        and type(value['schema_version']) is int and value['schema_version']==1
        and value['container_path'] in ('','/result')
        and value['document_range']=='contiguous_chunks_v1')


def qualified_range(contract, arguments, body):
    if not valid_contract({'evidence_result':contract}) or not contract or not isinstance(body,dict):return None
    meta=body.get('meta');items=body.get('items')
    if not isinstance(meta,dict) or not isinstance(items,list) or not 1<=len(items)<=640:return None
    doc=meta.get('doc_id');version=meta.get('source_version')
    start,count,total=(meta.get(k) for k in ('offset','returned_chunks','total_chunks'))
    if (not isinstance(doc,str) or not 0<len(doc)<=512 or doc!=arguments.get('doc_id')
        or not isinstance(version,dict) or not 1<=len(version)<=12
        or not isinstance(version.get('raw_text_sha256'),str) or not re.fullmatch('[a-f0-9]{64}',version['raw_text_sha256'])
        or any(not isinstance(k,str) or len(k)>100 or type(v) not in (str,int,bool,type(None))
               or isinstance(v,str) and len(v)>256 for k,v in version.items())
        or any(type(v) is not int for v in (start,count,total))
        or not 0<=start<start+count<=total<=1_000_000 or count!=len(items)
        or start!=arguments.get('offset',0) or type(arguments.get('offset',0)) is not int
        or arguments.get('source_version') is not None and arguments['source_version']!=version
        or start and arguments.get('source_version') is None):return None
    end=start+count
    if (type(meta.get('end_reached')) is not bool or meta['end_reached']!=(end==total)
        or (meta.get('next_offset') is not None if end==total else type(meta.get('next_offset')) is not int or meta['next_offset']!=end)):
        return None
    previous=None;ids=set()
    for i,row in enumerate(items):
        if (not isinstance(row,dict) or not isinstance(row.get('body'),str) or not row['body'].strip()
            or type(row.get('read_offset')) is not int or row['read_offset']!=start+i
            or type(row.get('seq')) is not int or row['seq']<0
            or previous is not None and row['seq']<=previous
            or row.get('doc_id',doc)!=doc or row.get('source_version',version)!=version
            or not isinstance(row.get('id'),str) or not row['id'] or row['id'] in ids):return None
        previous=row['seq'];ids.add(row['id'])
    return {**deepcopy({k:meta[k] for k in ('doc_id','source_version','offset','returned_chunks','total_chunks','next_offset','end_reached')}),
        'document_complete':start==0 and end==total,'exceptions_complete':False}


def bound_source_result(qualification, arguments, result):
    proof=qualification.get('source_result') if isinstance(qualification,dict) else None
    if not isinstance(proof,dict):return None
    try:
        canonical=lambda v:json.dumps(v,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
        body=result if proof['container_path']=='' else result['result']
        actual=arguments
        if 'resolved_arguments' in proof:
            resolved=proof['resolved_arguments']
            if not isinstance(resolved,dict) or set(resolved)-{'doc_id','source_version','offset','limit','max_chars'}:return None
            if resolved.get('doc_id')!=arguments.get('doc_id') or resolved.get('offset')!=arguments.get('offset',0):return None
            if resolved.get('limit')!=min(arguments.get('limit',3),20) or resolved.get('max_chars')!=arguments.get('max_chars',6000):return None
            if 'source_version' in arguments and resolved.get('source_version')!=arguments['source_version']:return None
            actual={**arguments,**resolved}
            if hashlib.sha256(canonical(actual)).hexdigest()!=proof.get('resolved_arguments_digest'):return None
        if (hashlib.sha256(canonical(body)).hexdigest()!=qualification.get('response_sha256')
            or hashlib.sha256(canonical(arguments)).hexdigest()!=qualification.get('arguments_digest')
            or qualified_range(proof['declaration'],actual,body)!=proof['range']):return None
        return body,proof
    except (KeyError,TypeError,ValueError,RecursionError,UnicodeError):return None
