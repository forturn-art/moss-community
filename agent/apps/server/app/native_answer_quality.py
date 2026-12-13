"""Current-request scope and source checks; no extra model or hidden rewrite."""
from copy import deepcopy
import re

_WEATHER=re.compile(r'天气|气温|下雨|降雨|降水|下雪|weather|rain forecast',re.I)
_TRANSFORM=re.compile(r'翻译|translate|改写|润色|语法|这句话',re.I)


class AnswerQuality:
    def __init__(self,request,history=(),source_reader=None):
        self.request=request
        self.history={str(row.get('id')):row for row in history if isinstance(row,dict)}
        self.source_reader=source_reader
        self.weather=bool(_WEATHER.search(request) and not _TRANSFORM.search(request))
        if re.fullmatch(r'\s*(?:那|那么)?(?:明天|后天|今天)呢[？?]?\s*',request):
            self.weather=any(row.get('role')=='user' and _WEATHER.search(row.get('content','')) for row in self.history.values())
        self.strict=bool(re.search(r'只(?:写|输出|返回|回答|给|告诉|说明)|仅(?:写|输出|返回|回答)|严格输出|不要.*(?:解释|过程|补充)|[一二三四五六七八九十\d]+句(?:话|解释|回答)|不超过\d+个?字',request))
        closed_material=bool(re.search(r'(?:只|仅)(?:依据|根据|按|用|基于).{0,12}(?:材料|本轮|以下|下列|合成|文本)',request))
        self.closed_material=closed_material
        needs_background=bool(re.search(r'本项目|项目约定|我的偏好|结合.{0,12}(?:项目|背景)|按.{0,8}个人',request))
        self.restrict_background=self.weather or closed_material or (self.strict and not needs_background)
        lengths=[int(n) for n in re.findall(r'(\d+)\s*(?:个字符|字符|字)',request)]
        short_contract=bool(re.search(r'数字|百分比|[一二三四五六七八九十\d]+句|严格输出.{0,3}行',request)) or bool(lengths and max(lengths)<=400)
        self.buffer_output=self.strict and short_contract and not (lengths and max(lengths)>400)
        self.accepted_location=None
        self.explicit_weather_defaults=[]
        self.allow_weather_defaults=not bool(re.search(r'(?:不|别|不要|不得).{0,12}(?:默认|保存|个人|项目|工作)',request))

    def policy(self):
        text='标量四则运算或明确同日/次日HH:MM时长扣减，先用 calculate_answer 从用户原文计算；多项算式一次以分号分隔。吨/千克/公斤/克换算用原文数值加unit和convert_to；程序在算式前已统一变量单位，expression不得再乘除换算系数。quote必须逐字连续复制用户原文，不能添改字。该工具不验证业务规则，不是历法日期或时区转换器，不要为这些问题尝试不支持的参数。'
        text+=' 简短事实问题通常用一两句直接回答并附必要来源，不复述题目、不另列长清单或收尾邀请。工具失败用普通话简短说明未取得什么；用户没问排障时不展示错误码、推测故障原因或让用户选择重试方案。'
        if self.restrict_background:
            text+=' 本轮只使用用户明确给出的材料和直接相关的本会话上下文；不要补入个人工作地点、项目名称或旧任务。'
        if self.closed_material:
            text+=' 用户限定仅按给定材料时，结论与缺口都限于这些材料；未提供的法律、权限、审批或行业规则不能补成必需条件。材料冲突就简短指出冲突，材料缺项就只指出原文缺项，不另列通用核验清单、表格或重复总结。'
        if self.strict:
            text+=' 用户限定的字数、行数、句数和输出形式高于默认解释、建议及收尾话术；直接给要求的正文。'
        text+=' 天气查询在 weather_location 提供用户原文location和quote；最近用户原文自动核对，较旧消息用read_conversation_history取得真实message_id，不编造ID。天气追问沿用用户已确认城市，不重复问地点；跨轮重读用url，不沿用上轮source_ref。已有明确当前数据覆盖追问时直接答复并说明数据时点。工作地点、项目地点、助手猜测均不算天气地点。地点未知就简短询问城市，不外查猜城市。'
        return text

    def web_tools(self,tools):
        result=[]
        for tool in tools:
            if tool['function']['name'] not in ('search_web','read_web_page'):
                result.append(tool);continue
            tool=deepcopy(tool)
            tool['function']['parameters'].setdefault('properties',{})['weather_location']={
                'type':'object','description':'天气查询地点的用户原文来源；非天气无需填写。',
                'properties':{'location':{'type':'string'},'quote':{'type':'string'},'message_id':{'type':'string'}},
                'required':['location','quote']}
            result.append(tool)
        return result

    def check_web(self,args):
        ref=args.get('weather_location')
        required=self.weather or bool(_WEATHER.search(str(args.get('query',''))))
        if ref is None and not required:return None
        if ref is None and self.accepted_location and (not args.get('query') or self.accepted_location in args['query']):return None
        if isinstance(ref,dict):
            location=ref.get('location');quote=ref.get('quote');mid=ref.get('message_id')
            source=self.request
            if mid:
                row=self.history.get(str(mid))
                if row is None and self.source_reader:row=self.source_reader(str(mid))
                source=row.get('content','') if isinstance(row,dict) and row.get('role')=='user' else ''
            elif isinstance(quote,str) and quote not in source:
                rows=list(self.history.values())
                if not rows and self.source_reader:rows=self.source_reader(None) or []
                matches=[r for r in rows if r.get('role')=='user' and quote in r.get('content','')]
                if len(matches)==1:source=matches[0]['content']
            defaults=self.explicit_weather_defaults if self.allow_weather_defaults else []
            candidates=[source,*defaults] if not mid else [source]
            if (isinstance(location,str) and 1<len(location)<=80 and isinstance(quote,str) and quote
                    and location in quote and any(quote in s for s in candidates)
                    and (_WEATHER.search(quote) or self._clarified_city(location,quote,source))
                    and not _TRANSFORM.search(quote)
                    and (not args.get('query') or location in args['query'])):
                self.accepted_location=location
                return None
        return {'ok':False,'error':'weather_location_required',
                'message':'天气地点缺少用户明确来源。请简短询问城市；不能从工作或项目地点推断。','retryable':False}

    def _clarified_city(self,location,quote,source):
        # A bare city is usable only as a reply to the immediately preceding
        # weather-location question, not as a random past work/home location.
        rows=list(self.history.values())
        if not rows and self.source_reader:rows=self.source_reader(None) or []
        if source==self.request and quote in source and re.fullmatch(
                r'\s*(?:那|换|改查|改为|查)(?:成|到)?\s*'+re.escape(location)+r'(?:呢)?[？?。!！]?\s*',source):
            previous=[r for r in rows if r.get('role')=='user' and r.get('content')!=self.request]
            for row in reversed(previous):
                previous_text=row.get('content','')
                if _WEATHER.search(previous_text) and not _TRANSFORM.search(previous_text):return True
                if not re.fullmatch(r'\s*(?:那|那么)?(?:明天|后天|今天)呢[？?]?\s*',previous_text):break
        if quote.strip(' 。！!')!=location or source.strip(' 。！!')!=location:return False
        for i,row in enumerate(rows):
            if (row.get('role')=='assistant' and re.search(r'城市|地区|地点',row.get('content',''))
                    and i>0 and rows[i-1].get('role')=='user'
                    and _WEATHER.search(rows[i-1].get('content',''))):
                following=rows[i+1:]
                if not following and source==self.request:return True
                if following and following[0].get('role')=='user' and following[0].get('content','').strip(' 。！!')==location:
                    return True
        return False

    def finish(self,text):
        if not self.buffer_output or not isinstance(text,str):return text
        text=text.strip()
        fenced=re.fullmatch(r'```(?:text|plaintext)?\s*\n([\s\S]*?)\n```',text)
        if fenced:text=fenced.group(1)
        if re.search(r'不要空行|不含空行|严格输出.{0,3}行',self.request):
            text='\n'.join(line.strip() for line in text.splitlines() if line.strip())
        if (len(text)<=400 and re.search(r'一句(?:话|解释|回答)',self.request)
                and not any(marker in text for marker in ('`','"',"'"))):
            quoted=[];parts=[]
            for i,char in enumerate(text):
                if char in '“「':quoted.append({'“':'”','「':'」'}[char])
                elif quoted and char==quoted[-1]:quoted.pop()
                if char=='。' and not quoted and text[i+1:].strip():char='；'
                parts.append(char)
            text=''.join(parts)
        return text
