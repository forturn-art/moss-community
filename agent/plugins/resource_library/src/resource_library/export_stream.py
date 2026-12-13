"""Bounded, deterministic table output for the library's internal asset writer."""
import csv
import hashlib
import re
import zipfile
from xml.sax.saxutils import escape

MAX_GENERATED_BYTES = 64 * 1024 * 1024

class _MeasuredSink:
    def __init__(self, target, check, maximum):
        self.target=target; self.check=check; self.maximum=maximum
        self.count=0; self.hasher=hashlib.sha256()
    def write(self, raw):
        self.check()
        if self.count+len(raw)>self.maximum:raise ValueError('invalid_asset_request')
        self.hasher.update(raw);self.count+=len(raw)
        if self.target is not None:
            written=self.target.write(raw)
            if written is not None and written!=len(raw):raise ValueError('export_write_incomplete')
        return len(raw)
    def tell(self):return self.count
    def flush(self):pass

class ReplayableExport:
    """First pass measures; every replay must reproduce exactly those bytes."""
    def __init__(self, emit, check, *, max_bytes=MAX_GENERATED_BYTES):
        self.emit=emit;self.check=check;self.maximum=max_bytes
        sink=_MeasuredSink(None,check,max_bytes);emit(sink);check()
        if not sink.count:raise ValueError('invalid_asset_request')
        self.size_bytes=sink.count;self.content_sha256=sink.hasher.hexdigest()
    def write_to(self,target):
        sink=_MeasuredSink(target,self.check,self.maximum);self.emit(sink);self.check()
        if sink.count!=self.size_bytes or sink.hasher.hexdigest()!=self.content_sha256:
            raise ValueError('export_content_changed')

class _CsvText:
    def __init__(self,sink):self.sink=sink
    def write(self,text):self.sink.write(text.encode('utf-8'));return len(text)

def _text(value):return '' if value is None else str(value)
def _xml(text):
    if re.search('[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]',text):
        raise ValueError('excel_invalid_character_use_csv')
    return escape(text).replace('\r','&#13;')
def _column(index):
    name=''
    while index:
        index,rem=divmod(index-1,26);name=chr(65+rem)+name
    return name

def emit_table(fmt,schema,rows,sink,check,created):
    keys=[c.get('key') or c.get('name') for c in schema]
    names=[_text(c.get('name') or c.get('key')) for c in schema]
    if fmt=='csv':
        sink.write(b'\xef\xbb\xbf');writer=csv.writer(_CsvText(sink),lineterminator='\r\n');writer.writerow(names)
        for record in rows():check();writer.writerow([_text(record.get(k)) for k in keys])
        return
    if fmt!='xlsx':raise ValueError('invalid_export_format')
    if len(keys)>16384:raise ValueError('excel_column_limit_use_csv')
    ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    def member(book,name,content):
        info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED;info.external_attr=0o600<<16
        with book.open(info,'w',force_zip64=True) as output:
            if isinstance(content,str):output.write(content.encode('utf-8'))
            else:content(output)
    def sheet(output):
        output.write(('<worksheet xmlns="'+ns+'"><sheetData>').encode())
        def row(index,values):
            check();output.write(('<row r="'+str(index)+'">').encode())
            for col,value in enumerate(values,1):
                text=_text(value)
                if len(text)>32767:raise ValueError('excel_cell_limit_use_csv')
                output.write(('<c r="'+_column(col)+str(index)+'" t="inlineStr"><is><t xml:space="preserve">'+_xml(text)+'</t></is></c>').encode('utf-8'))
            output.write(b'</row>')
        row(1,names)
        for index,record in enumerate(rows(),2):
            if index>1048576:raise ValueError('excel_row_limit_use_csv')
            row(index,(_text(record.get(k)) for k in keys))
        output.write(b'</sheetData></worksheet>')
    with zipfile.ZipFile(sink,'w',compression=zipfile.ZIP_DEFLATED,allowZip64=True) as book:
        member(book,'[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>')
        member(book,'_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>')
        member(book,'docProps/core.xml','<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dcterms:created xsi:type="dcterms:W3CDTF">'+_xml(created)+'Z</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">'+_xml(created)+'Z</dcterms:modified></cp:coreProperties>')
        member(book,'xl/workbook.xml','<workbook xmlns="'+ns+'" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="导出" sheetId="1" r:id="rId1"/></sheets></workbook>')
        member(book,'xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        member(book,'xl/worksheets/sheet1.xml',sheet)
