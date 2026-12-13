"""Manifest-declared continuation references; never confirmation or authority."""
from copy import deepcopy
import hashlib
import json
import re
import uuid

LIMIT=512*1024
FORBIDDEN={'action','principal','tenant','account','tenant_id','account_id','permissions','confirmation_ref','confirmation_token'}

def encoded(value):
    try:return json.dumps(value,ensure_ascii=False,separators=(',',':'),sort_keys=True,allow_nan=False).encode('utf-8')
    except (ValueError,TypeError,RecursionError,OverflowError,UnicodeError) as exc:raise ValueError('continuation_invalid') from exc

def path_value(value,path):
    for key in path.split('.'):
        if not isinstance(value,dict) or key not in value:raise ValueError('continuation_invalid')
        value=value[key]
    return deepcopy(value)

def valid_contract(item):
    c=item.get('continuation')
    if c is None:return True
    if not isinstance(c,dict):return False
    if set(c)=={'from_tool'}:return isinstance(c['from_tool'],str) and bool(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,100}',c['from_tool']))
    if set(c)!={'fields','key_fields','summary'}:return False
    fields=c['fields'];props=item.get('parameters',{}).get('properties',{})
    if not isinstance(fields,dict) or not 1<=len(fields)<=8 or set(fields)&FORBIDDEN or set(fields)-set(props):return False
    paths=[*fields.values(),c['summary'],*(c['key_fields'] if isinstance(c['key_fields'],list) else [])]
    return (isinstance(c['key_fields'],list) and 1<=len(c['key_fields'])<=4 and
            all(isinstance(v,str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.]{0,150}',v) for v in paths))

def signature(item):return hashlib.sha256(encoded(item)).hexdigest()
def binding(row):
    from .plugin_dialogue import _binding
    return _binding(row)

class Continuations:
    def __init__(self,account,cid,choices,verify_source,*,records=(),cancel=None,lookup=None):
        self.account=dict(account or {});self.cid=cid;self.choices=choices;self.verify_source=verify_source;self.cancel=cancel;self._records=[];self._source_versions={};self.lookup=lookup
        for record in records:
            if self._current(record):self._replace(deepcopy(record))
    def _version_key(self,row,source_id):
        principal=row.get('account') or {}
        if (not self.cid or not isinstance(source_id,str) or not source_id or len(source_id)>512
                or principal.get('account_id')!=self.account.get('account_id')
                or principal.get('tenant_id')!=self.account.get('tenant_id')
                or self.cancel is not None and self.cancel.is_set()):return None
        return (self.cid,binding(row),source_id)
    def remember_source_version(self,row,source_id,version):
        # Metadata only, scoped to this live run; every actual read rechecks access/version.
        key=self._version_key(row,source_id)
        if key is None or not isinstance(version,dict) or not version or len(version)>12:return
        if not all(isinstance(k,str) and len(k)<=100 and (v is None or type(v) in (str,int,bool))
                   and (not isinstance(v,str) or len(v)<=256) for k,v in version.items()):return
        if len(encoded(version))>2048:return
        self._source_versions.pop(key,None)
        self._source_versions[key]=deepcopy(version)
        while len(self._source_versions)>8:self._source_versions.pop(next(iter(self._source_versions)))
    def source_version(self,row,source_id):
        key=self._version_key(row,source_id)
        return deepcopy(self._source_versions.get(key)) if key is not None else None
    def _current(self,record):
        try:
            if self.cancel is not None and self.cancel.is_set():return False
            if not isinstance(record,dict):return False
            if not self.cid or record.get('tenant')!=self.account.get('tenant_id') or record.get('account_id')!=self.account.get('account_id') or record.get('conversation_id')!=self.cid:return False
            if not isinstance(record.get('key'),str) or not record['key']:return False
            if not isinstance(record.get('ref'),str) or not re.fullmatch('[0-9a-f]{32}',record['ref']) or len(encoded(record))>LIMIT:return False
            chosen=self.choices().get(record.get('tool'));row,item=chosen if chosen else (None,None)
            if row is None or not valid_contract(item) or binding(row)!=record.get('binding') or signature(item)!=record.get('declaration'):return False
            fields=record.get('inputs')
            if not isinstance(fields,dict) or not isinstance(record.get('summary'),dict):return False
            source=fields.get('source_ref');sha=fields.get('source_sha256')
            return self.verify_source(source,sha)
        except (ValueError,TypeError,KeyError,PermissionError,OSError,AttributeError):return False
    def _replace(self,record):
        values=[r for r in self._records if r['key']!=record['key']]+[record]
        if len(values)>8 or len(encoded(values))>LIMIT:raise ValueError('continuation_limit')
        self._records=values
    def capture(self,name,row,item,args,reply):
        c=item.get('continuation')
        if not c or 'fields' not in c or not reply.get('ok'):return
        if not valid_contract(item):raise ValueError('continuation_invalid')
        body=reply.get('result');fields={key:path_value(body,path) for key,path in c['fields'].items()};summary=path_value(body,c['summary'])
        key=hashlib.sha256(encoded([name,binding(row),[path_value(body,p) for p in c['key_fields']]])).hexdigest()
        record={'ref':uuid.uuid4().hex,'key':key,'tool':name,'tenant':self.account.get('tenant_id'),'account_id':self.account.get('account_id'),'conversation_id':self.cid,'binding':binding(row),'declaration':signature(item),'inputs':fields,'summary':summary}
        if len(encoded(record))>LIMIT:raise ValueError('continuation_limit')
        if self._current(record):
            self._replace(record)
            return record['ref']
        return None
    def resolve(self,row,item,args):
        args=deepcopy(args);ref=args.pop('continuation_ref',None)
        if ref is None:return args
        candidates=list(self._records)
        if self.lookup and isinstance(ref,str) and re.fullmatch('[0-9a-f]{32}',ref):
            # Exact consumption is independent of the bounded display/capture directory.
            candidates.extend(candidate for candidate in self.lookup(ref) if self._current(candidate))
        c=item.get('continuation') or {};producer=c.get('from_tool') or item.get('name')
        record=next((r for r in candidates if r['ref']==ref and r['tool']==producer and r['binding']==binding(row) and self._current(r)),None)
        if record is None:raise ValueError('continuation_unavailable')
        fields=record['inputs'];props=item.get('parameters',{}).get('properties',{})
        if set(fields)-set(props):raise ValueError('continuation_unavailable')
        if any(k in args and args[k]!=v for k,v in fields.items()):raise ValueError('continuation_argument_conflict')
        return {**deepcopy(fields),**args}
    def context(self):
        records=[{'tool':r['tool'],'continuation_ref':r['ref'],'summary':r['summary']} for r in self._records if self._current(r)]
        if len(encoded(records))>16000:
            return [{'message':'续接摘要超过上下文预算，请缩小核对范围后重新识别；完整快照未截断。'}]
        return records
    def records(self):return deepcopy(self._records)


def prepare_original_range(row,item,arguments,continuation=None):
    """One host-owned range policy for all declared original-text providers."""
    if not isinstance(arguments,dict):return arguments,{}
    contract=item.get('evidence_result')
    if not contract or contract.get('document_range')!='contiguous_chunks_v1':return dict(arguments),{}
    actual=dict(arguments);meta={}
    actual.setdefault('limit',3);actual.setdefault('max_chars',6000)
    limit=actual['limit']
    if type(limit) is int and limit>20:
        actual['limit']=20;meta['page_limit_adjustment']={'requested':limit,'effective':20}
    if continuation is not None and actual.get('offset') and 'source_version' not in actual:
        version=continuation.source_version(row,actual.get('doc_id'))
        if version is not None:
            actual['source_version']=version;meta['source_version_supplied_by_host']=True
    return actual,meta


def finish_original_range(row,item,arguments,result,adjustment,continuation=None):
    if not item.get('evidence_result') or not isinstance(result,dict) or not isinstance(result.get('meta'),dict):return result
    meta=dict(result['meta'])
    if continuation is not None and result.get('ok') is True and meta.get('doc_id')==arguments.get('doc_id'):
        continuation.remember_source_version(row,meta['doc_id'],meta.get('source_version'))
    if arguments.get('full_text') is True:meta['requested_scope']='full_document'
    return {**result,'meta':{**meta,**adjustment}}
