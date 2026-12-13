"""Public paginated catalog and authenticated market-only operations."""
import json
import sqlite3
from django.contrib.auth import authenticate,login,logout
from django.db import OperationalError,IntegrityError
from django.conf import settings
from django.http import JsonResponse,HttpResponse
from django.db.models import Q
from django.core.paginator import Paginator
from . import reviews, services as s
from . import audience, federation
from .dsh_auth.login import LoginStep, for_database
from .models import Item,Version,Vocabulary,Feedback,Audit,PrivateDraft
from .validation import CONFIG_LIFECYCLE,digest,MAX_PACKAGE,validate_role,canonical

VERSION='0.2.23'

def ok(value):return JsonResponse({'ok':True,'result':value},json_dumps_params={'ensure_ascii':False})
def body(request):
    if request.content_type!='application/json':raise s.MarketError('content_type','请使用application/json')
    value=json.loads(request.body)
    if not isinstance(value,dict):raise s.MarketError('invalid_request','请求必须是对象')
    return value

def number(value,default=1,maximum=1000000):
    try:n=int(value)
    except (ValueError,TypeError):return default
    return default if n<1 else min(n,maximum)

def identity(user):
    if not user.is_authenticated:return {'authenticated':False}
    return {'authenticated':True,'username':user.username,'display_name':user.get_full_name() or user.username,'publisher':s.has_role(user,'publishers'),'reviewer':s.has_role(user,'reviewers')}


def login_session(request):
    submitted = body(request)
    username = submitted.get('username', '')
    password = submitted.get('password', '')
    s.text(username, 'username', True, 150)
    s.text(password, 'password', True, 1000)

    def verify_password():
        account = authenticate(request, username=username, password=password)
        if account is None:
            raise s.MarketError('login_failed', '用户名或密码不正确', 401)
        return account

    try:
        gate = for_database(str(settings.STATE / 'web-login-protection.sqlite3'))
        account = gate.verify(username.strip(), request.META.get('REMOTE_ADDR', ''),
                              submitted.get('challenge_id'), submitted.get('challenge_answer'), verify_password,
                              lambda error: isinstance(error, s.MarketError) and error.code == 'login_failed')
    except LoginStep as step:
        response = JsonResponse({'ok':False, 'error':step.detail}, status=step.status)
        response['Cache-Control'] = 'no-store'
        if step.status == 429:
            response['Retry-After'] = str(step.detail['retry_after'])
        return response
    except (OSError, sqlite3.Error, ValueError):
        raise s.MarketError('login_protection_unavailable', '登录验证暂不可用，请稍后重试。', 503) from None
    rp = federation.client()
    token = request.COOKIES.get(rp.session_cookie)
    try:
        if rp.requires_federation(str(account.pk)):
            raise s.MarketError('central_login_required','这个市场账号已关联 APP，请使用 Moss Agent 登录。',403)
        if token and rp.available:
            rp.drop(token)
    except federation.FederationError as error:
        raise s.MarketError(error.code,'暂时无法核对这个账号的登录方式，请稍后重试。',error.status) from None
    login(request, account)
    response = ok(identity(account))
    if token:
        response.delete_cookie(rp.session_cookie,path='/',samesite='Lax')
    return response

CATALOG_RECOMMENDATIONS = {'plugin': (), 'role': ()}

def catalog(params, tenant=None):
    query=params.get('q','').strip().lower();kind=params.get('kind','all');industry=params.get('industry','全部行业');purpose=params.get('purpose','全部');include_general=params.get('general','true')=='true'
    # Read public snapshots only; a new private draft cannot change public names or filters.
    candidates=Version.objects.filter(state='published').select_related('item__app__owner').defer('artifact','check_report').order_by('-created')
    latest={}
    for v in candidates:
        if v.item_id not in latest:latest[v.item_id]=v
    rows=[]
    for v in latest.values():
        if not audience.includes(v.item, tenant):continue
        c=v.content
        if kind!='all' and v.item.kind!=kind:continue
        if industry!='全部行业' and industry not in c['industries'] and not (include_general and industry!='通用' and '通用' in c['industries']):continue
        if purpose!='全部' and purpose!=c['purpose']:continue
        searchable=' '.join([c['name'],c['summary'],v.item.app.owner.username,v.item.app.owner.get_full_name(),c['purpose'],*c['industries'],c.get('role',{}).get('identity','')]).lower()
        if query not in searchable:continue
        rows.append(s.version_dict(v,False))
    if params.get('sort')=='name':rows.sort(key=lambda r:r['content']['name'].lower())
    pager=Paginator(rows,12);page=pager.get_page(number(params.get('page')))
    result={'items':list(page),'total':pager.count,'page':page.number,'pages':pager.num_pages,'page_size':12}
    featured=CATALOG_RECOMMENDATIONS.get(kind, ())
    if featured and not query and industry=='全部行业' and purpose=='全部' and params.get('sort','recent')=='recent' and page.number==1:
        by_id={row['item_id']:row for row in rows}
        result['recommended']=[by_id[item_id] for item_id in featured if item_id in by_id][:2]
    return result

def detail(slug,selected=None, *, tenant=None):
    versions=list(Version.objects.filter(item_id=slug,state__in=['published','withdrawn']).select_related('item__app__owner','reviewer','upstream_release').order_by('-created','-pk'))
    if not versions or not audience.includes(versions[0].item, tenant):
        raise s.MarketError('not_found','公开商品不存在',404)
    if selected is None:
        available = [v for v in versions if v.state == 'published']
        active = available[0] if available else versions[0]
        for version in available:
            try:
                s.approved_artifact(version)
            except s.MarketError:
                continue
            active = version
            break
    else:
        active=next((v for v in versions if str(v.id)==str(selected)),None)
        if active is None:raise s.MarketError('not_found','此商品的公开版本不存在',404)
    result=s.version_dict(active)
    result['customer_exclusive'] = active.item.customer_access is not None
    try:
        s.approved_artifact(active)
        result['configuration_available'] = active.item.kind == 'role'
    except s.MarketError as error:
        result.update(configuration_available=False, download_available=False, distribution_error=error.code)
    if active.item.kind=='role' and not result['configuration_available']:
        result['content']={**result['content'],'role':{k:active.content['role'].get(k) for k in ['name','avatar','identity','responsibility','tags']}}
        result['check'] = {'message': '此版本当前不可分发'}
    result['versions'] = [
        {**s.version_dict(v,False), **({'download_available':result['download_available']} if v.pk==active.pk else {})}
        for v in versions
    ]
    result['feedback']=[s.feedback_dict(f) for f in Feedback.objects.filter(version__item_id=slug).select_related('author','version').prefetch_related('replies__author').order_by('-created')[:100]]
    result['bindings']=s.bindings(active) if result['configuration_available'] else None
    return result

def dispatch(request,route):
    try:return route_request(request,route)
    except IntegrityError:raise s.MarketError('conflict','已有同版本或并发请求，请先读取当前状态',409) from None
    except OperationalError:raise s.MarketError('temporarily_unavailable','保存暂忙，请保留输入，读取当前状态后用原请求标识重试',503) from None

def route_request(request,route):
    method=request.method;user=request.user
    parts=route.split('/')
    if route=='contract' and method=='GET':
        from .program_releases import ProgramReleaseError, running_release
        try:
            release = running_release()
        except ProgramReleaseError:
            raise s.MarketError('program_mismatch', '市场程序与受控运行记录不一致', 503) from None
        rp = federation.client()
        auth_mode = ('APP OpenID Connect + CSRF' if rp.enabled else
                     'APP OpenID Connect or existing Django session + CSRF' if rp.available else 'Django session + CSRF')
        return ok({'schema_version':1,'market_version':release['version'] if release else VERSION,'program_release':release,'source_sha256':settings.MARKET_SOURCE_SHA256,'source_kind':'sealed-release' if release else 'workspace-source','upstream':'Nextcloud App Store v5.0.0','artifact_format':'tar.gz source distribution with plugin.json and pyproject.toml','role_schema':'dsh-robot-configuration/1','max_package_bytes':MAX_PACKAGE,'auth':auth_mode,'permissions':['market_publishers','market_reviewers'],'host_actions':False,'reference_case':{'source':'版本市场元数据reference_case；不写入插件runtime schema','methods':['query','invoke','config_only'],'arguments':['payload','payload_principal'],'comparison':'query/invoke 的非空 expected 对象递归子集匹配','config_only':{'arguments':'none','input':{},'expected':{'ok':True,'result':dict.fromkeys(CONFIG_LIFECYCLE,True)},'runner':'aap-isolated-receipt/v1'}},'routes':['GET catalog','GET items/{id}','GET versions/{id}/download','GET/POST session','POST logout','GET workspace','GET developer','GET installations','GET operations/overview','GET operations/items','GET operations/versions','GET operations/tests','GET operations/runs/{id}','POST operations/runs/{id}/cancel','GET operations/feedback','GET operations/program','POST versions/{id}/install','POST installations/{id}/invoke','POST versions/{id}/recheck','POST versions','PUT versions/{id}','POST versions/{id}/upload|check|submit|review','GET/PUT private/{version}/{role|feedback}','POST feedback','POST feedback/{id}/reply'],'errors':['unauthorized','forbidden','not_found','revision_conflict','withdrawn','check_required','temporarily_unavailable']})
    if parts[0]=='developer' and method=='GET':
        from . import developer
        if len(parts)==1:return ok(developer.info())
        if len(parts)==2:return developer.download(parts[1])
    if parts[0]=='installations':
        from . import trial
        if len(parts)==1 and method=='GET':return ok(trial.installations(user))
        if len(parts)==2 and method=='GET':return ok(trial.receipt(trial.get(user,number(parts[1],0)),show_case=True))
        if len(parts)==3 and parts[2]=='invoke' and method=='POST':
            return ok(trial.invoke(user,number(parts[1],0),body(request).get('input')))
    if parts[:2] == ['operations', 'runs'] and len(parts) in (3, 4):
        run_id = number(parts[2], 0)
        if method == 'GET' and len(parts) == 3:
            return ok(reviews.read_run(user, run_id))
        if method == 'POST' and len(parts) == 4 and parts[3] == 'cancel':
            p = body(request)
            return ok(reviews.cancel(user, run_id, p.get('reason', ''), p.get('request_id')))
    if parts[:2] == ['operations', 'items'] and len(parts) == 4 and parts[3] == 'audience':
        if method == 'GET':
            return ok(audience.projection(audience.read(user, parts[2])))
        if method == 'PUT':
            return ok(audience.change(user, parts[2], body(request)))
    if parts[0]=='operations' and method=='GET':
        from . import operations
        if route=='operations/overview':return ok(operations.overview(user))
        if route=='operations/items':return ok(operations.items(user,request.GET))
        if route=='operations/versions':return ok(operations.versions(user,request.GET))
        if route=='operations/tests':return ok(operations.tests(user,request.GET))
        if route=='operations/feedback':return ok(operations.feedback(user,request.GET))
        if route=='operations/program':
            s.require_role(user,'reviewers')
            from .program_releases import ProgramReleaseError, summary
            try:
                return ok({'workspace_version': VERSION, 'workspace_sha256': settings.MARKET_SOURCE_SHA256, **summary()})
            except ProgramReleaseError:
                raise s.MarketError('program_mismatch','无法读取受控市场程序记录',503) from None
    if route=='session':
        if method=='GET':
            result = identity(user)
            rp = federation.client()
            result.update(federation.host_app_binding(request, rp))
            if rp.available:
                result['federated_available'] = True
                result['federated_login'] = rp.enabled
            return ok(result)
        if method=='POST':
            if federation.client().enabled:
                raise s.MarketError('central_login_required','请从 APP 统一登录。',403)
            return login_session(request)
    if route=='logout' and method=='POST':
        rp = federation.client()
        logout(request)
        if rp.enabled or (rp.available and request.COOKIES.get(rp.session_cookie)):
            try:
                target = rp.logout(request.COOKIES.get(rp.session_cookie))
            except federation.FederationError as error:
                raise s.MarketError(error.code,'本站已退出，统一身份服务暂不可用。',error.status) from None
            response = ok({'authenticated':False, 'logout_url':target})
            response.delete_cookie(rp.session_cookie,path='/',samesite='Lax')
            return response
        return ok({'authenticated':False})
    if route=='vocabulary' and method=='GET':return ok({'industries':list(Vocabulary.objects.filter(kind='industry').values_list('name',flat=True)),'purposes':list(Vocabulary.objects.filter(kind='purpose').values_list('name',flat=True))})
    if route=='vocabulary' and method=='POST':
        s.require_role(user,'reviewers');p=body(request)
        if not isinstance(p.get('kind'),str) or p['kind'] not in {'industry','purpose'}:raise s.MarketError('validation','词表类型错误',fields={'kind':'类型必须是industry或purpose字符串'})
        s.text(p.get('name',''),'name',True,60);row,_=Vocabulary.objects.get_or_create(kind=p['kind'],name=p['name'].strip());return ok({'id':row.id,'kind':row.kind,'name':row.name})
    if route=='catalog' and method=='GET':
        return ok(catalog(request.GET, audience.tenant_from_request(request, 'browse')))
    if parts[0]=='items' and len(parts)==2 and method=='GET':
        tenant = audience.tenant_from_request(request, 'install') or audience.tenant_from_request(request, 'browse')
        return ok(detail(parts[1], request.GET.get('version'), tenant=tenant))
    if route=='workspace' and method=='GET':
        s.require_user(user)
        publisher = s.has_role(user, 'publishers')
        reviewer = s.has_role(user, 'reviewers')
        if not publisher and not reviewer:
            raise s.MarketError('forbidden', '当前账号没有市场后台权限', 403)
        versions = Version.objects.select_related('item__app__owner', 'reviewer').defer('artifact', 'check_report')
        rows = versions.filter(item__app__owner=user).order_by('-updated') if publisher else []
        pending = versions.filter(state='pending').order_by('updated') if reviewer else []
        reviewed = versions.filter(state__in=['published', 'withdrawn']).order_by('-updated')[:100] if reviewer else []
        return ok({'versions':[s.version_dict(v,False) for v in rows],'pending':[s.version_dict(v,False) for v in pending],'reviewed':[s.version_dict(v,False) for v in reviewed]})
    if route=='versions' and method=='POST':
        p=body(request);return ok(s.create_version(user,p,p.get('request_id')))
    if parts[0]=='versions' and len(parts)>=2:
        identifier=number(parts[1],0)
        if len(parts)==2:
            if method=='GET':
                snapshot = number(request.GET['submission_id'], 0) if 'submission_id' in request.GET else None
                return ok(reviews.review_read(user, identifier, snapshot)[2])
            if method=='PUT':
                p=body(request);return ok(s.save_version(user,identifier,p.get('revision'),p.get('content')))
        if len(parts)==3:
            action=parts[2]
            if action=='inspect-download' and method=='GET':
                snapshot = number(request.GET['submission_id'], 0) if 'submission_id' in request.GET else None
                v, raw, sha = reviews.inspect(user, identifier, snapshot)
                response=HttpResponse(raw,content_type='application/octet-stream');response['Content-Disposition']=f'attachment; filename="inspection-{v.item_id}-{v.number}.bin"';response['Cache-Control']='no-store';response['X-Artifact-SHA256']=sha;return response
            if action=='download' and method=='GET':
                v=s.public_version(identifier, tenant=audience.tenant_from_request(request, 'install'))
                data=s.approved_artifact(v)
                ext='json' if v.item.kind=='role' else 'tar.gz'
                response=HttpResponse(data,content_type='application/json' if ext=='json' else 'application/gzip')
                response['Content-Disposition']=f'attachment; filename="{v.item_id}-{v.number}.{ext}"';response['X-Artifact-SHA256']=v.sha256;response['Cache-Control']='no-store';return response
            if action=='install' and method=='POST':
                from . import trial
                return ok(trial.install(user,identifier,body(request).get('sha256')))
            if action=='recheck' and method=='POST':
                p=body(request)
                return ok(reviews.recheck(user,identifier,p.get('revision'),p.get('request_id'),p.get('submission_id')))
            if action=='upload' and method=='POST':
                s.require_role(user,'publishers');f=request.FILES.get('package')
                if f is None:raise s.MarketError('validation','请选择插件包')
                if f.size>MAX_PACKAGE:raise s.MarketError('too_large','包超过20MiB',413)
                raw=f.read(MAX_PACKAGE+1);return ok(s.upload_package(user,identifier,number(request.POST.get('revision'),0),raw))
            if action=='check' and method=='POST':p=body(request);return ok(s.check_version(user,identifier,p.get('revision')))
            if action=='submit' and method=='POST':
                p=body(request)
                return ok(s.submit_version(user,identifier,p.get('revision'),p.get('request_id'),p.get('check_id')))
            if action=='review' and method=='POST':
                p=body(request)
                return ok(s.review_version(user,identifier,p.get('revision'),p.get('decision'),p.get('note',''),
                                           p.get('request_id'),submission_id=p.get('submission_id'),
                                           evidence_id=p.get('evidence_id'),
                                           comparison_id=p.get('comparison_id'),duplicate_reason=p.get('duplicate_reason',''),
                                           **({'fallback_id':p['fallback_id']} if 'fallback_id' in p else {})))
            if action=='audit' and method=='GET':
                selected = number(request.GET['submission_id'], 0) if 'submission_id' in request.GET else None
                v, snapshot, _ = reviews.review_read(user, identifier, selected)
                rows=Audit.objects.filter(version=v).select_related('actor')
                if selected is not None or (v.item.app.owner_id != user.id and v.state not in reviews.VISIBLE):
                    rows = rows.filter(Q(detail__submission_id=snapshot.pk) | Q(pk=snapshot.first_check_audit_id))
                elif v.item.app.owner_id != user.id and v.submissions.exists():
                    checked = v.submissions.exclude(first_check_audit_id__isnull=True).values('first_check_audit_id')
                    rows = rows.exclude(action__in=('saved','created','uploaded')).filter(~Q(action='checked') | Q(pk__in=checked))
                if 'limit' in request.GET:
                    rows=rows.order_by('-at','-pk')[:number(request.GET.get('limit'),20,50)]
                else:
                    rows=rows.order_by('at')
                return ok([{'action':a.action,'actor':a.actor.username,'detail':a.detail,'at':a.at.isoformat()} for a in rows])
    if route=='private' and method=='GET':
        s.require_user(user)
        return ok([{'source_id':d.source_id,'item_id':d.source.item_id,'version':d.source.number,'name':d.content.get('name',''),'revision':d.revision,'updated':d.updated.isoformat()} for d in PrivateDraft.objects.filter(owner=user,kind='role').select_related('source').order_by('-updated')])
    if parts[0]=='private' and len(parts)==4 and parts[2:] == ['role','export'] and method=='GET':
        draft=s.private_draft(user,number(parts[1],0),'role')
        config=validate_role(draft['content'],True)
        result={'schema':'dsh-robot-configuration','schema_version':1,'source':draft['source'],'configuration':config,'execution':draft['execution'],'requires_local_binding':['tools','model','materials']}
        raw=canonical(result);response=HttpResponse(raw,content_type='application/json');response['Content-Disposition']='attachment; filename="private-robot-configuration.json"';response['X-Artifact-SHA256']=digest(raw);response['Cache-Control']='no-store';return response
    if parts[0]=='private' and len(parts)==3:
        identifier=number(parts[1],0);kind=parts[2]
        if method=='GET':return ok(s.private_draft(user,identifier,kind))
        if method=='PUT':p=body(request);return ok(s.save_private_draft(user,identifier,kind,p.get('revision'),p.get('content')))
    if route=='feedback' and method=='POST':
        p=body(request)
        return ok(s.add_feedback(user,p.get('version_id'),p.get('description',''),p.get('steps',''),
                                 p.get('request_id'),p.get('draft_revision')))
    if parts[0]=='feedback' and len(parts)==3 and parts[2]=='reply' and method=='POST':
        p=body(request)
        return ok(s.reply_feedback(user,number(parts[1],0),p.get('text',''),p.get('transition',p.get('state')),
                                   p.get('request_id'),expected=p.get('revision'),
                                   resolution_kind=p.get('resolution_kind'),fix_version_id=p.get('fix_version_id')))
    raise s.MarketError('not_found','市场没有此操作；主站安装和导入不在本期接口范围',404)
