"""Tenant-owned task records through the public hosted plugin contract."""
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import base64
import binascii
import uuid
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import socket
from urllib.parse import urlsplit
import threading

if __package__:
    from .task_tree import TaskTree
else:  # Existing isolated plugin tests load this entry point by filename.
    import importlib.util
    _tree_spec = importlib.util.spec_from_file_location('fde_task_tree', Path(__file__).with_name('task_tree.py'))
    _tree_module = importlib.util.module_from_spec(_tree_spec)
    _tree_spec.loader.exec_module(_tree_module)
    TaskTree = _tree_module.TaskTree

from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.adapters import principal_from_account
from dsh_plugin_runtime.client_context import get_client_context

STATES = ('待领取', '进行中', '已完成')
IDENTITY = {'tenant_id', 'account_id', 'permissions', 'principal', 'roles', 'session'}
DEFAULT_PROMPTS = {
    'add': '可先登记标题，再补简短描述、核心要求和怎样算完成；记录真实提出者。统一TASK六位编号，旧号留作别名；资料只放有用链接，原型可选。未确认的需求只登记，不自动开发。先读取项目规则和最新任务，保存后读回，不覆盖他人。',
    'claim': '允许干中学：在已授权范围内持续完善任务；讨论确认的范围、交付要求和验收变化及时写回原任务与现行设计，保留变更原因，关闭前核对最终版本。新增业务或权限取舍先与项目负责人确认，不自行扩权或降低标准。先读取最新任务、管理约定和项目规则。仅按项目负责人已同意的范围领取；写明AI客户端、对话和负责范围，已领取不得重复领取，包括同用户不同对话；原领取者接续读取即可。超过五天无实质进展回收，历史保留。先核对文件和运行占用，收到实际领取确认再开始。只同步确认范围、开发完成、加载生效、验收、阻塞和交付等关键里程碑，写清做了什么、还差什么、下一步；调试细节不刷进度。未成功领取的开发无效，不补造过去领取。',
    'submit': '提交最后做成什么、已确认的变化和未完成项。更新现行设计，列出文档、代码、可选原型、检查记录的位置和真实时间。逐项记录通过、失败或未检查与受测版本，说明实际生效阶段。跨用户先提交管家检查、合并与合并后复验，保持进行中；同用户按原方式。全部必交完成、文档更新且必需检查通过才完成，保存后读回。后续从最终实现继续，不只修改状态。',
}


def now():
    return datetime.now(timezone.utc).isoformat()


def text(value, label, limit=12000, optional=False):
    if optional and value in (None, ''):
        return ''
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{label}不能为空，最多{limit}字')
    # Credentials are not task material. Reject, never persist them or return them in errors.
    if re.search(r'(?i)\bBearer\s+\S+|\bsk-[A-Za-z0-9_-]{16,}', value):
        raise ValueError('任务资料不能包含凭据')
    return value.strip()


def collection(value, label, maximum=100):
    if not isinstance(value, list) or len(value) > maximum or not all(isinstance(x, dict) for x in value):
        raise ValueError(f'{label}格式不正确或超过{maximum}项')
    return value


def material(value):
    kind = value.get('kind', 'document')
    if kind not in {'document', 'code', 'prototype', 'verification', 'reference'}:
        raise ValueError('资料类型不支持')
    location = text(value.get('location'), '资料位置', 2000)
    if re.match(r'(?i)\s*(javascript|data|vbscript):', location):
        raise ValueError('资料地址不安全')
    result = {'kind': kind, 'name': text(value.get('name'), '资料名称', 120), 'location': location,
              'purpose': text(value.get('purpose'), '用途', 2000, True)}
    if location.startswith('task-attachment:') and value.get('attachment_id'):
        result.update({k:value[k] for k in ('attachment_id','mime','size','author','created_at') if k in value})
    viewport = value.get('viewport')
    if viewport is not None:
        if not isinstance(viewport, dict) or set(viewport) != {'width', 'height'} or any(type(viewport[k]) is not int or not 100 <= viewport[k] <= 8000 for k in viewport):
            raise ValueError('原型画布尺寸不正确')
        result['viewport'] = viewport
    if 'completed_at' in value:
        date = value['completed_at']
        if date is not None:
            try:
                datetime.fromisoformat(date.replace('Z', '+00:00'))
            except (ValueError, TypeError, AttributeError):
                raise ValueError('成果时间不正确') from None
        result['completed_at'] = date
    return result


def usage_summary(runs):
    recorded=[r['tokens'] for r in runs if r.get('tokens') is not None]
    return {'active_seconds':sum(r['active_seconds'] for r in runs), 'runs':len(runs),
            'token_count':sum(t['count'] for t in recorded) if recorded else None,
            'token_runs':len(recorded), 'estimated_token_runs':sum(t['kind']=='estimated' for t in recorded)}


def run_record(raw):
    if not isinstance(raw, dict):
        raise ValueError('请提供实际开发运行记录')
    result={k:text(raw.get(k), '运行记录', 2000) for k in ('id','started_at','ended_at','source')}
    try:
        begin=datetime.fromisoformat(result['started_at'].replace('Z','+00:00'))
        end=datetime.fromisoformat(result['ended_at'].replace('Z','+00:00'))
        if begin.tzinfo is None or end.tzinfo is None:
            raise ValueError
        elapsed=(end-begin).total_seconds()
    except (ValueError, TypeError):
        raise ValueError('运行起止时间须包含时区且格式正确') from None
    seconds=raw.get('active_seconds')
    if type(seconds) is not int or seconds<0 or seconds>elapsed:
        raise ValueError('实际运行秒数不能为负数或超过起止区间；暂停和等待不计')
    result['active_seconds']=seconds
    tokens=raw.get('tokens')
    if tokens is not None:
        if not isinstance(tokens,dict) or type(tokens.get('count')) is not int or tokens['count']<0 or tokens.get('kind') not in {'reported','estimated'}:
            raise ValueError('token需有实际数量或明确估算；未知请留空')
        tokens={k:tokens[k] for k in ('count','kind')}
        tokens['source']=text(raw['tokens'].get('source'),'token来源与估算方法',2000)
    result['tokens']=tokens
    return result


def scope_hash(task):
    return hashlib.sha256(json.dumps([task.get('requirements'),task.get('acceptance')],sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def check_results(task, raw):
    cleaned=[]
    for item in collection(raw,'验收结果',30):
        if item.get('id') not in {x['id'] for x in task['acceptance']} or item.get('result') not in {'passed','failed','unverified','not_applicable'}:
            raise ValueError('验收结果与当前标准不一致')
        cleaned.append({'id':item['id'],'result':item['result'],'evidence':text(item.get('evidence'),'验收依据'), 'version':text(item.get('version'),'受测版本',2000)})
    if len({x['id'] for x in cleaned})!=len(cleaned):raise ValueError('验收结果编号不能重复')
    return cleaned


def acceptance_progress(task):
    required=[x for x in task.get('acceptance',[]) if x['required']]
    report=task.get('verification',{});valid=report.get('scope_hash')==scope_hash(task)
    checks=report.get('checks',[]) if valid else []
    delivery=task.get('deliveries',[])[-1] if task.get('deliveries') else {}
    if task.get('ended_at') and task.get('ended_at')==delivery.get('completed_at') and delivery.get('requirements')==task.get('requirements') and delivery.get('acceptance')==task.get('acceptance'):
        checks=delivery.get('checks',[])
    historical=bool(delivery.get('historical') and not checks and not report)
    results={x['id']:x for x in checks};passed=sum(results.get(x['id'],{}).get('result')=='passed' for x in required)
    failed=sum(results.get(x['id'],{}).get('result')=='failed' for x in required)
    return {'passed':passed,'required':len(required),'failed':failed,'unverified':len(required)-passed-failed,
            'percent':round(100*passed/len(required),1) if required and not historical else None,'historical':historical,'stale':bool(report and not valid),
            'basis':'按当前必需验收的记录计算；开发者报告不代替实际质量验收'}


def task_fields(raw):
    if not isinstance(raw, dict) or IDENTITY.intersection(raw):
        raise ValueError('任务资料包含不可信身份或格式不正确')
    acceptance = []
    for item in collection(raw.get('acceptance', []), '验收标准', 30):
        if type(item.get('required', True)) is not bool:
            raise ValueError('必需验收必须为布尔值')
        acceptance.append({'id': text(item.get('id'), '验收编号', 80),
                           'text': text(item.get('text'), '验收内容', 2000),
                           'required': item.get('required', True) is not False})
    if len({x['id'] for x in acceptance}) != len(acceptance):
        raise ValueError('验收编号不能重复')
    return {'title': text(raw.get('title'), '标题', 180), 'brief': text(raw.get('brief'), '简短描述', 500, True),
            'requirements': text(raw.get('requirements'), '核心要求', optional=True),
            'approval': text(raw.get('approval'), '确认依据', 4000, True),
            'acceptance': acceptance, 'materials': [material(x) for x in collection(raw.get('materials', []), '资料')],
            'project': text(raw.get('project'), '项目', 200, True),
            'location': text(raw.get('location'), '工作位置', 2000, True),
            'due_at': text(raw.get('due_at'), '截止时间', 100, True)}


def manual_fields(raw):
    if not isinstance(raw,dict):raise ValueError('人工任务资料格式不正确')
    result={'assignee':text(raw.get('assignee'),'指派对象',200,True)}
    if raw.get('assignee_id'):result['assignee_id']=text(raw['assignee_id'],'指派对象标识',200)
    deadline=raw.get('deadline')
    if deadline is not None:
        if not isinstance(deadline,dict) or len(deadline)!=1:raise ValueError('截止时间格式不正确')
        if 'days' in deadline:
            if type(deadline['days']) is not int or not 1<=deadline['days']<=36500:raise ValueError('截止天数必须为正整数')
        elif 'date' in deadline:
            try:datetime.strptime(deadline['date'],'%Y-%m-%d')
            except (ValueError,TypeError):raise ValueError('截止日期格式不正确') from None
        else:raise ValueError('截止时间格式不正确')
    result['deadline']=deadline
    return result


def client_fields(raw):
    if not isinstance(raw, dict):
        raise ValueError('请使用实际工具对话授权')
    return {k:text(raw.get(k), label, limit) for k,label,limit in [('name','工具',120),('conversation','对话',500)]} | {k:text(raw[k],'注册工具身份',200) for k in ('user','tool','grant_id','client_id','client_name') if k in raw}


def actor_record(actor, client=None):
    c=client or {}
    return {'account_id':actor,'user':c.get('user',''),'tool':c.get('tool',c.get('name','')),'conversation':c.get('conversation','')}


def preparation(task):
    if task.get('archived'):
        return '已归档'
    if task.get('frozen'):
        return '已冻结'
    if task.get('requirements') and task.get('approval') and any(x['required'] for x in task.get('acceptance',[])):
        return '可以领取'
    if any(x['kind']=='prototype' for x in task.get('materials',[])):
        return '已有原型'
    if task.get('requirements') or task.get('materials'):
        return '已有方案'
    return '只有标题'


def commit_id(value):
    if not isinstance(value,str) or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}',value):
        raise ValueError('请提供40或64位实际提交指纹')
    return value


def workspace_source(raw):
    if not isinstance(raw,dict):raise ValueError('独立提交需要来源用户、工具和设备')
    result={k:text(raw.get(k),'工作区来源',200) for k in ('user_slug','tool_slug','device_slug')}
    if any(not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',v) for v in result.values()):raise ValueError('来源须为小写字母数字短名')
    return result


def validate_workspace_source(workspace,raw,identifier):
    source=workspace_source(raw)
    prefix='codex/'+ '-'.join(source[k] for k in ('user_slug','tool_slug','device_slug'))+'/task-'+identifier.removeprefix('TASK-')+'-'
    if not workspace['branch'].startswith(prefix) or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',workspace['branch'][len(prefix):]):raise ValueError('分支须对应来源与实际六位任务号')
    return source


def workspace_fields(raw):
    if not isinstance(raw,dict) or raw.get('mode')!='worktree':
        raise ValueError('跨用户领取需声明独立worktree、分支和固定基线')
    return {'mode':'worktree',**{k:text(raw.get(k),'worktree位置与分支',2000) for k in ('path','branch','target_branch')},'base_commit':commit_id(raw.get('base_commit'))}


def github_pr_url(value):
    value=text(value,'GitHub PR地址',500)
    match=re.fullmatch(r'https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)',value)
    allowed=json.loads((Path(__file__).parents[1]/'plugin.json').read_text()).get('client_access',{}).get('github_read',{}).get('allowed_repositories',[])
    if not match or '/'.join(match.groups()[:2]) not in allowed:raise ValueError('请填写已允许仓库的GitHub PR地址')
    return value


def add_notice(task,actor,client,target,reason,next_action,version='',kind='action'):
    values={'target':target,'reason':reason,'next':next_action,'version':version,'kind':kind}
    key=hashlib.sha256(json.dumps(values,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    notices=task.setdefault('notices',[])
    if not any(n['key']==key for n in notices):
        notices.append({**values,'key':key,'id':uuid.uuid4().hex,'status':'pending','at':now(),'source':{'account_id':actor,'client':deepcopy(client)}})
    return notices


def resolve_notices(task,actor,client,kinds):
    for item in task.get('notices',[]):
        if item['status']=='pending' and item['kind'] in kinds:
            item.update(status='resolved',resolved_at=now(),resolved_by={'account_id':actor,'client':deepcopy(client)})


class TaskManagementPlugin:
    @property
    def tree(self):
        return TaskTree(self, task_fields, text, client_fields, now)
    supports_cancellation = True

    def __init__(self, context):
        self.context = context
        self.lock = threading.RLock()
        self.db = None
        self.center = self._center_info()

    def _center_info(self):
        path = Path(self.context.data_dir) / 'central-instance.json'
        if path.is_symlink():
            raise ValueError('invalid_central_instance')
        value = json.loads(path.read_text())
        origin = value['origin'].rstrip('/')
        parts = urlsplit(origin)
        if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.path or parts.query or parts.fragment:
            raise ValueError('中央任务入口必须是无凭据的HTTPS服务地址')
        result = {'origin': origin, 'label': value.get('label', 'Moss FDE'), 'is_center': False, 'instance_id': ''}
        marker = Path(self.context.data_dir) / 'central-instance.json'
        if marker.exists() and not marker.is_symlink():
            try:
                installed = json.loads(marker.read_text())
                if installed.get('host') == socket.gethostname() and installed.get('origin') == origin and isinstance(installed.get('instance_id'), str) and installed['instance_id']:
                    result.update(is_center=True, instance_id=installed['instance_id'])
            except (OSError, ValueError, TypeError):
                pass  # Invalid deployment markers must fail closed, not grant writes.
        return result

    def start(self):
        with self.lock:
            if self.db is not None:
                return
            self.center = self._center_info()
            root = Path(self.context.data_dir)
            root.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(root / 'tasks.sqlite3', timeout=10, check_same_thread=False, isolation_level=None)
            self.db.execute('PRAGMA journal_mode=WAL').fetchone()
            self.db.executescript((Path(__file__).parents[1] / 'schema.sql').read_text(encoding='utf-8'))

    def close(self):
        with self.lock:
            if self.db is not None:
                self.db.close()
                self.db = None

    @staticmethod
    def principal(account):
        return principal_from_account(account)

    def health(self):
        return {'state': 'ready' if self.db is not None else 'stopped'}

    def _rules(self, tenant, include_history=True):
        ordering = 'ORDER BY revision' if include_history else 'ORDER BY revision DESC LIMIT 1'
        rows = self.db.execute('SELECT data FROM rules WHERE tenant=? '+ordering, (tenant,)).fetchall()
        if not rows:
            record = {'revision': 1, 'prompts': deepcopy(DEFAULT_PROMPTS), 'author': '插件初始约定', 'created_at': now()}
            self.db.execute('INSERT INTO rules VALUES(?,?,?)', (tenant, 1, json.dumps(record, ensure_ascii=False)))
            rows = [(json.dumps(record, ensure_ascii=False),)]
        history = [json.loads(x[0]) for x in rows]
        return {**history[-1], 'history': history} if include_history else history[-1]

    def _settings(self, tenant):
        row=self.db.execute('SELECT data FROM task_settings WHERE tenant=?',(tenant,)).fetchone()
        settings=json.loads(row[0]) if row else {'revision':1,'states':list(STATES),'sort_mode':'updated','order':[]}
        ids=[x[0] for x in self.db.execute('SELECT id FROM tasks WHERE tenant=? ORDER BY rowid DESC',(tenant,))]
        settings.setdefault('categories',[{'id':x,'name':n,'kind':x} for x,n in [('development','开发任务'),('test','测试任务'),('manual','人工任务')]])
        settings.setdefault('tab_order',['tasks']+['category:'+c['id'] for c in settings['categories']]+['statistics','developers','rules','contract'])
        if 'statistics' not in settings['tab_order']:settings['tab_order'].insert(settings['tab_order'].index('developers'),'statistics')
        settings['order']=[x for x in ids if x not in settings['order']]+[x for x in settings['order'] if x in ids]
        return settings

    def _category_kind(self, tenant, identifier):
        category=next((c for c in self._settings(tenant)['categories'] if c['id']==identifier),None)
        if category is None:raise ValueError('分类不存在')
        return category['kind']

    @staticmethod
    def _claimed_kind(task):
        # Legacy active claims have no trusted manual-purpose receipt; never infer
        # their original purpose from a category editable after the claim.
        return task.get('claim_kind') or next((e.get('claim_kind') for e in reversed(task.get('history',[])) if e.get('action')=='claim' and e.get('claim_kind')),None) or 'development'

    def _validate_category_change(self, tenant, task, identifier):
        new=self._category_kind(tenant,identifier)
        if task.get('owner') and task['status']!='已完成':
            current=self._category_kind(tenant,task.get('category_id','development'))
            if (new=='manual')!=(current=='manual') or (new=='manual')!=(self._claimed_kind(task)=='manual'):
                raise ValueError('有效AI领取期间不能改变人工或开发用途；请原负责人先交回任务')
        return new

    def _listing(self, tenant, rules, *, summary=False):
        settings=self._settings(tenant)
        # Only paging drops sections absent from its summary/filter contract.
        # Legacy records needing history-derived fields keep the original path.
        projection="CASE WHEN json_type(data,'$.proposed_by')='object' AND json_type(data,'$.milestones')='array' THEN json_remove(data,'$.history','$.rounds','$.milestones') ELSE data END" if summary else 'data'
        tasks=[self._enrich(json.loads(x[0])) for x in self.db.execute('SELECT '+projection+' FROM tasks WHERE tenant=?',(tenant,))]
        positions={identifier:i for i,identifier in enumerate(settings['order'])}
        for t in tasks:t['sequence']=positions[t['id']]+1
        if settings['sort_mode']=='manual':tasks.sort(key=lambda t:positions[t['id']])
        else:tasks.sort(key=lambda t:(t.get('updated_at') or '',t['id']),reverse=True)
        return {'center':deepcopy(self.center),'tasks':tasks,'rules':rules,'states':settings['states'],'version':'0.1.12','manual_order':settings['order'],
                'settings_revision':settings['revision'],'sort_mode':settings['sort_mode'],'categories':settings['categories'],'tab_order':settings['tab_order']}

    @staticmethod
    def _viewer_relations(task, account):
        found=[]
        if task.get('proposed_by',{}).get('account_id')==account or any(r.get('proposed_by',{}).get('account_id')==account for r in task.get('requests',[])):
            found.append('我添加的')
        if task['status']=='进行中' and task.get('owner')==account:found.append('我执行的')
        if task['status']=='已完成' and (task.get('manual',{}).get('completion',{}).get('author')==account or any((d.get('developer',{}).get('author') or d.get('author'))==account for d in task.get('deliveries',[]))):
            found.append('我完成的')
        return found

    def _paged_listing(self, tenant, rules, account, query):
        if not isinstance(query,dict):raise ValueError('清单查询格式不正确')
        page,size=query.get('page',1),query.get('page_size',20)
        if type(page) is not int or page<1 or type(size) is not int or not 1<=size<=100:raise ValueError('页码必须为正整数，每页1至100项')
        mine=query.get('mine',False);kind=query.get('mine_type','全部')
        if type(mine) is not bool or kind not in {'全部','我添加的','我执行的','我完成的'}:raise ValueError('我的任务筛选不正确')
        search=query.get('search','');category=query.get('category_id','');state=query.get('state','全部' if mine and kind=='我完成的' else '未完成')
        if not all(isinstance(v,str) for v in (search,category,state)) or len(search)>500:raise ValueError('清单筛选格式不正确')
        reference=query.get('feedback_reference')
        if reference is not None and (not isinstance(reference,str) or not re.fullmatch(r'fb_[a-f0-9]{24}',reference)):
            raise ValueError('缺陷引用编号不正确')
        location='/workspace/diagnostics?feedback='+reference if reference is not None else None
        result=self._listing(tenant,rules,summary=True)
        search=search.lower();matched=[]
        for task in result['tasks']:
            if category and task.get('category_id','development')!=category:continue
            if location is not None and not any(m.get('kind')=='reference' and m.get('location')==location
                                               for m in task.get('materials',[])):continue
            if state=='未完成':
                if task['status']=='已完成':continue
            elif state!='全部' and task['display_status']!=state:continue
            relations=self._viewer_relations(task,account)
            if mine and (not relations or kind!='全部' and kind not in relations):continue
            haystack=' '.join([task['id'],*task.get('legacy_ids',[]),task['title'],task.get('brief','')]).lower()
            if search and search not in haystack:continue
            matched.append((task,relations))
        total=len(matched);page=min(page,max(1,(total+size-1)//size))
        keys={'id','title','brief','legacy_ids','category_id','status','display_status','archived','frozen','revision','updated_at','owner','owner_client','members','proposed_by','display_solver','historical_solver','solver_conversation_id','solver_conversation_title','merged_into','preparation','progress','usage','acceptance_progress','design_stage','human_review','difficulty','kind','parent_id','required','split_replaced','development_stage','development_progress'}
        summaries=[]
        for task,relations in matched[(page-1)*size:page*size]:
            item={k:deepcopy(task[k]) for k in keys if k in task}
            item['viewer_relations']=relations
            item['source']={'mode':task.get('source',{}).get('mode')}
            item['manual']={'assignee':task.get('manual',{}).get('assignee','')}
            if task.get('kind')=='goal':item['task_tree']=self.tree.summary(task,tenant)
            summaries.append(item)
        result.update(tasks=summaries,total=total,page=page,page_size=size,task_ids=[t['id'] for t,_ in matched],viewer={'account_id':account})
        if reference is not None:result['feedback_reference']=reference
        return result

    @staticmethod
    def _history_page(items, revision, query):
        if type(query.get('expected_revision')) is not int or query['expected_revision'] != revision:
            raise ValueError('读取版本已变化，请重新读取当前版本后从第一页开始')
        page, size = query.get('page', 1), query.get('page_size', 20)
        if type(page) is not int or page < 1 or type(size) is not int or not 1 <= size <= 100:
            raise ValueError('页码必须为正整数，每页1至100项')
        if page > max(1, (len(items) + size - 1) // size):
            raise ValueError('历史页码超出范围')
        return {'items': deepcopy(items[(page-1)*size:page*size]), 'revision': revision,
                'total': len(items), 'page': page, 'page_size': size, 'has_more': page*size < len(items)}

    def _current_task(self, task, account):
        result = deepcopy({key:value for key,value in task.items() if key not in ('history','rounds','milestones','deliveries')})
        result['view_context'] = {'viewer_relations': self._viewer_relations(task, account)}
        result['sections'] = {}
        for key in ('history', 'rounds', 'milestones', 'deliveries'):
            result['sections'][key] = {'present': key in task, 'total': len(task.get(key, [])),
                                       'revision': task['revision']}
            result.pop(key, None)
        if task.get('deliveries'):
            result['sections']['deliveries']['latest_implementation'] = task['deliveries'][-1].get('implementation', '')
        if task.get('rounds'):
            result['sections']['rounds']['last_received_at'] = task['rounds'][-1].get('received_at')
        return result

    def _statistics(self, tenant, rules, query):
        difficulty=query.get('difficulty','all');person=query.get('person','');role=query.get('relation','all')
        page,size=query.get('page',1),query.get('page_size',20)
        if difficulty not in ('all',None,1,2,3,4,5) or isinstance(difficulty,bool):raise ValueError('难度筛选不正确')
        if not isinstance(person,str) or role not in {'all','proposed','solved'}:raise ValueError('人员筛选不正确')
        if type(page) is not int or page<1 or type(size) is not int or not 1<=size<=100:raise ValueError('统计页码不正确')
        category=query.get('category_id','')
        if not isinstance(category,str):raise ValueError('分类筛选不正确')
        def identity(account, name):
            return {'key':'account:'+account if account else 'legacy:'+name if name else 'unknown',
                    'name':name or account or '未记录','historical':not bool(account)}
        people={};matched=[];buckets={str(n):0 for n in range(1,6)};buckets['unrated']=0
        for data, in self.db.execute('SELECT data FROM tasks WHERE tenant=?',(tenant,)):
            t=self._enrich(json.loads(data))
            if t.get('merged_into') or t.get('kind')=='goal' or t.get('split_replaced') or (t.get('archived') and t['status']!='已完成'):continue
            if category and t['category_id']!=category:continue
            if difficulty!='all' and t['difficulty']!=difficulty:continue
            proposed=t.get('proposed_by',{});a=identity(proposed.get('account_id',''),proposed.get('user',''))
            done=t['status']=='已完成';b=None
            if done:
                completion=t.get('manual',{}).get('completion') or (t.get('deliveries') or [{}])[-1]
                developer=completion.get('developer',{})
                account=developer.get('author') or completion.get('author') or t.get('owner','')
                member=next((m for m in t.get('members',[]) if m.get('account_id')==account),{})
                client=developer.get('client') or completion.get('client') or member.get('client') or t.get('owner_client',{})
                b=identity(account,client.get('user') or t.get('display_solver') or t.get('historical_solver') or '')
            bucket=str(t['difficulty']) if t['difficulty'] else 'unrated'
            for who,field in [(a,'proposed')]+([(b,'solved')] if b else []):
                row=people.setdefault(who['key'],{**who,'proposed':0,'solved':0,'proposed_by_difficulty':{str(n):0 for n in range(1,6)},'solved_by_difficulty':{str(n):0 for n in range(1,6)}})
                row[field]+=1;row[field+'_by_difficulty'][bucket]=row[field+'_by_difficulty'].get(bucket,0)+1
            if person and not ((role in {'all','proposed'} and a['key']==person) or (role in {'all','solved'} and b and b['key']==person)):continue
            if not person and role=='solved' and not done:continue
            buckets[bucket]+=1
            matched.append({k:deepcopy(t.get(k)) for k in ('id','title','brief','display_status','difficulty','updated_at')})
        matched.sort(key=lambda t:t['updated_at'] or '',reverse=True)
        total=len(matched);page=min(page,max(1,(total+size-1)//size))
        return {'people':sorted(people.values(),key=lambda p:(-p['solved'],-p['proposed'],p['name'])),
                'total':total,'difficulty_counts':buckets,'tasks':matched[(page-1)*size:page*size],
                'page':page,'page_size':size,'basis':'提出按原提出者，解决只计已完成工作项；总目标、已拆分替代、合并、取消不重复计。历史姓名单列，未评定不猜星级。'}

    def _get(self, tenant, identifier):
        identifier = text(identifier, '任务号', 100)
        alias = self.db.execute('SELECT canonical FROM aliases WHERE tenant=? AND alias=?', (tenant, identifier)).fetchone()
        row = self.db.execute('SELECT data FROM tasks WHERE tenant=? AND id=?', (tenant, alias[0] if alias else identifier)).fetchone()
        if row is None:
            raise LookupError('任务不存在或无权查看')
        return self._enrich(json.loads(row[0]))

    def _enrich(self, task):
        task.setdefault('kind','work')
        task.setdefault('category_id','development')
        task.setdefault('design_stage','未设计')
        task.setdefault('human_review','未人工复验')
        task.setdefault('difficulty',None)
        task.setdefault('development_progress',{'percent':None,'scope_kind':'task','scope':'','basis':'','author':'','at':None})
        development=task['development_progress']
        development['stale']=bool(development.get('scope_hash') and development['scope_hash']!=scope_hash(task))
        task.setdefault('notices',[])
        git=task.get('git')
        if git:
            try:git['stale']=(datetime.now(timezone.utc)-datetime.fromisoformat(git.get('facts_at','').replace('Z','+00:00')))>timedelta(minutes=10)
            except (ValueError,TypeError):git['stale']=True
        task['preparation']=preparation(task)
        task['display_status']='已归档' if task.get('archived') else '冻结' if task.get('frozen') else task.get('custom_status') or task['status']
        task['acceptance_progress']=acceptance_progress(task)
        task['acceptance_scope_hash']=scope_hash(task)
        if 'proposed_by' not in task:
            first={} if task.get('source') else next((e for e in task.get('history',[]) if e.get('action')=='save'),{})
            task['proposed_by']=actor_record(first.get('author',''),first.get('client'))
        if 'handovers' not in task:
            task['handovers']=[deepcopy(task['handover'])] if task.get('handover') else []
        if 'milestones' not in task:
            task['milestones']=[]
            labels={'claim':'已领取任务','admin_reclaim':'管理员已回收任务，原成果保留，等待重新领取','handoff':'任务已交接','submit':'已提交最终成果','reopen':'按新要求继续修改'}
            for event in task.get('history',[]):
                summary=event.get('progress',{}).get('done') if event.get('action')=='progress' else labels.get(event.get('action'))
                if summary:
                    task['milestones'].append({'kind':event.get('milestone_kind') or event['action'],'summary':summary,'at':event.get('at'),'author':event.get('author',''),'client':deepcopy(event.get('client',{}))})
        return task

    def _normalize_unowned(self, tenant, rules, tasks=None):
        # Historical descriptions are not trusted current claims. Keep every prior artifact.
        if tasks is None:
            tasks=(self._enrich(json.loads(row[0])) for row in self.db.execute(
                "SELECT data FROM tasks WHERE tenant=? AND json_extract(data,'$.status')='进行中' AND coalesce(json_extract(data,'$.owner'),'')='' AND coalesce(json_extract(data,'$.archived'),0)=0",(tenant,)).fetchall())
        for task in tasks:
            if task['status'] != '进行中' or task.get('owner') or task.get('archived') or task.get('manual_status',{}).get('after')=='进行中':
                continue
            task.update(status='待领取', owner_client={}, members=[], reserved_for='',
                        revision=task['revision'] + 1, updated_at=now())
            task.setdefault('history', []).append({'action': 'normalize_unowned', 'author': '系统',
                'at': task['updated_at'], 'rules_revision': rules['revision'],
                'notice': '历史进行中没有真实领取者，已规整为待领取；原成果与记录保留'})
            self._put(tenant, task)

    def _reclaim_stale(self, tenant, rules, tasks=None):
        current=datetime.fromisoformat(now())
        if tasks is None:
            tasks=(self._enrich(json.loads(row[0])) for row in self.db.execute(
                "SELECT data FROM tasks WHERE tenant=? AND json_extract(data,'$.status')='进行中' AND coalesce(json_extract(data,'$.owner'),'')!='' AND coalesce(json_extract(data,'$.archived'),0)=0 AND coalesce(json_extract(data,'$.frozen'),0)=0",(tenant,)).fetchall())
        for task in tasks:
            if not task.get('owner') or task['status']!='进行中' or task.get('archived') or task.get('frozen') or task.get('source',{}).get('mode')=='reference':
                continue
            stamp=task.get('last_activity_at') or next((e['at'] for e in reversed(task.get('history',[])) if e.get('action') in {'claim','progress','handover','review','reopen'} and e.get('at')),None) or task.get('imported_at') or task.get('started_at')
            if not stamp:
                continue
            try:
                elapsed=current-datetime.fromisoformat(stamp.replace('Z','+00:00'))
            except (ValueError,TypeError):
                continue
            if elapsed<=timedelta(days=5):
                continue
            event={'action':'reclaim','kind':'reclaim','summary':'超过五天没有关键进展，已回收为待领取；原成果保留','author':'系统','client':{'name':'任务管理','tool':'系统','conversation':''},'at':now(),'rules_revision':rules['revision']}
            task.update(status='待领取',owner='',owner_client={},members=[],reserved_for='',revision=task['revision']+1,updated_at=now())
            task['history'].append(deepcopy(event));task['milestones'].append(event)
            task.pop('handover',None)
            self._put(tenant,task)

    @staticmethod
    def _same_client(left, right):
        # Old claims retain their original label; new grants carry a stable ID.
        if left.get('client_id') and right.get('client_id'):
            return left['client_id']==right['client_id'] and left.get('conversation')==right.get('conversation')
        if left.get('grant_id') and right.get('grant_id'):
            return left['grant_id'] == right['grant_id']
        return all(left.get(k) == right.get(k) for k in ('name', 'conversation'))

    def _next_number(self):
        while True:
            seq = self.db.execute('SELECT value FROM sequence WHERE id=1').fetchone()[0] + 1
            self.db.execute('UPDATE sequence SET value=? WHERE id=1', (seq,))
            identifier = f'TASK-{seq:06d}'
            if not self.db.execute('SELECT 1 FROM tasks WHERE id=?', (identifier,)).fetchone():
                return identifier

    def _put(self, tenant, record):
        self.db.execute('INSERT OR REPLACE INTO tasks VALUES(?,?,?)', (tenant, record['id'], json.dumps(record, ensure_ascii=False)))
        return record

    def _related(self, tenant, raw):
        values = task_fields(raw)
        def normalized(value):
            return re.sub(r'[\W_]+', '', value.casefold())
        title = normalized(values['title'])
        def grams(value):
            return {value[i:i+2] for i in range(len(value)-1)}
        matches = []
        for row in self.db.execute('SELECT data FROM tasks WHERE tenant=?', (tenant,)):
            task = self._enrich(json.loads(row[0]))
            other = normalized(task['title'])
            a, b = grams(title), grams(other)
            similar = len(title) >= 4 and len(other) >= 4 and len(a & b) / max(1, len(a | b)) >= .6
            alias = any(title == normalized(x) for x in task.get('legacy_ids', []))
            same_content = any(len(normalized(values[k])) >= 8 and normalized(values[k]) == normalized(task.get(k) or '') for k in ('brief','requirements'))
            if title == other or similar or alias or same_content:
                target = self._get(tenant, task['merged_into']) if task.get('merged_into') else task
                if not any(x['id'] == target['id'] for x in matches):
                    matches.append(target)
        return sorted(matches, key=lambda t: (t.get('updated_at') or '', t['id']), reverse=True)[:10]

    def _reclaimable(self, task):
        orphan_reservation = (task.get('status') == '待领取' and not task.get('owner')
                              and not task.get('owner_client') and bool(task.get('reserved_for')))
        return bool((task.get('owner') or orphan_reservation) and task['status'] != '已完成'
                    and not task.get('archived') and not task.get('frozen')
                    and task.get('source', {}).get('mode') != 'reference'
                    and self._claimed_kind(task) != 'manual'
                    and task.get('category_id') != 'manual')

    def _task_result(self, result, principal, *, current=False):
        if isinstance(result, dict) and 'id' in result and 'owner' in result:
            result = dict(result) if current else deepcopy(result)
            if 'sections' not in result:
                result['can_admin_reclaim'] = ('platform:admin' in principal.permissions and self._reclaimable(result))
            result['can_edit_development_progress'] = ('platform:admin' in principal.permissions and result.get('kind')!='goal' and not result.get('split_replaced') and result.get('source',{}).get('mode')!='reference')
            if result.get('kind') == 'goal':
                result['task_tree'] = self.tree.summary(result, principal.tenant_id)
        return result

    def call(self, operation, payload, principal, config=None, cancel_event=None):
        require_principal(principal)
        if not {'platform:admin', 'task:manage'}.intersection(principal.permissions):
            raise PermissionError('任务管理未授权')
        if operation != 'invoke' or not isinstance(payload, dict) or IDENTITY.intersection(payload):
            raise PermissionError('不可信请求')
        def cancelled():
            if cancel_event is not None and cancel_event.is_set():
                raise ValueError('请求已取消，未保存')
        with self.lock:
            if self.db is None:
                return {'ok': False, 'result': {}, 'error': '任务插件已停用', 'code': 'stopped'}
            try:
                cancelled()
                action = payload.get('action')
                if action == 'contract' and payload.get('view') == 'identity':
                    # Hosting has already checked the live account and parent client.
                    # Do not load task history/rules or create a file approval here.
                    ctx = get_client_context(principal)
                    if (ctx is None or ctx.source_plugin not in {'fde-platform','fde-task-management'}
                            or not ctx.client_id or not ctx.conversation or not ctx.grant_id):
                        raise ValueError('client_identity_required')
                    return {'ok': True, 'result': {
                        'schema_version': 1, 'center': deepcopy(self.center),
                        'identity': {'tenant_id': principal.tenant_id,
                                     'account_id': principal.account_id,
                                     'client_id': ctx.client_id,
                                     'conversation': ctx.conversation,
                                     'grant_binding': ctx.grant_id,
                                     # The v1 task client treats this field as its protocol route.
                                     # The host has already verified the platform enrollment scope.
                                     'source_plugin': 'fde-task-management'}}, 'error': ''}
                read_actions = {'task_children', 'statistics', 'list', 'status', 'export', 'related', 'contract', 'get', 'attachment_get', 'validate_submission', 'round_get', 'rules_current', 'rules_history', 'task_section'}
                self.db.execute('BEGIN' if action in read_actions else 'BEGIN IMMEDIATE')
                light_rules = action in {'rules_current', 'task_section'} or (action == 'get' and payload.get('view') == 'current') or (action == 'list' and payload.get('rules_view') == 'reference')
                rules = self._rules(principal.tenant_id, include_history=not light_rules)
                if action == 'admin_reclaim' and 'platform:admin' not in principal.permissions:
                    raise ValueError('此操作需要任务管理员')
                read_actions = {'task_children', 'statistics', 'list', 'status', 'export', 'related', 'contract', 'get', 'attachment_get', 'validate_submission', 'round_get', 'rules_current', 'rules_history', 'task_section'}
                if not self.center['is_center'] and action not in read_actions:
                    self.db.rollback()
                    return {'ok': False, 'result': {'center': deepcopy(self.center)}, 'error': '本实例不是中央任务台，请到 '+self.center['origin']+' 操作；原记录保留，可读取导出', 'code': 'not_task_center'}
                target_task=None
                if action in {'task_children','get','task_section','round_get','attachment_get','validate_submission'}:
                    target_task=self._get(principal.tenant_id,payload.get('id'))
                if self.center['is_center'] and action not in {'contract','rules_current','rules_history'} and not (isinstance(action,str) and action.startswith('write_')):
                    targets=[target_task] if target_task is not None else None
                    target_revision=target_task.get('revision') if target_task is not None else None
                    self._normalize_unowned(principal.tenant_id, rules, targets)
                    self._reclaim_stale(principal.tenant_id, rules, targets)
                    if target_task is not None and target_task.get('revision') != target_revision:
                        self._enrich(target_task)
                if isinstance(action,str) and action.startswith('write_'):
                    if self.context.services.get('authority_receipts') is None:raise ValueError('write_authority_unavailable')
                    from .write_authority import ACTIONS,WriteAuthority
                    if action not in ACTIONS:raise ValueError('unsupported_write_authority_action')
                    if action not in {'write_scope_get','write_scope_verify'}:
                        text(payload.get('request_id'),'请求号',100)
                        if payload.get('rules_revision')!=rules['revision']:raise ValueError('管理约定已更新，请先读取最新版')
                    result=WriteAuthority(self).handle(payload,principal)
                elif action in {'status', 'export'}:
                    result=self._listing(principal.tenant_id,rules)
                    result['viewer']={'account_id':principal.account_id}
                elif action == 'list':
                    result=self._paged_listing(principal.tenant_id,rules,principal.account_id,payload)
                    if payload.get('rules_view') == 'reference':
                        result['rules'] = {'revision': rules['revision']}
                elif action == 'rules_current':
                    if 'expected_revision' in payload and (type(payload['expected_revision']) is not int or payload['expected_revision'] != rules['revision']):
                        raise ValueError('读取版本已变化，请重新读取当前版本')
                    result = {k: deepcopy(v) for k, v in rules.items() if k != 'history'}
                elif action == 'rules_history':
                    result = self._history_page(rules['history'], rules['revision'], payload)
                elif action == 'task_section':
                    task = target_task
                    section = payload.get('section')
                    if section not in {'history', 'rounds', 'milestones', 'deliveries'}:
                        raise ValueError('不支持的历史分区')
                    result = self._history_page(task.get(section, []), task['revision'], payload)
                elif action == 'statistics':
                    result=self._statistics(principal.tenant_id,rules,payload)
                elif action == 'related':
                    result = {'tasks': self._related(principal.tenant_id, payload.get('task'))}
                elif action == 'contract':
                    scope_contract={'schema_version':1,'available':False,'activated':False}
                    if self.context.services.get('authority_receipts') is not None:
                        from .write_authority import WriteAuthority
                        scope_contract=WriteAuthority(self).contract(principal)
                    result = {'center': deepcopy(self.center), 'version': '1.0', 'write_scope_contract':scope_contract,
                              'task_tree': {'schema_version':1,'levels':2,'actions':['split','task_children'],'evidence_reuse':True},
                              'development_progress': {'schema_version':1,'action':'development_progress','manual_permission':'platform:admin'},
                              'settings_result': {'schema_version':1,'response_view':'settings'},
                              'document': (Path(__file__).parents[1] / 'PLATFORM-INTEGRATION.md').read_text(encoding='utf-8'), 'rules': rules}
                elif action == 'validate_submission':
                    task = target_task
                    try:
                        self._delivery(task, self.tree.delivery(task, payload.get('delivery'), payload, principal.tenant_id))
                        issues = []
                    except ValueError as exc:
                        issues = [str(exc)]
                    result = {'format_valid': not issues, 'issues': issues, 'quality_verified': False, 'task_revision': task['revision'], 'rules_revision': rules['revision']}
                elif action == 'attachment_get':
                    task=target_task
                    row=self.db.execute('SELECT id,name,mime,content,author,created_at FROM attachments WHERE tenant=? AND task_id=? AND id=?',(principal.tenant_id,task['id'],text(payload.get('attachment_id'),'附件号',100))).fetchone()
                    if row is None:raise LookupError('附件不存在或无权查看')
                    result={'metadata':{'id':row[0],'name':row[1],'mime':row[2],'size':len(row[3]),'author':row[4],'created_at':row[5]},'name':row[1],'mime':row[2],'bytes':len(row[3]),'content_base64':base64.b64encode(row[3]).decode()}
                elif action == 'round_get':
                    task=target_task
                    client=client_fields(payload.get('client'))
                    if task.get('owner')!=principal.account_id or not self._same_client(task.get('owner_client',{}),client):
                        raise ValueError('只允许原负责对话核对本轮回执')
                    identifier=text(payload.get('round_id'),'轮次号',200)
                    receipt=next((r for r in task.get('rounds',[]) if r['round_id']==identifier and r['author']==principal.account_id and self._same_client(r['client'],client)),None)
                    if receipt is None:raise LookupError('本轮尚未同步')
                    result=deepcopy(receipt)
                elif action == 'get':
                    result = target_task
                    if payload.get('view') == 'current':
                        result = self._current_task(self._task_result(result, principal, current=True), principal.account_id)
                    elif payload.get('view', 'full') != 'full':
                        raise ValueError('任务读取视图不支持')
                elif action == 'task_children':
                    result = self.tree.page(target_task, principal.tenant_id, payload)
                else:
                    key = text(payload.get('request_id'), '请求号', 100)
                    command={k:v for k,v in payload.items() if k!='_github_snapshot'} if action=='git_sync' else payload
                    digest = hashlib.sha256(json.dumps(command, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()
                    old = self.db.execute('SELECT digest,response FROM requests WHERE tenant=? AND actor=? AND id=?', (principal.tenant_id, principal.account_id, key)).fetchone()
                    if old:
                        if digest != old[0]:
                            raise ValueError('同一请求号不能提交不同内容')
                        cached=json.loads(old[1])
                        if action == 'admin_reclaim':
                            current = self._get(principal.tenant_id, payload.get('id'))
                            previous = cached['result']
                            if current.get('owner') or current.get('claim_generation', 0) != previous.get('claim_generation', 0):
                                raise ValueError('回收后任务已有新的领取，请刷新；不能重放旧回收')
                        if action in {'claim','progress','round_sync','run_record','handover'}:
                            current=self._get(principal.tenant_id,payload.get('id'))
                            previous=cached['result']
                            current_client=client_fields(payload.get('client'))
                            independent=next((c for c in rules.get('integration',{}).get('independent_clients',[]) if c['client_id']==current_client.get('client_id')),None)
                            if independent:
                                if not current.get('workspace'):raise ValueError('当前客户端已配置独立提交，请声明工作区后重新领取')
                                validate_workspace_source(current['workspace'],independent,current['id'])
                            if current.get('claim_generation',0)!=previous.get('claim_generation',0) or not current.get('owner') or current['status']!='进行中' or current.get('frozen') or current.get('archived'):
                                raise ValueError('原领取已结束或回收，请读取当前任务，不能重放旧领取')
                        cancelled()
                        self.db.commit()
                        cached['result'] = self._task_result(cached['result'], principal)
                        return cached
                    if payload.get('rules_revision') != rules['revision']:
                        raise ValueError('管理约定已更新，请先读取最新版')
                    result = self._write(action, payload, principal, rules)
                    response = {'ok': True, 'result': self._task_result(result, principal), 'error': ''}
                    self.db.execute('INSERT INTO requests VALUES(?,?,?,?,?)', (principal.tenant_id, principal.account_id, key, digest, json.dumps(response, ensure_ascii=False)))
                cancelled()
                self.db.commit()
                return {'ok': True, 'result': deepcopy(self._task_result(result, principal)), 'error': ''}
            except (ValueError, LookupError, KeyError, TypeError) as exc:
                self.db.rollback()
                return {'ok': False, 'result': {}, 'error': str(exc) if isinstance(exc, (ValueError, LookupError)) else '请求字段不完整', 'code': 'not_found' if isinstance(exc, LookupError) else 'invalid'}
            except Exception:
                self.db.rollback()
                return {'ok': False, 'result': {}, 'error': '任务保存失败，请稍后重试；原记录保留', 'code': 'storage_error'}

    def _write(self, action, payload, principal, rules, *, tree_split_parent=None):
        tenant, actor = principal.tenant_id, principal.account_id
        if action == 'split':
            return self.tree.split(payload, principal, rules)
        if action in {'rules_save', 'import', 'renumber', 'history_update', 'cancel','admin_reclaim','set_state','design_stage','development_progress','human_review','difficulty','fill_missing_names','state_add','reorder','sort_mode','category_save','category_delete','tab_reorder','manual_assign','git_sync'} and 'platform:admin' not in principal.permissions:
            raise ValueError('此操作需要任务管理员')
        if action in {'state_add','reorder','sort_mode','category_save','category_delete','tab_reorder'}:
            if 'response_view' in payload and (payload['response_view']!='settings' or 'list_query' in payload):
                raise ValueError('设置返回视图不支持或与清单分页冲突')
            settings=self._settings(tenant)
            if payload.get('expected_settings_revision')!=settings['revision']:raise ValueError('清单设置已更新，请刷新')
            if action=='category_save':
                raw=payload.get('category',{});name=text(raw.get('name'),'分类名称',80);kind=raw.get('kind')
                if kind not in {'development','test','manual'}:raise ValueError('分类类型不支持')
                identifier=text(raw.get('id'),'分类号',100,True) or uuid.uuid4().hex
                current=next((c for c in settings['categories'] if c['id']==identifier),None)
                if current:
                    if identifier in {'development','test','manual'} and kind!=identifier:raise ValueError('默认分类类型不能改变')
                    if current['kind']!=kind and any(json.loads(r[0]).get('category_id','development')==identifier for r in self.db.execute('SELECT data FROM tasks WHERE tenant=?',(tenant,))):raise ValueError('已有任务的分类用途不能改变')
                    current.update(name=name,kind=kind)
                else:
                    settings['categories'].append({'id':identifier,'name':name,'kind':kind});settings['tab_order'].insert(settings['tab_order'].index('developers'),'category:'+identifier)
            elif action=='category_delete':
                identifier=text(payload.get('category_id'),'分类号',100)
                if identifier in {'development','test','manual'} or any(json.loads(r[0]).get('category_id','development')==identifier for r in self.db.execute('SELECT data FROM tasks WHERE tenant=?',(tenant,))):raise ValueError('默认分类或有任务的分类不能删除')
                if not any(c['id']==identifier for c in settings['categories']):raise ValueError('分类不存在')
                settings['categories']=[c for c in settings['categories'] if c['id']!=identifier];settings['tab_order'].remove('category:'+identifier)
            elif action=='tab_reorder':
                order=payload.get('tab_order')
                if not isinstance(order,list) or len(order)!=len(settings['tab_order']) or len(set(order))!=len(order) or set(order)!=set(settings['tab_order']):raise ValueError('请提供全部页签且不可重复')
                settings['tab_order']=order
            elif action=='state_add':
                state=text(payload.get('state'),'状态名称',30)
                if state in settings['states'] or state in {'全部','我的','已归档','冻结'}:raise ValueError('状态已存在或属于保留分类')
                if len(settings['states'])>=20:raise ValueError('状态最多20项，请保持清单简洁')
                settings['states'].append(state)
            elif action=='sort_mode':
                if payload.get('sort_mode') not in {'manual','updated'}:raise ValueError('排序方式不支持')
                settings['sort_mode']=payload['sort_mode']
            else:
                ids=payload.get('ids')
                if not isinstance(ids,list) or len(ids)!=len(set(ids)) or not ids or any(x not in settings['order'] for x in ids):raise ValueError('排序任务不正确或无权查看')
                slots=[i for i,x in enumerate(settings['order']) if x in ids]
                for index,identifier in zip(slots,ids):settings['order'][index]=identifier
                settings['sort_mode']='manual'
            settings['revision']+=1
            self.db.execute('INSERT OR REPLACE INTO task_settings VALUES(?,?)',(tenant,json.dumps(settings,ensure_ascii=False)))
            if payload.get('response_view')=='settings':
                return {'states':deepcopy(settings['states']),'categories':deepcopy(settings['categories']),
                        'tab_order':deepcopy(settings['tab_order']),'sort_mode':settings['sort_mode'],
                        'manual_order':deepcopy(settings['order']),'settings_revision':settings['revision'],
                        'viewer':{'account_id':actor}}
            if 'list_query' in payload:return self._paged_listing(tenant,rules,actor,payload['list_query'])
            return {**self._listing(tenant,rules),'viewer':{'account_id':actor}}
        if action == 'renumber':
            mappings = []
            for old, data in self.db.execute('SELECT id,data FROM tasks WHERE tenant=? ORDER BY rowid', (tenant,)).fetchall():
                if re.fullmatch(r'TASK-[0-9]{6,}', old):
                    continue
                identifier = self._next_number()
                task = json.loads(data)
                task['id'] = identifier
                task['legacy_ids'] = list(dict.fromkeys(task.get('legacy_ids', []) + [old]))
                self.db.execute('UPDATE tasks SET id=?,data=? WHERE tenant=? AND id=?', (identifier, json.dumps(task, ensure_ascii=False), tenant, old))
                self.db.execute('INSERT INTO aliases VALUES(?,?,?)', (tenant, old, identifier))
                mappings.append({'old': old, 'id': identifier})
            return {'changed': len(mappings), 'mappings': mappings}
        if action == 'rules_save':
            if payload.get('expected_revision') != rules['revision']:
                raise ValueError('管理约定已更新，请刷新')
            prompts = payload.get('prompts')
            if not isinstance(prompts, dict) or set(prompts) != set(DEFAULT_PROMPTS):
                raise ValueError('需要添加、领取和提交三段约定')
            record = {'revision': rules['revision'] + 1, 'prompts': {key: text(prompts[key], '管理约定') for key in DEFAULT_PROMPTS}, 'author': actor, 'created_at': now()}
            integration=payload.get('integration',rules.get('integration'))
            if integration is not None:
                if not isinstance(integration,dict) or not {'account_id','conversation'}<=set(integration) or set(integration)-{'account_id','conversation','independent_clients','reviewer_client_id'}:
                    raise ValueError('管家审核配置需有注册账号和固定对话')
                record['integration']={k:text(integration[k],'管家审核身份',500) for k in ('account_id','conversation')}
                if integration.get('reviewer_client_id'):record['integration']['reviewer_client_id']=text(integration['reviewer_client_id'],'管家客户端标识',200)
                clients=[]
                for item in collection(integration.get('independent_clients',[]),'独立客户端',100):
                    item={k:text(item.get(k),'独立客户端来源',200) for k in ('client_id','user_slug','tool_slug','device_slug')}
                    if any(not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*',item[k]) for k in ('user_slug','tool_slug','device_slug')):raise ValueError('来源须为小写字母数字短名')
                    if any(c['client_id']==item['client_id'] for c in clients):raise ValueError('独立客户端不可重复')
                    clients.append(item)
                record['integration']['independent_clients']=clients
            self.db.execute('INSERT INTO rules VALUES(?,?,?)', (tenant, record['revision'], json.dumps(record, ensure_ascii=False)))
            return self._rules(tenant)
        if action == 'import':
            return self._import(tenant, actor, payload, rules)
        if action == 'save' and not payload.get('id'):
            task = task_fields(payload.get('task'))
            save_changes = {key: {'before': None, 'after': deepcopy(value)}
                            for key, value in task.items() if key not in {'requirements', 'acceptance'}}
            task['category_id']=payload['task'].get('category_id','development')
            category=next((c for c in self._settings(tenant)['categories'] if c['id']==task['category_id']),None)
            if not category:raise ValueError('分类不存在')
            if category['kind']=='manual':task['manual']=manual_fields(payload['task'].get('manual',{}))
            self.tree.prepare_new(task, payload['task'], payload, principal, tree_split_parent)
            if self._related(tenant, payload.get('task')):
                text(payload.get('related_decision'), '有类似任务，请补充原任务，或说明为何另建', 2000)
            identifier = self._next_number()
            task.update(id=identifier, status='待领取', revision=1, owner='', members=[], prompts={}, deliveries=[],
                        progress={'done': '已登记，尚未领取', 'gap': '', 'next': '读取要求并领取'},
                        created_at=now(), updated_at=now(), created_by=actor, history=[], rules_revision=rules['revision'],
                        started_at=None, ended_at=None, runs=[], usage=usage_summary([]), milestones=[], proposed_by=actor_record(actor,payload.get('client')))
            task['difficulty']=None
            task['preparation']=preparation(task)
        else:
            task = self._get(tenant, payload.get('id'))
            if task.get('source', {}).get('mode') == 'reference':
                raise ValueError('这是只读历史快照，请到原来源更新；不能在这里恢复或覆盖任务')
            if type(payload.get('expected_revision')) is not int or payload['expected_revision'] != task['revision']:
                raise ValueError('任务已被更新，请刷新后再操作')
            self.tree.before(task, action, payload, principal)
            if task['status'] == '已完成' and action not in {'reopen','history_update','rename','add_request','set_state','design_stage','development_progress','human_review','difficulty','fill_missing_names','task_category','git_link','git_sync','notice_add','notice_resolve'}:
                raise ValueError('完成记录已固定；后续修改请带原因重开，保留原交付')
            task.setdefault('runs', [])
            task.setdefault('usage', usage_summary(task['runs']))
            task.setdefault('started_at', None)
            task.setdefault('ended_at', None)
            if (task.get('archived') or task.get('frozen')) and action in {'task_category','manual_start','manual_assign','manual_complete','attachment_upload'}:raise ValueError('冻结或归档任务不能操作')
            if task.get('archived') and action in {'claim','progress','round_sync','submit','run_record','reopen'}:
                raise ValueError('原任务已取消、停止或合并，只保留追溯；不能自动恢复')
            if task.get('frozen') and action in {'claim','progress','round_sync','submit','run_record','handover','review','reopen','handoff'}:
                raise ValueError('任务已冻结，请有权用户先解除冻结')
            if action in {'git_link','notice_add'} and 'platform:admin' not in principal.permissions:
                client=client_fields(payload.get('client'))
                if task.get('owner')!=actor or not self._same_client(task.get('owner_client',{}),client):raise ValueError('只允许任务管理员或当前负责对话维护')
            if action=='git_link':
                url=github_pr_url(payload.get('pr_url'))
                if task.get('handover') and url!=task['handover'].get('git',{}).get('pr_url',task.get('git',{}).get('pr_url')):raise ValueError('候选成果待审核期间不能更换PR；请先退回并重新交付')
                if task.get('git',{}).get('pr_url')!=url:task['git']={'pr_url':url,'sync':{'status':'unknown'},'stale':True}
            elif action=='git_sync':
                url=github_pr_url(payload.get('pr_url'))
                if task.get('git',{}).get('pr_url')!=url:raise ValueError('PR链接已改变，请先读取当前任务')
                snapshot=payload.get('_github_snapshot')
                if not isinstance(snapshot,dict):raise ValueError('GitHub只读适配尚未接通，未同步')
                if snapshot.get('pr_url')!=url or snapshot.get('status') not in {'fresh','failed'}:raise ValueError('GitHub读取来源不匹配')
                observed=text(snapshot.get('observed_at'),'GitHub读取时间',100)
                if datetime.fromisoformat(observed.replace('Z','+00:00')).tzinfo is None:raise ValueError('读取时间须包含时区')
                git=task['git'];git['sync']={'status':snapshot['status'],'at':observed}
                if snapshot['status']=='failed':git['sync']['error']=text(snapshot.get('error'),'GitHub读取结果',200)
                else:
                    facts=snapshot.get('facts')
                    if not isinstance(facts,dict) or facts.get('url')!=url:raise ValueError('GitHub读取来源不匹配')
                    # Only the platform adapter's read-only whitelist enters the task record.
                    keys={'repository','number','url','title','state','draft','head_branch','head_commit','base_branch','base_commit','merge_commit','merged_at','updated_at','merge_state','checks','checks_complete'}
                    git['facts']={k:deepcopy(v) for k,v in facts.items() if k in keys};git['facts_at']=observed
            elif action=='notice_add':
                raw=payload.get('notice')
                if not isinstance(raw,dict) or not isinstance(raw.get('target'),dict):raise ValueError('请说明接收者和下一动作')
                target={'account_id':text(raw['target'].get('account_id'),'接收者',200),'conversation':text(raw['target'].get('conversation'),'接收对话',500,True)}
                participants={actor,task.get('owner'),task.get('proposed_by',{}).get('account_id'),rules.get('integration',{}).get('account_id')} | {m['account_id'] for m in task.get('members',[])}
                if target['account_id'] not in participants:raise ValueError('接收者须为本任务参与者或指定管家')
                client=client_fields(payload['client']) if payload.get('client') else {}
                add_notice(task,actor,client,target,text(raw.get('reason'),'原因',2000),text(raw.get('next'),'下一动作',2000),text(raw.get('version'),'相关版本',2000,True))
            elif action=='notice_resolve':
                item=next((n for n in task.get('notices',[]) if n['id']==payload.get('notice_id')),None)
                if not item:raise LookupError('待处理事项不存在')
                client=client_fields(payload['client']) if payload.get('client') else {}
                if 'platform:admin' not in principal.permissions and (actor!=item['target']['account_id'] or item['target'].get('conversation') and client.get('conversation')!=item['target']['conversation']):raise ValueError('只允许接收者或任务管理员处理')
                if item['status']=='pending':item.update(status='resolved',resolved_at=now(),resolved_by={'account_id':actor,'client':deepcopy(client)})
            elif action=='task_category':
                identifier=text(payload.get('category_id'),'分类号',100)
                self._validate_category_change(tenant,task,identifier)
                task['category_id']=identifier
            elif action in {'manual_start','manual_assign','manual_complete'}:
                category=next(c for c in self._settings(tenant)['categories'] if c['id']==task.get('category_id','development'))
                if category['kind']!='manual':raise ValueError('此操作仅用于人工任务')
                if task.get('owner'):
                    if action=='manual_complete' and self._claimed_kind(task)!='manual':raise ValueError('原AI领取不是人工用途，不能用人工完成绕过交付')
                    if action!='manual_complete':raise ValueError('任务已有AI负责人，请由原对话继续')
                    if 'platform:admin' not in principal.permissions:
                        client=client_fields(payload.get('client'))
                        if actor!=task['owner'] or not self._same_client(task.get('owner_client',{}),client):raise ValueError('任务已有AI负责人，请由原对话继续')
                        task['_client']=client
                manual_client=client_fields(payload['client']) if payload.get('client') else None
                if manual_client:task['_client']=manual_client
                receipt={'author':actor,'at':now(),'source':'page' if not manual_client or manual_client.get('tool')=='网页' else 'client'}
                if manual_client:receipt['client']=deepcopy(manual_client)
                manual=task.setdefault('manual',{})
                if action=='manual_assign':manual.update(manual_fields(payload.get('manual',{})));manual['assignment']=deepcopy(receipt)
                elif action=='manual_start':
                    task['status']='进行中';task['started_at']=task['started_at'] or now();manual['start']=deepcopy(receipt);task['manual_status']={'after':'进行中'}
                else:
                    stamp=receipt['at'];manual['completion']={**receipt,'summary':text(payload.get('summary'),'完成说明',2000)};task['status']='已完成';task['ended_at']=stamp
            elif action=='attachment_upload':
                encoded=payload.get('content_base64')
                if not isinstance(encoded,str) or len(encoded)>13981016:raise ValueError('附件最多10MiB')
                try:content=base64.b64decode(encoded,validate=True)
                except (ValueError,binascii.Error):raise ValueError('附件base64格式不正确') from None
                if len(content)>10*1024*1024:raise ValueError('附件最多10MiB')
                identifier=uuid.uuid4().hex;name=text(payload.get('name'),'附件名称',255);mime=text(payload.get('mime'),'附件类型',200);stamp=now()
                self.db.execute('INSERT INTO attachments VALUES(?,?,?,?,?,?,?,?)',(tenant,task['id'],identifier,name,mime,content,actor,stamp))
                task.setdefault('attachments',[]).append({'id':identifier,'name':name,'mime':mime,'bytes':len(content),'author':actor,'created_at':stamp})
                task['materials'].append({'kind':'reference','name':name,'location':'task-attachment:'+identifier,'purpose':'任务附件','attachment_id':identifier,'mime':mime,'size':len(content),'author':actor,'created_at':stamp})
            elif action == 'difficulty':
                value=payload.get('difficulty')
                if value is not None and (type(value) is not int or not 1<=value<=5):raise ValueError('难度只允许一至五星')
                task['difficulty_change']={'author':actor,'at':now(),'before':task.get('difficulty'),'after':value}
                task['difficulty']=value
            elif action == 'human_review':
                if task['status'] != '已完成':raise ValueError('只有已完成任务可以标记人工复验')
                value=payload.get('human_review')
                if value not in ('未人工复验','已人工复验'):raise ValueError('人工复验标签不正确')
                task['human_review_change']={'author':actor,'at':now(),'before':task.get('human_review','未人工复验'),'after':value}
                task['human_review']=value
            elif action == 'fill_missing_names':
                name=text(payload.get('name'),'历史姓名',200)
                if payload.get('conversation_title'):
                    if payload.get('conversation') != task.get('owner_client',{}).get('conversation'):raise ValueError('会话名称须对应当前解决者的真实会话')
                    task['solver_conversation_title']=text(payload['conversation_title'],'完整会话名称',500)
                    task['solver_conversation_id']=payload['conversation']
                proposed=task.setdefault('proposed_by',{})
                if not proposed.get('user'):proposed['user']=name
                member=next((m for m in task.get('members',[]) if m.get('account_id')==task.get('owner')),None)
                known=(member or {}).get('client',{}).get('user') or task.get('owner_client',{}).get('user') or task.get('historical_solver') or task.get('manual',{}).get('assignee')
                if not known and not task.get('display_solver'):task['display_solver']=name
                task['name_correction']={'author':actor,'at':now(),'reason':'项目负责人确认缺失历史姓名补齐；不改变领取身份'}
            elif action == 'development_progress':
                if task.get('kind')=='goal' or task.get('split_replaced'):
                    raise ValueError('总目标或已拆分来源不手填开发百分比，请查看子项交付')
                raw=payload.get('development_progress')
                if not isinstance(raw,dict):raise ValueError('请提供开发进度及依据')
                value=raw.get('percent')
                if value is not None and (type(value) is not int or not 0<=value<=100):
                    raise ValueError('开发百分比只允许0至100整数或未核定')
                stage=raw.get('stage')
                if stage not in {'开发中','开发完成','已加载','验收中','暂停','阻塞'}:raise ValueError('开发阶段不正确')
                if raw.get('scope_kind') not in {'task','batch'}:raise ValueError('请明确整项或有限批范围')
                previous=deepcopy(task['development_progress'])
                previous['stage']=task.get('development_stage')
                task['development_progress']={'percent':value,'scope_kind':raw['scope_kind'],
                    'scope':text(raw.get('scope'),'计量范围',1000),'basis':text(raw.get('basis'),'开发进度依据',2000),
                    'author':actor,'at':now(),'scope_hash':scope_hash(task)}
                task['development_stage']=stage
                task['development_progress_change']={'before':previous,'after':{**deepcopy(task['development_progress']),'stage':stage}}
            elif action == 'design_stage':
                value=payload.get('design_stage')
                if value not in ('未设计','已设计'):raise ValueError('设计标签只允许未设计或已设计')
                before=task.get('design_stage','未设计')
                task['design_stage']=value
                task['design_stage_change']={'author':actor,'at':now(),'before':before,'after':value}
            elif action == 'set_state':
                state=text(payload.get('state'),'状态',30);reason=text(payload.get('reason'),'整理原因',2000)
                if task.get('archived'):raise ValueError('已归档只保留历史，不能自动恢复')
                if state not in self._settings(tenant)['states']+['冻结','已归档']:raise ValueError('请先添加这个状态')
                previous=task.get('display_status',task['status'])
                if state=='已归档':
                    if task.get('owner') and task['status']!='已完成':raise ValueError('任务仍有人负责，请先由原对话交回再归档')
                    task['archived']=True;task['frozen']=False
                elif state=='冻结':task['frozen']=True
                else:
                    task['frozen']=False
                    task['custom_status']=state if state not in STATES else ''
                    if state in STATES:task['status']=state
                task['manual_status']={'author':actor,'at':now(),'before':previous,'after':state,'reason':reason,'quality_verified':False}
            elif action == 'rename':
                task['title'] = text(payload.get('title'), '标题', 180)
                if 'brief' in payload:
                    task['brief'] = text(payload['brief'], '简短描述', 500, True)
            elif action == 'cancel':
                if task.get('archived'):
                    raise ValueError('任务已归档，不能重复取消')
                reason = text(payload.get('reason'), '取消原因', 4000)
                task['cancellation'] = {'reason': reason, 'author': actor, 'at': now()}
                task.update(archived=True, owner='', owner_client={}, members=[], reserved_for='')
                task.pop('handover', None)
                previous = task['progress'].get('done', '')
                task['progress'] = {'done': '任务已取消：' + reason + ('。原记录：' + previous if previous else ''), 'gap': '', 'next': '仅保留历史和成果，不再领取或开发'}
            elif action == 'add_request':
                if task.get('archived'):
                    raise ValueError('归档项不能补充开发请求，请查看接续任务或明确登记新的独立范围')
                request = task_fields(payload.get('task'))
                request.update(at=now(), proposed_by=actor_record(actor, payload.get('client')), rules_revision=rules['revision'])
                task.setdefault('requests', []).append(request)
            elif action=='history_update':
                if not task.get('source') or task.get('owner'):
                    raise ValueError('历史整理仅限有文档来源且未被实际领取的记录，不能覆盖当前开发')
                source=payload.get('source')
                if not isinstance(source,dict):
                    raise ValueError('请提供此次核对文档与固定版本')
                task['correction_source']={k:text(source.get(k),'核对文档来源',2000) for k in ('location','snapshot')}
                task['progress']={k:text(payload.get('progress',{}).get(k),'历史进展',8000,k=='gap') for k in ('done','gap','next')}
                for k in ('brief','historical_solver'):
                    if k in payload:task[k]=text(payload[k],'历史资料',2000,True)
                if payload.get('merged_into'):
                    target = self._get(tenant, payload['merged_into'])
                    if target['id'] == task['id'] or target.get('merged_into') or target.get('archived') or task['status'] == '已完成':
                        raise ValueError('不能循环合并、接续归档项或把历史完成改成合并')
                    task.update(merged_into=target['id'], archived=True)
                if 'title' in payload:
                    task['title'] = text(payload['title'], '标题', 180)
                for m in collection(payload.get('milestones',[]),'历史里程碑',20):
                    summary=text(m.get('summary'),'历史里程碑',2000)
                    stamp=m.get('at')
                    if stamp is not None:
                        try:datetime.fromisoformat(stamp.replace('Z','+00:00'))
                        except (ValueError,TypeError,AttributeError):raise ValueError('历史时间不正确；未知留空') from None
                    key=text(m.get('id'),'历史里程碑编号',100)
                    if not any(x.get('source_id')==key for x in task['milestones']):
                        task['milestones'].append({'source_id':key,'kind':'historical','summary':summary,'at':stamp,'author':'文档记录','client':{k:text(m.get(k),'历史身份',500,True) for k in ('user','tool','conversation')},'source':deepcopy(task['correction_source'])})
            elif action == 'save':
                updated = task_fields(payload.get('task'))
                if task['status'] == '进行中' and any(updated[k] != task[k] for k in ('requirements', 'acceptance', 'approval')):
                    text(payload.get('change_reason'), '要求变更的确认依据', 4000)
                save_changes = {key: {'before': deepcopy(task.get(key)), 'after': deepcopy(value)}
                                for key, value in updated.items()
                                if key not in {'requirements', 'acceptance'} and task.get(key) != value}
                if 'category_id' in payload.get('task',{}):
                    category_id=payload['task']['category_id']
                    self._validate_category_change(tenant,task,category_id)
                    updated['category_id']=category_id
                if 'manual' in payload.get('task',{}):
                    new_manual=manual_fields(payload['task']['manual'])
                    if 'platform:admin' not in principal.permissions and any(new_manual.get(k)!=task.get('manual',{}).get(k) for k in ('assignee','assignee_id','deadline')):raise ValueError('修改人工指派需要任务管理员')
                    updated['manual']={**task.get('manual',{}),**manual_fields(payload['task']['manual'])}
                task.update(updated)
            elif action == 'prompt_save':
                prompts = payload.get('prompts')
                if not isinstance(prompts, dict) or set(prompts) != {'claim', 'submit'}:
                    raise ValueError('需要领取与提交两段提示词')
                task['prompts'] = {key: text(prompts[key], '提示词') for key in prompts}
            elif action in {'claim', 'progress', 'round_sync', 'submit', 'run_record', 'handover'}:
                client = client_fields(payload.get('client'))
                task['_client'] = client
                members = list(task['members'])
                if action == 'claim':
                    claim_kind=self._category_kind(tenant,task.get('category_id','development'))
                    if task.get('kind') == 'goal':claim_kind='coordination'
                    human=claim_kind=='manual'
                    if not human and (not task.get('requirements') or not task.get('approval') or not any(x['required'] for x in task['acceptance'])):
                        raise ValueError('请先补齐确认依据与最低验收标准；未自动领取')
                    scope = text(payload.get('scope'), '负责范围', 2000)
                    if task.get('owner'):
                        raise ValueError('任务已领取，不能重复领取；原工具对话读取任务后继续')
                    if task.get('reserved_for') and task['reserved_for']!=actor:
                        raise ValueError('任务已交接给指定用户，请由接收者领取')
                    integration=rules.get('integration',{})
                    independent=next((c for c in integration.get('independent_clients',[]) if c['client_id']==client.get('client_id')),None)
                    if not human and integration and (actor!=integration['account_id'] or independent):
                        task['workspace']=workspace_fields(payload.get('workspace'))
                        source=independent or payload.get('workspace',{}).get('source')
                        task['workspace']['source']=validate_workspace_source(task['workspace'],source,task['id'])
                    else:
                        task.pop('workspace',None)
                    task.pop('custom_status',None)
                    task['claim_kind']=claim_kind
                    task['claim_generation']=task.get('claim_generation',0)+1
                    task['members']=[{'account_id':actor,'scope':scope,'client':client,'claimed_at':now()}]
                    task['owner']=actor;task['owner_client']=deepcopy(client)
                    task.pop('coordinator_reservation',None)
                    task['reserved_for']=''
                    task['last_activity_at']=now()
                    task['status'] = '进行中'
                    task['started_at'] = task['started_at'] or now()
                else:
                    if task.get('owner')!=actor or not self._same_client(task.get('owner_client') or next((m['client'] for m in members if m['account_id']==actor),{}),client):
                        raise ValueError('请先用当前工具对话领取自己的负责范围')
                    if action=='run_record' and not any(x['account_id']==actor and self._same_client(x['client'],client) for x in members):
                        raise ValueError('请先用当前AI客户端领取自己的负责范围')
                    if action == 'round_sync':
                        identifier=text(payload.get('round_id'),'轮次号',200)
                        stage=text(payload.get('stage'),'开发阶段',100)
                        if stage not in {'开发中','开发完成','已加载','验收中','暂停','阻塞'}:raise ValueError('开发阶段不正确')
                        stamp=text(payload.get('occurred_at'),'原发生时间',100)
                        try:
                            occurred=datetime.fromisoformat(stamp.replace('Z','+00:00'))
                            if occurred.tzinfo is None or occurred>datetime.now(timezone.utc)+timedelta(minutes=5):raise ValueError()
                        except (ValueError,TypeError):raise ValueError('请提供带时区且不在未来的原发生时间') from None
                        progress=payload.get('progress')
                        if not isinstance(progress,dict):raise ValueError('本轮须写成果、缺口和下一步')
                        progress={k:text(progress.get(k),'本轮进展',8000,k=='gap') for k in ('done','gap','next')}
                        checks=check_results(task,payload['checks']) if 'checks' in payload else []
                        if checks and payload.get('scope_hash')!=scope_hash(task):raise ValueError('验收范围已改变，请核对后重新结账')
                        content={'round_id':identifier,'stage':stage,'occurred_at':stamp,'progress':progress,'checks':checks}
                        digest=hashlib.sha256(json.dumps(content,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
                        rounds=task.setdefault('rounds',[])
                        old=next((r for r in rounds if r['round_id']==identifier and r['author']==actor and self._same_client(r['client'],client)),None)
                        if old:
                            if old['report_hash']!=digest:raise ValueError('同一轮次不能提交不同成果')
                            task.pop('_client',None)
                            return task
                        applied=True
                        if task.get('progress_updated_at'):
                            applied=occurred>=datetime.fromisoformat(task['progress_updated_at'].replace('Z','+00:00'))
                        receipt={**content,'report_hash':digest,'author':actor,'client':deepcopy(client),'received_at':now(),'task_revision':task['revision']+1,'applied_to_current':applied,'claim_generation':task.get('claim_generation',0)}
                        rounds.append(receipt)
                        if applied:
                            task['progress']=progress;task['development_stage']=stage;task['progress_updated_at']=stamp
                            task['milestone_kind']={'开发中':'implementation_ready','开发完成':'implementation_ready','已加载':'loaded','验收中':'verification','暂停':'blocked','阻塞':'blocked'}[stage]
                            if checks:
                                prior=task.get('verification',{})
                                records={x['id']:x for x in prior.get('checks',[]) if prior.get('scope_hash')==scope_hash(task)}
                                records.update({x['id']:x for x in checks})
                                task['verification']={'scope_hash':scope_hash(task),'checks':list(records.values()),'at':now(),'author':actor,'client':deepcopy(client)}
                        task['last_activity_at']=now()
                    elif action == 'run_record':
                        entry=run_record(payload.get('run'))
                        old=next((r for r in task['runs'] if r['id']==entry['id'] and r['author']==actor and self._same_client(r['client'],client)),None)
                        if old is not None and any(old[k]!=entry[k] for k in entry):
                            raise ValueError('相同运行编号已有不同内容，未覆盖')
                        if old is None:
                            task['runs'].append({**entry,'author':actor,'client':client,'recorded_at':now()})
                        task['usage']=usage_summary(task['runs'])
                    elif action == 'progress':
                        human_test_changed='human_test' in payload and payload['human_test']!=task.get('human_test','')
                        if 'human_test' in payload:
                            task['human_test']=text(payload['human_test'],'人工试用步骤',4000,True)
                        progress = payload.get('progress')
                        if not isinstance(progress, dict):
                            raise ValueError('请写进展说明')
                        kind = payload.get('milestone_kind', 'implementation_ready')
                        if kind not in {'scope_confirmed','implementation_ready','loaded','verification','blocked','delivery_ready'}:
                            raise ValueError('请只同步关键里程碑')
                        updated={key:text(progress.get(key),'进展说明',8000,key=='gap') for key in ('done','gap','next')}
                        if 'checks' in payload:
                            checks=check_results(task,payload['checks']);old=task.get('verification',{})
                            records={x['id']:x for x in old.get('checks',[]) if old.get('scope_hash')==scope_hash(task)}
                            records.update({x['id']:x for x in checks})
                            task['verification']={'scope_hash':scope_hash(task),'checks':list(records.values()),'at':now(),'author':actor,'client':client}
                        if 'checks' not in payload and not human_test_changed and updated==task.get('progress') and kind==task.get('milestone_kind'):
                            raise ValueError('同一进展已记录，请只同步新的关键结果')
                        task['milestone_kind']=kind;task['progress']=updated;task['progress_updated_at']=now()
                        task['last_activity_at']=now()
                    else:
                        integration=rules.get('integration',{})
                        independent=next((c for c in integration.get('independent_clients',[]) if c['client_id']==client.get('client_id')),None)
                        cross_user=bool(integration and (actor!=integration['account_id'] or independent))
                        if action=='submit' and cross_user:
                            raise ValueError('跨用户成果请handover交管家，合并复验通过后才能完成')
                        receipt=None
                        if task.get('rounds'):
                            receipt=next((r for r in reversed(task['rounds']) if r['author']==actor and self._same_client(r['client'],client)),None)
                            if not receipt or payload.get('round_id')!=receipt['round_id'] or receipt['task_revision']!=task['revision'] or not receipt['applied_to_current'] or receipt.get('claim_generation',task.get('claim_generation',0))!=task.get('claim_generation',0):
                                raise ValueError('请先同步本轮成果并取得当前任务中央回执，再提交或交接')
                        tree_delivery=self.tree.delivery(task,payload.get('delivery'),payload,tenant)
                        delivery=self._delivery(task,tree_delivery)
                        if task.get('kind')=='goal':delivery['task_tree']=tree_delivery['task_tree']
                        if receipt:delivery['round_id']=receipt['round_id']
                        delivery.update(author=actor,client=client,completed_at=now(),usage=deepcopy(task['usage']),rules_revision=rules['revision'],task_revision=task['revision'],requirements=task['requirements'],acceptance=deepcopy(task['acceptance']))
                        if action=='handover':
                            if not cross_user or not task.get('workspace'):
                                raise ValueError('跨用户交付需要已配置管家和独立工作区')
                            delivery['head_commit']=commit_id(payload.get('head_commit'))
                            git=task.get('git')
                            if git:
                                facts=git.get('facts',{})
                                if git['sync']['status']!='fresh' or git.get('stale') or facts.get('head_commit')!=delivery['head_commit'] or facts.get('head_branch')!=task['workspace']['branch'] or facts.get('base_branch')!=task['workspace']['target_branch'] or facts.get('base_commit')!=task['workspace']['base_commit']:raise ValueError('PR来源或候选/基线版本不匹配，请先核对并刷新GitHub')
                                delivery['git']=deepcopy(git)
                            delivery['workspace']=deepcopy(task['workspace'])
                            source=independent or payload.get('source') or delivery['workspace'].get('source')
                            if not delivery['workspace'].get('source'):
                                delivery['workspace']['source']=workspace_source(source)
                            elif independent:
                                validate_workspace_source(delivery['workspace'],source,task['id'])
                            task.setdefault('handovers',[]).append(deepcopy(delivery))
                            task['handover']=delivery
                            resolve_notices(task,actor,client,{'repair'})
                            add_notice(task,actor,client,{'account_id':integration['account_id'],'conversation':integration['conversation']},'开发成果已提交','核对候选分支、合并并复验',delivery['head_commit'],'review')
                            task['progress']={'done':'开发成果已提交','gap':'等管家检查、合并和合并后复验','next':'管家按交付版本核对并记录结果'}
                        else:
                            task.pop('custom_status',None);task['deliveries'].append(delivery);task['status']='已完成';task['ended_at']=delivery['completed_at']
                            task['progress']={'done':delivery['implementation'],'gap':delivery['remaining'],'next':'后续修改从最终交付与现行设计继续'}
                        task['last_activity_at']=now()
            elif action=='review':
                client=client_fields(payload.get('client'));integration=rules.get('integration',{})
                if not integration.get('reviewer_client_id'):raise ValueError('管家审核尚未绑定可信客户端，请管理员先配置')
                if actor!=integration.get('account_id') or client['conversation']!=integration.get('conversation') or client.get('client_id')!=integration['reviewer_client_id']:
                    raise ValueError('只允许已配置的管家用户及对话审核；无需重复领取')
                candidate=task.get('handover')
                if not candidate or task['status']!='进行中':
                    raise ValueError('当前没有待合并审核的交付')
                if candidate['requirements']!=task['requirements'] or candidate['acceptance']!=task['acceptance']:
                    raise ValueError('要求已改变，请解决者按最新版重新交付')
                task['_client']=client
                resolve_notices(task,actor,client,{'review'})
                if payload.get('reason'):
                    add_notice(task,actor,client,{'account_id':task['owner'],'conversation':task['owner_client']['conversation']},text(payload['reason'],'需修正的内容',4000),'修正后按新提交重新交付',candidate['head_commit'],'repair')
                    task['progress']={'done':'管家已检查交付','gap':text(payload['reason'],'需修正的内容',4000),'next':'解决者修正后重新交付'}
                    task.pop('handover')
                else:
                    tree_delivery=self.tree.delivery(task,payload.get('delivery'),payload,tenant)
                    delivery=self._delivery(task,tree_delivery)
                    if task.get('kind')=='goal':delivery['task_tree']=tree_delivery['task_tree']
                    git=task.get('git');candidate_git=candidate.get('git')
                    if git or candidate_git:
                        if not git or not candidate_git:raise ValueError('PR来源已改变，请退回并重新交付')
                        facts=git.get('facts',{});original=candidate_git.get('facts',{})
                        repository='/'.join(candidate_git.get('pr_url','').split('/')[3:5])
                        same_source=bool(repository) and facts.get('repository')==original.get('repository')==repository and git.get('pr_url')==candidate_git.get('pr_url')==facts.get('url')==original.get('url') and all(facts.get(k)==original.get(k) for k in ('head_branch','base_branch','head_commit'))
                        same_merge=not original.get('merge_commit') or facts.get('merge_commit')==original['merge_commit']
                        if not same_source or not same_merge or git['sync']['status']!='fresh' or git.get('stale') or facts.get('state')!='MERGED' or facts.get('head_commit')!=candidate['head_commit'] or facts.get('merge_commit')!=payload.get('merged_commit'):raise ValueError('PR合并事实、来源或版本尚未核对，请刷新后复验')
                        delivery['git']=deepcopy(git)
                    delivery.update(merged_commit=commit_id(payload.get('merged_commit')),developer=deepcopy(candidate),author=actor,client=client,completed_at=now(),usage=deepcopy(task['usage']),rules_revision=rules['revision'],task_revision=task['revision'],requirements=task['requirements'],acceptance=deepcopy(task['acceptance']))
                    task.pop('custom_status',None);task['deliveries'].append(delivery);task['status']='已完成';task['ended_at']=delivery['completed_at']
                    task['progress']={'done':delivery['implementation'],'gap':delivery['remaining'],'next':'后续修改依据合并后的实现及现行文档'}
                    task.pop('handover')
                task['last_activity_at']=now()
            elif action == 'admin_reclaim':
                if not self._reclaimable(task):
                    raise ValueError('仅可回收有效AI领取或待领取的孤立预留，冻结、归档和人工任务除外')
                reason = text(payload.get('reason'), '回收原因', 4000)
                task['last_reclaim'] = {'previous_owner': task['owner'],
                    'previous_owner_client': deepcopy(task.get('owner_client', {})),
                    'previous_reserved_for': task.get('reserved_for', ''),
                    'previous_revision': task['revision'], 'reason': reason,
                    'author': actor, 'at': now()}
                if payload.get('client'):
                    task['_client'] = client_fields(payload['client'])
                task.update(status='待领取', owner='', owner_client={}, members=[], reserved_for='',
                            claim_generation=task.get('claim_generation', 0) + 1)
                task.pop('handover', None)
                task.pop('custom_status', None)
            elif action == 'handoff':
                client=client_fields(payload.get('client'))
                if actor!=task.get('owner') or not self._same_client(task.get('owner_client',{}),client):
                    raise ValueError('只有当前解决者的工具对话可以交接')
                text(payload.get('reason'),'交接原因',4000)
                task['_client']=client
                task.update(owner='',owner_client={},members=[],status='待领取',reserved_for=text(payload.get('to'),'接收账号',200,True))
                task.pop('handover',None)
            elif action == 'reopen':
                if task['status'] != '已完成':
                    raise ValueError('只能重开已完成任务')
                reason = text(payload.get('reason'), '重开原因', 4000)
                task['status'] = '进行中' if task.get('owner') else '待领取'
                task['last_activity_at']=now()
                task['ended_at'] = None
                task['progress'] = {'done': '原最终交付已保留', 'gap': reason, 'next': '按新增确认范围继续'}
            else:
                raise ValueError('不支持的任务操作')
            task['revision'] += 1
        event = {'action': action, 'author': actor, 'at': now(), 'rules_revision': rules['revision'], 'revision': task['revision']}
        if action == 'admin_reclaim':event.update(deepcopy(task['last_reclaim']))
        if action == 'round_sync':event['round']=deepcopy(task['rounds'][-1])
        if action == 'progress':
            event['progress'] = deepcopy(task['progress'])
            event['milestone_kind'] = task.get('milestone_kind')
        if action == 'claim':
            if payload.get('conversation_title'):
                task['solver_conversation_title']=text(payload['conversation_title'],'完整会话名称',500)
                task['solver_conversation_id']=task['owner_client']['conversation']
            event['scope'] = payload['scope']
            event['claim_kind']=task['claim_kind']
        if action == 'difficulty':event['difficulty']=deepcopy(task['difficulty_change'])
        if action == 'human_review':event['human_review']=deepcopy(task['human_review_change'])
        if action == 'fill_missing_names':event['name_correction']=deepcopy(task['name_correction'])
        if action == 'design_stage':
            event['design_stage']=deepcopy(task['design_stage_change'])
        if action == 'development_progress':
            event['development_progress']=task.pop('development_progress_change')
        if action == 'set_state':
            event['manual_status']=deepcopy(task['manual_status'])
        if action == 'prompt_save':
            event['prompts'] = deepcopy(task['prompts'])
        if action == 'rename':
            event['title'] = task['title']
            if 'brief' in payload:
                event['brief'] = task['brief']
        if action == 'add_request':
            event['request'] = deepcopy(task['requests'][-1])
        if action == 'save':
            event['requirements'] = task['requirements']
            event['acceptance'] = deepcopy(task['acceptance'])
            if save_changes:
                event['task_changes'] = save_changes
        if task.get('_client') or payload.get('client'):
            event['client'] = task.pop('_client',None) or client_fields(payload['client'])
        for key in ('change_reason', 'reason'):
            if key in payload:
                event[key] = text(payload[key], '变更原因', 4000)
        task['history'].append(event)
        labels={'claim':'已领取任务','admin_reclaim':'管理员已回收任务，原成果保留，等待重新领取','handoff':'已交接，等接收者领取' if task.get('reserved_for') else '已交回待领取','submit':'已提交最终成果','handover':'开发成果已交管家审核','review':'管家已检查交付' if payload.get('reason') else '管家合并后复验通过','reopen':'按新要求继续修改'}
        summary=('任务已取消：' + task['cancellation']['reason']) if action=='cancel' else task['progress']['done'] if action=='progress' else ('本轮补传：'+task['rounds'][-1]['progress']['done']) if action=='round_sync' else labels.get(action)
        if summary:
            task.setdefault('milestones',[]).append({'kind':task.get('milestone_kind') if action=='progress' else action,'summary':summary,'at':event['at'],'author':actor,'client':deepcopy(event.get('client',{}))})
        task=self._enrich(task)
        task['updated_at'] = now()
        saved=self._put(tenant, task)
        if action=='save' and not payload.get('id'):
            self.tree.touch_parent(saved,principal,rules,'child_added')
        if action=='development_progress':
            return self._current_task(self._task_result(saved,principal),actor)
        return saved

    def _delivery(self, task, raw):
        if not isinstance(raw, dict):
            raise ValueError('请提交实际最终成果')
        if raw.get('scope_complete') is not True:
            raise ValueError('本次约定范围尚未全部完成，保持进行中')
        result = {key: text(raw.get(key), '最终交付内容') for key in ('implementation', 'changes', 'remaining', 'stage', 'docs_updated')}
        artifacts = [material(x) for x in collection(raw.get('artifacts'), '成果')]
        if not any(x['kind'] == 'document' for x in artifacts) or any('completed_at' not in x for x in artifacts):
            raise ValueError('需要更新后的文档成果及每项真实时间；未记录的时间用null')
        checks = collection(raw.get('checks'), '验收结果', 30)
        if len({x.get('id') for x in checks}) != len(checks):
            raise ValueError('验收结果编号不能重复')
        cleaned = []
        for x in checks:
            if x.get('id') not in {y['id'] for y in task['acceptance']} or x.get('result') not in {'passed', 'failed', 'unverified', 'not_applicable'}:
                raise ValueError('验收结果与当前标准不一致')
            cleaned.append({'id': x['id'], 'result': x['result'], 'evidence': text(x.get('evidence'), '验收依据'), 'version': text(x.get('version'), '受测版本', 2000)})
        results = {x['id']: x for x in cleaned}
        if any(x['required'] and results.get(x['id'], {}).get('result') != 'passed' for x in task['acceptance']):
            raise ValueError('必需验收尚未全部通过，保持进行中')
        result.update(artifacts=artifacts, checks=cleaned)
        return result

    def _import(self, tenant, actor, payload, rules):
        imported = []
        for raw in collection(payload.get('items'), '导入任务', 200):
            identifier = text(raw.get('id'), '原任务号', 100)
            if not re.fullmatch(r'[\w#.-]+', identifier) or identifier.startswith('TASK-'):
                raise ValueError('原任务号格式不正确或占用了自动编号')
            source = raw.get('source')
            if not isinstance(source, dict):
                raise ValueError('历史任务需要原始来源')
            source = {'location': text(source.get('location'), '原始位置', 2000), 'snapshot': text(source.get('snapshot'), '来源版本', 200)}
            if raw['source'].get('mode') is not None:
                if raw['source']['mode'] not in {'reference','migrated'}:
                    raise ValueError('历史来源模式不支持')
                source['mode'] = raw['source']['mode']
            alias = self.db.execute('SELECT canonical FROM aliases WHERE tenant=? AND alias=?',(tenant,identifier)).fetchone()
            existing = self.db.execute('SELECT data FROM tasks WHERE tenant=? AND id=?', (tenant, alias[0] if alias else identifier)).fetchone()
            if existing:
                current = json.loads(existing[0])
                if current.get('source') != source:
                    raise ValueError('原编号已存在不同来源，请核对；未覆盖')
                imported.append(current)
                continue
            task = task_fields(raw)
            if raw.get('status') not in STATES:
                raise ValueError('导入主状态只能是待领取、进行中或已完成')
            task.update(id=identifier, status='待领取' if raw['status']=='进行中' else raw['status'], revision=1, owner='', members=[], prompts={}, deliveries=[], source=source,
                        created_at=raw.get('created_at') or None, started_at=raw.get('started_at') or None, ended_at=raw.get('completed_at') or None, runs=[], usage=usage_summary([]),
                        legacy_responsible=text(raw.get('legacy_responsible'),'原负责方',2000,True), archived=raw.get('archived') is True,
                        source_record=text(raw.get('source_record'),'原任务完整记录',250000,True), imported_at=now(), updated_at=now(), created_by=actor, rules_revision=rules['revision'],
                        progress={k: text(raw.get('progress', {}).get(k), '历史进展', 12000, True) for k in ('done', 'gap', 'next')},
                        history=[{'action': 'import', 'author': actor, 'at': now(), 'rules_revision': rules['revision'], 'notice': '历史导入，未在本轮复验'}])
            for key in ('created_at', 'started_at', 'completed_at'):
                date = raw.get(key)
                if date is not None:
                    try:
                        datetime.fromisoformat(date.replace('Z', '+00:00'))
                    except (ValueError, TypeError, AttributeError):
                        raise ValueError('原记录时间不正确；未知时间应留空') from None
            if task['status'] == '已完成':
                conclusion = text(raw.get('historical_delivery'), '原关闭结论')
                task['deliveries'] = [{'implementation': conclusion, 'historical': True, 'source': source, 'notice': '原任务完成记录，未在本轮复验', 'completed_at': raw.get('completed_at') or None, 'author': '原记录'}]
            imported.append(self._put(tenant, task))
        return imported


def create_plugin(context):
    return TaskManagementPlugin(context)
