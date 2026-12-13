"""Turn-local data provenance and typed statistic rendering; authority is supplied by caller."""
from copy import deepcopy
from decimal import Decimal, localcontext, ROUND_HALF_UP
import re
import uuid


def cache_data(sources, result, question, *, database_request=None):
    if not result.get("ok"):
        raise ValueError("query_failed")
    ref = "data:" + uuid.uuid4().hex
    items = result.get("items") or []
    if not isinstance(items, list):
        raise ValueError("invalid_query_data")
    sources[ref] = {"items": deepcopy(items[:10000]), "total": result.get("total", len(items)),
                         "question": question, "meta": deepcopy(result.get("meta") or {}),
                         "truncated": len(items) > 10000 or bool((result.get("meta") or {}).get("truncated"))}
    if result.get('source') == 'database':
        if not isinstance(database_request,dict) or not database_request.get('connection_id') or not database_request.get('sql'):
            sources.pop(ref,None)
            raise ValueError('database_provenance_required')
        # Private per-turn provenance is never returned to the model or persisted in artifact metadata.
        sources[ref]['database_request'] = deepcopy({key: database_request[key]
            for key in ('connection_id','sql','params','limit') if key in database_request})
    return ref



def statistic_binding(sources, specification, validate_source):
    """Resolve a numeric selector only from this turn's governed source cache."""
    allowed={'data_ref','row','column','divisor','decimal_places'}
    if not isinstance(specification,dict) or set(specification)-allowed:
        raise ValueError('invalid_statistic_reference')
    row=specification.get('row',0);column=specification.get('column')
    if type(row) is not int or row<0 or not isinstance(column,str) or not isinstance(specification.get('data_ref'),str):
        raise ValueError('invalid_statistic_reference')
    source=sources.get(specification.get('data_ref'))
    if source is None or source['truncated'] or source['total']!=len(source['items']):
        raise ValueError('statistic_source_unavailable_or_partial')
    if row>=len(source['items']) or not isinstance(source['items'][row],dict) or column not in source['items'][row]:
        raise ValueError('invalid_statistic_reference')
    validate_source(source)
    metadata=source['meta'];fid=metadata.get('file_id')
    raw=source['items'][row][column];divisor=specification.get('divisor',1);places=specification.get('decimal_places',0)
    if type(raw) not in (int,float,str) or type(divisor) not in (int,float) or type(places) is not int or not 0<=places<=6:
        raise ValueError('statistic_requires_finite_numeric_value')
    if isinstance(raw,str) and (len(raw)>128 or not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?',raw.strip())):
        raise ValueError('statistic_requires_finite_numeric_value')
    value=Decimal(str(raw));unit=Decimal(str(divisor))
    if not value.is_finite() or not unit.is_finite() or unit<=0 or abs(value.adjusted())>100 or abs(unit.adjusted())>100:
        raise ValueError('statistic_requires_finite_numeric_value')
    with localcontext() as ctx:
        ctx.prec=220
        number=(value/unit).quantize(Decimal(1).scaleb(-places),rounding=ROUND_HALF_UP)
    rendered=format(number,f'.{places}f')
    numeric=int(number) if number==number.to_integral_value() else float(number)
    return rendered,numeric,{'data_ref':specification['data_ref'],'row':row,'column':column,
                            'divisor':divisor,'decimal_places':places,'rendered':rendered,
                            'file_id':fid,'content_hash':metadata.get('content_hash')}



def bind_statistics(payload, bindings, fmt, resolve):
    if not isinstance(bindings,dict) or not 1<=len(bindings)<=32:
        raise ValueError('provide_1_to_32_statistics')
    resolved={}
    for name,specification in bindings.items():
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}',name):
            raise ValueError('invalid_statistic_name')
        resolved[name]=resolve(specification)
    used=set();pattern=re.compile(r'\{\{stat:([A-Za-z][A-Za-z0-9_]{0,63})\}\}')
    def render(value,numeric=False):
        if isinstance(value,list):return [render(v,numeric) for v in value]
        if not isinstance(value,str):return value
        def replacement(match):
            name=match.group(1)
            if name not in resolved:raise ValueError('unknown_statistic_name')
            used.add(name);return resolved[name][0]
        full=pattern.fullmatch(value)
        if numeric and full:
            replacement(full);text,number,_=resolved[full.group(1)]
            # The existing XLSX writer serializes numeric values at 16 significant
            # digits. Refuse a lossy numeric cell before any output is created.
            if Decimal(format(number,'.16g'))!=Decimal(text):
                raise ValueError('statistic_excel_precision_loss')
            return number
        rendered=pattern.sub(replacement,value)
        if '{{stat:' in rendered:raise ValueError('invalid_statistic_placeholder')
        return rendered
    result=dict(payload)
    if fmt=='docx':
        for key in ('title','content','subtitle','recipient','issuer','date','summary','tables'):
            if key in result:result[key]=render(result[key])
        fields={'heading':('text',),'paragraph':('text',),'list':('items',),
                'table':('rows','caption'),'image':('caption',),'page_break':()}
        if 'blocks' in result:
            result['blocks']=[{k:render(v) if k in fields.get(block.get('type'),()) else v
                              for k,v in block.items()} for block in result['blocks']]
    elif fmt=='xlsx' and 'sheets' in result:
        if not isinstance(result['sheets'],(list,tuple)):raise ValueError('sheets_must_be_array')
        sheets=[]
        for sheet in result['sheets']:
            if not isinstance(sheet,dict):raise ValueError('worksheet_must_be_object')
            sheet=dict(sheet)
            if 'name' in sheet:sheet['name']=render(sheet['name'])
            # The writer has older iterable-header compatibility. Preserve it;
            # only array header entries consume a whole statistic placeholder.
            if isinstance(sheet.get('headers'),(list,tuple)):
                sheet['headers']=render(list(sheet['headers']))
            def cell(value):
                if isinstance(value,dict):
                    value=dict(value)
                    if value.get('type')=='text':value['value']=render(value.get('value'))
                    elif value.get('type')=='formula' and '{{stat:' in str(value.get('value','')):
                        raise ValueError('statistics_in_formula_unsupported')
                    return value
                return render(value,numeric=True)
            if 'rows' in sheet:
                rows=sheet['rows'] if sheet['rows'] is not None else []
                if not isinstance(rows,(list,tuple)) or any(not isinstance(row,(list,tuple)) for row in rows):
                    raise ValueError('每行须为单元格数组')
                sheet['rows']=[[cell(value) for value in row] for row in rows]
            sheets.append(sheet)
        result['sheets']=sheets
    if used!=set(resolved):raise ValueError('unused_statistic_reference')
    return result,{name:resolved[name][2] for name in used}

