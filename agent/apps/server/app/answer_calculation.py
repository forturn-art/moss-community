"""Read-only, source-bound calculations for conversational numeric answers."""
import ast
import re
from decimal import Decimal, Inexact, localcontext

from .answer_arithmetic import evaluate_expression

NAME = 'calculate_answer'
_MASS_FACTORS={'吨':Decimal(1000),'千克':Decimal(1),'公斤':Decimal(1),'克':Decimal('0.001')}
_TIME_FACTORS={'小时':Decimal(3600),'分钟':Decimal(60),'秒':Decimal(1)}
_UNIT_FACTORS={**_MASS_FACTORS,**_TIME_FACTORS}
TOOL = {'type':'function','function':{'name':NAME,
    'description':'有界四则与HH:MM同日/次日时长计算，不支持日历差或时区转换。arithmetic: values逐项name（中英文变量名）/value（原文数字，不能先换算）/用户原文quote；最近用户原文自动定位，较旧给真实message_id，当前更正优先。同类单位换算用convert_to=吨/千克/公斤/克或小时/分钟/秒，并给每项原文unit；程序转换，禁止自造换算后数字或混加未统一单位。expression用变量和四则，也可单个变量；100可换百分比；分号分隔，一次最多8项，超限拆分；decimals为舍入位数。duration: start/end给time(HH:MM)/本轮quote，次日必须在quote明确；deductions列齐minutes/quote。',
    'parameters':{'type':'object','properties':{
        'operation':{'type':'string','enum':['arithmetic','duration']},
        'values':{'type':'array','items':{'type':'object','properties':{'name':{'type':'string'},'value':{'type':'string'},'quote':{'type':'string','description':'逐字连续引用用户原文，不得添字、改写或补单位。'},'unit':{'type':'string'},'message_id':{'type':'string'}},'required':['name','value','quote']}},
        'convert_to':{'type':'string','enum':list(_UNIT_FACTORS),'description':'算式执行前先把所有同类变量转换成该单位，expression使用转换后的变量，不再乘除换算系数；不能跨质量和时间换算。'},
        'expression':{'type':'string','description':'使用来源绑定变量的四则算式；设置convert_to后变量已经统一单位，例如total-taken，不得再次乘1000。'},'decimals':{'type':'integer'},'unit':{'type':'string'},
        'start':{'type':'object','properties':{'time':{'type':'string'},'quote':{'type':'string'}},'required':['time','quote']},
        'end':{'type':'object','properties':{'time':{'type':'string'},'quote':{'type':'string'},'day_offset':{'type':'integer'}},'required':['time','quote']},
        'deductions':{'type':'array','items':{'type':'object','properties':{'minutes':{'type':'number'},'quote':{'type':'string'}},'required':['minutes','quote']}}
    },'required':['operation']}}}


def _quote(request, item):
    if not isinstance(item,dict):raise ValueError('operand_source_required')
    quote = item.get('quote')
    if not isinstance(quote,str) or not quote or len(quote)>500 or quote not in request:
        raise ValueError('operand_source_required')
    return quote


def _number(value, quote):
    raw = str(value)
    if not re.fullmatch(r'-?\d+(?:\.\d+)?',raw) or len(raw)>32:
        raise ValueError('invalid_number')
    if Decimal(raw) not in [Decimal(m.group()) for m in re.finditer(r'(?<![\d.])-?\d+(?:\.\d+)?(?![\d.])',quote)]:
        raise ValueError('operand_source_mismatch')
    return Decimal(raw)


def _source_unit(item, value, quote):
    matches={unit for number,unit in re.findall(r'(?<![\d.])(-?\d+(?:\.\d+)?)\s*(小时|分钟|千克|公斤|吨|克|秒)',quote)
             if Decimal(number)==value}
    unit=item.get('unit')
    if unit in _UNIT_FACTORS:
        if unit not in matches:raise ValueError('unit_source_required')
        return unit
    if len(matches)>1 or matches and unit:
        raise ValueError('unit_source_required')
    return next(iter(matches),'')


def calculate(request, args, *, source_reader=None):
    try:
        if not isinstance(request,str) or len(request)>32000 or not isinstance(args,dict):
            raise ValueError('calculation_bounds')
        if args.get('operation') == 'duration':
            if re.search(r'\d{4}[-/年]\d{1,2}[-/月]\d{1,2}|\d{1,2}月\d{1,2}日',request):
                raise ValueError('unsupported_calendar_duration')
            times=[]
            for key in ('start','end'):
                item=args[key];quote=_quote(request,item);clock=item['time']
                if not isinstance(clock,str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',clock) or clock not in quote:
                    raise ValueError('time_source_required')
                next_day=bool(re.search(r'次日|翌日|第二天|next day',quote,re.I))
                offset=item.get('day_offset',1 if key=='end' and next_day else 0)
                if type(offset) is not int or offset not in (0,1) or (key=='start' and offset):
                    raise ValueError('unsupported_day_offset')
                if (offset and not next_day) or (key=='end' and next_day and offset!=1):
                    raise ValueError('explicit_next_day_required')
                h,m=map(int,clock.split(':'));times.append(h*60+m+offset*1440)
            gross=times[1]-times[0]
            if gross<0: raise ValueError('explicit_next_day_required')
            deductions=args.get('deductions',[])
            if not isinstance(deductions,list) or len(deductions)>24:raise ValueError('deduction_bounds')
            total=Decimal(0);quotes=[]
            for item in deductions:
                quote=_quote(request,item);amount=_number(item['minutes'],quote)
                if amount<0 or quote in quotes or not re.search(r'分钟|minutes?',quote,re.I):
                    raise ValueError('invalid_deduction')
                total+=amount;quotes.append(quote)
            # Explicitly labelled excluded minutes must not silently disappear.
            covered=set()
            for match in re.finditer(r'(?:前置|检查|准备|收尾|清理|缓冲|扣除|减去|预留)[^，。；\n]{0,16}?\d+(?:\.\d+)?\s*分钟|\d+(?:\.\d+)?\s*分钟\s*(?:缓冲|准备|收尾)',request):
                amount=Decimal(re.search(r'(\d+(?:\.\d+)?)\s*分钟',match.group())[1])
                index=next((i for i,q in enumerate(quotes) if i not in covered
                            and Decimal(str(deductions[i]['minutes']))==amount
                            and (match.group() in q or q in match.group())),None)
                if index is None:
                    raise ValueError('deduction_missing')
                covered.add(index)
            if total>gross:raise ValueError('deductions_exceed_duration')
            value=Decimal(gross)-total
            return {'ok':True,'value':format(value,'f'),'unit':'分钟','gross_minutes':gross,
                    'deducted_minutes':float(total),'sources':[args['start']['quote'],args['end']['quote'],*quotes]}
        if args.get('operation') != 'arithmetic':raise ValueError('unsupported_operation')
        items=args.get('values',[])
        if not isinstance(items,list) or not 1<=len(items)<=24:raise ValueError('operand_bounds')
        values={};operand_sources=[];recent=None;source_units=set()
        for item in items:
            name=item['name']
            if not isinstance(name,str) or not name.isidentifier() or name.startswith('_') or len(name)>24 or name in values:
                raise ValueError('invalid_operand_name')
            source=request
            message_id=item.get('message_id')
            if item.get('message_id'):
                row=source_reader(item['message_id']) if source_reader else None
                source=row.get('content','') if isinstance(row,dict) and row.get('role')=='user' else ''
            elif isinstance(item.get('quote'),str) and item['quote'] not in request and source_reader:
                if recent is None:recent=source_reader(None) or []
                matches=[r for r in recent if isinstance(r,dict) and r.get('role')=='user'
                         and item['quote'] in r.get('content','')]
                if len(matches)==1:
                    source=matches[0]['content'];message_id=matches[0].get('id')
            quote=_quote(source,item);value=_number(item['value'],quote)
            operand={'name':name,'quote':quote,'message_id':message_id or 'input:0'}
            unit=_source_unit(item,value,quote)
            if unit:source_units.add(unit)
            target=args.get('convert_to')
            if target is not None:
                factors=_MASS_FACTORS if target in _MASS_FACTORS else _TIME_FACTORS
                if target not in factors or unit not in factors:
                    raise ValueError('unit_source_required')
                operand.update(input_value=str(value),input_unit=unit)
                with localcontext() as ctx:
                    ctx.prec=80;ctx.traps[Inexact]=args.get('decimals') is None
                    value=value*factors[unit]/factors[target]
                operand.update(normalized_value=str(value),normalized_unit=target)
            values[name]=value
            operand_sources.append(operand)
        if args.get('convert_to') is None:
            # Known source scales cannot silently be added or relabelled. Other
            # units (e.g. price times count) retain the existing arithmetic path.
            for factors in (_MASS_FACTORS,_TIME_FACTORS):
                scales={factors[u] for u in source_units if u in factors}
                output_unit=args.get('unit','')
                if scales and output_unit in factors:scales.add(factors[output_unit])
                if len(scales)>1:raise ValueError('unit_conversion_required')
        expression=args['expression']
        if not isinstance(expression,str) or len(expression)>1440:raise ValueError('expression_bounds')
        expressions=expression.split(';')
        if len(expressions)>8:raise ValueError('expression_count_exceeded')
        results=[]
        for expr in expressions:
            expr=expr.strip()
            tree=ast.parse(expr,mode='eval')
            for node in ast.walk(tree):
                if isinstance(node,ast.Constant) and node.value not in (0,1,100):
                    raise ValueError('use_source_bound_variables')
            value=evaluate_expression(expr,values,args.get('decimals'))
            results.append({'expression':expr,'value':format(value,'f')})
        unit=args.get('convert_to') or args.get('unit','')
        if not isinstance(unit,str) or len(unit)>12:raise ValueError('unit_bounds')
        return {'ok':True,'unit':unit,**(results[0] if len(results)==1 else {'results':results}),
                'sources':[i['quote'] for i in items],'operand_sources':operand_sources}
    except (ValueError,TypeError,KeyError,SyntaxError,ArithmeticError,RecursionError) as error:
        messages={'operand_source_required':'某项quote不在本轮或最近用户原文中；用read_conversation_history查原用户消息并补真实message_id，禁止猜ID或反复重试相同参数。',
                  'operand_source_mismatch':'某个value与其quote中的数字不符；按原文核对数值及引用。',
                  'unsupported_calendar_duration':'duration只支持同日或明确次日的时分差，不支持跨日期历法；不要重复用它计算日期差。',
                  'use_source_bound_variables':'若设置convert_to，变量已在算式前统一单位，不要再乘除换算系数。业务数字必须通过values引用原文；此工具不支持自造单位转换系数。',
                  'unit_source_required':'unit须与quote中该数字的原文单位一致；convert_to只能在吨/千克/公斤/克或小时/分钟/秒的同一类内换算，不能改写原文数值或跨类换算。',
                  'unit_conversion_required':'原文单位尺度尚未统一；请用原文数值和unit，设置同类目标convert_to，expression直接使用转换后的变量，不要自行乘除换算系数。',
                  'expression_count_exceeded':'一次最多8项算式；请将算式按最多8项拆分调用，保留全部所需结果，不要重复提交超限参数。',
                  'expression_bounds':'expression须为不超过1440字符的字符串，每项算式不超过180字符。',
                  'unsupported':'算式仅支持已绑定变量、四则和括号，或单个已绑定变量；不支持函数、幂、索引及未绑定变量，每项最多180字符。',
                  'rounding_required':'换算或计算结果不是有限小数；请按所需精度明确decimals（0至12），不要把近似值当精确值。',
                  'deduction_missing':'原文明确扣除项未逐项列齐；请补全deductions并保留各项原文。'}
        code='rounding_required' if isinstance(error,Inexact) else str(error) if str(error) in messages else 'calculation_input_invalid'
        return {'ok':False,'error':code,'retryable':False,
                'message':messages.get(code,'请核对完整扣除项、明确跨日与变量；仅支持四则，多个算式用分号。不支持的类型不要重复尝试。')}
