"""Read XLSX cells without executing formulas, links, scripts or workbook macros."""
import posixpath
import time
from xml.etree import ElementTree as ET

from dsh_plugin_runtime.office_archive import OfficeArchive

NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
MAX_CELLS = 100000
MAX_TEXT = 2000000


class XMLStream:
    def __init__(self, stream):
        self.stream, self.tail = stream, b''

    def read(self, size=65536):
        data = self.stream.read(min(size if size >= 0 else 65536, 65536))
        scan = (self.tail + data).upper()
        if b'<!DOCTYPE' in scan or b'<!ENTITY' in scan or b'\x00' in data:
            raise ValueError('Excel包含不支持的XML声明或编码')
        self.tail = scan[-16:]
        return data


def elements(archive, name, tag):
    with archive.open(name) as stream:
        for _, element in ET.iterparse(XMLStream(stream), events=('end',)):
            if element.tag == NS + tag:
                yield element
                element.clear()


def workbook_rows(source):
    """Yield sheet/physical row/cell values; dimensions never stand in for data."""
    deadline, cells, chars = time.monotonic() + 30, 0, 0
    try:
        with OfficeArchive(source) as archive:
            shared = []
            if 'xl/sharedStrings.xml' in archive.namelist():
                for element in elements(archive, 'xl/sharedStrings.xml', 'si'):
                    value = ''.join(t.text or '' for t in element.iter(NS + 't'))
                    chars += len(value)
                    if chars > MAX_TEXT or len(shared) >= MAX_CELLS or time.monotonic() > deadline:
                        raise ValueError('Excel文字或解析时间超过读取范围，请拆分文件；未截断导入')
                    shared.append(value)
            with archive.open('xl/_rels/workbook.xml.rels') as stream:
                relationships = ET.parse(XMLStream(stream)).getroot()
            targets = {r.attrib['Id']: r.attrib.get('Target', '') for r in relationships
                       if r.attrib.get('TargetMode') != 'External' and r.attrib.get('Type', '').endswith('/worksheet')}
            for sheet in elements(archive, 'xl/workbook.xml', 'sheet'):
                name = sheet.attrib.get('name', '')
                target = targets.get(sheet.attrib.get(REL + 'id'))
                if not target:
                    raise ValueError('Excel工作表关联无效，不支持外部工作表')
                member = posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'xl/' + target)
                if not member.startswith('xl/') or member not in archive.namelist():
                    raise ValueError('Excel工作表路径无效')
                for row in elements(archive, member, 'row'):
                    values, formulas = {}, set()
                    for cell in row.findall(NS + 'c'):
                        cells += 1
                        coordinate = cell.attrib.get('r', '')
                        if cells > MAX_CELLS or time.monotonic() > deadline:
                            raise ValueError('Excel超过100000个单元格或30秒读取范围，请拆分文件；未截断导入')
                        kind = cell.attrib.get('t')
                        value = cell.findtext(NS + 'v', '')
                        if kind == 's':
                            if not value.isdigit() or int(value) >= len(shared):
                                raise ValueError('Excel共享文字引用无效')
                            value = shared[int(value)]
                        elif kind == 'inlineStr':
                            value = ''.join(t.text or '' for t in cell.iter(NS + 't'))
                        formula = cell.find(NS + 'f')
                        if formula is not None:
                            formulas.add(coordinate)
                            value = '=' + (formula.text or '') + (' [缓存值：' + value + '，未重算]' if value else ' [无缓存，未计算]')
                        chars += len(value)
                        if chars > MAX_TEXT:
                            raise ValueError('Excel文字超过读取范围，请拆分文件；未截断导入')
                        if value:
                            values[coordinate] = value
                    yield name, row.attrib.get('r', '?'), values, formulas
    except (ET.ParseError, KeyError, OSError) as exc:
        raise ValueError('Excel文件结构无效或不可读，请提供有效.xlsx文件') from exc


def material_text(source, limit):
    lines, size, previous = [], 0, None
    for sheet, row, values, _ in workbook_rows(source):
        if sheet != previous:
            heading = '工作表：' + sheet
            lines.append(heading)
            size += len(heading) + 1
            previous = sheet
        if values:
            line = '第' + row + '行：' + '\t'.join(k + '=' + v for k, v in values.items())
            size += len(line) + 1
            if size > limit:
                raise ValueError(f'Excel可读内容超过{limit}字，请选取较小测试素材；未截断后当全文使用')
            lines.append(line)
    return '\n'.join(lines)


COLUMNS = {
    '测试名称': 'title', '案例名称': 'title', 'title': 'title',
    '测试输入': 'input', '输入': 'input', 'input': 'input',
    '预期结果': 'expected', '检查标准': 'expected', 'expected_output': 'expected', 'expected': 'expected',
    '背景': 'story', 'story': 'story', '分类': 'category', 'category': 'category',
}


def import_cases(source):
    items, columns = [], {}
    for sheet, row, values, formulas in workbook_rows(source):
        if not values:
            continue
        if sheet not in columns:
            headers = {}
            for coordinate, value in values.items():
                field = COLUMNS.get(value.strip())
                if field:
                    if field in headers.values():
                        raise ValueError(f'工作表「{sheet}」第{row}行存在重复列：{value}')
                    headers[''.join(c for c in coordinate if c.isalpha())] = field
            if 'input' not in headers.values() or 'expected' not in headers.values():
                raise ValueError(f'工作表「{sheet}」第{row}行表头需要「测试输入」和「预期结果」；其他列可用测试名称、背景、分类')
            columns[sheet] = headers
            continue
        if formulas:
            raise ValueError(f'工作表「{sheet}」第{row}行包含公式，请先粘贴为值再导入')
        data = {columns[sheet][column]: value.strip() for coordinate, value in values.items()
                if (column := ''.join(c for c in coordinate if c.isalpha())) in columns[sheet]}
        if not data:
            continue
        for key, label, limit in (('input', '测试输入', 8000), ('expected', '预期结果', 1000)):
            if not data.get(key) or len(data[key]) > limit:
                raise ValueError(f'工作表「{sheet}」第{row}行「{label}」不能为空且不能超过{limit}字')
        items.append({'title': data.get('title') or data['input'][:100], 'goal': data['expected'],
                      'expected': data['expected'], 'criteria': [data['expected']],
                      'story': data.get('story', ''), 'category': data.get('category', ''),
                      'kind': 'regression', 'subject': 'regression', 'confirmed': False,
                      'human_review': True, 'shared': False,
                      'steps': [{'message': data['input'], 'checks': []}]})
        if len(items) > 100:
            raise ValueError('一次最多导入100条案例，请拆分Excel；本次未导入任何案例')
    if not items:
        raise ValueError('Excel没有可导入的案例，请在表头后填写测试输入和预期结果')
    return {'items': items}
