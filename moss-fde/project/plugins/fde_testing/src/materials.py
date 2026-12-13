"""File-size admission is separate from bounded, complete test-context extraction."""
import base64
import io
from pathlib import Path
from dsh_plugin_runtime.office import inspect_office
from .uploads import MAX_FILE_BYTES, filename

MATERIAL_SINGLE_CHARS = 24000
MATERIAL_TOTAL_CHARS = 36000
MATERIAL_FIRST_STEP_CHARS = 30000


def read_material(name, encoded):
    filename(name)
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_FILE_BYTES + 2) // 3):
        raise ValueError('单文件上限120.52MB（120517260字节）')
    try:
        raw = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise ValueError('材料编码无效') from None
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError('单文件上限120.52MB（120517260字节）')
    return _read(name, io.BytesIO(raw))


def read_material_file(name, path):
    filename(name)
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError('单文件上限120.52MB（120517260字节）')
    with path.open('rb') as stream:
        return _read(name, stream)


def _read(name, stream):
    suffix = Path(name).suffix.lower()
    signature=stream.read(8);stream.seek(0)
    if signature.startswith(b'PK\x03\x04'):
        import zipfile
        with zipfile.ZipFile(stream) as archive:
            members=set(archive.namelist())
        stream.seek(0)
        if 'xl/workbook.xml' in members:suffix='.xlsx'
        elif 'word/document.xml' in members:suffix='.docx'
    elif signature.startswith(b'\xd0\xcf\x11\xe0'):suffix='.xls'
    elif suffix in {'.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff'}:
        from PIL import Image
        with Image.open(stream) as image:
            if image.width*image.height>20000000:raise ValueError('图片超过2000万像素，请精简测试素材')
            image.verify()
        return {'name':name,'content':'图片原件（未OCR；由被测对象识别）','raw_required':True}

    if suffix in {'.txt', '.md', '.csv', '.json'}:
        raw = stream.read(MATERIAL_SINGLE_CHARS * 4 + 4)
        if stream.read(1):
            raise ValueError('材料可读内容超过24000字，请精简后再添加；未截断使用')
        try:
            content = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise ValueError('请将文本保存为UTF-8') from None
    elif suffix == '.xlsx':
        from .excel import material_text
        content = material_text(stream, MATERIAL_SINGLE_CHARS)
    elif suffix == '.xls':
        import xlrd
        book=xlrd.open_workbook(file_contents=stream.read(),on_demand=True)
        try:
            parts=[];count=0;cell_count=0
            for sheet in book.sheets():
                cell_count+=sheet.nrows*sheet.ncols
                if cell_count>100000:raise ValueError('Excel超过100000单元格')
                parts.append('工作表：'+sheet.name)
                for row in range(sheet.nrows):
                    cells=[f'{column+1}={sheet.cell_value(row,column)}' for column in range(sheet.ncols) if sheet.cell_value(row,column)!='']
                    if cells:parts.append(f'第{row+1}行：'+'\t'.join(cells))
                    count=sum(map(len,parts))+len(parts)-1
                    if count>MATERIAL_SINGLE_CHARS:raise ValueError('Excel可读内容超过24000字，未截断使用')
            content='\n'.join(parts)
        finally:book.release_resources()
    elif suffix == '.docx':
        # The public SDK retains its own decompression/Office parsing budget.
        raw = stream.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            from .excel import XMLStream
            from dsh_plugin_runtime.office_archive import OfficeArchive
            from xml.etree import ElementTree as ET
            stream.seek(0)
            paragraphs, count = [], 0
            with OfficeArchive(stream) as archive:
                with archive.open('word/document.xml') as document:
                    for _, element in ET.iterparse(XMLStream(document), events=('end',)):
                        if element.tag == '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p':
                            line = ''.join(t.text or '' for t in element.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t'))
                            count += len(line) + 1
                            if count > MATERIAL_SINGLE_CHARS:
                                raise ValueError('Word可读内容超过24000字，请精简后再添加；未截断使用')
                            paragraphs.append(line)
                            element.clear()
            content = '\n'.join(paragraphs)
        else:
            result = inspect_office(name, raw, {'limit': 100})
            if result.get('truncated'):
                raise ValueError('文档超过测试材料读取范围，请提供精简素材，未截断后冒充全文')
            content = '\n'.join(p['text'] for p in result['paragraphs']) + '\n' + '\n'.join('\t'.join(row) for table in result['tables'] for row in table['rows'])
    elif suffix == '.pdf':
        from pypdf import PdfReader
        reader = PdfReader(stream)
        if reader.is_encrypted or len(reader.pages) > 30:
            raise ValueError('加密或超过30页，请先提供精简可读材料')
        parts, count = [], 0
        for page in reader.pages:
            part = page.extract_text() or ''
            count += len(part) + 1
            if count > MATERIAL_SINGLE_CHARS:
                raise ValueError('PDF可读内容超过24000字，请精简后再添加；未截断使用')
            parts.append(part)
        content = '\n'.join(parts)
        if not content.strip():
            return {'name':name,'content':'扫描PDF原件（未OCR；由被测对象识别）','raw_required':True}
    else:
        raise ValueError('支持PDF、Word、Excel（.xls/.xlsx）、图片和UTF-8文本')
    if not content.strip() or len(content) > MATERIAL_SINGLE_CHARS:
        raise ValueError(f'材料无可读文字或超过{MATERIAL_SINGLE_CHARS}字，请精简后再添加')
    return {'name': name, 'content': content}
