"""Public bounded Office reader with an explicit, limited XLSX metadata scan.

Business authorization belongs to callers. No path is accepted over this API.
"""
from datetime import date, datetime
import io
import hashlib
from pathlib import Path
import re
from .office_archive import OfficeArchive
from xml.etree.ElementTree import ParseError

MAX_RAW=8*1024*1024


def inspect_office(filename,raw,options=None):
    """Read an authorized byte snapshot, never a path.

    XLSX range defaults to A1:J50 and is capped at 10000 cells. Metadata is
    bounded by default: dimensions are declarations, not verified row counts;
    absent declarations stay unknown. Use describe_office once for a complete
    scan and expected_source_sha256 on subsequent range requests. raw_value
    is returned only with include_cell_metadata=True and retains the original
    XML numeric literal; value preserves legacy decoding. Default cells retain
    the legacy cell/value/type dictionary shape.
    Formula cache presence does not prove freshness, and dependency tokens are
    unresolved references, never a claim that linked cells exist.
    """
    options=options or {}
    if any(key in options for key in ('path','output_path','base64','content_base64')):raise ValueError('untrusted_file_path')
    if len(raw)>MAX_RAW:raise ValueError('preview_too_large')
    with OfficeArchive(io.BytesIO(raw)) as archive:
        if len(archive.infolist())>10000 or sum(x.file_size for x in archive.infolist())>64*1024*1024:
            raise ValueError('preview_expanded_limit')
    ext=Path(filename).suffix.lower()
    source_sha256 = hashlib.sha256(raw).hexdigest()
    if options.get('expected_source_sha256') not in (None, source_sha256):
        raise ValueError('source_version_mismatch')
    if ext=='.xlsx':
        try:
            return _inspect_xlsx(filename, raw, options, source_sha256)
        except ParseError:
            raise ValueError('invalid_office_xml') from None
    if ext=='.docx':
        from docx import Document
        doc=Document(io.BytesIO(raw));start=max(0,int(options.get('offset',0)));limit=min(100,max(1,int(options.get('limit',50))))
        return {'format':'docx','paragraphs':[{'index':i,'text':p.text} for i,p in enumerate(doc.paragraphs) if start<=i<start+limit],
            'paragraph_count':len(doc.paragraphs),'table_count':len(doc.tables),
            'tables':[{'index':i,'row_count':len(t.rows),'rows':[[c.text for c in row.cells] for row in t.rows[:50]]} for i,t in enumerate(doc.tables[:10])],
            'truncated':len(doc.paragraphs)>start+limit or len(doc.tables)>10 or any(len(t.rows)>50 for t in doc.tables)}
    raise ValueError('unsupported_office_format')


def open_workbook_bytes(raw, *, sheet=None):
    """Authorized XLSX bytes, bounded decode, read-only explicit-sheet view.

    Caller must close the returned workbook. No paths, writes, external links or
    recalculation. When sheet is specified only that sheet body is initialized;
    named ranges/print metadata of other sheets are intentionally unavailable.
    This is a cell-read view, not a workbook editing or persistence API.
    """
    from openpyxl.reader.excel import ExcelReader
    from openpyxl.worksheet._read_only import ReadOnlyWorksheet
    if len(raw) > MAX_RAW:
        raise ValueError('preview_too_large')

    class SelectedReader(ExcelReader):
        def read_worksheets(self):
            if sheet is None:
                return super().read_worksheets()
            selected = next(((item, rel) for item, rel in self.parser.find_sheets()
                             if item.name == sheet), None)
            if selected is None:
                raise KeyError(sheet)
            item, rel = selected
            if rel.target not in self.valid_files or 'chartsheet' in rel.Type:
                raise ValueError('invalid_worksheet_target')
            ws = ReadOnlyWorksheet(self.wb, item.name, rel.target, self.shared_strings)
            ws.sheet_state = item.state
            self.wb._sheets.append(ws)
            # Reader.read() then calls assign_names using original sheet indices;
            # a partial view cannot correctly bind other sheets' named metadata.
            self.parser.assign_names = lambda: None

    archive = OfficeArchive(io.BytesIO(raw))
    original_open = archive.open
    def safe_open(name, *args, **kwargs):
        stream = original_open(name, *args, **kwargs)
        member = getattr(name, 'filename', name)
        return _SafeXMLReader(stream) if str(member).endswith(('.xml', '.rels')) else stream
    archive.open = safe_open
    try:
        reader = SelectedReader(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        reader.archive.close()
        reader.archive = archive
        reader.valid_files = archive.namelist()
        try:
            reader.read()
        except ValueError as exc:
            cause = exc
            while cause.__cause__ is not None:
                cause = cause.__cause__
            if str(cause) in ('preview_expanded_limit', 'invalid_office_zip_stream'):
                raise ValueError(str(cause)) from exc
            raise
        return reader.wb
    except BaseException:
        archive.close()
        raise

def describe_office(filename, raw, options=None):
    """Explicit, resource-limited full XLSX metadata scan; returns no cell values.

    Call once, then bind range pages using expected_source_sha256. This does not
    grant file access, resolve source references, or recalculate formulas.

    Options: sheet, expected_source_sha256, max_scan_rows (default/hard max
    1048576), max_scan_cells (default/hard max 1000000),
    scan_timeout_seconds (default 10, max 30), cancel_check (callable).
    The existing 8 MiB input and 64 MiB ZIP expansion limits still apply.
    Counts describe the actual cell-coordinate extent, not business records.
    """
    if Path(filename).suffix.lower() != '.xlsx':
        raise ValueError('unsupported_office_metadata_format')
    options = dict(options or {})
    options.update(metadata_mode='full', metadata_only=True)
    return inspect_office(filename, raw, options)


class _SafeXMLReader:
    """Reject DTD/entity declarations without buffering the worksheet."""

    def __init__(self, stream):
        self.stream = stream
        self.tail = b''

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return self.stream.__exit__(*args)

    def read(self, size=-1):
        data = self.stream.read(size)
        probe = (self.tail + data).replace(b'\x00', b'')
        if b'<!DOCTYPE' in probe or b'<!ENTITY' in probe:
            raise ValueError('unsafe_office_xml')
        self.tail = (self.tail + data)[-64:]
        return data


def _xlsx_xml_metadata(raw, name, bounds, options):
    import posixpath
    import time
    from xml.etree import ElementTree as ET
    from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries

    ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    relns = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
    full = options.get('metadata_mode', 'bounded') == 'full'
    if options.get('metadata_mode', 'bounded') not in ('bounded', 'full'):
        raise ValueError('invalid_metadata_mode')
    max_rows = options.get('max_scan_rows', 1048576)
    max_cells = options.get('max_scan_cells', 1000000)
    timeout = options.get('scan_timeout_seconds', 10)
    if type(max_rows) is not int or type(max_cells) is not int or type(timeout) not in (int, float):
        raise ValueError('invalid_metadata_scan_limit')
    if not 1 <= max_rows <= 1048576 or not 1 <= max_cells <= 1000000 or not 0 < timeout <= 30:
        raise ValueError('invalid_metadata_scan_limit')
    cancel = options.get('cancel_check')
    if cancel is not None and not callable(cancel):
        raise ValueError('invalid_cancel_check')
    deadline = time.monotonic() + timeout

    def check():
        if cancel and cancel():
            raise ValueError('metadata_scan_cancelled')
        if time.monotonic() > deadline:
            raise ValueError('metadata_scan_timeout')

    check()
    left, top, right, bottom = bounds
    result = {'raw_cells': {}, 'merged_ranges': [], 'hidden_rows': [],
              'hidden_columns': [], 'declared_rows': None, 'declared_columns': None,
              'calculation_properties': {}, 'metadata_complete': full}
    actual_row = actual_col = count = row_count = 0
    sheet_data = None
    with OfficeArchive(io.BytesIO(raw)) as archive:
        with archive.open('xl/workbook.xml') as stream:
            workbook = ET.parse(_SafeXMLReader(stream)).getroot()
        names = [s.get('name') for s in workbook.findall(ns + 'sheets/' + ns + 'sheet')]
        name = name or names[0]
        if name not in names:
            raise KeyError(name)
        result.update(sheet=name, sheets=names)
        selected = next(s for s in workbook.findall(ns + 'sheets/' + ns + 'sheet') if s.get('name') == name)
        calc = workbook.find(ns + 'calcPr')
        result['calculation_properties'] = dict(calc.attrib) if calc is not None else {}
        with archive.open('xl/_rels/workbook.xml.rels') as stream:
            relationships = ET.parse(_SafeXMLReader(stream)).getroot()
        relation = next(r for r in relationships if r.get('Id') == selected.get(relns + 'id'))
        if relation.get('TargetMode') == 'External':
            raise ValueError('external_worksheet_target')
        target = relation.get('Target', '')
        path = posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('xl', target))
        if not path.startswith('xl/'):
            raise ValueError('invalid_worksheet_target')
        with archive.open(path) as stream:
            for event, element in ET.iterparse(_SafeXMLReader(stream), events=('start', 'end')):
                tag = element.tag.rsplit('}', 1)[-1]
                if event == 'start' and tag == 'sheetData':
                    sheet_data = element
                if event == 'start' and tag == 'row':
                    check()
                    row_count += 1
                    if row_count > max_rows:
                        raise ValueError('metadata_scan_limit')
                    row_number = int(element.get('r', 0))
                    if not full and row_number > bottom:
                        break
                    if full and row_number > max_rows:
                        raise ValueError('metadata_scan_limit')
                    if element.get('hidden') in ('1', 'true'):
                        result['hidden_rows'].append(row_number)
                if event != 'end':
                    continue
                if tag == 'dimension':
                    _, _, col, row = range_boundaries(element.get('ref', 'A1'))
                    result.update(declared_rows=row, declared_columns=col)
                elif tag == 'col' and element.get('hidden') in ('1', 'true'):
                    result['hidden_columns'].append({'min': int(element.get('min')), 'max': int(element.get('max'))})
                elif tag == 'mergeCell':
                    result['merged_ranges'].append(element.get('ref'))
                elif tag == 'c':
                    count += 1
                    if count > max_cells:
                        raise ValueError('metadata_scan_limit')
                    check()
                    coordinate = element.get('r')
                    row, col = coordinate_to_tuple(coordinate)
                    if full and row > max_rows:
                        raise ValueError('metadata_scan_limit')
                    actual_row, actual_col = max(actual_row, row), max(actual_col, col)
                    if left <= col <= right and top <= row <= bottom and not options.get('metadata_only'):
                        value = element.find(ns + 'v')
                        formula = element.find(ns + 'f')
                        raw_value = value.text if value is not None else None
                        result['raw_cells'][coordinate] = {
                            'raw_value': raw_value, 'xml_type': element.get('t', 'n'),
                            'has_formula': formula is not None,
                            'formula_attributes': dict(formula.attrib) if formula is not None else {},
                        }
                    element.clear()
                elif tag == 'row':
                    element.clear()
                    if sheet_data is not None:
                        sheet_data.clear()
    if full:
        result.update(total_rows=actual_row, total_columns=actual_col, total_rows_known=True,
                      dimension_status='scanned', scanned_cells=count)
    else:
        result.update(total_rows=result['declared_rows'], total_columns=result['declared_columns'],
                      total_rows_known=False, dimension_status='declared' if result['declared_rows'] is not None else 'unknown')
    return result


def _inspect_xlsx(filename, raw, options, source_sha256):
    from openpyxl.utils.cell import range_boundaries

    rich = options.get('include_cell_metadata', False)
    if not isinstance(rich, bool):
        raise ValueError('invalid_include_cell_metadata')
    region = options.get('range') or 'A1:J50'
    if not re.fullmatch(r'[A-Za-z]{1,3}[1-9][0-9]{0,6}(?::[A-Za-z]{1,3}[1-9][0-9]{0,6})?', region):
        raise ValueError('invalid_cell_range')
    left, top, right, bottom = bounds = range_boundaries(region)
    if right > 16384 or bottom > 1048576 or left > right or top > bottom or (right-left+1)*(bottom-top+1) > 10000:
        raise ValueError('invalid_cell_range')
    metadata = _xlsx_xml_metadata(raw, options.get('sheet'), bounds, options)
    name = metadata.pop('sheet')
    names = metadata.pop('sheets')
    xml_cells = metadata.pop('raw_cells')
    book = None
    try:
        cells = []
        if not options.get('metadata_only'):
            book = open_workbook_bytes(raw, sheet=name)
            sheet = book[name]
            # The declared dimension can be stale or absent; explicit bounds win.
            sheet.reset_dimensions()
            for row in sheet.iter_rows(min_row=top, max_row=bottom, min_col=left, max_col=right):
                for cell in row:
                    if cell.value is None:
                        continue
                    cells.append(_office_cell(cell, xml_cells.get(cell.coordinate, {}), rich))
        return {'format': 'xlsx', 'sheets': names, 'sheet': name, 'range': region,
                'cells': cells, 'scope': 'metadata_only' if options.get('metadata_only') else 'requested_range',
                'source_sha256': source_sha256, 'formula_status': 'not_recalculated', **metadata}
    finally:
        if book is not None:
            book.close()

def iter_office_cells(filename, raw, options=None):
    """Yield <=10000-cell row pages from one authorized XLSX snapshot.

    The generator owns its readers: exhaust or close it to release resources.
    No global cache; original XML numeric/formula evidence matches inspect_office.
    XML scan timeout counts XML parsing time, as in inspect_office; decode and
    consumer time do not extend that budget. Cancellation is checked per row/cell.
    """
    import time
    from xml.etree import ElementTree as ET
    from openpyxl.utils.cell import range_boundaries, coordinate_to_tuple, get_column_letter
    options = dict(options or {})
    if any(k in options for k in ('path', 'output_path', 'base64', 'content_base64')):
        raise ValueError('untrusted_file_path')
    if Path(filename).suffix.lower() != '.xlsx':
        raise ValueError('unsupported_office_format')
    if len(raw) > MAX_RAW:
        raise ValueError('preview_too_large')
    sha = hashlib.sha256(raw).hexdigest()
    if options.get('expected_source_sha256') not in (None, sha):
        raise ValueError('source_version_mismatch')
    region = options.get('range') or 'A1:J50'
    if not re.fullmatch(r'[A-Za-z]{1,3}[1-9][0-9]{0,6}(?::[A-Za-z]{1,3}[1-9][0-9]{0,6})?', region):
        raise ValueError('invalid_cell_range')
    left, top, right, bottom = range_boundaries(region)
    if right > 16384 or bottom > 1048576 or left > right or top > bottom or right-left+1 > 10000:
        raise ValueError('invalid_cell_range')
    max_rows = options.get('max_scan_rows', 1048576)
    max_cells = options.get('max_scan_cells', 1000000)
    timeout = options.get('scan_timeout_seconds', 10)
    if type(max_rows) is not int or type(max_cells) is not int or type(timeout) not in (int, float):
        raise ValueError('invalid_metadata_scan_limit')
    if not 1 <= max_rows <= 1048576 or not 1 <= max_cells <= 1000000 or not 0 < timeout <= 30:
        raise ValueError('invalid_metadata_scan_limit')
    cancel = options.get('cancel_check')
    if cancel is not None and not callable(cancel):
        raise ValueError('invalid_cancel_check')
    scan_elapsed = 0.0
    scan_started = None
    def check():
        if cancel and cancel(): raise ValueError('metadata_scan_cancelled')
        active = time.monotonic()-scan_started if scan_started is not None else 0.0
        if scan_elapsed+active > timeout: raise ValueError('metadata_scan_timeout')
    check()
    book = None
    try:
        # Validate metadata/targets through the same safe public-reader path.
        meta = inspect_office(filename, raw, {'sheet': options.get('sheet'), 'range': 'A1:A1',
                                            'metadata_only': True, 'cancel_check': cancel,
                                            'scan_timeout_seconds': timeout})
        name = meta['sheet']
        book = open_workbook_bytes(raw, sheet=name)
        sheet = book[name]
        sheet.reset_dimensions()
        with OfficeArchive(io.BytesIO(raw)) as archive:
            with archive.open(sheet._worksheet_path) as stream:
                events = iter(ET.iterparse(_SafeXMLReader(stream), events=('start', 'end')))
                scanned_cells = scanned_rows = 0
                evidence = {}
                sheet_data = None
                evidence_row = 0
                def evidence_for(row_number):
                    nonlocal scanned_cells, scanned_rows, sheet_data, evidence_row, scan_elapsed, scan_started
                    if evidence_row >= row_number: return
                    scan_started = time.monotonic()
                    for event, element in events:
                        tag = element.tag.rsplit('}', 1)[-1]
                        if event == 'start' and tag == 'sheetData': sheet_data = element
                        if event == 'start' and tag == 'row':
                            check();scanned_rows += 1
                            if scanned_rows > max_rows or int(element.get('r', 0)) > max_rows:
                                raise ValueError('metadata_scan_limit')
                        if event != 'end': continue
                        if tag == 'c':
                            check();scanned_cells += 1
                            if scanned_cells > max_cells: raise ValueError('metadata_scan_limit')
                            coordinate = element.get('r')
                            r, c = coordinate_to_tuple(coordinate)
                            if r > max_rows: raise ValueError('metadata_scan_limit')
                            if top <= r <= bottom and left <= c <= right:
                                value = element.find('{*}v');formula = element.find('{*}f')
                                evidence[coordinate] = {'raw_value':value.text if value is not None else None,
                                    'xml_type':element.get('t','n'),
                                    'formula_attributes':dict(formula.attrib) if formula is not None else {}}
                            element.clear()
                        elif tag == 'row':
                            r = int(element.get('r',0));evidence_row = r;element.clear()
                            if sheet_data is not None: sheet_data.clear()
                            if r >= row_number:
                                scan_elapsed += time.monotonic()-scan_started
                                scan_started = None
                                return
                    scan_elapsed += time.monotonic()-scan_started
                    scan_started = None
                page = [];page_top = top
                rows_per_page = max(1,10000//(right-left+1))
                evidence_for(top)
                for row_number, row in enumerate(sheet.iter_rows(min_row=top,max_row=bottom,min_col=left,max_col=right),top):
                    check()
                    if row_number > top: evidence_for(row_number)
                    for cell in row:
                        if cell.value is None: continue
                        page.append(_office_cell(cell, evidence.get(cell.coordinate, {}), True))
                    # Keep evidence only for a sparse row read ahead of an empty row.
                    evidence = {k:v for k,v in evidence.items() if coordinate_to_tuple(k)[0] > row_number}
                    if row_number-page_top+1 == rows_per_page or row_number == bottom:
                        yield {'format':'xlsx','sheet':name,'sheets':meta['sheets'],
                               'range':f'{get_column_letter(left)}{page_top}:{get_column_letter(right)}{row_number}',
                               'cells':page,'scope':'requested_range','source_sha256':sha,
                               'formula_status':'not_recalculated'}
                        page=[];page_top=row_number+1
                while page_top <= bottom:
                    check()
                    page_end = min(bottom, page_top+rows_per_page-1)
                    yield {'format':'xlsx','sheet':name,'sheets':meta['sheets'],
                           'range':f'{get_column_letter(left)}{page_top}:{get_column_letter(right)}{page_end}',
                           'cells':page,'scope':'requested_range','source_sha256':sha,
                           'formula_status':'not_recalculated'}
                    page=[];page_top=page_end+1
    except ParseError:
        raise ValueError('invalid_office_xml') from None
    finally:
        if book is not None: book.close()


def _office_cell(cell, evidence, rich):
    from openpyxl.formula import Tokenizer
    item = {'cell':cell.coordinate,
            'value':cell.value.isoformat() if isinstance(cell.value,(date,datetime)) else cell.value,
            'type':cell.data_type}
    if not rich: return item
    item['number_format'] = cell.number_format
    item.update(raw_value=evidence.get('raw_value'),xml_type=evidence.get('xml_type'))
    if cell.data_type == 'f':
        raw_cache=evidence.get('raw_value');cached_type=evidence.get('xml_type','n')
        cache=(raw_cache=='1') if cached_type=='b' and raw_cache is not None else raw_cache
        try:
            dependencies=[t.value for t in Tokenizer(cell.value).items if t.type=='OPERAND' and t.subtype=='RANGE']
            dependency_status='tokenized_unresolved'
        except Exception:
            dependencies,dependency_status=[],'unparsed'
        item.update(cached_value=cache,cached_type=cached_type,
                    cache_status='present_unverified' if raw_cache is not None else 'missing',
                    cache_freshness='unknown',dependencies=dependencies,dependency_status=dependency_status,
                    formula_attributes=evidence.get('formula_attributes',{}))
    return item
