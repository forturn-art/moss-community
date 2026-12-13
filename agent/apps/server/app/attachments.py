"""对话附件解析：消息里的 @个人空间文件 → 可读正文。

依据：架构基线 §5 资源对象（文件·文件解析）/ §4.3（资源 = 插件 = 独立服务）；
AGENTS.md 规则 5（主服务只通过接口调用插件、不内嵌插件逻辑）。

为什么需要（P-017）：GUI 附件按钮只把「@文件名」这段文本插进消息（views.tsx attachLocal），
后端从未把它解析成正文——模型只能自己去开二进制文件，宿主沙箱一坏就彻底读不到 Word/PDF/Excel。
本模块在对话入口把 @ 提到的文件经「文件读写」资源插件（action=read）抽成文本，拼进送给
模型的消息；插件接口与目录不变，主服务不内嵌任何格式解析逻辑。
"""
from __future__ import annotations

import re
from pathlib import Path
from contextlib import ExitStack
import time
from copy import deepcopy

from .hosting import call_interface
from dsh_plugin_runtime.file_access import scoped_file_access
from dsh_plugin_runtime.host import require_principal
from .service_providers.library_files import HostedFileAccessService

# 与前端 chip 渲染保持同一套：@ 后到空白为止（renderUserText 用 /(@[^\s@]+)/）
_MENTION = re.compile(r"@([^\s@]+)")

# 单文件注入上限：防止超长文档挤爆上下文（超出部分截断并明确告知）。
# 40000 字：覆盖 30-50 页扫件（35 页明细实测 28250 字），不再截断末页丢项目（向红梅 30 页案例）。
MAX_CHARS_PER_FILE = 40000
# 单条消息最多解析的附件数
MAX_FILES = 5

IMAGE_FORMATS = {"png", "jpg", "jpeg", "gif", "bmp", "webp", "tiff"}


class ExtractionResult(tuple):
    """Preserve (text, error) unpacking and carry source/completeness separately."""
    def __new__(cls, text, error=None, metadata=None):
        value = super().__new__(cls, (text, error))
        value.metadata = deepcopy(metadata or {})
        return value


_extract_cache: dict[str, tuple] = {}
_EXTRACT_CACHE_MAX = 64


def clear_extract_cache(file_ids: str | list[str] | None = None) -> int:
    """清除进程内附件正文缓存。

    file_ids 为空 → 清空全部；否则只清指定 file_ids 的条目。返回清除条数。
    """
    if not file_ids:
        n = len(_extract_cache)
        _extract_cache.clear()
        return n
    ids = file_ids if isinstance(file_ids, list) else [x.strip() for x in str(file_ids).split(",") if x.strip()]
    n = 0
    for fid in ids:
        for k in [key for key in _extract_cache if isinstance(key,tuple) and key[2]==fid]:
            if _extract_cache.pop(k, None) is not None:
                n += 1
    return n


def clear_owned_extract_cache(file_refs, principal):
    """Invalidate only this real actor's keys, including stale/deleted references."""
    require_principal(principal)
    if (type(file_refs) is not list or not file_refs
            or any(not isinstance(ref,str) or not ref or len(ref)>512 for ref in file_refs)):
        raise ValueError('invalid_cache_request')
    refs=set(file_refs)
    keys=[key for key in list(_extract_cache) if isinstance(key,tuple) and len(key)>=3
          and key[:2]==(principal.tenant_id,principal.account_id) and key[2] in refs]
    return sum(_extract_cache.pop(key,None) is not None for key in keys)


class OwnedAttachmentReader:
    """Public metadata/byte reader bound to exactly one real request identity."""
    def __init__(self,principal,*,file_access=None,cancel_event=None,deadline=None):
        self.principal=require_principal(principal)
        self.service=file_access or HostedFileAccessService()
        self.cancel_event=cancel_event;self.deadline=deadline
        self.observed={}

    def get(self,fid):
        try:info=self.service.invoke({'action':'describe','file_ref':fid},self.principal,
            cancel_event=self.cancel_event,deadline=self.deadline)
        except ValueError as exc:
            if str(exc)=='file_not_found':return None
            raise
        self.service._identity(info,fid)
        rec={**info,'id':fid,'tenant':self.principal.tenant_id,'owner_account_id':self.principal.account_id,
                'type':info.get('content_type'),'content_hash':info['sha256'],'size_bytes':info['total_bytes']}
        old=self.observed.get(fid)
        if old is not None and self.service._identity(old,fid)!=self.service._identity(rec,fid):raise ValueError('file_changed')
        self.observed.setdefault(fid,rec)
        return rec

    def verify(self,rec):
        current=self.get(rec['id'])
        if current is None or self.service._identity(current,rec['id'])!=self.service._identity(rec,rec['id']):
            raise ValueError('file_changed')

    def verify_all(self):
        for rec in list(self.observed.values()):self.verify(rec)

    def collect_paths(self,file_ids,formats,stack):
        if not isinstance(stack,ExitStack):raise ValueError('attachment_scope_required')
        paths=[]
        for fid in file_ids or []:
            rec=self.get(fid)
            if rec is None or Path(rec['name']).suffix.lstrip('.').lower() not in formats:continue
            snapshot=stack.enter_context(self.service.snapshot(fid,self.principal,
                cancel_event=self.cancel_event,deadline=self.deadline))
            path=snapshot['path']
            stack.enter_context(scoped_file_access(self.principal,read_files=[path]))
            stack.callback(self.verify,rec)
            paths.append(str(path))
        return paths


def _check_request(cancel_event, deadline):
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError('attachment_cancelled')
    if deadline is not None and time.monotonic() >= deadline:
        raise RuntimeError('attachment_timeout')


def _configuration(fmt, mode, principal, cancel_event, deadline):
    _check_request(cancel_event, deadline)
    try:
        reply = call_interface('attachment.invoke.v1', 'invoke',
            {'action': 'attachment_configuration', 'format': fmt, 'mode': mode},
            principal, cancel_event=cancel_event)
    except (ValueError, RuntimeError, PermissionError):
        _check_request(cancel_event, deadline)
        return None
    _check_request(cancel_event, deadline)
    result = reply.get('result') if reply.get('ok') else None
    revision = result.get('cache_revision') if isinstance(result, dict) else None
    return revision if isinstance(revision, str) and revision else None


def _extract(rec: dict, principal=None, *, mode='auto', file_access=None,
             cancel_event=None, deadline=None) -> tuple[str, str | None]:
    """Read authorized immutable bytes through the unique public attachment provider."""
    _check_request(cancel_event, deadline)
    reader = OwnedAttachmentReader(principal, file_access=file_access,
                                   cancel_event=cancel_event, deadline=deadline)
    current = reader.get(rec['id'])
    if current is None:
        raise ValueError('file_not_found')
    fmt = Path(current['name']).suffix.lstrip('.').lower()
    revision = _configuration(fmt, mode, reader.principal, cancel_event, deadline)
    key = (reader.principal.tenant_id, reader.principal.account_id, current['id'],
           current['version'], current['sha256'], mode, fmt, revision)
    hit = _extract_cache.get(key) if revision is not None else None
    if hit is not None:
        reader.verify(current)
        if _configuration(fmt, mode, reader.principal, cancel_event, deadline) != revision:
            raise ValueError('attachment_configuration_changed')
        return ExtractionResult(hit[0], hit[1], {**deepcopy(hit[2]), 'cache_hit': True})
    with reader.service.snapshot(current['id'], reader.principal,
            cancel_event=cancel_event, deadline=deadline) as snapshot:
        if reader.service._identity(snapshot,current['id']) != reader.service._identity(current,current['id']):
            raise ValueError('file_changed')
        _check_request(cancel_event, deadline)
        timeout = deadline-time.monotonic() if deadline is not None else None
        payload = {'action': 'extract_document', 'path': str(snapshot['path']),
                   'format': fmt, 'mode': mode, 'timeout': timeout}
        try:
            with scoped_file_access(reader.principal, read_files=[snapshot['path']]):
                reply = call_interface('attachment.invoke.v1', 'invoke', payload,
                                       reader.principal, cancel_event=cancel_event)
        except (ValueError, RuntimeError, PermissionError, OSError):
            _check_request(cancel_event, deadline)
            reader.verify(current)
            return ExtractionResult('', '附件解析失败，请重试。',
                                    {'complete': False, 'error_code': 'attachment_extraction_failed'})
        _check_request(cancel_event, deadline)
        reader.verify(current)
        if not reply.get('ok') or not isinstance(reply.get('result'), dict):
            return ExtractionResult('', '附件解析失败，请重试。',
                                    {'complete': False, 'error_code': 'attachment_extraction_failed'})
        result = deepcopy(reply['result'])
        if result.get('source_sha256') != current['sha256']:
            raise ValueError('file_changed')
        text = result.pop('text', '')
        if not isinstance(text, str):
            raise ValueError('attachment_result_invalid')
        metadata = {**result, 'provider': deepcopy(reply.get('meta') or {})}
        error = None if text.strip() else '该附件没有可抽取正文，请核对原件。'
        fresh = _configuration(fmt, mode, reader.principal, cancel_event, deadline)
        if revision is not None and fresh != revision:
            raise ValueError('attachment_configuration_changed')
        reader.verify(current)
    if len(_extract_cache) >= _EXTRACT_CACHE_MAX:
        _extract_cache.clear()
    if revision is not None and not error and metadata.get('complete') is True:
        _extract_cache[key] = (text, error, deepcopy(metadata))
    return ExtractionResult(text, error, metadata)


def expand(message: str, files=None, max_files: int = MAX_FILES, tenant: str = "default", account_id: str | None = None, lazy_pdf: bool = False, principal=None, *, file_access=None, cancel_event=None, deadline=None, lazy_images=False) -> tuple[str, str, list[dict]]:
    """把消息里的 @文件名 展开成附件正文。

    files：保留旧签名，当前不用；读取只通过可信 Principal 的公开个人空间入口。
    tenant：附件按租户隔离，只解析本租户个人空间里的文件（决定账 #17）。
    返回 (送给模型的消息, 附件正文块, 附件清单)。清单元素：
      {name, format, chars, truncated, error}
    正文块单独返回，便于能力调用时把同一份正文再接一次（能力拿到的 query 是模型转述的，
    不能保证带上原文）。未命中个人空间的 @词（如普通 @某人）原样保留、不报错——@ 本身是合法文本。
    """
    reader=OwnedAttachmentReader(principal,file_access=file_access,cancel_event=cancel_event,deadline=deadline)
    if reader.principal.tenant_id!=tenant or account_id is not None and reader.principal.account_id!=account_id:
        raise PermissionError('attachment_principal_mismatch')
    msg=message or ''
    mentions=list(dict.fromkeys(_MENTION.findall(msg)))
    if not mentions:return msg,'',[]
    # Exact lookup is bounded before returning and spans this owner's folders.
    from .hosting import get_host

    blocks: list[str] = []
    attached: list[dict] = []
    for name in mentions[:max_files]:
        response=get_host().call('resource-library','query',{'action':'find_files','name':name,'limit':2},reader.principal,cancel_event=cancel_event)
        if not response.get('ok'):raise ValueError(response.get('error','resource_library_unavailable'))
        matches=response['result']
        if len(matches)>1:
            blocks.append(f"【附件：{name}】存在多个可访问的同名文件，请从个人空间选择具体文件。")
            continue
        rec=reader.get(matches[0]['id']) if matches else None
        if rec is None:  # 不是个人空间文件，保持原样
            continue
        if rec['name']!=name:raise ValueError('file_changed')
        if lazy_images and name.lower().endswith(('.png','.jpg','.jpeg','.webp')):
            reader.verify(rec)
            blocks.append(f"【附件：{name}；file_id={rec['id']}】已选原图将在本轮按模型图片许可读取；此处不重复提取正文。")
            attached.append({'file_id':rec['id'],'version':rec['version'],'sha256':rec['sha256'],'name':name,
                'format':name.rsplit('.',1)[-1].lower(),'chars':0,'truncated':False,'error':None,'deferred':True})
            continue
        if lazy_pdf and name.lower().endswith('.pdf'):
            reader.verify(rec)
            probe = _extract(rec, principal=reader.principal, file_access=reader.service,
                             cancel_event=cancel_event, deadline=deadline)
            probe_text, probe_error = probe
            complete = (getattr(probe, 'metadata', None) or {}).get('complete', True)
            if probe_error and not probe_text.strip():
                blocks.append(
                    f"【附件：{name}；file_id={rec['id']}】\n（平台未能抽取正文——{probe_error}。"
                    f"请如实告知用户读不到该附件，不要臆测其内容。）"
                )
                attached.append({"file_id":rec["id"],"version":rec["version"],"sha256":rec["sha256"],
                                 "name":name,"format":"pdf","chars":0,"truncated":False,
                                 "error":probe_error,"deferred":True})
                continue
            if complete:
                truncated = len(probe_text) > MAX_CHARS_PER_FILE
                body = probe_text[:MAX_CHARS_PER_FILE]
                if truncated:
                    body += f"\n……（正文过长，已截断，全文 {len(probe_text)} 字）"
                blocks.append(f"【附件：{name}；file_id={rec.get('id', '')}】\n{body}")
                attached.append({"file_id":rec["id"],"version":rec["version"],"sha256":rec["sha256"],
                                 "name":name,"format":"pdf","chars":len(probe_text),
                                 "truncated":truncated,"error":None,
                                 **({'extraction':deepcopy(probe.metadata)} if getattr(probe,'metadata',None) else {})})
                continue
            blocks.append(f"【附件：{name}；file_id={rec['id']}】\nPDF正文提取不完整，请使用read_office按页读取或search_file分批检索。")
            attached.append({'file_id':rec['id'],'version':rec['version'],'sha256':rec['sha256'],'name':name,'format':'pdf','chars':0,'truncated':True,'error':None,'deferred':True})
            continue
        reply = _extract(rec,principal=reader.principal,file_access=reader.service,cancel_event=cancel_event,deadline=deadline)
        text,err=reply
        evidence={'extraction':deepcopy(reply.metadata)} if getattr(reply,'metadata',None) else {}
        fmt = name.rsplit(".", 1)[-1].lower() if "." in name else (rec.get("type") or "?")
        if err:
            attached.append({"file_id":rec["id"],"version":rec["version"],"sha256":rec["sha256"],"name": name, "format": fmt, "chars": 0, "truncated": False, "error": err, **evidence})
            blocks.append(
                f"【附件：{name}】\n（平台未能抽取正文——{err}。"
                f"请如实告知用户读不到该附件，不要臆测其内容。）"
            )
            continue
        truncated = len(text) > MAX_CHARS_PER_FILE
        body = text[:MAX_CHARS_PER_FILE]
        if truncated:
            body += f"\n……（正文过长，已截断，全文 {len(text)} 字）"
        attached.append(
            {"file_id":rec["id"],"version":rec["version"],"sha256":rec["sha256"],"name": name, "format": fmt, "chars": len(text), "truncated": truncated, "error": None, **evidence}
        )
        blocks.append(f"【附件：{name}；file_id={rec.get('id', '')}】\n{body}")

    if not blocks:
        return msg, "", []
    reader.verify_all()
    block = "\n\n".join(blocks)
    return f"{msg}\n\n{block}", block, attached
