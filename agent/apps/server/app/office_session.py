"""Conversation Office gateway. Model supplies file IDs, never filesystem paths.

Format work belongs to the existing hosted file plugin. This gateway owns trusted
identity, file provenance, quotas and immutable output registration.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack

from dsh_plugin_runtime.file_access import scoped_file_access
from dsh_plugin_runtime.adapters import principal_from_account
from copy import deepcopy

from .office_data import cache_data, statistic_binding, bind_statistics
import hashlib
import copy
import json
import logging
import re
from .analysis_context import FILE_TEXT_CACHE
from .localization import LocaleSnapshot, resolve_locale, resolve_output_locales
from .model_projection import mark_public_result
from dsh_plugin_sdk.localization import normalize_message_metadata
from pathlib import Path
import tempfile
import threading
from functools import cached_property, wraps

_PAGE_COUNT = r"(?P<count>[1-9][0-9]?|100|[一二三四五六七八九十两])"
_EXACT_PAGE_REQUIREMENTS = (
    re.compile(r'(?:请)?(?:生成|制作|形成|写|输出)(?:一份|一个)?' + _PAGE_COUNT
               + r'\s*页(?:的)?(?:Word|word|DOCX)?(?:报告|文档|摘要)'),
    re.compile(r'(?:报告|文档|摘要)(?:必须|需要|要求|要)?(?:为|是)?' + _PAGE_COUNT + r'\s*页'),
)


_STATISTIC_SELECTOR = {'type':'object','properties':{'data_ref':{'type':'string'},'row':{'type':'integer','minimum':0},'column':{'type':'string'},'divisor':{'type':'number','exclusiveMinimum':0},'decimal_places':{'type':'integer','minimum':0,'maximum':6}},'required':['data_ref','column'],'additionalProperties':False}
TOOLS = [
    {"type": "function", "function": {"name": "read_office", "description": "按授权file_id读取文件。总结/分析用view=text，支持Word、PDF、文本、表格和演示文稿抽取，PDF先用page_start按10页读取，返回total_pages/next_page；offset/limit在该页组内按字符分页，先读完next_offset再切next_page。其他格式按字符分页；complete只代表本轮已读取全部可抽取文本，不包含图片OCR或排版理解。Excel业务内容用text；指定sheet/range只读取该工作表范围（省略range为A1:J50），按offset/next_offset续读，selection_complete仅表示该范围读完。view=workbook仅提供整本结构/公式核对，不含业务明细，不能代替内容读取。修改Word/Excel用structure取得位置、值/公式和content_hash。",
     "parameters": {"type": "object", "properties": {"file_id": {"type": "string"}, "view": {"type": "string", "enum": ["text", "structure", "workbook"]}, "page_start": {"type": "integer", "minimum": 1}, "sheet": {"type": "string"}, "range": {"type": "string"}, "offset": {"type": "integer", "minimum": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 32000}}, "required": ["file_id"]}}},
    {"type": "function", "function": {"name": "create_office", "description": "调用现有文件插件生成Word/Excel临时成果；仅用户明确要求保存或归档时，再调用save_file保存到个人空间。数据查询优先传query_data返回的data_ref，原始行由服务端填入，不能将预览样本编造为全量。Word若读取结果已有writing_method即已加载方法，否则先document_help按需读取插件写作与排版方法，自主判断用途；purpose描述目的，document_type可自由指定文种，layout和blocks组织可编辑结构，不把聊天直接塞入Word。生成后review_office核对成品，需整体重写时带parent_file_id与expected_hash生成新版本。Excel返回workbook_check核对全部工作表，普通生成只核对一次，有问题才定向修复；数值列合计不代表业务口径，formula_status=not_recalculated不得当计算通过。sheets.number_formats用列字母指定格式（如C:0.0%）；公式单元格用{type:formula,value:=SUM(A2:A10)}，普通等号文本不执行。统计正文使用statistics命名引用成功data_ref及字段，文本/表格填{{stat:名称}}，宿主核对来源并填数；Excel完整单元格引用保留数值类型。新小计先analyze_sheet，不能心算后手填。返回真实成果ID。",
     "parameters": {"type": "object", "properties": {"request_id":{"type":"string"}, "format": {"type": "string", "enum": ["docx", "xlsx"]}, "document_type": {"type":"string"}, "purpose":{"type":"string"}, "expected_pages":{"type":"integer","minimum":1,"maximum":100}, "layout":{"type":"object","properties":{"preset":{"type":"string","enum":["formal","official","editorial","plain","compact"]},"orientation":{"type":"string","enum":["portrait","landscape"]},"body_size":{"type":"number","minimum":10,"maximum":16},"title_size":{"type":"number","minimum":18,"maximum":28},"page_numbers":{"type":"boolean"}}}, "blocks":{"type":"array","items":{"type":"object","properties":{"type":{"type":"string","enum":["heading","paragraph","list","table","image","page_break"]},"text":{"type":"string"},"level":{"type":"integer","minimum":1,"maximum":6},"alignment":{"type":"string","enum":["left","center","right","justify"]},"items":{"type":"array","items":{"type":"string"}},"ordered":{"type":"boolean"},"rows":{"type":"array","items":{"type":"array","items":{}}},"caption":{"type":"string"},"file_id":{"type":"string","description":"已授权图片ID，仅image使用"},"width_cm":{"type":"number","exclusiveMinimum":0}},"required":["type"]}}, "parent_file_id":{"type":"string"}, "expected_hash":{"type":"string"}, "subtitle":{"type":"string"}, "recipient":{"type":"string"}, "issuer":{"type":"string"}, "date":{"type":"string"}, "summary":{"type":"string"}, "title": {"type": "string"}, "content": {"type": "string"}, "tables": {"type": "array", "items": {"type": "array", "items": {"type": "array", "items": {}}}}, "sheets": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}, "headers": {"type": "array", "items": {"type": "string"}}, "number_formats": {"type":"object", "additionalProperties":{"type":"string"}}, "rows": {"type": "array", "items": {"type": "array", "items": {}}}}}}, "data_ref": {"type": "string"}, "statistics": {"type":"object","maxProperties":32,"additionalProperties":_STATISTIC_SELECTOR}}, "required": ["format", "title"]}}},
    {"type": "function", "function": {"name": "edit_office", "description": "局部修改已读取的Word段落/表格或Excel单元格，另存新版本并保留原件。可选output_name指定含同格式扩展名的文件名（不可含路径）；省略沿用原名。把读取返回的content_hash放入expected_hash；docx下标从0开始，edits用target=paragraph/index/text或target=cell/table/row/column/text；xlsx用sheet/cell/value，可带expected_value。整体改稿、重排或缩成一页，用create_office并传parent_file_id和expected_hash。",
     "parameters": {"type": "object", "properties": {"request_id":{"type":"string"}, "file_id": {"type": "string"}, "expected_hash": {"type": "string"}, "output_name": {"type": "string", "minLength": 1, "maxLength": 105, "description": "新文件名，须含与原件一致的.docx或.xlsx扩展名，不可含路径"}, "edits": {"type": "array", "items": {"type": "object", "properties": {"target":{"type":"string","enum":["paragraph","cell"]},"index":{"type":"integer","minimum":0},"table":{"type":"integer","minimum":0},"row":{"type":"integer","minimum":0},"column":{"type":"integer","minimum":0},"text":{"type":"string"},"sheet":{"type":"string"},"cell":{"type":"string"},"value":{},"expected_value":{}}}}}, "required": ["file_id", "expected_hash", "edits"]}}},
]


def _tool(name, description, properties, required=()):
    return {'type':'function','function':{'name':name,'description':description,'parameters':{'type':'object','properties':properties,'required':list(required)}}}

TOOLS.extend([
    _tool('document_help','按需读取文件方法：无topic为原Word写作/排版方法；topic=read/convert/quality只取对应主题指导，不执行转换或证明已检查。',{'topic':{'type':'string'}}),
    _tool('review_office','检查授权Word的结构并渲染，返回分页文本、页数、空页或溢出问题；用next_page读完。不是视觉或事实验收，不得声称视觉已通过。',{'file_id':{'type':'string'},'page_start':{'type':'integer','minimum':1},'expected_pages':{'type':'integer','minimum':1,'maximum':100}},['file_id']),
    _tool('save_file','仅用户明确要求保存或归档时，把本人临时成果保存到个人空间；不复制文件，保留原file_id。生成或预览不代表保存授权。',{'file_id':{'type':'string'}},['file_id']),
    _tool('find_files','按名称搜索当前账号可见个人空间文件，返回稳定file_id；不读取其他账号私有文件。',{'query':{'type':'string'},'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':50}}),
    _tool('search_file','按file_id搜索字面词并返回片段和字符offset；PDF每次只查page_start起10页，用next_page继续，不能将单批无匹配当作全文无匹配；不传query列出章节标题。用read_office按offset续读。只代表可抽取文本，扫描件需要OCR。',{'file_id':{'type':'string'},'query':{'type':'string'},'page_start':{'type':'integer','minimum':1},'offset':{'type':'integer','minimum':0}},['file_id']),
    _tool('analyze_sheet','全量统计授权Excel/CSV工作表，column与group_by必须用读取结果中的实际表头名，不能用A/B等Excel坐标。按列分组、过滤（in/not_in为值数组；gt/gte/lt/lte支持数值及YYYY-MM-DD日期范围，日期按自然日比较）和count/count_distinct/sum/min/max/mean计算；公式未重算拒绝统计。count不传column计记录数，传column计非空值；count_distinct须指定column，计非空去重值，可同次计算；原始分组的条件/例外不得擅自合并。结果data_ref用于Word/Excel；来源版本和参数相同才复用，不同filters分别统计，不以预览估算全量。',{'file_id':{'type':'string'},'sheet':{'type':'string'},'group_by':{'type':'array','items':{'type':'string'}},'metrics':{'type':'array','items':{'type':'object','properties':{'column':{'type':'string'},'op':{'type':'string','enum':['count','count_distinct','sum','min','max','mean']}},'required':['op']}},'filters':{'type':'array','items':{'type':'object','properties':{'column':{'type':'string'},'op':{'type':'string','enum':['eq','ne','in','not_in','gt','gte','lt','lte']},'value':{}},'required':['column','op','value']}}},['file_id'])
])
_create_contract=next(t['function'] for t in TOOLS if t['function']['name']=='create_office')
_create_contract['parameters']['properties']['data_ref']['description']='完整导出该查询/统计结果，由宿主生成数据表和来源页；不要同时传sheets，不能以sheets替换此结果。自定义布局用sheets+statistics，并把data_ref放在statistics指标内。'
_create_contract['parameters']['properties']['statistics']['description']='命名指标引用：键须以英文字母开头，只含字母、数字、下划线，最多64字符；每个指标须在所生成模板中用{{stat:指标名}}消费。直接data_ref整表导出不必重复传statistics。'
_create_contract['parameters']['properties']['letterhead']={'type':'string','minLength':1,'maxLength':200,'description':'Word红头的发文机关标志文字；要求红头时填写，空模板可用机关名称占位。不编造机关，不用黑色文字模拟红头。'}
_create_contract['description']+=' Word红头模板用letterhead填写机关标志或模板占位，插件生成真实红色机关标志及分隔线。'
_create_contract['parameters']['properties'].update(
    output_locales={'type': 'array', 'minItems': 1, 'maxItems': 2,
                    'items': {'type': 'string', 'maxLength': 64},
                    'description': '有明确成品语言要求时填写，每件成果独立，第一种决定排版方向。省略沿用本轮回复语言。'},
    language_mode={'type': 'string', 'enum': ['single', 'bilingual'],
                   'description': '默认单语。明确要求双语时选 bilingual，并按顺序提供两种不同的 output_locales。'},
)
for _page_tool in (t['function'] for t in TOOLS if t['function']['name'] in ('create_office', 'review_office')):
    _page_tool['parameters']['properties']['page_requirement_quote'] = {
        'type': 'string', 'description': '仅精确页数要求时逐字引用用户原话，如“生成6页Word报告”或“报告必须为6页”。不引用阅读页码、否定、最多/至少/大约；未要求页数时省略。'}
    _page_tool['description'] += ' expected_pages仅为用户明确的精确页数，须同时提供page_requirement_quote；未指定时不自行设硬目标。'
READ_TOOLS={'read_office','find_files','search_file','analyze_sheet','document_help','review_office'}
TOOL_NAMES={t['function']['name'] for t in TOOLS}




def _with_public_files(method):
    @wraps(method)
    def scoped(self,*args,**kwargs):
        with self._public_file_scope():
            return method(self,*args,**kwargs)
    return scoped


class _OfficeProviderFailure(ValueError):
    """Carry bounded presentation data across the existing exception conversion."""
    def __init__(self,message,result):
        super().__init__(message)
        checked=normalize_message_metadata({'message_descriptor':result.get('message_descriptor')},'file')
        self.display_metadata=checked
        code=result.get('code')
        if isinstance(code,str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',code):
            self.display_metadata['code']=code


def _office_error(exc,body):
    if isinstance(exc,_OfficeProviderFailure):
        return mark_public_result({**body,**exc.display_metadata},'file')
    return body


class OfficeSession:
    def __init__(self, store, files_dir, call, principal, account, conversation_id, check_quota, *,
                 user_request=None, locale_snapshot: LocaleSnapshot | None = None):
        from .service_providers.library_office import HostedOfficeFiles
        self.call = call
        self.user_request = user_request
        self.locale_snapshot = locale_snapshot
        self.store = HostedOfficeFiles(principal_from_account(principal))
        self._file_stack = None
        self._snapshots = {}
        self.principal, self.account = principal, dict(account)
        self.account_resolver = None
        self._file_principal = principal_from_account(principal)
        self._authorized_file_ids = {}
        self.conversation_id, self.check_quota = conversation_id, check_quota
        self.sources, self.artifacts, self.completed = {}, [], {}
        self._write_lock = threading.RLock()
        self.reads, self._text_cache = {}, {}
        self._text_bindings = {}
        self.reviews = {}
        self.pending_updates = None
        self._review_cache = {}
        self._unavailable_reviews = {}
        self._document_method = None
        self._document_topics = {}
        self._writing_method_shared = False
        self._document_incompatible = False
        self._spreadsheet_incompatible = False

    @staticmethod
    def _valid_extraction(value):
        """Validate the public v1 quality contract without trusting malformed metadata."""
        if (not isinstance(value, dict) or type(value.get('schema_version')) is not int
                or value['schema_version'] != 1
                or value.get('status') not in ('complete', 'partial', 'needs_ocr', 'failed')):
            return False
        engine, validation = value.get('engine'), value.get('validation')
        if (not isinstance(engine, dict) or not all(isinstance(engine.get(k), str) and engine[k]
                                                  for k in ('name', 'version'))
                or not isinstance(validation, dict)
                or any(validation.get(k) not in ('performed', 'not_performed') for k in ('structure', 'human'))):
            return False
        warnings, omitted, coverage = (value.get(k) for k in ('warnings', 'omitted', 'coverage'))
        if not all(isinstance(v, list) for v in (warnings, omitted, coverage)):
            return False
        if any(not isinstance(w, dict) or not isinstance(w.get('position'), dict)
               or not all(isinstance(w.get(k), str) and w[k] for k in ('code', 'reason', 'next_step'))
               for w in warnings):
            return False
        if any(not isinstance(o, dict) or not isinstance(o.get('kind'), str) or not o['kind']
               or not isinstance(o.get('position'), dict) for o in omitted):
            return False
        for item in coverage:
            if (not isinstance(item, dict) or not isinstance(item.get('unit'), str) or not item['unit']
                    or type(item.get('truncated')) is not bool
                    or any(type(item.get(k)) is not int or item[k] < 0 for k in ('total', 'returned'))
                    or any(k not in item or (item[k] is not None and (type(item[k]) is not int or item[k] < 0))
                           for k in ('start', 'end', 'next'))):
                return False
            for key in ('pending', 'page_kinds'):
                if key in item and (not isinstance(item[key], list)
                                    or any(not isinstance(entry, dict) for entry in item[key])):
                    return False
        if value['status'] == 'complete' and (warnings or omitted
                or any(c['truncated'] or c.get('pending') for c in coverage)):
            return False
        try:
            json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
        except (TypeError, ValueError, UnicodeError, RecursionError):
            return False
        return True

    @staticmethod
    def _quality_receipt(record, digest, content):
        """Small trusted file binding survives model text-result truncation."""
        extraction = content.get('extraction')
        available = OfficeSession._valid_extraction(extraction)
        receipt = {'file_id':record['id'], 'content_hash':digest, 'available':available,
                   'status':extraction['status'] if available else 'unknown',
                   'scope':content.get('extraction_scope', 'not_reported')}
        if available:
            warnings = extraction.get('warnings', [])
            omitted = extraction.get('omitted', [])
            receipt.update(warning_codes=sorted({str(item.get('code', 'unknown'))[:80]
                           for item in warnings if isinstance(item, dict)})[:10],
                           warning_count=len(warnings), omitted_count=len(omitted),
                           human_validation=extraction.get('validation', {}).get('human', 'not_recorded'),
                           read_with='read_tool_result when truncated; read_office for authorized continuation')
        return receipt

    def _intake_options(self, record, path, args):
        # Trust persisted upload purpose, never a worker/model-supplied flag.
        if path.suffix.lower() != '.xlsx' or self.store.lifecycle(record['id']).get('policy') != 'excel-intake':
            return {**args, '_intake_bounded': False}
        return {**args, 'range': args.get('range') or 'A1:J50',
                'metadata_mode': 'bounded', '_intake_bounded': True}

    def _text_key(self, record, path, args, digest):
        return (self.store.namespace, self.account['tenant_id'], self.account['account_id'], record['id'], digest,
                'text-v6-intake' if args.get('_intake_bounded') else 'text-v5', str(args.get('sheet') or '') if path.suffix.lower() == '.xlsx' else '',
                str(args.get('range') or '') if path.suffix.lower() == '.xlsx' else '',
                self._text_bindings.get((record['id'], digest)),
                max(1, int(args.get('page_start', 1))) if path.suffix.lower() == '.pdf' else 0)

    @staticmethod
    def _provider_receipt(envelope):
        meta = envelope.get('meta') if isinstance(envelope.get('meta'), dict) else {}
        receipt = {key: deepcopy(meta[key]) for key in
                   ('engine', 'configuration_receipt', 'execution_source', 'read_receipt', 'usage') if key in meta}
        if 'execution_source' in envelope:
            receipt['execution_source'] = deepcopy(envelope['execution_source'])
        return receipt

    @classmethod
    def _read_binding(cls, envelope):
        """Only verified public config/source fields can qualify a reusable parse."""
        receipt = cls._provider_receipt(envelope)
        config = receipt.get('configuration_receipt')
        source = receipt.get('read_receipt') if 'read_receipt' in receipt else receipt.get('execution_source')
        if 'read_receipt' in receipt and (not isinstance(source, dict)
                or type(source.get('schema_version')) is not int or source['schema_version'] != 1
                or source.get('configuration_revision') != (config or {}).get('revision')
                or source.get('engine') != receipt.get('engine')):
            return None
        if (receipt.get('engine') not in ('native', 'markitdown') or not isinstance(config, dict)
                or config.get('service') != 'platform.plugin.settings.v1'
                or type(config.get('revision')) is not int or not isinstance(source, dict)
                or source.get('plugin_id') != 'file'
                or not all(isinstance(source.get(key), str) and source[key] for key in
                           ('plugin_version', 'manifest_sha256', 'instance_id'))
                or not re.fullmatch(r'[0-9a-f]{64}', source['manifest_sha256'])):
            return None
        return (receipt['engine'], config['revision'], source['plugin_id'], source['plugin_version'],
                source['manifest_sha256'], source['instance_id'])

    def _read_text(self, record, path, args, digest):
        args = self._intake_options(record, path, args)
        current = self._invoke({'action': 'info', 'path': str(path)}, with_receipt=True)
        provider_binding = self._read_binding(current)
        binding = ((self.account['tenant_id'], self.account['account_id'], *provider_binding)
                   if provider_binding is not None else None)
        scope = (record['id'], digest)
        if self._text_bindings.get(scope) != binding or binding is None:
            self.reads.pop(record['id'], None)
        self._text_bindings[scope] = binding
        key = self._text_key(record, path, args, digest)
        pdf = path.suffix.lower() == '.pdf'
        selected_xlsx = path.suffix.lower() == '.xlsx' and bool(args.get('sheet') or args.get('range'))
        metadata = {}
        cached = FILE_TEXT_CACHE.get(key) if binding is not None else None
        if binding is None:
            self._text_cache.pop(key, None)
        cache_hit = cached is not None or key in self._text_cache
        if cached is not None:
            self._text_cache[key] = cached
        if key not in self._text_cache:
            if selected_xlsx:
                response = self._invoke({'action': 'inspect_office', 'path': str(path),
                                         **{name: args[name] for name in ('sheet', 'range', 'metadata_mode') if name in args}},
                                        with_receipt=True)
                data = response['result']
                text = json.dumps(data.get('cells', []), ensure_ascii=False, default=str)
                metadata = {name: data[name] for name in
                            ('sheet', 'range', 'total_rows', 'total_columns', 'formula_status', 'metadata_complete') if name in data}
                if args.get('_intake_bounded'):
                    metadata.update(workbook_check_executed=False)
            else:
                response = self._invoke({'action': 'read', 'path': str(path),
                                         **({'page_start':key[-1], 'page_count':10, 'include_tables':False} if pdf else {})},
                                        with_receipt=True)
                data = response['result']
                text = data.get('text')
            if self._read_binding(response) != provider_binding:
                raise ValueError('file_configuration_or_source_changed')
            if data.get('pages') and isinstance(data['pages'], list):
                text = ('\n\n'.join(f"[第 {page.get('page', i + 1)} 页]\n{page.get('text', '')}" for i, page in enumerate(data['pages']))
                        if any(str(page.get('text') or '').strip() for page in data['pages']) else '')
            if text is None and (data.get('sheets') or data.get('pages')):
                text = json.dumps(data.get('sheets') or data.get('pages'), ensure_ascii=False, default=str)
            if not isinstance(text, str) or not text.strip():
                if not (pdf and data.get('total_pages')):
                    raise ValueError('no_extractable_text_use_ocr_or_another_source')
                text = ''
            if pdf:
                metadata = {k:data[k] for k in ('page_start','page_end','total_pages','next_page') if k in data}
            extraction = data.get('meta', {}).get('extraction') if isinstance(data.get('meta'), dict) else None
            if not self._valid_extraction(extraction):
                extraction = None
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError('file_source_changed')
            text = json.dumps({'text':text, 'metadata':metadata, 'extraction':extraction,
                               'provider_receipt':self._provider_receipt(response)}, ensure_ascii=False, default=str)
            self._text_cache[key] = text
            if binding is not None:
                FILE_TEXT_CACHE.put(key, text)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError('file_source_changed')
        envelope = json.loads(self._text_cache[key])
        text, metadata, extraction = envelope['text'], envelope['metadata'], envelope['extraction']
        if not self._valid_extraction(extraction):
            extraction = None
        quality_info = {'provider_receipt':deepcopy(envelope.get('provider_receipt', {})),
                        'extraction':extraction, 'extraction_available':extraction is not None,
                        'extraction_scope':'current_batch' if pdf else 'requested_range' if selected_xlsx else 'file_text_extraction'}
        if pdf and not text:
            coverage = self.reads.get(record['id'], {})
            if coverage.get('content_hash') != digest:
                coverage = {'file_id':record['id'], 'name':record['name'], 'content_hash':digest,
                            'total_pages':metadata['total_pages'], 'covered_pages':0, 'complete':False,
                            'scope':'extractable_text_only', **deepcopy(quality_info)}
            coverage = deepcopy(coverage)
            chunks = coverage.setdefault('page_chunks', {})
            chunks[str(key[-1])] = {'ranges':[], 'complete':False,
                                   'page_start':metadata['page_start'], 'page_end':metadata['page_end'],
                                   **deepcopy(quality_info)}
            coverage.update(deepcopy(quality_info))
            self.reads[record['id']] = coverage
            page_kinds = [page.get('kind') for span in (extraction or {}).get('coverage', [])
                          for page in span.get('page_kinds', [])]
            blank = bool(page_kinds) and all(kind == 'blank' for kind in page_kinds)
            needs_ocr = False if blank else True if extraction is None or extraction.get('status') == 'needs_ocr' else None
            warning = ('本批为空白页，无需OCR；原件视觉和业务内容仍未核验。' if blank else
                       '本批无可抽取文字；可继续next_page，检查质量报告和原页后决定是否需要公共OCR，不能视为已核验。')
            return {**metadata, **deepcopy(quality_info), 'text':'', 'offset':0, 'end_offset':0, 'total_characters':0,
                    'next_offset':None, 'coverage':deepcopy(coverage), 'cache_hit':cache_hit,
                    'scope':'extractable_text_only', 'needs_ocr':needs_ocr, 'warning':warning}
        start = max(0, int(args.get('offset', 0)))
        limit = max(1, min(32000, int(args.get('limit', 12000))))
        if start >= len(text):
            raise ValueError('offset_out_of_range')
        end = min(len(text), start + limit)
        old = self.reads.get(record['id'], {})
        selection = {name: metadata.get(name) for name in ('sheet', 'range')} if selected_xlsx else None
        if old.get('content_hash') != digest or old.get('selection') != selection: old = {}
        chunks = dict(old.get('page_chunks', {}))
        chunk_key = str(key[-1])
        ranges = chunks.get(chunk_key, {}).get('ranges', []) if pdf else old.get('ranges', [])
        merged = []
        for a, b in sorted([*ranges, [start, end]]):
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        covered = sum(b - a for a, b in merged)
        self.reads[record['id']] = {'file_id': record['id'], 'name': record['name'],
            'content_hash': digest, 'total_characters': len(text), 'covered_characters': covered,
            'ranges': merged, 'complete': covered == len(text) and not selected_xlsx,
            'scope':'extractable_text_only', **deepcopy(quality_info)}
        if selected_xlsx:
            self.reads[record['id']].update(selection=selection, selection_complete=covered == len(text),
                                           scope='requested_range')
        if pdf and metadata:
            chunks[chunk_key] = {'ranges':merged, 'complete':covered==len(text),
                                 'page_start':metadata['page_start'], 'page_end':metadata['page_end'],
                                 **deepcopy(quality_info)}
            seen = set()
            for chunk in chunks.values():
                if chunk['complete']:seen.update(range(chunk['page_start'],chunk['page_end']+1))
            self.reads[record['id']].update(page_chunks=chunks, total_pages=metadata['total_pages'],
                covered_pages=len(seen), complete=len(seen)==metadata['total_pages'], scope='extractable_text_only')
        return {**metadata, **deepcopy(quality_info), 'text': text[start:end], 'offset': start, 'end_offset': end,
                'total_characters': len(text), 'next_offset': end if end < len(text) else None,
                'coverage': deepcopy(self.reads[record['id']]), 'scope': 'requested_range' if selected_xlsx else 'extractable_text_only', 'cache_hit': cache_hit}

    def add_data(self, result, question, *, database_request=None):
        with self._write_scope():
            return cache_data(self.sources, result, question, database_request=database_request)
    def _authorize_database_exports(self,args):
        # Free-text and hand-entered rows can copy query previews without a data_ref.
        # Recheck every database source seen this turn, not just model-declared refs.
        refs = {ref for ref, source in self.sources.items() if 'database_request' in source}
        if isinstance(args.get('data_ref'),str):
            refs.add(args['data_ref'])
        statistics=args.get('statistics')
        if isinstance(statistics,dict):
            refs.update(value['data_ref'] for value in statistics.values()
                if isinstance(value,dict) and isinstance(value.get('data_ref'),str))
        for ref in refs:
            source=self.sources.get(ref)
            if source is None:
                raise ValueError('data_reference_not_found')
            self._validate_data_source(source)
            if 'database_request' not in source:
                continue
            request={**source['database_request'],'action':'query','export_mode':True,'purpose':'生成办公成果'}
            cancel=getattr(self,'database_cancel_event',None)
            result=(self.call('database','query',request,self.principal,{'cancel_event':cancel})
                    if cancel is not None else self.call('database','query',request,self.principal))
            if not result.get('ok'):
                raise ValueError(result.get('error') or 'database_export_forbidden')
            if result.get('items') != source['items'] or result.get('total') != source['total']:
                raise ValueError('database_result_changed_requery')


    def _file(self, fid, *, lease=True):
        self.store.principal=self._file_principal
        record=self.store.get(fid)
        if record is None:raise ValueError('file_not_found')
        if not lease:return record,Path(record['name'])
        if self._file_stack is None:raise ValueError('office_file_scope_required')
        previous=self._snapshots.get(fid)
        if previous is not None:
            snapshot,path=previous
            if self.store.access._identity(record,fid)!=self.store.access._identity(snapshot,fid):
                raise ValueError('file_changed')
        else:
            snapshot=self._file_stack.enter_context(self.store.access.snapshot(fid,self._file_principal,cancel_event=self.store.cancel_event))
            path=snapshot['path'];self._snapshots[fid]=(snapshot,path)
        self._authorized_file_ids[str(path.resolve())]=fid
        return record,path

    @_with_public_files
    def source_info(self, fid):
        """Authorized catalog identity without hashing or extracting file content."""
        record,path=self._file(fid, lease=False)
        result={'id':record['id'],'file_id':record['id'],'name':record['name'],'format':path.suffix[1:].lower(),
                'created_at':record.get('created_at')}
        state=self.store.lifecycle(fid)
        for key in ('version','lifecycle','conversation_id'):
            if key in state:result[key]=state[key]
        if state.get('artifact_id'):
            try:
                self._file(state['artifact_id'], lease=False);result['artifact_id']=state['artifact_id']
            except (ValueError,OSError):result['artifact_available']=False
        if state.get('parent_id'):
            try:
                self._file(state['parent_id'], lease=False);result['parent_id']=state['parent_id']
            except (ValueError,OSError):result['parent_available']=False
        catalog=self.store.version_catalog(fid)
        if catalog['artifact_version'] is not None:
            result['version']=catalog['artifact_version']
        versions=catalog['items']
        result['version_catalog_complete']=len(versions)<=50
        accessible=[]
        for version in versions[:50]:
            try:
                self._file(version['id'], lease=False);accessible.append(version)
            except (ValueError,OSError):continue
        if result['version_catalog_complete'] and accessible:
            highest=max(version.get('version',1) for version in accessible)
            latest=[version['id'] for version in accessible if version.get('version',1)==highest]
            if len(latest)==1:result['latest_file_id']=latest[0]
        return result

    @_with_public_files
    def source_version(self, fid):
        """Trusted public identity/version view; never expose a filesystem path."""
        record, path = self._file(fid)
        return {'id': record['id'], 'file_id': record['id'], 'name': record['name'],
                'format': path.suffix[1:].lower(), 'content_hash': hashlib.sha256(path.read_bytes()).hexdigest()}

    @_with_public_files
    def scalar_rule_source(self, fid, expected_hash):
        """Public authorized complete rule view, never general calculation evidence."""
        record,path=self._file(fid)
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        coverage=self.reads.get(fid,{})
        if (path.suffix.lower()!='.docx' or not expected_hash or digest!=expected_hash
                or coverage.get('content_hash')!=digest or coverage.get('complete') is not True):
            raise ValueError('scalar_complete_current_rule_required')
        extraction=coverage.get('extraction')
        if (not self._valid_extraction(extraction) or extraction.get('status')!='complete'
                or extraction.get('omitted')):
            raise ValueError('scalar_complete_current_rule_required')
        key=self._text_key(record,path,{},digest)
        envelope=json.loads(self._text_cache.get(key,'{}'))
        text=envelope.get('text')
        if not isinstance(text,str) or not text.strip() or len(text)>16000:
            raise ValueError('scalar_rule_text_unavailable')
        inspected=self._invoke({'action':'inspect_office','path':str(path),'limit':100,
                                'expected_source_sha256':digest})
        if inspected.get('format')!='docx' or inspected.get('table_count')!=0 or inspected.get('truncated') is not False:
            raise ValueError('scalar_rule_dataset_not_supported')
        # Recheck after worker use as well; never qualify stale cached text.
        if self.source_version(fid)['content_hash']!=digest:raise ValueError('scalar_rule_version_changed')
        return {'file_id':fid,'content_hash':digest,'text':text}

    @_with_public_files
    def source_status(self, ref):
        """Actual cached scope/version, not a model's preview or copied metadata."""
        source = self.sources.get(ref)
        if not source:
            return {'complete': False, 'error': 'data_reference_not_found'}
        total = source['total'] if source['total'] is not None else len(source['items'])
        meta = source['meta']
        complete = (type(total) is int and total == len(source['items']) and not source['truncated']
                    and not meta.get('truncated') and meta.get('data_scope') != 'partial')
        fid = meta.get('file_id')
        if fid:
            try:
                version = self.source_version(fid)
                complete = complete and bool(meta.get('content_hash')) and version['content_hash'] == meta['content_hash']
            except (ValueError, OSError):
                complete = False
        return {'complete': complete, 'returned_rows': len(source['items']), 'total_rows': total}

    def _invoke(self, payload, *, with_receipt=False):
        # Only IDs already resolved by this gateway can grant a read; recheck
        # visibility/lifecycle before each actual use. Raw model paths grant nothing.
        candidates = [payload.get('path')]
        candidates.extend(block.get('path') for block in payload.get('blocks', []) if isinstance(block, dict))
        reads = []
        for candidate in candidates:
            if not candidate:
                continue
            fid = self._authorized_file_ids.get(str(Path(candidate).resolve()))
            if fid:
                _, source = self._file(fid)
                reads.append(source)
        with scoped_file_access(self._file_principal, read_files=reads):
            result = self.call("file", "invoke", payload, self.principal,cancel_event=getattr(self,'database_cancel_event',None))
        if not result.get("ok"):
            error = str(result.get("error") or "unknown")[:250]
            if payload.get('action') in ('document_guide','review_docx') and any(marker in error for marker in ('未知动作','unsupported_action','unknown_action')):
                self._document_incompatible = True
                raise ValueError('document_plugin_upgrade_required')
            raise _OfficeProviderFailure("office_operation_failed: " + error,result)
        if with_receipt:
            return {**result, 'result': result.get('result') or {}}
        return result.get("result") or {}

    def writing_context(self):
        """Provide the public writing method once without another model round."""
        if self._writing_method_shared:
            return None
        try:
            guide=self._document_guide()
            method={key:guide[key] for key in ('version','writing_review','layout') if key in guide}
            if (type(method.get('version')) is not int or method.get('version')!=1 or not isinstance(method.get('writing_review'),dict)
                    or not isinstance(method.get('layout'),dict) or len(json.dumps(method,ensure_ascii=False,allow_nan=False))>8000):
                raise ValueError('document_method_unavailable')
        except (ValueError,OSError,TypeError):
            method={'ok':False,'error':'document_method_unavailable','read_with':'document_help'}
        self._writing_method_shared=True
        return copy.deepcopy(method)

    def _document_guide(self, topic=None):
        if isinstance(topic,str) and topic in ('read','convert','quality'):
            if topic not in self._document_topics:
                guide=self._invoke({'action':'document_guide','topic':topic})
                method=guide.get('method') if isinstance(guide,dict) else None
                if (not isinstance(guide,dict) or type(guide.get('version')) is not int or guide['version']!=1
                        or guide.get('topic')!=topic or guide.get('execution')!='guidance_only' or not isinstance(guide.get('source'),dict)
                        or not isinstance(method,dict) or not isinstance(method.get('purpose'),str)
                        or any(not isinstance(method.get(k),list) or any(not isinstance(v,str) for v in method[k]) for k in ('steps','checks','limits'))
                        or len(json.dumps(guide,ensure_ascii=False))>4000):
                    raise ValueError('document_method_topic_unavailable')
                self._document_topics[topic]=copy.deepcopy(guide)
            return copy.deepcopy(self._document_topics[topic])
        if self._document_incompatible:
            raise ValueError('document_plugin_upgrade_required')
        if self._document_method is None:
            try:
                guide = self._invoke({'action':'document_guide'})
            except ValueError as exc:
                if any(marker in str(exc) for marker in ('未知动作', 'unsupported_action', 'unknown_action')):
                    self._document_incompatible = True
                    raise ValueError('document_plugin_upgrade_required') from exc
                raise
            if not isinstance(guide, dict) or guide.get('version') != 1 or not guide.get('workflow'):
                self._document_incompatible = True
                raise ValueError('document_plugin_upgrade_required')
            self._document_method = guide
        return self._document_method

    def _metadata(self, fid, metadata=None):
        if metadata is not None:raise ValueError('office_metadata_is_immutable')
        return self.store.metadata(fid)

    def _page_metadata(self, fid, digest):
        metadata = dict(self._metadata(fid))
        review = self.reviews.get(fid) or metadata.get('document_review') or {}
        source = review.get('expected_pages_source')
        if (review.get('content_hash') == digest and isinstance(source, dict)
                and source.get('kind') == 'user_request'):
            metadata.update(expected_pages=review['expected_pages'], expected_pages_source=source)
        return metadata

    def _quoted_page_count(self, quote):
        if (not isinstance(quote, str) or not quote or self.user_request.count(quote) != 1):
            raise ValueError('page_requirement_user_quote_required')
        start = self.user_request.index(quote)
        clause = re.split(r'[，。！？；\n]', self.user_request[:start])[-1]
        suffix = re.split(r'[，。！？；\n]', self.user_request[start + len(quote):])[0]
        nearby = clause + quote + suffix
        if re.search(r'不|无需|勿|别|最多|至少|大约|左右|以内|以上|以下|上限|下限|第', nearby):
            raise ValueError('exact_page_requirement_required')
        match = next((match for pattern in _EXACT_PAGE_REQUIREMENTS
                      if (match := pattern.fullmatch(quote))), None)
        if match is None:
            raise ValueError('exact_page_requirement_required')
        value = match['count']
        return int(value) if value.isascii() else dict(zip('一二三四五六七八九十两', [1,2,3,4,5,6,7,8,9,10,2]))[value]

    @cached_property
    def page_requirement_quotes(self):
        """Offer only exact current quotes the existing page validator accepts."""
        if not self.user_request:
            return ()
        candidates = dict.fromkeys(
            match.group() for pattern in _EXACT_PAGE_REQUIREMENTS
            for match in pattern.finditer(self.user_request)
        )
        accepted = []
        for quote in candidates:
            try:
                self._quoted_page_count(quote)
            except ValueError:
                continue
            accepted.append(quote)
        return tuple(accepted)

    def _page_requirement(self, args, metadata, *, review=False):
        candidate = args.get('expected_pages')
        if candidate is not None and (type(candidate) is not int or not 1 <= candidate <= 100):
            raise ValueError('invalid_expected_pages')
        source = metadata.get('expected_pages_source')
        stored = metadata.get('expected_pages')
        if self.user_request is None:  # Compatibility for existing non-product callers.
            if review and stored is not None and candidate not in (None, stored):
                raise ValueError('page_requirement_conflict')
            return candidate if candidate is not None else stored, source
        if not isinstance(source, dict) or source.get('kind') != 'user_request':
            stored, source = None, None
        quote = args.get('page_requirement_quote')
        if quote is None:
            return stored, source
        count = self._quoted_page_count(quote)
        if candidate not in (None, count):
            raise ValueError('page_requirement_quote_mismatch')
        if review and stored is not None and stored != count:
            raise ValueError('page_requirement_conflict')
        return count, {'kind': 'user_request', 'quote': quote,
                       'request_sha256': hashlib.sha256(self.user_request.encode()).hexdigest()}

    def execute(self, name, args, *, include_writing_method=True):
        try:
            with self._write_scope():
                return self._execute_in_scope(name, args, include_writing_method=include_writing_method)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            hints={
                'office_data_layout_conflict':'Excel整表导出只传顶层data_ref；自定义模板使用sheets+statistics，data_ref放在statistics指标内。两种布局不能同时指定，本次未生成文件。',
                'invalid_statistic_name':'statistics键须以英文字母开头，只含字母、数字、下划线，最多64字符；中文含义放在正文或表头。',
                'unused_statistic_reference':'statistics每个指标必须在实际生成的模板内通过{{stat:指标名}}消费。直接data_ref整表导出无需重复声明statistics；显式sheets与顶层data_ref互斥。本次未生成文件。'}
            if str(exc) in hints:
                return {'ok':False,'error':str(exc),'hint':hints[str(exc)]}
            read_errors = {
                'office_operation_failed: file_read_failed': ('file_read_failed', '文件读取失败，请检查文件能否正常打开，修复或重新上传后再试。'),
                'office_operation_failed: file_read_dependency_unavailable': ('file_read_dependency_unavailable', '文件读取所需组件不可用，请联系管理员修复组件后再试。'),
            }
            if str(exc) in read_errors:
                code, message = read_errors[str(exc)]
                return _office_error(exc,{'ok': False, 'error': code, 'retryable': False, 'message': message})
            if str(exc) == 'spreadsheet_plugin_upgrade_required':
                return {'ok':False,'error':str(exc),'retryable':False,
                        'message':'运行中的文件插件尚不支持Excel完整核对，本轮不再创建版本；需DSH重载file插件后重试，不能把局部检查当全量验收。'}
            if str(exc) == 'document_plugin_upgrade_required':
                return {'ok':False,'error':str(exc),'retryable':False,
                        'message':'运行中的文件插件不支持新版文档契约。本轮停止生成/改写Word，不要反复创建版本；需DSH重载文件插件后重试。可在对话提供文本，但不得声称文档已完成。'}
            if str(exc)=='office_revision_limit':
                return {'ok':False,'error':str(exc),'retryable':False,'message':'本轮该Word已有初稿和一次修订，保留最新成果并说明未满足项，不再生成新版本。'}
            return _office_error(exc,{"ok": False, "error": str(exc)})

    def _execute_in_scope(self, name, args, *, include_writing_method=True):
        self._committed_result=None
        try:
            with self._public_file_scope():
                return self._execute(name,args, include_writing_method=include_writing_method)
        except Exception:
            if self._committed_result is None:
                raise
            # A confirmed publication remains a fact even if lease cleanup
            # fails afterwards. The budget provider retains its pending charge.
            logging.getLogger(__name__).exception('office cleanup failed after publication')
            result={**self._committed_result,'cleanup_pending':True,
                'warning':'成果已生成，临时文件清理待完成；不要重复生成。'}
            self.completed[(name,json.dumps(args,sort_keys=True,ensure_ascii=False))]=result
            return result

    def _execute(self, name, args, *, include_writing_method=True):
        if self.account_resolver is not None:
            live = self.account_resolver(self.account.get("account_id"))
            if not live or any(live.get(key)!=self.account.get(key) for key in ('tenant_id','account_id')):
                raise ValueError("trusted_current_account_required")
            self.account = dict(live)
            self.principal = principal_from_account(live)
            self._file_principal = self.principal
        if not self.account.get("account_id") or not self.account.get("tenant_id"):
            raise ValueError("trusted_account_required")
        if any(key in args for key in ("path", "output_path", "base64")):
            raise ValueError("use_file_id_not_path")
        if name == 'document_help':
            topic=args.get('topic')
            guide = self._document_guide(topic)
            if not isinstance(topic,str) or topic not in ('read','convert','quality'):
                self._writing_method_shared = True
            return {'ok':True, **guide}
        if name == 'review_office':
            record,path=self._file(str(args.get('file_id') or ''))
            self._document_guide()
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            expected, page_source = self._page_requirement(args, self._page_metadata(record['id'], digest), review=True)
            page_start = args.get('page_start', 1)
            if type(page_start) is not int or page_start < 1: raise ValueError('invalid_page_start')
            previous = self.reviews.get(record['id'])
            if previous and (previous.get('content_hash') != digest or previous.get('expected_pages') != expected):
                # A changed file/target must be rechecked even if bytes later
                # return to a previously seen hash. Never mix page coverage.
                self._review_cache = {k: v for k, v in self._review_cache.items() if k[0] != record['id']}
                self._unavailable_reviews = {k: v for k, v in self._unavailable_reviews.items() if k[0] != record['id']}
                self.reviews.pop(record['id'], None)
            scope = (record['id'], digest, expected)
            cache_key = (*scope, page_start)
            cached = self._unavailable_reviews.get(scope) or self._review_cache.get(cache_key)
            if cached is not None:
                return {**cached, 'covered_pages': self.reviews.get(record['id'], {}).get('covered_pages', cached['covered_pages']), 'reused': True}
            data=self._invoke({'action':'review_docx','path':str(path),'page_start':args.get('page_start',1),**({'expected_pages':expected} if expected is not None else {})})
            old=self.reviews.get(record['id'],{})
            covered=set(old.get('covered_pages',[])) if old.get('content_hash')==digest else set()
            covered.update(p['page'] for p in data.get('pages',[]))
            review={'content_hash':digest,'render_status':data.get('render_status'),
                    'visual_status':'not_reviewed','covered_pages':sorted(covered),
                    'total_pages':data.get('total_pages'),
                    'issues':list(dict.fromkeys([*(old.get('issues',[]) if old.get('content_hash')==digest else []),*data.get('issues',[])]))}
            if expected is not None:
                review['expected_pages']=expected
                if page_source is not None:review['expected_pages_source']=page_source
                actual=review.get('total_pages')
                if actual is not None and actual!=expected:review['issues'].append(f'目标{expected}页，实际{actual}页')
            self.reviews[record['id']]=review
            for artifact in self.artifacts:
                if artifact['id']==record['id']:
                    artifact.update(document_review=review,render_status=data.get('render_status'))
                    if expected is not None:
                        artifact['expected_pages']=expected
                        if page_source is not None:artifact['expected_pages_source']=page_source
                    elif self.user_request is not None:
                        artifact.pop('expected_pages', None)
                        artifact.pop('expected_pages_source', None)
            self.store.review(record['id'],review)
            response = {'ok':True,'file_id':record['id'],'content_hash':digest,**data,'covered_pages':review['covered_pages']}
            if data.get('render_status') == 'unavailable':
                response.update(retryable=False, message='本轮渲染能力不可用；同一文件无需换页或重复检查。保留原文件并说明分页未验证，继续处理可修的内容缺口。')
                self._unavailable_reviews[scope] = response
            self._review_cache[cache_key] = response
            return response

        if name == 'find_files':
            query = str(args.get('query') or '').casefold()
            items = [r for r in self.store.list_all(self.account['tenant_id'])
                     if (r.get('owner_account_id') == self.account['account_id'] or r.get('shared'))
                     and r.get('lifecycle') == 'saved'
                     and query in r['name'].casefold()]
            start=max(0,int(args.get('offset',0)));limit=max(1,min(50,int(args.get('limit',20))))
            return {'ok':True,'items':[{'file_id':r['id'],'name':r['name']} for r in items[start:start+limit]],'total':len(items),
                    'next_offset':start+limit if start+limit<len(items) else None}
        if name in ('search_file','analyze_sheet'):
            record,path=self._file(str(args.get('file_id') or ''))
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            if name=='analyze_sheet':
                if self._intake_options(record, path, {}).get('_intake_bounded') and (
                        not isinstance(args.get('sheet'), str) or not args['sheet'].strip()
                        or not isinstance(args.get('metrics'), list) or not args['metrics']):
                    raise ValueError('excel_intake_explicit_sheet_and_metrics_required')
                payload={k:args[k] for k in ('sheet','group_by','metrics','filters') if k in args}
                if self._intake_options(record, path, {}).get('_intake_bounded'):
                    payload['bounded_read'] = True
                data=self._invoke({'action':'analyze_sheet','path':str(path),**payload})
                ref=self.add_data({'ok':True,**data,'meta':{'file_id':record['id'],'content_hash':digest,'file_version':record.get('version'),**payload,
                    'calculation_scope':data.get('scope')}}, '工作表统计：'+record['name'])
                return {'ok':True,**data,'items':data['items'],'data_ref':ref,'content_hash':digest}
            # Reuse extraction without falsely crediting the entire file as read.
            args=self._intake_options(record,path,args)
            previous=self.reads.get(record['id'])
            try:
                info=self._read_text(record,path,{**args,'offset':0,'limit':1},digest)
            finally:
                if previous is None:self.reads.pop(record['id'],None)
                else:self.reads[record['id']]=previous
            key=self._text_key(record,path,args,digest)
            text=json.loads(self._text_cache[key])['text']
            query=str(args.get('query') or '')
            start=max(0,int(args.get('offset',0)));hits=[]
            pattern=re.compile(re.escape(query),re.IGNORECASE) if query else re.compile(r'(?m)^(?:#{1,6}\s+|第[^\n]{1,20}[章节篇部分]|\d+(?:\.\d+)*[、. ]).{0,120}')
            for match in pattern.finditer(text,start):
                offset=max(0,match.start()-80)
                hits.append({'offset':offset,'match_offset':match.start(),'text':text[offset:match.end()+180]})
                if len(hits)>=20:break
            return {'ok':True,'file_id':record['id'],'content_hash':digest,'items':hits,'total_characters':len(text),
                    'file_quality':self._quality_receipt(record, digest, info),
                    **{k:info[k] for k in ('page_start','page_end','total_pages','next_page','needs_ocr','warning','extraction','extraction_available',
                                             'sheet','range','metadata_complete','workbook_check_executed') if k in info},
                    'next_offset':match.end() if len(hits)==20 else None,'cache_hit':info['cache_hit'],'scope':'matching_extractable_text_only'}
        if name == "read_office":
            args = {key: value for key, value in args.items() if value is not None or key not in ("offset", "limit", "page_start")}
            record, path = self._file(str(args.get("file_id") or ""))
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            args = self._intake_options(record, path, args)
            intake = args.get('_intake_bounded', False)
            payload = {k: args[k] for k in ("sheet", "range", "offset", "limit", "view", "metadata_mode") if k in args}
            if intake:
                # view=workbook is a legacy full-scan branch in the file plugin.
                payload.pop('view', None)
            if args.get('view') == 'text' or path.suffix.lower() not in ('.docx', '.xlsx'):
                data = self._read_text(record, path, args, digest)
            else:
                workbook_view = args.get('view') == 'workbook' and path.suffix.lower() == '.xlsx' and not intake
                if workbook_view and self._spreadsheet_incompatible:
                    raise ValueError('spreadsheet_plugin_upgrade_required')
                data = self._invoke({"action": "inspect_office", "path": str(path), **payload})
                if workbook_view:
                    audit = data.get('workbook_check')
                    if (not isinstance(audit, dict) or audit.get('scope') != 'entire_workbook'
                            or audit.get('status') not in ('checked', 'issues_found')
                            or not isinstance(audit.get('sheets'), list)
                            or not isinstance(audit.get('errors'), list)):
                        self._spreadsheet_incompatible = True
                        raise ValueError('spreadsheet_plugin_upgrade_required')
            if intake:
                data.update(workbook_check_executed=False,
                            warning='仅检查所选Sheet的有限选区，未执行整本工作簿检查。')
            response = {"ok": True, "file_id": record["id"], "content_hash": digest, "content": data,
                        "file_quality":self._quality_receipt(record, digest, data)}
            if include_writing_method and path.suffix.lower() == '.docx':
                method=self.writing_context()
                if method is not None:response['writing_method']=method
            return response
        if name not in ("create_office", "edit_office", "save_file"):
            raise ValueError("unknown_office_tool")
        permissions = set(self.account.get("permissions") or [])
        if not permissions.intersection({"task:run", "platform:admin"}):
            raise ValueError("office_write_forbidden")
        if not permissions.intersection({"data:export", "platform:admin"}):
            raise ValueError("data_export_forbidden")
        if name=='create_office' and args.get('format')=='xlsx' and args.get('data_ref') and 'sheets' in args:
            raise ValueError('office_data_layout_conflict')
        if name == "save_file":
            record, _ = self._file(str(args.get('file_id') or ''))
            if record.get('owner_account_id') != self.account['account_id']:
                raise ValueError('file_not_found')
            result = self.store.save_file(record['id'])
            if result is None:
                raise ValueError('file_expired')
            return {'ok':True,'file':result}
        if name == 'create_office' and args.get('format') == 'docx':
            self._document_guide()
        elif name == 'edit_office':
            _, edit_path = self._file(str(args.get('file_id') or ''))
            if edit_path.suffix.lower() == '.docx':
                self._document_guide()
        with self._write_scope():
            self._authorize_database_exports(args)
            signature = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))
            if signature in self.completed:
                cached=self.completed[signature]
                self._file(cached['artifact']['id'])
                return {**cached, "reused": True}
            parent_id=args.get('parent_file_id') if name=='create_office' else args.get('file_id')
            chain={a['id']:a for a in self.artifacts if a.get('format')=='docx'}
            count=0
            while parent_id in chain:
                count+=1;parent_id=chain[parent_id].get('parent_id')
            if count>=2:raise ValueError('office_revision_limit')
            result = self._write(name, args, permissions)
            self.completed[signature] = result
            return result

    @_with_public_files
    def quality_gaps(self, file_ids=None, *, repairable_only=False):
        replaced={a.get('parent_id') for a in self.artifacts}
        gaps=[]
        for artifact in self.artifacts:
            if artifact.get('format')!='docx' or artifact['id'] in replaced or (file_ids is not None and artifact['id'] not in file_ids):continue
            review=self.reviews.get(artifact['id'])
            if not review:
                gaps.append(artifact['name']+'：尚未review_office检查成品')
            elif review.get('content_hash')!=artifact.get('content_hash'):
                gaps.append(artifact['name']+'：检查对应旧版本，须重新检查当前成果')
            elif review.get('render_status')!='rendered':
                if not (repairable_only and review.get('render_status') == 'unavailable'):
                    gaps.append(artifact['name']+'：排版检查不可用，请明确说明')
                if review.get('issues'):
                    gaps.append(artifact['name']+'：'+ '；'.join(review['issues']))
            elif len(review['covered_pages'])!=review.get('total_pages'):
                gaps.append(artifact['name']+'：未检查所有分页，请用review_office的page_start继续')
            elif artifact.get('expected_pages') is not None and review.get('total_pages')!=artifact['expected_pages']:
                gaps.append(artifact['name']+f'：目标{artifact["expected_pages"]}页，实际{review.get("total_pages")}页')
            elif review['issues']:
                gaps.append(artifact['name']+'：'+ '；'.join(review['issues']))
        return gaps

    def _validate_data_source(self, source):
        metadata=source['meta'];fid=metadata.get('file_id')
        if fid:
            record,path=self._file(fid)
            if (not metadata.get('content_hash')
                    or hashlib.sha256(path.read_bytes()).hexdigest()!=metadata['content_hash']
                    or metadata.get('file_version',record.get('version'))!=record.get('version')):
                raise ValueError('statistic_source_changed_recalculate')

    def _statistic_binding(self, specification):
        return statistic_binding(self.sources, specification, self._validate_data_source)
    def _bind_statistics(self, payload, bindings, fmt):
        return bind_statistics(payload, bindings, fmt, self._statistic_binding)

    def _write(self, name, args, permissions):
        parent = None
        output_name = None
        metadata = {"conversation_id": self.conversation_id, "data_scope": "user_or_model_supplied"}
        consumed = set()
        output_language = {}
        explicit_language = False
        if name == "edit_office":
            parent, source = self._file(str(args.get("file_id") or ""))
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            if not args.get("expected_hash") or args["expected_hash"] != digest:
                raise ValueError("file_version_conflict_read_again")
            fmt, title = source.suffix[1:].lower(), Path(parent["name"]).stem
            if "output_name" in args:
                output_name = args["output_name"]
                if (not isinstance(output_name, str) or not output_name
                        or output_name != output_name.strip()
                        or any(c in output_name for c in '/\\\x00')
                        or any(ord(c) < 32 or ord(c) == 127 for c in output_name)
                        or Path(output_name).suffix.lower() != f".{fmt}"):
                    raise ValueError("invalid_office_output_name")
                title = Path(output_name).stem
            metadata.update(self._page_metadata(parent["id"], hashlib.sha256(source.read_bytes()).hexdigest()))
            metadata.update(parent_id=parent["id"], conversation_id=self.conversation_id)
            metadata.pop("document_review",None)
            payload = {"action": "edit_office", "path": str(source), "edits": args.get("edits")}
        else:
            fmt, title = args.get("format"), str(args.get("title") or "办公成果").strip()
            payload = {k: args[k] for k in ("content", "tables", "sheets", "document_type", "letterhead", "subtitle", "recipient", "issuer", "date", "summary", "purpose", "blocks", "layout") if k in args}
            payload.update(action=f"generate_{fmt}", title=title)
            if args.get('parent_file_id'):
                parent,source=self._file(str(args['parent_file_id']))
                if hashlib.sha256(source.read_bytes()).hexdigest()!=args.get('expected_hash'):
                    raise ValueError('file_version_conflict_read_again')
                metadata.update(self._page_metadata(parent['id'], hashlib.sha256(source.read_bytes()).hexdigest()))
                metadata.update(parent_id=parent['id'],conversation_id=self.conversation_id)
                metadata.pop('document_review',None)
            for key in ('output_locales', 'language_mode'):
                metadata.pop(key, None)
            explicit_language = 'output_locales' in args or 'language_mode' in args
            if explicit_language or self.locale_snapshot is not None:
                if 'output_locales' in args and args['output_locales'] is None:
                    raise ValueError('invalid_output_languages')
                mode = args.get('language_mode', 'single')
                snapshot = self.locale_snapshot or resolve_locale(None)
                locales = resolve_output_locales(snapshot, args.get('output_locales'), mode)
                output_language = {'output_locales': list(locales), 'language_mode': mode}
                payload.update(output_language)
            resolved=[]
            for block in payload.get('blocks') or []:
                if not isinstance(block,dict):raise ValueError('invalid_document_block')
                if any(k in block for k in ('path','output_path','base64')):raise ValueError('use_file_id_not_path')
                block=dict(block)
                if block.get('type')=='image':
                    image_record,image_path=self._file(str(block.pop('file_id','')))
                    if image_path.suffix.lower() not in ('.png','.jpg','.jpeg'):raise ValueError('document_image_requires_png_or_jpeg')
                    block['path']=str(image_path)
                resolved.append(block)
            if 'blocks' in payload:payload['blocks']=resolved

            if args.get("data_ref"):
                if not permissions.intersection({"data:export", "platform:admin"}):
                    raise ValueError("data_export_forbidden")
                data = self.sources.get(args["data_ref"])
                if data is None:
                    raise ValueError("data_reference_not_found")
                items = data["items"]
                if any(not isinstance(row, dict) for row in items):
                    raise ValueError("query_rows_must_be_objects")
                headers = list(dict.fromkeys(k for row in items for k in row))
                rows = [[json.dumps(row.get(k), ensure_ascii=False) if isinstance(row.get(k), (dict, list)) else row.get(k) for k in headers] for row in items]
                total = data["total"] if data["total"] is not None else len(items)
                metadata.update(data_ref=args["data_ref"], query=data["question"], query_meta=data["meta"],
                                returned_rows=len(items), total_rows=total,
                                data_scope="partial" if data["truncated"] or total != len(items) else "returned_result")
                consumed.add(args["data_ref"])
                if fmt == "xlsx":
                    payload["sheets"] = [{"name": "数据", "headers": headers, "rows": rows},
                        {"name": "来源与范围", "rows": [["问题", data["question"]], ["返回行数", len(items)],
                                                          ["报告总行数", total], ["范围", metadata["data_scope"]]]}]
                else:
                    payload["tables"] = [[headers, *rows[:100]]] if headers else []
                    metadata["document_table_rows"] = min(100, len(rows))
                    note = f"数据来源：{data['question']}。本次查询返回{len(items)}行，报告总行数{total}；本文件展示前{min(100, len(rows))}行。"
                    payload["content"] = str(payload.get("content") or "") + "\n\n" + note
                    if len(rows) > 100:
                        metadata["data_scope"] = "partial"
        metadata.pop('statistics_bindings',None)
        if 'statistics' in args:
            if name!='create_office':raise ValueError('statistics_requires_create_office')
            payload,bound=self._bind_statistics(payload,args['statistics'],fmt)
            metadata['statistics_bindings']=bound
            consumed.update(binding['data_ref'] for binding in bound.values())
            title=payload['title']
        # Always overwrite inherited provenance with only this writer's actual inputs.
        metadata['consumed_data_refs'] = sorted(consumed)
        expected, page_source = self._page_requirement(args, metadata)
        if self.user_request is not None:
            metadata.pop('expected_pages', None)
            metadata.pop('expected_pages_source', None)
        if expected is not None:
            if fmt!='docx' or type(expected) is not int or not 1<=expected<=100:raise ValueError('invalid_expected_pages')
            metadata['expected_pages']=expected
            if page_source is not None:metadata['expected_pages_source']=page_source
        if fmt=='docx' and name=='create_office':
            layout=args.get('layout') or {}
            if not isinstance(layout,dict) or set(layout)-{'preset','orientation','body_size','title_size','page_numbers'}:
                raise ValueError('office_layout_invalid')
            for key,low,high in [('body_size',10,16),('title_size',18,28)]:
                if key in layout and (type(layout[key]) not in (int,float) or not low<=layout[key]<=high):raise ValueError('office_layout_invalid')
            if layout.get('preset','editorial') not in ('formal','official','editorial','plain','compact') or layout.get('orientation','portrait') not in ('portrait','landscape'):raise ValueError('office_layout_invalid')
        if fmt not in ("docx", "xlsx"):
            raise ValueError("unsupported_office_format")
        if fmt == 'xlsx' and self._spreadsheet_incompatible:
            raise ValueError('spreadsheet_plugin_upgrade_required')
        if not title or len(title) > 100 or any(c in title for c in '/\\\x00') or title in (".", ".."):
            raise ValueError("invalid_file_title")
        if len(json.dumps(payload, ensure_ascii=False, default=str)) > 4_000_000:
            raise ValueError("office_payload_too_large")
        # The plugin writes only into a server-owned temporary directory.
        from .file_snapshot_budget import snapshot_budget
        holder=[None]
        def deleted():
            return holder[0] is None or not holder[0].exists() and not holder[0].is_symlink()
        with snapshot_budget(self._file_principal,0,deleted,cancel_event=getattr(self,'database_cancel_event',None),authorize=self._output_authorized) as output_charge:
            with tempfile.TemporaryDirectory(prefix="dsh-office-") as temporary, ExitStack() as file_scope:
                holder[0]=Path(temporary)
                output_charge.register_directory(holder[0])
                target = Path(temporary) / f"result.{fmt}"
                file_scope.enter_context(scoped_file_access(self._file_principal, read_files=[target], write_files=[target],output_budget=output_charge))
                payload["output_path"] = str(target)
                produced = self._invoke(payload)
                if output_language:
                    receipt = {key: produced[key] for key in output_language if key in produced}
                    if receipt == output_language:
                        metadata.update(receipt)
                    elif explicit_language or receipt:
                        raise ValueError('office_output_language_contract_unavailable')
                if fmt == 'xlsx':
                    audit = produced.get('workbook_check')
                    if not isinstance(audit,dict) or audit.get('scope')!='entire_workbook' or not audit.get('saved_values_verified'):
                        self._spreadsheet_incompatible = True
                        raise ValueError('spreadsheet_plugin_upgrade_required')
                    if audit.get('status')!='checked' or audit.get('errors'):
                        raise ValueError('spreadsheet_check_failed')
                    metadata['workbook_check'] = audit
                if not target.is_file() or target.stat().st_size == 0:
                    raise ValueError("office_output_missing")
                if fmt != 'xlsx':
                    self._invoke({"action": "inspect_office", "path": str(target)})
                content = target.read_bytes()
                digest=hashlib.sha256(content).hexdigest()
                metadata.update(content_hash=digest,format=fmt,render_status='not_rendered')
                if fmt=='xlsx':metadata['formula_status']=audit['formula_status']
                self._validate_snapshots()
                parent_snapshot=self._snapshots.get(metadata.get('parent_id'))
                parent_guard=({'expected_parent_file_version':parent_snapshot[0]['version'],
                    'expected_parent_sha256':parent_snapshot[0]['sha256']} if parent_snapshot else {})
                record=self.store.publish(output_name or f'{title}.{fmt}',content,
                    conversation_id=self.conversation_id,metadata=metadata,parent_file_id=metadata.get('parent_id'),**parent_guard)
                self._publication_committed=True
                metadata.update(lifecycle=record['lifecycle'],artifact_id=record['artifact_id'],
                    version=record['artifact_version'])
                artifact = {**metadata, "id": record["id"], "name": record["name"], "file_id": record["id"], "file_name": record["name"]}
                self.artifacts.append(artifact)
                self._committed_result={"ok":True,"artifact":artifact}
        return self._committed_result

    @contextmanager
    def _write_scope(self):
        cancel=getattr(self,'database_cancel_event',None)
        while True:
            if cancel is not None and cancel.is_set():
                raise ValueError('cancelled')
            if self._write_lock.acquire(timeout=0.05):
                break
        try:
            if cancel is not None and cancel.is_set():
                raise ValueError('cancelled')
            yield
        finally:
            self._write_lock.release()

    def _validate_snapshots(self):
        for fid,(snapshot,path) in self._snapshots.items():
            fresh=self.store.access.invoke({'action':'describe','file_ref':fid},self._file_principal,
                cancel_event=self.store.cancel_event)
            if self.store.access._identity(fresh,fid)!=self.store.access._identity(snapshot,fid):
                raise ValueError('file_changed')

    @contextmanager
    def _public_file_scope(self):
        # The lock covers scope creation as well as generation: another thread
        # must not mistake an active session's leases for its own nested call.
        with self._write_scope():
            if self._file_stack is not None:
                yield
                return
            with ExitStack() as stack:
                self.store.cancel_event=getattr(self,'database_cancel_event',None)
                self._file_stack=stack;self._snapshots={};self._publication_committed=False
                previous_sources=set(self.sources)
                try:
                    yield
                    if not self._publication_committed:
                        self._validate_snapshots()
                except BaseException:
                    for ref in self.sources.keys()-previous_sources:
                        self.sources.pop(ref,None)
                    raise
                finally:
                    self._file_stack=None;self._snapshots={};self._authorized_file_ids={}

    def _output_authorized(self):
        if self.account_resolver is not None:
            live=self.account_resolver(self._file_principal.account_id)
            if (not live or live.get('tenant_id')!=self._file_principal.tenant_id
                    or live.get('account_id')!=self._file_principal.account_id
                    or not self._file_principal.permissions.issubset(live.get('permissions') or [])):
                return False
        from .hosting import get_host
        access=get_host().services.get('plugin_access')
        return access is not None and all(access.check(pid,self._file_principal) is True
            for pid in ('file','resource-library'))

