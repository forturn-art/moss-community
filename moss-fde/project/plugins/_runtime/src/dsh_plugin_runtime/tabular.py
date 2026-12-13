"""Trusted seekable table streams; no paths, identity grants or business inference.

The caller owns the authorized stream. CSV decoding is strict over the full
source; selected content is bounded independently of the one-GiB input limit.
"""
import csv
import io
import json
import posixpath
import time
from contextlib import contextmanager
from pathlib import Path
from xml.etree import ElementTree as ET

from .office import _SafeXMLReader
from .office_archive import OfficeArchive

MAX_INPUT_BYTES = 2 * 1024**3
MAX_SELECTED_BYTES = 8*1024**2
MAX_FIELD_CHARS = 65536
NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
RNS = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'


@contextmanager
def open_csv_stream(stream, *, check=lambda: None):
    """Strict original CSV decoder shared with file's path adapter; never close owner FD."""
    stream.seek(0);bom=stream.read(4)
    encodings=(['utf-32'] if bom.startswith((b'\xff\xfe\x00\x00',b'\x00\x00\xfe\xff'))
               else ['utf-16'] if bom.startswith((b'\xff\xfe',b'\xfe\xff'))
               else ['utf-8-sig','gb18030'])
    for encoding in encodings:
        stream.seek(0);handle=io.TextIOWrapper(stream,encoding=encoding,newline='')
        try:
            while chunk:=handle.read(65536):
                check()
                if '\x00' in chunk:raise UnicodeError('nul_in_csv_text')
            handle.seek(0)
        except UnicodeError:
            handle.detach();continue
        except BaseException:
            handle.detach();raise
        try:yield handle
        finally:handle.detach()
        return
    raise ValueError('unsupported_csv_encoding')


class TabularStream:
    def __init__(self, filename, stream, options=None, *, preprocessing=False):
        from openpyxl.utils.cell import range_boundaries
        self.preprocessing=preprocessing
        self.stream=stream;self.options=dict(options or {});self.archive=None;self.csv_context=None;self.handle=None
        self.deadline=time.monotonic()+30;self.mode=self.options.get('mode','scan' if preprocessing else 'preview')
        if self.mode not in ('preview','scan'):raise ValueError('invalid_tabular_mode')
        self.check();stream.seek(0,2)
        if stream.tell()>MAX_INPUT_BYTES:raise ValueError('source_too_large')
        stream.seek(0)
        self.region=self.options.get('range') or ('A1:XFD1048576' if preprocessing else 'A1:J50' if self.mode=='preview' else 'A1:IV100001')
        self.left,self.top,self.right,self.bottom=range_boundaries(self.region)
        if not all(type(v) is int and v>0 for v in (self.left,self.top,self.right,self.bottom)) or self.left>self.right or self.top>self.bottom or self.right>16384 or self.bottom>(2**53-1 if Path(filename).suffix.lower()=='.csv' else 1048576):
            raise ValueError('invalid_cell_range')
        if not preprocessing and self.mode=='preview' and (self.right-self.left+1)*(self.bottom-self.top+1)>10000:raise ValueError('invalid_cell_range')
        if not preprocessing and self.mode=='scan' and (self.bottom-self.top+1>100001 or self.right-self.left+1>256):raise ValueError('import_scope_limit')
        self.metadata={'format':Path(filename).suffix.lower()[1:],'range':self.region,'sheet':'CSV','sheets':['CSV'],
                       'metadata_complete':False,'full_scan_performed':False,'total_rows':None,'total_columns':None,
                       'merged_ranges':None,'hidden_rows':None,'hidden_columns':None,'calculation_properties':{},
                       'formula_status':'not_recalculated','scope':'requested_range'}
        self.used=0;self.closed=False
        try:
            if self.metadata['format']=='csv':
                if self.options.get('sheet') not in (None,'CSV'):raise ValueError('sheet_not_found')
                self.csv_context=open_csv_stream(stream,check=self.check);self.handle=self.csv_context.__enter__()
                self.metadata['encoding']=self.handle.encoding
            elif self.metadata['format']=='xlsx':self._xlsx_open()
            else:raise ValueError('unsupported_tabular_format')
        except BaseException:self.close();raise

    def check(self):
        if self.options.get('cancel_check',lambda:False)():raise ValueError('request_cancelled')
        if time.monotonic()>self.deadline:raise ValueError('tabular_scan_timeout')

    def _charge(self,cell):
        self.check();self.used+=len(json.dumps(cell,ensure_ascii=False).encode())
        if self.used>MAX_SELECTED_BYTES:raise ValueError('selected_range_bytes_limit')
        return cell

    def _csv_cells(self):
        from openpyxl.utils.cell import get_column_letter
        # Bound each physical line before csv.reader may allocate a logical row;
        # quote-aware total record budget also catches multiline quoted fields.
        def lines():
            record=0;quoted=False
            while True:
                line=self.handle.readline(MAX_FIELD_CHARS+2)
                if not line:break
                self.check()
                if len(line)>MAX_FIELD_CHARS:raise ValueError('csv_field_limit')
                record+=len(line)
                if record>MAX_FIELD_CHARS:raise ValueError('csv_field_limit')
                quoted=quoted ^ bool(line.count('"')%2)
                yield line
                if not quoted:record=0
        count=width=0;complete=True
        if self.preprocessing:self.bottom=2**53
        try:
            for rn,row in enumerate(csv.reader(lines(),strict=True),1):
                self.check()
                if self.preprocessing:self.used=0
                if rn>self.bottom:complete=False;break
                count=rn;width=max(width,len(row))
                if len(row)>16384:raise ValueError('csv_column_limit')
                if self.top<=rn:
                    for cn in range(self.left,min(self.right,len(row))+1):
                        value=row[cn-1]
                        if value!='':yield self._charge({'cell':f'{get_column_letter(cn)}{rn}','value':value,'type':'s','xml_type':'str','raw_value':value,'number_format':'General'})
        except csv.Error as exc:raise ValueError('invalid_csv:'+str(exc)) from None
        self.metadata.update(total_rows=count,total_columns=width,selection_complete=True,
                             full_scan_performed=complete,metadata_complete=complete)
        if self.mode=='preview':self.metadata['metadata_complete']=False
        if self.mode=='scan' and not self.options.get('range') and not complete:raise ValueError('import_scope_limit')

    def _xlsx_open(self):
        self.archive=OfficeArchive(self.stream,check_declared_total=False)
        def document(path):
            info=self.archive.getinfo(path)
            if info.file_size>2*1024**2:raise ValueError('tabular_metadata_limit')
            with self.archive.open(path) as s:return ET.parse(_SafeXMLReader(s)).getroot()
        book=document('xl/workbook.xml');sheets=book.findall(NS+'sheets/'+NS+'sheet')
        names=[s.get('name') for s in sheets];name=self.options.get('sheet') or names[0]
        if name not in names:raise ValueError('sheet_not_found')
        selected=sheets[names.index(name)];rel=document('xl/_rels/workbook.xml.rels')
        relation=next((r for r in rel if r.get('Id')==selected.get(RNS+'id')),None)
        if relation is None or relation.get('TargetMode')=='External':raise ValueError('invalid_worksheet_target')
        target=relation.get('Target','');self.path=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('xl',target))
        if not self.path.startswith('xl/'):raise ValueError('invalid_worksheet_target')
        self.metadata.update(sheet=name,sheets=names)
        calc=book.find(NS+'calcPr');self.metadata['calculation_properties']=dict(calc.attrib) if calc is not None else {}
        self.formats=['General']
        if 'xl/styles.xml' in self.archive.namelist():
            from openpyxl.styles.numbers import BUILTIN_FORMATS
            styles=document('xl/styles.xml');custom={int(n.get('numFmtId')):n.get('formatCode') for n in styles.findall(NS+'numFmts/'+NS+'numFmt')}
            self.formats=[custom.get(int(n.get('numFmtId','0')),BUILTIN_FORMATS.get(int(n.get('numFmtId','0')),'General')) for n in styles.findall(NS+'cellXfs/'+NS+'xf')]

    @staticmethod
    def _text(element):
        if element is None:return ''
        return ''.join(n.text or '' for n in [*element.findall(NS+'t'),*element.findall(NS+'r/'+NS+'t')])

    def _xlsx_cells(self):
        from openpyxl.utils.cell import coordinate_to_tuple
        chosen=[];ids=set();rows=cols=0;complete=True;scanned=0;shared={}
        strings={};string_bytes=0;merged=[];hidden_rows=[];hidden_ranges=[];hidden_count=0;hidden_columns=[]
        if self.preprocessing and 'xl/sharedStrings.xml' in self.archive.namelist():
            with self.archive.open('xl/sharedStrings.xml') as source:
                root=None;index=0
                for event,el in ET.iterparse(_SafeXMLReader(source),events=('start','end')):
                    if root is None:root=el
                    if event=='end' and el.tag==NS+'si':
                        self.check();value=self._text(el);string_bytes+=len(value.encode('utf-8'))+96
                        if len(value)>MAX_FIELD_CHARS or string_bytes>MAX_SELECTED_BYTES:
                            raise ValueError('preprocess_shared_strings_limit')
                        strings[index]=value;index+=1;root.clear()
        with self.archive.open(self.path) as stream:
            parent=None
            for event,el in ET.iterparse(_SafeXMLReader(stream),events=('start','end')):
                tag=el.tag.rsplit('}',1)[-1]
                if event=='start' and tag=='sheetData':parent=el
                if event=='start' and tag=='row':
                    self.check()
                    if self.preprocessing:
                        self.used=0
                        if el.get('hidden')=='1':
                            number=int(el.get('r','0'));hidden_count+=1
                            if hidden_ranges and number==hidden_ranges[-1][1]+1:
                                hidden_ranges[-1][1]=number
                            else:
                                if len(hidden_ranges)>=10000:raise ValueError('metadata_scan_limit')
                                hidden_ranges.append([number,number])
                            # Dense filtered worksheets retain a complete compact
                            # index; their cells are still emitted unchanged.
                            if hidden_rows is not None:
                                if hidden_count>10000:hidden_rows=None
                                else:hidden_rows.append(number)
                    if int(el.get('r','0'))>self.bottom:complete=False;break
                if event!='end':continue
                if tag=='c':
                    scanned+=1
                    if not self.preprocessing and scanned>1000000:raise ValueError('metadata_scan_limit')
                    rn,cn=coordinate_to_tuple(el.get('r'));rows=max(rows,rn);cols=max(cols,cn)
                    f=el.find(NS+'f')
                    if f is not None and f.get('t')=='shared' and f.text:
                        if len(shared)>=10000:raise ValueError('metadata_scan_limit')
                        shared[f.get('si')]=(el.get('r'),'='+f.text)
                    if self.top<=rn<=self.bottom and self.left<=cn<=self.right:
                        value=el.find(NS+'v');raw=value.text if value is not None else None;typ=el.get('t','n');formula=el.find(NS+'f')
                        style=int(el.get('s','0'));fmt=self.formats[style] if style<len(self.formats) else 'General'
                        text=self._text(el.find(NS+'is'))
                        cell={'cell':el.get('r'),'value':text if typ=='inlineStr' else raw,'type':'s' if typ in ('s','inlineStr','str') else typ,'raw_value':raw,'xml_type':typ,'number_format':fmt}
                        if typ=='s' and raw is not None and not self.preprocessing:ids.add(int(raw))
                        if formula is not None:
                            expression='='+formula.text if formula.text else None
                            if expression is None and formula.get('t')=='shared' and formula.get('si') in shared:
                                from openpyxl.formula.translate import Translator
                                origin,master=shared[formula.get('si')]
                                try:expression=Translator(master,origin=origin).translate_formula(el.get('r'))
                                except Exception:pass
                            from openpyxl.formula import Tokenizer
                            try:
                                if expression is None:raise ValueError('unresolved_formula')
                                deps=[t.value for t in Tokenizer(expression).items if t.type=='OPERAND' and t.subtype=='RANGE'];status='tokenized_unresolved'
                            except Exception:deps=[];status='unparsed'
                            cell.update(value=expression,type='f',cached_value=raw,cached_type=typ,cache_status='present_unverified' if raw is not None else 'missing',cache_freshness='unknown',dependencies=deps,dependency_status=status,formula_attributes=dict(formula.attrib))
                        if self.preprocessing:
                            if typ=='s' and cell['type']!='f':
                                if int(raw) not in strings:raise ValueError('invalid_shared_string')
                                cell['value']=strings[int(raw)]
                            if isinstance(cell['value'],str) and len(cell['value'])>MAX_FIELD_CHARS:raise ValueError('cell_text_limit')
                            yield self._charge(cell)
                        else:self._charge(cell);chosen.append(cell)
                    el.clear()
                elif tag=='row' and parent is not None:parent.clear()
                elif self.preprocessing and tag=='mergeCell':
                    if len(merged)>=10000:raise ValueError('metadata_scan_limit')
                    merged.append(el.get('ref'))
                elif self.preprocessing and tag=='col' and el.get('hidden')=='1':
                    if len(hidden_columns)>=10000:raise ValueError('metadata_scan_limit')
                    hidden_columns.append({'min':el.get('min'),'max':el.get('max')})
        if not self.preprocessing:strings={}
        if ids:
            if 'xl/sharedStrings.xml' not in self.archive.namelist():raise ValueError('invalid_shared_string')
            with self.archive.open('xl/sharedStrings.xml') as stream:
                index=0;root=None
                for event,el in ET.iterparse(_SafeXMLReader(stream),events=('start','end')):
                    if root is None:root=el
                    if event=='end' and el.tag==NS+'si':
                        self.check()
                        if index in ids:
                            value=self._text(el)
                            if len(value)>MAX_FIELD_CHARS:raise ValueError('cell_text_limit')
                            strings[index]=value
                        index+=1;root.clear()
                        if len(strings)==len(ids):break
            if len(strings)!=len(ids):raise ValueError('invalid_shared_string')
        for cell in chosen:
            if cell['xml_type']=='s' and cell['type']!='f':cell['value']=strings[int(cell['raw_value'])]
            if isinstance(cell['value'],str) and len(cell['value'])>MAX_FIELD_CHARS:raise ValueError('cell_text_limit')
            yield self._charge(cell)
        self.metadata.update(total_rows=rows,total_columns=cols,selection_complete=True,full_scan_performed=complete,metadata_complete=self.preprocessing,
                             **({'merged_ranges':merged,'hidden_rows':hidden_rows,'hidden_row_ranges':hidden_ranges,
                                 'hidden_row_count':hidden_count,'hidden_columns':hidden_columns} if self.preprocessing else {}))
        if self.mode=='scan' and not self.options.get('range') and not complete:raise ValueError('import_scope_limit')

    def cells(self):return self._csv_cells() if self.metadata['format']=='csv' else self._xlsx_cells()

    def close(self):
        if self.csv_context is not None:self.csv_context.__exit__(None,None,None);self.csv_context=None
        if self.archive is not None:self.archive.close();self.archive=None
        self.closed=True

    def __enter__(self):return self
    def __exit__(self,*exc):self.close()
