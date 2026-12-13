"""Bounded display projection of the standalone runtime's public Office reader."""
from datetime import time
from io import BytesIO
import math
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from dsh_plugin_runtime.office import MAX_RAW, inspect_office
from dsh_plugin_runtime.office_archive import OfficeArchive


def _validate_word_archive(raw):
    # python-docx's package reader opens a separate ZipFile. Verify actual
    # expansion first and bound merged-cell expansion before asking for rows.
    from lxml import etree
    tag='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    with OfficeArchive(BytesIO(raw)) as archive:
        for member in archive.infolist():
            if not member.is_dir():
                with archive.open(member) as stream:
                    while stream.read(128*1024):
                        pass
        with archive.open('word/document.xml') as document:
            cells=spans=0
            for _,element in etree.iterparse(document,events=('end',),resolve_entities=False,no_network=True):
                if element.tag==tag+'tc':
                    cells+=1
                elif element.tag==tag+'gridSpan':
                    width=int(element.get(tag+'val','1'))
                    if not 1<=width<=100:
                        raise ValueError('office_preview_expanded_cells')
                    spans+=width
                if cells+spans>20000:
                    raise ValueError('office_preview_expanded_cells')
                element.clear()


def office_preview(name,raw,*,digest,sheet,page):
    from lxml.etree import XMLSyntaxError
    suffix=Path(name).suffix.lower()
    options={'expected_source_sha256':digest}
    try:
        if suffix=='.docx':
            _validate_word_archive(raw)
            options.update(offset=(page-1)*50,limit=50)
        else:
            options.update(range='A1:AD200',sheet=sheet or None)
        view=inspect_office(name,raw,options)
    except (BadZipFile,XMLSyntaxError,ParseError,KeyError,IndexError,TypeError,AttributeError,ValueError) as error:
        if str(error)=='source_version_mismatch':
            raise
        raise ValueError('invalid_office_preview') from None

    budget=200000
    truncated=bool(view.get('truncated'))
    def scalar(value,limit=1500):
        nonlocal budget,truncated
        if value is None or type(value) in (bool,int) or type(value) is float and math.isfinite(value):
            return value
        text=value.isoformat() if isinstance(value,time) else str(value)
        length=min(len(text),limit,budget)
        budget-=length
        if length<len(text):
            truncated=True
        return text[:length]

    if suffix=='.xlsx':
        cells=[{**cell,'value':scalar(cell['value'])} for cell in view['cells']]
        observed=max((int(cell['cell'].lstrip('ABCDEFGHIJKLMNOPQRSTUVWXYZ')) for cell in cells),default=0)
        return {'preview_kind':'sheet','sheets':view['sheets'],'sheet':view['sheet'],'range':view['range'],
                'total_rows':min(200,max(view.get('total_rows') or 0,observed)), 'cells':cells,
                'formula_status':view['formula_status'],'truncated':truncated}
    paragraphs=[{**p,'text':scalar(p['text'],12000)} for p in view['paragraphs']]
    tables=[]
    for table in view['tables']:
        rows=[]
        for row in table['rows']:
            truncated |= len(row)>30
            rows.append([scalar(cell) for cell in row[:30]])
        tables.append({**table,'rows':rows})
    return {'preview_kind':'document','paragraphs':paragraphs,'paragraph_count':view['paragraph_count'],
            'tables':tables,'truncated':truncated}
