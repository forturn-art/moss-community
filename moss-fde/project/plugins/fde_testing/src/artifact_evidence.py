"""Bounded evidence from authorized public file sources; never exposes raw bytes."""
import base64
import binascii
import hashlib
import json
import re
import time
import io
import zipfile
from pathlib import Path

from dsh_plugin_runtime.office import inspect_office

MAX_TOTAL = 2 * 1024 * 1024
MAX_PAGE = 1024 * 1024


def collect_artifact_evidence(service, principal, artifacts, cancel_event=None, timeout_s=10):
    deadline = time.monotonic() + min(10, max(0, timeout_s))
    remaining = MAX_TOTAL
    output = []
    if not isinstance(artifacts, list):
        return output
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            output.append({'status':'unknown','reason':'invalid_artifact','visual_status':'unknown'})
            continue
        fid = artifact.get('file_id') or artifact.get('id')
        name = artifact.get('name') or artifact.get('file_name')
        recorded_hash = artifact.get('content_hash')
        version = artifact.get('version')
        item = {'fid':fid if isinstance(fid,str) else None,'name':name if isinstance(name,str) else None,
                'hash':recorded_hash if isinstance(recorded_hash,str) else None,'version':version,
                'status':'unknown','reason':'','visual_status':'unknown'}
        output.append(item)
        if not isinstance(fid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',fid) or not isinstance(name,str) or Path(name).name!=name or Path(name).suffix.lower() not in {'.docx','.xlsx'} or not isinstance(recorded_hash,str) or not re.fullmatch(r'[0-9a-f]{64}',recorded_hash) or type(version) is not int:
            item['reason']='invalid_artifact';continue
        if service is None or not callable(getattr(service,'invoke',None)):
            item['reason']='source_unavailable';continue
        if cancel_event is not None and cancel_event.is_set():
            item['reason']='request_cancelled';continue
        if time.monotonic()>=deadline:
            item['reason']='request_timeout';continue
        ref={'kind':'library_file','fid':fid}
        def invoke(payload):
            return service.invoke(payload,principal,cancel_event=cancel_event,deadline=deadline)
        try:
            info=invoke({'action':'describe','source_ref':ref})
            if not isinstance(info,dict):raise ValueError('invalid_source_response')
            size=info.get('size')
            if (info.get('source_sha256')!=recorded_hash or info.get('version')!=version or
                    info.get('name')!=name or info.get('source_ref')!=ref):
                raise ValueError('source_changed')
            if type(size) is not int or size<0:raise ValueError('invalid_source_response')
            item['size']=size
            if size == 0:
                item.update(status='failed', reason='empty_file', download_status='unknown')
                continue
            if size>remaining:raise ValueError('source_too_large')
            remaining-=size
            raw=bytearray()
            while len(raw)<size:
                if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
                if time.monotonic()>=deadline:raise ValueError('request_timeout')
                offset=len(raw)
                chunk=invoke({'action':'read','source_ref':ref,'offset':offset,'max_bytes':min(MAX_PAGE,size-offset),
                              'expected_source_sha256':recorded_hash,'expected_version':version})
                if not isinstance(chunk,dict):raise ValueError('invalid_source_response')
                if any(chunk.get(key)!=value for key,value in (('source_ref',ref),('source_sha256',recorded_hash),('version',version),('name',name),('size',size),('offset',offset))):
                    raise ValueError('source_changed')
                value=chunk.get('content_base64')
                try:
                    if not isinstance(value,str) or len(value)>4*((MAX_PAGE+2)//3):raise ValueError()
                    part=base64.b64decode(value,validate=True)
                except (ValueError,binascii.Error):raise ValueError('invalid_source_response') from None
                next_offset=chunk.get('next_offset')
                if not part or len(part)>MAX_PAGE or next_offset!=offset+len(part) or next_offset>size:
                    raise ValueError('invalid_source_response')
                if chunk.get('eof')!=(next_offset==size):raise ValueError('incomplete_read')
                raw.extend(part)
            if hashlib.sha256(raw).hexdigest()!=recorded_hash:raise ValueError('source_changed')
            if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
            if time.monotonic()>=deadline:raise ValueError('request_timeout')
            content=inspect_office(name,bytes(raw),{'expected_source_sha256':recorded_hash,'limit':100,'include_cell_metadata':True})
            if time.monotonic()>=deadline:raise ValueError('request_timeout')
            if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
            encoded=json.dumps(content,ensure_ascii=False,sort_keys=True,separators=(',',':'))
            if len(encoded)>1000000:raise ValueError('content_too_large')
            item.update(status='partial',reason='结构化检查范围有限，正文、下载与视觉验收仍需分别核验',
                        content_json=encoded if len(encoded)<=12000 else '',
                        content_parts=[encoded[n:n+10000] for n in range(0,len(encoded),10000)] if len(encoded)>12000 else [],
                        content_truncated=False)
        except ValueError as exc:
            code=str(exc)
            item['reason']=code if code in {'content_too_large','source_not_found','source_changed','source_too_large','source_unavailable','source_not_ready','request_cancelled','request_timeout','incomplete_read','invalid_source_response'} else 'inspect_failed'
        except Exception:
            item['reason']='source_unavailable'
    return output


def collect_reported_artifact_evidence(result):
    """Inspect bounded self-reported ZIPs without claiming download or visual verification."""
    found=[]
    def visit(value, depth=0):
        if depth>5 or len(found)>=4:return
        if isinstance(value,dict):
            for key,item in list(value.items())[:100]:
                if key=='zip_base64' and isinstance(item,str):found.append(item)
                elif isinstance(item,(dict,list)):visit(item,depth+1)
        elif isinstance(value,list):
            for item in value[:100]:visit(item,depth+1)
    visit(result)
    output=[]
    for encoded in found:
        base={'source':'target_self_report','download_status':'unknown','visual_status':'unknown'}
        try:
            if len(encoded)>4*((MAX_TOTAL+2)//3):raise ValueError('source_too_large')
            raw=base64.b64decode(encoded,validate=True)
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                members=[m for m in archive.infolist() if not m.is_dir()]
                if len(members)>100:raise ValueError('too_many_artifacts')
                remaining=MAX_TOTAL
                for member in members:
                    item={**base,'name':member.filename,'size':member.file_size,'status':'unknown'}
                    output.append(item)
                    if member.file_size==0:
                        item.update(status='failed',reason='empty_file');continue
                    if member.file_size>remaining:
                        item['reason']='source_too_large';continue
                    remaining-=member.file_size
                    content=archive.read(member)
                    item.update(status='reported',reason='仅被测对象自报，未验证宿主下载和视觉结果',hash=hashlib.sha256(content).hexdigest())
        except Exception as exc:
            reason=str(exc) if isinstance(exc,ValueError) and str(exc) in {'source_too_large','too_many_artifacts'} else 'invalid_reported_zip'
            output.append({**base,'status':'unknown','reason':reason})
    return output
