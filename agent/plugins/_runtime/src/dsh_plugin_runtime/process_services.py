
from dsh_plugin_sdk.errors import RemoteServiceError
"""Limited JSON facades for already registered settings, credentials and browser APIs."""
import json
import math
from contextvars import copy_context
import threading
import time
from .host import HostError, require_principal
from .browser_skill import BrowserSkillError
from .public_services import DIRECTORY_VALIDATE_USER, ServiceContractError

BROWSER_ERRORS = frozenset({'cancelled','plugin_disabled','forbidden','runtime_not_prepared','cleanup_required',
    'invalid_url','invalid_query','browser_timeout','browser_proxy_failed','browser_tls_failed','browser_unavailable','browser_busy','unsupported_browser_version',
    'unsupported_filter','search_results_unavailable','empty_page','page_unavailable','invalid_request','invalid_browser_response','response_too_large'})
ASSET_ERRORS = frozenset({'invalid_asset_request','asset_store_unavailable','asset_not_found',
    'asset_content_changed','asset_cleanup_pending','asset_not_uploading','folder_not_found',
    'quota_exceeded','idempotency_conflict','asset_offset_conflict','asset_version_changed',
    'asset_size_mismatch','asset_preview_changed','user_confirmation_required','asset_not_sealed',
    'asset_commit_failed','asset_commit_uncertain','invalid_asset_range','unsupported_asset_action',
    'configuration_required','dataset_store_unavailable','library_busy',
    'request_cancelled','request_timeout'})



class RequestInterrupted(BaseException):
    """Private worker control, not a recoverable business/provider error.

    Ordinary ``except Exception`` handlers must not continue business work after
    the host has cancelled this request. This is cooperative control, not an OS
    sandbox against finally blocks or deliberate BaseException interception.
    """


def browser_health(service):
    if service is None:
        return {'state':'unconfigured','cleanup_required':False,'provider':'browserskill','browser_connection':'checked_per_call'}
    try: facts=service.health()
    except Exception: facts={}
    if not isinstance(facts,dict):facts={}
    return {'state':facts.get('state') if facts.get('state') in ('ready','unconfigured','failed') else 'failed',
            'cleanup_required':facts.get('cleanup_required') is True,'provider':'browserskill','browser_connection':'checked_per_call'}


def settings_state(context, principal):
    service=context.services.get('plugin_settings')
    if service is None:raise HostError('public_service_unavailable')
    if callable(getattr(service,'get_state',None)):
        result=service.get_state(context.plugin_id,principal.tenant_id)
    else:
        result={'config':service.get(context.plugin_id,principal),'revision':None}
    if not isinstance(result,dict) or not isinstance(result.get('config'),dict):raise HostError('invalid_service_result')
    revision=result.get('revision')
    if revision is not None and (type(revision) is not int or revision<0):raise HostError('invalid_service_result')
    return {'plugin_id':context.plugin_id,'tenant_id':principal.tenant_id,'config':dict(result['config']),'revision':revision, 'configured': result.get('configured') if type(result.get('configured')) is bool else revision is not None and revision>0}


def _scope(context,payload,principal,*,account=False):
    if payload.get('plugin_id',context.plugin_id)!=context.plugin_id or payload.get('tenant_id')!=principal.tenant_id:
        raise PermissionError('untrusted_service_scope')
    if account and payload.get('account_id')!=principal.account_id:raise PermissionError('untrusted_service_scope')


def _keys(payload,expected):
    if set(payload)!=set(expected):raise HostError('invalid_service_payload')


def read_service(context,name,payload,principal,state):
    """Read-only methods; no worker-supplied identity reaches a provider."""
    if name=='file_sources':
        service=context.services.get(name)
        if service is None:raise HostError('public_service_unavailable')
        return service.invoke(payload,principal)
    if name=='file_access':
        service=context.services.get('file_access')
        if service is None:raise HostError('public_service_unavailable')
        return service.authorize(payload,principal)
    if name=='plugin_settings':
        _keys(payload,('action','plugin_id','tenant_id'));_scope(context,payload,principal)
        if payload['action'] not in ('get','get_state'):raise HostError('unsupported_service_operation')
        result=settings_state(context,principal);state['settings']=result
        return result['config'] if payload['action']=='get' else result
    if name=='credentials':
        _keys(payload,('action','plugin_id','tenant_id','name'));_scope(context,payload,principal)
        if payload['action']!='get' or not isinstance(payload['name'],str) or not 1<=len(payload['name'])<=128:
            raise HostError('unsupported_service_operation')
        if context.credentials is None:raise HostError('public_service_unavailable')
        # The parent owns both the active worker manifest and the trusted tenant.
        resolve = getattr(context.credentials, 'get_for_hosted_manifest', None)
        if callable(resolve):
            result = resolve(context.manifest, context.plugin_id, payload['name'], principal.tenant_id)
        else:
            result = context.credentials.get(context.plugin_id, payload['name'], principal.tenant_id)
        if result is not None and (not isinstance(result,str) or len(result)>8192):raise HostError('invalid_service_result')
        return result
    raise HostError('unsupported_service_operation')


def cancellable_service(context,name,payload,principal,cancel,deadline):
    """Keep request ownership until the cancellation-aware provider settles."""
    service=context.services.get(name)
    if getattr(service,'supports_cancellation',False) is not True:
        raise HostError('cancelable_dependency_unavailable')
    return plain_result(service.invoke(payload,principal,cancel_event=cancel,deadline=deadline))


def dataset_call(context,payload,principal,cancel,deadline):
    """Mutating provider runs synchronously; cancellation settles its transaction."""
    try:
        return cancellable_service(context,'library_datasets',payload,principal,cancel,deadline)
    except (ValueError,PermissionError) as exc:
        # Providers expose only stable error codes, not SQL, paths or row values.
        import re
        code=str(exc)
        raise HostError(code if re.fullmatch(r'[a-z][a-z0-9_]{0,100}',code) else 'dataset_service_failed') from None


def asset_call(context,payload,principal,cancel,deadline):
    """Run asset publication in this trusted request; never retain its Principal."""
    try:
        return cancellable_service(context,'library_assets',payload,principal,cancel,deadline)
    except (ValueError,PermissionError) as exc:
        code=str(exc)
        raise HostError(code if code in ASSET_ERRORS else 'asset_service_failed') from None


def bounded_read(fn,cancel,deadline):
    """Read-only provider: abandon a late value, never forward it to a worker."""
    values=[];done=threading.Event()
    def run():
        try:
            from .file_access import selected_source_work
            with selected_source_work():values.append((True,fn()))
        except Exception as exc:values.append((False,exc))
        finally:done.set()
    scope=copy_context()
    threading.Thread(target=lambda:scope.run(run),daemon=True).start()
    while not done.wait(.025):
        if cancel.is_set():raise HostError('request_cancelled')
        if time.monotonic()>=deadline:raise HostError('request_timeout')
    if cancel.is_set():raise HostError('request_cancelled')
    if time.monotonic()>=deadline:raise HostError('request_timeout')
    if not values[0][0]:raise values[0][1]
    return values[0][1]


def browser_call(context,payload,principal,state,cancel,deadline):
    action=payload.get('action')
    if action=='health':
        _keys(payload,('action',))
        if cancel.is_set():raise HostError('request_cancelled')
        if time.monotonic()>=deadline:raise HostError('request_timeout')
        return bounded_read(lambda:browser_health(context.services.get('browser_skill')),cancel,deadline)
    if action not in ('search','read_page'):raise HostError('unsupported_service_operation')
    expected={'action','tenant_id','account_id','browser_id','query','max_results'} if action=='search' else {'action','tenant_id','account_id','browser_id','url'}
    _keys(payload,expected);_scope(context,payload,principal,account=True)
    service=context.services.get('browser_skill')
    if getattr(service,'supports_cancellation',False) is not True:raise HostError('cancelable_dependency_unavailable')
    observed=state.get('settings')
    if observed is None:raise HostError('settings_snapshot_required')
    binding=payload.get('browser_id')
    # Keep each fresh authority read in its original trusted scope. A descendant
    # cancellation must not re-enter itself through the configuration owner gate.
    # The original identity, generation, cancellation and deadline stay binding.
    authority_context=copy_context()
    def binding_changed():
        try:
            fresh=authority_context.copy().run(
                lambda:bounded_read(lambda:settings_state(context,principal),cancel,deadline))
            cfg=fresh['config']
            return (fresh['revision']!=observed['revision'] or cfg.get('enabled') is not True
                    or cfg.get('browser_enabled') is not True or cfg.get('owner_account_id')!=principal.account_id
                    or not isinstance(binding,str) or not binding or cfg.get('browser_id')!=binding)
        except Exception:return True
    class Cancellation:
        def is_set(self):return cancel.is_set() or binding_changed()
    stopped=Cancellation()
    if stopped.is_set():raise BrowserSkillError('cancelled')
    from .browser_skill import browser_principal_scope
    with browser_principal_scope(principal):
        try:
            if action=='search':
                limit=payload.get('max_results')
                if type(limit) is not int or not 1<=limit<=10:raise HostError('invalid_service_payload')
                configured=observed['config'].get('max_results',5)
                if type(configured) is not int:configured=5
                limit=min(limit,max(1,min(10,configured)))
                result=service.search(principal.tenant_id,principal.account_id,binding,payload.get('query'),max_results=limit,cancel=stopped)
            else:
                result=service.read_page(principal.tenant_id,principal.account_id,binding,payload.get('url'),cancel=stopped)
            if stopped.is_set():raise BrowserSkillError('cancelled')
            return result
        except BrowserSkillError as exc:
            code=str(exc)
            raise BrowserSkillError(code if code in BROWSER_ERRORS else 'browser_unavailable') from None

def browser_html_call(context,payload,principal,cancel,deadline):
    action=payload.get('action')
    if action in ('render_html','render_bound_html'):
        keys={'action','tenant_id','account_id','url','deadline'}
        if action=='render_bound_html':keys.add('browser_id')
        _keys(payload,keys)
        _scope(context,payload,principal,account=True)
        service=context.services.get('browser_html')
        method=getattr(service,action,None)
        if getattr(service,'supports_cancellation',False) is not True or not callable(method):
            raise BrowserSkillError('runtime_not_prepared')
        supplied=payload.get('deadline')
        if isinstance(supplied,bool) or not isinstance(supplied,(int,float)) or not math.isfinite(supplied):
            raise HostError('invalid_service_payload')
        if cancel.is_set():raise BrowserSkillError('cancelled')
        args=(principal.tenant_id,principal.account_id)
        if action=='render_bound_html':
            browser=payload['browser_id']
            if not isinstance(browser,str) or not browser or len(browser)>200:raise HostError('invalid_service_payload')
            args=(*args,browser)
        return method(*args,payload.get('url'),deadline=min(deadline,supplied),cancel=cancel)
    raise HostError('unsupported_service_operation')


def plain_result(value, *, limit=2*1024*1024):
    """Provider output must consist of bounded JSON values, never Python handles."""
    try:
        encoded=json.dumps(value,ensure_ascii=False,allow_nan=False)
        if len(encoded.encode())>limit:raise ValueError('too_large')
        return json.loads(encoded)
    except (TypeError,ValueError,RecursionError):raise HostError('invalid_service_result') from None


class SettingsProxy:
    def __init__(self,request):self.request=request
    def get(self,plugin_id,principal):return self.request('plugin_settings',{'action':'get','plugin_id':plugin_id,'tenant_id':principal.tenant_id})
    def get_state(self,plugin_id,tenant_id):return self.request('plugin_settings',{'action':'get_state','plugin_id':plugin_id,'tenant_id':tenant_id})
    def update_for_tenant(self,plugin_id,tenant_id,patch,expected_revision):return self.request('plugin_settings',dict(action='update_for_tenant',plugin_id=plugin_id,tenant_id=tenant_id,patch=patch,expected_revision=expected_revision))


class CredentialsProxy:
    def __init__(self,request):self.request=request
    def get(self,plugin_id,name,tenant_id):return self.request('credentials',{'action':'get','plugin_id':plugin_id,'name':name,'tenant_id':tenant_id})


class BrowserProxy:
    def __init__(self,request,health):self.request=request
    def health(self):
        # Startup has no trusted invocation: never turn its snapshot into live readiness.
        from .execution_scope import current_execution_cancel
        if current_execution_cancel() is None:return browser_health(None)
        return self._call({'action':'health'})
    def _call(self,payload,*,cancel=None):
        try:return self.request('browser_skill',payload,**({'cancel_event':cancel} if cancel is not None else {}))
        except RemoteServiceError as exc:
            code=str(exc)
            raise BrowserSkillError(code if code in BROWSER_ERRORS else 'browser_unavailable') from None
    def search(self,tenant_id,account_id,browser_id,query,*,max_results=5,cancel=None):
        return self._call({'action':'search','tenant_id':tenant_id,'account_id':account_id,'browser_id':browser_id,'query':query,'max_results':max_results},cancel=cancel)
    def read_page(self,tenant_id,account_id,browser_id,url,*,cancel=None):
        return self._call({'action':'read_page','tenant_id':tenant_id,'account_id':account_id,'browser_id':browser_id,'url':url},cancel=cancel)


class BrowserHTMLProxy:
    def __init__(self,request):self.request=request
    def render_html(self,tenant_id,account_id,url,*,deadline,cancel=None):
        try:return self.request('browser_html',{'action':'render_html','tenant_id':tenant_id,'account_id':account_id,'url':url,'deadline':deadline})
        except RemoteServiceError as exc:
            code=str(exc)
            raise BrowserSkillError(code if code in BROWSER_ERRORS else 'browser_unavailable') from None
    def render_bound_html(self,tenant_id,account_id,browser_id,url,*,deadline,cancel=None):
        try:return self.request('browser_html',{'action':'render_bound_html','tenant_id':tenant_id,'account_id':account_id,'browser_id':browser_id,'url':url,'deadline':deadline})
        except RemoteServiceError as exc:
            code=str(exc)
            raise BrowserSkillError(code if code in BROWSER_ERRORS else 'browser_unavailable') from None


class PluginCallsProxy:
    """Worker supplies only declared interface and input; host binds caller identity."""
    def __init__(self,request):self.request=request
    def describe(self,interface,operation,principal):
        # Principal is rebound from the authenticated parent request by the host.
        return self.request('plugin_calls',{'action':'describe','interface':interface,'operation':operation})
    def call(self,interface,operation,payload,principal,config=None,*,cancel_event=None,call_id=None,attempt=None,source_reads=None):
        if config is not None:raise ValueError('peer_config_override_forbidden')
        frame={'interface':interface,'operation':operation,'payload':payload}
        if source_reads is not None:frame['source_reads']=source_reads
        if call_id is None:
            if attempt is not None:raise ValueError('retry_requires_call_id')
        else:
            from .governance_usage import observation
            _, child_id, child_attempt=observation(call_id=call_id,attempt=1 if attempt is None else attempt)
            frame['call_id']=child_id
            if attempt is not None:frame['attempt']=child_attempt
        return self.request('plugin_calls',frame,**({'cancel_event':cancel_event} if cancel_event is not None else {}))


class _ManagedWriteReceipt:
    """Parent-only completed write fact; never deserialized from a service DTO."""
    __slots__=('committed','value')
    def __init__(self):self.committed=False;self.value=None
    def capture(self,value):self.value=value;self.committed=True


_MANAGED_WRITE_TERMINALS=frozenset({'request_cancelled','request_timeout',
    'provider_generation_expired','consumer_generation_expired'})


def record_bootstrap(context):
    from .public_services import _ServiceReference
    service=context.services.get('record')
    if type(service) is _ServiceReference:return service.bootstrap(context)
    return [str(key) for key,gateway in (service or {}).items()
            if getattr(getattr(gateway,'scope',None),'plugin_id',None)==context.plugin_id]


def record_call(context,payload,principal,budget=None):
    from .public_services import _ServiceReference
    service=context.services.get('record')
    if type(service) is _ServiceReference:
        call=getattr(service,'record_call',None)
        if not callable(call):raise HostError('public_service_unavailable')
        receipt=_ManagedWriteReceipt()
        try:return call(context,payload,principal,budget,_commit_receipt=receipt)
        except (HostError,RuntimeError) as error:
            if receipt.committed and str(error) in _MANAGED_WRITE_TERMINALS:return receipt.value
            raise
    return _record_call_raw(context,payload,principal,budget)


def _record_call_raw(context, payload, principal, budget=None):
    """平台 record 公开服务：可信主体 + 有限动作，不接任意 SQL/路径。

    平台绑定可信插件 + data_scope_id：调用插件必须与 gateway 注册的 scope 归属一致，
    防止声明 platform.record.v1 的插件跨 scope 访问他人业务记录。
    """
    from .record_gateway import RecordGatewayError
    service = context.services.get('record')
    if not isinstance(service, dict):
        raise HostError('public_service_unavailable')
    gateway = service.get(payload.get('scope'))
    if gateway is None:
        raise HostError('scope_not_registered')
    caller = getattr(context, 'plugin_id', None)
    scope_owner = getattr(getattr(gateway, 'scope', None), 'plugin_id', None)
    if scope_owner is None or caller != scope_owner:
        raise HostError('record_scope_forbidden')
    action = payload.get('action')
    try:
        if action == 'schema':
            return gateway.schema(payload['table'], principal)
        if action == 'query':
            return gateway.query(payload['table'], list(payload['fields']), principal,
                                 int(payload['limit']), int(payload.get('offset', 0)),
                                 payload.get('expected_revision'),
                                 **{key: payload[key] for key in ('filters', 'order_by', 'tie_breaker') if key in payload})
        if action == 'get_by_id':
            return gateway.get_by_id(payload['table'], list(payload['fields']), principal, payload['id'])
        if action == 'count':
            return gateway.count(payload['table'], principal,
                                 **({'filters': payload['filters']} if 'filters' in payload else {}))
        if action == 'insert':
            return gateway.insert(payload['table'], payload['rows'], principal, **({'budget': budget} if budget is not None else {}))
        if action == 'update':
            return gateway.update(payload['table'], payload['rows'], principal, payload.get('expected_revision'), **({'budget': budget} if budget is not None else {}))
        if action == 'delete':
            options = {} if payload.get('expected_revision') is None else {'expected_revision': payload['expected_revision']}
            return gateway.delete(payload['table'], payload['ids'], principal, **options, **({'budget': budget} if budget is not None else {}))
    except RecordGatewayError as exc:
        # Scoped validation/CAS rejection is a public service error, not a broken worker protocol.
        raise HostError(str(exc)) from None
    except (ValueError, PermissionError):
        raise
    raise HostError('unsupported_service_operation')










def record_backup_call(context, payload, principal, budget=None):
    service = context.services.get('record_backup')
    scope=payload.get('scope')
    if type(scope) is not str or scope!=getattr(context,'plugin_id',None):raise HostError('record_backup_scope_forbidden')
    from .backup_records import record_backup_service
    try:provider=record_backup_service(service,scope)
    except (RuntimeError,ValueError) as error:raise HostError('record_backup_scope_forbidden') from error
    if provider is not None and getattr(provider,'plugin_id',scope)!=context.plugin_id:raise HostError('record_backup_scope_forbidden')
    if provider is None:
        raise HostError('public_service_unavailable')
    action = payload.get('action')
    if action == 'snapshot':
        return provider.snapshot_handle(principal, payload['handle'])
    if action == 'validate':
        return provider.validate_handle(principal, payload['handle'])
    if action == 'restore':
        return provider.restore_handle(principal, payload['handle'], payload['expected_revision'], budget)
    raise HostError('unsupported_service_operation')


def write_call(fn, cancel, deadline):
    """写事务同步执行并等待收束；提交后 cancel/deadline 不改变已提交事实。"""
    from dsh_plugin_runtime.backup import BackupBudget
    if cancel.is_set():
        raise HostError('request_cancelled')
    if time.monotonic() >= deadline:
        raise HostError('request_timeout')
    budget = BackupBudget(float('inf'), max(0.0, deadline - time.monotonic()), cancel)
    return fn(budget=budget)


class RecordGatewayProxy:
    """worker 侧 record 网关代理：固定 action，身份由 host 注入，不接 worker payload 身份。"""

    def __init__(self, request, scope):
        self._request = request
        self._scope = scope

    def _r(self, action, **payload):
        payload.update({'scope': self._scope, 'action': action})
        return self._request('record', payload)

    def schema(self, table, principal):
        return self._r('schema', table=table)

    def query(self, table, select_fields, principal, limit, offset=0, expected_revision=None, *, filters=None, order_by=None, tie_breaker="id"):
        options = {key: value for key, value in (("filters", filters), ("order_by", order_by)) if value is not None}
        if type(tie_breaker) is not str or tie_breaker not in ("id", "storage"): raise ValueError("invalid_order")
        if tie_breaker != "id": options["tie_breaker"] = tie_breaker
        return self._r('query', table=table, fields=list(select_fields), limit=limit, offset=offset,
                       expected_revision=expected_revision, **options)

    def get_by_id(self, table, select_fields, principal, record_id):
        return self._r('get_by_id', table=table, fields=list(select_fields), id=record_id)

    def count(self, table, principal, *, filters=None):
        options = {} if filters is None else {'filters': filters}
        return self._r('count', table=table, **options)

    def insert(self, table, rows, principal):
        return self._r('insert', table=table, rows=rows)

    def update(self, table, rows, principal, expected_revision):
        return self._r('update', table=table, rows=rows, expected_revision=expected_revision)

    def delete(self, table, record_ids, principal, expected_revision=None):
        options = {} if expected_revision is None else {'expected_revision': expected_revision}
        return self._r('delete', table=table, ids=record_ids, **options)






class RecordBackupProxy:
    def __init__(self, request, scope):
        if type(scope) is not str or not scope:raise ValueError("record_backup_scope_required")
        self._request = request
        self._scope = scope

    def snapshot(self, principal, handle):
        return self._request('record_backup', {'scope': self._scope, 'action': 'snapshot', 'handle': handle})

    def validate(self, principal, handle):
        return self._request('record_backup', {'scope': self._scope, 'action': 'validate', 'handle': handle})

    def restore(self, principal, handle, expected_revision):
        return self._request('record_backup', {'scope': self._scope, 'action': 'restore', 'handle': handle,
                                        'expected_revision': expected_revision})


class ConfigSupplyProxy:
    """worker 侧 config_supply 代理：consumer 由宿主可信上下文绑定，worker 不自报。"""

    def __init__(self, request, config_id):
        self._request = request
        self._config_id = config_id

    def read(self, principal):
        return self._request('config_supply', {'config_id': self._config_id, 'action': 'read'})

    def replace(self, value, expected_revision, principal):
        return self._request('config_supply', {'config_id': self._config_id, 'action': 'replace',
                                               'value': value, 'expected_revision': expected_revision})

    def prepare_read(self, principal):
        return self._request('config_supply', {'config_id':self._config_id,'action':'prepare_read'})

    def prepare_replace(self, principal):
        return self._request('config_supply', {'config_id':self._config_id,'action':'prepare_replace'})

    def commit_replace(self, plan, principal):
        return self._request('config_supply', {'config_id':self._config_id,'action':'commit_replace','plan':plan})

    def execution_read(self, execution):
        return self._request('config_supply', {'config_id': self._config_id, 'action': 'execution_read'})


def config_supply_bootstrap(context):
    from .public_services import _ServiceReference
    service=context.services.get('config_supply')
    if type(service) is _ServiceReference:return service.bootstrap(context)
    return [str(key) for key in (service or {}).keys()]


def config_supply_call(context,payload,principal,request_state=None,budget=None):
    from .public_services import _ServiceReference
    service=context.services.get('config_supply')
    if type(service) is _ServiceReference:
        call=getattr(service,'config_supply_call',None)
        if not callable(call):raise HostError('public_service_unavailable')
        receipt=_ManagedWriteReceipt()
        try:return call(context,payload,principal,request_state,budget,_commit_receipt=receipt)
        except (HostError,RuntimeError) as error:
            if receipt.committed and str(error) in _MANAGED_WRITE_TERMINALS:return receipt.value
            raise
    return _config_supply_call_raw(context,payload,principal,request_state,budget)


def _config_supply_call_raw(context, payload, principal, request_state=None, budget=None):
    """Call the existing provider with only the parent's authenticated identity."""
    from .config_supply import ConfigSupplyError
    action = payload.get('action')
    fields = {'config_id', 'action'} | ({'value', 'expected_revision'} if action == 'replace' else {'plan'} if action == 'commit_replace' else set())
    if set(payload) != fields or action not in {'read', 'replace', 'execution_read','prepare_read','prepare_replace','commit_replace'}:
        raise HostError('invalid_config_supply_request')
    service = context.services.get('config_supply')
    if not isinstance(service, dict):
        raise HostError('public_service_unavailable')
    supply = service.get(payload['config_id'])
    if supply is None:
        raise HostError('config_supply_unavailable')
    try:
        if action in ('prepare_read','prepare_replace','commit_replace'):
            from .config_supply import SecretConfigSupply
            if type(supply) is not SecretConfigSupply:raise HostError('config_plan_unavailable')
            kwargs={'request_state':request_state,'source_plugin':context.plugin_id}
            if action=='commit_replace':return supply.commit_replace(payload['plan'],principal,budget=budget,**kwargs)
            return getattr(supply,action)(principal,**kwargs)
        if action == 'read':
            return supply.read(principal)
        if action == 'replace':
            return supply.replace(payload['value'], payload['expected_revision'], principal)
        execution = {'principal': principal, 'consumer_id': getattr(context, 'plugin_id', None)}
        return supply.execution_read(execution)
    except PermissionError:
        raise HostError('forbidden') from None
    except ConfigSupplyError as error:
        import re
        code = str(error)
        raise HostError(code if re.fullmatch(r'[a-z][a-z0-9_]{0,100}', code) else 'public_service_failed') from None


TASK_DIALOGUE_FIELDS = {
    'targets': {'action'},
    'complete': {'action', 'prompt'},
    'create': {'action', 'plugin_id', 'prompt', 'target_conversation', 'idempotency_key', 'confirmation_token', 'task_action'},
    'message_receipt': {'action', 'delivery_key', 'target_conversation'},
    'publish_message': {'action', 'content', 'metadata', 'delivery_key', 'target_conversation'},
    'publish': {'action', 'prompt', 'articles', 'guidance', 'delivery_id', 'target_conversation', 'delivery_key', 'notices'},
}


class TaskDialogueResult:
    """Host-only durable receipt from the trusted task provider."""
    def __init__(self, value):self.value=value


def task_dialogue_call(context, payload, principal, cancel, deadline):
    """Wait for the cancellation-aware existing provider; never abandon a write."""
    action = payload.get('action')
    if not isinstance(action, str) or action not in TASK_DIALOGUE_FIELDS or set(payload) != TASK_DIALOGUE_FIELDS[action]:
        raise HostError('invalid_service_payload')
    if action == 'create' and payload['plugin_id'] != context.plugin_id:
        raise PermissionError('untrusted_service_scope')
    if cancel.is_set():raise HostError('request_cancelled')
    if time.monotonic() >= deadline:raise HostError('request_timeout')
    service = context.services.get('tasks')
    if getattr(service, 'supports_cancellation', False) is not True:
        raise HostError('cancelable_dependency_unavailable')
    values = {key: value for key, value in payload.items() if key != 'plugin_id'}
    try:
        value = plain_result(service.invoke(values, principal, plugin_id=context.plugin_id,
            cancel_event=cancel, deadline=deadline))
        # Only the host provider can establish these durable operation receipts.
        key = 'task_id' if action == 'create' else 'message_id' if action in ('publish', 'publish_message') else None
        if key and isinstance(value, dict) and isinstance(value.get(key), str) and value[key]:
            return TaskDialogueResult(value)
        return value
    except PermissionError:raise
    except TimeoutError:raise HostError('request_timeout') from None
    except RuntimeError as exc:
        raise HostError('request_cancelled' if str(exc) in ('request_cancelled', 'Cancelled') else 'task_service_failed') from None
    except (ValueError, KeyError, TypeError, OSError):
        raise HostError('invalid_task_request') from None
    except Exception:
        raise HostError('task_service_failed') from None


class TaskDialogueProxy:
    def __init__(self, request):self._request=request
    def targets(self, principal):
        return self._request('tasks', {'action':'targets'})
    def complete(self, principal, prompt):
        return self._request('tasks', {'action':'complete', 'prompt':prompt})
    def create(self, principal, plugin_id, prompt, target_conversation, idempotency_key, confirmation_token=None, *, action):
        return self._request('tasks', {'action':'create','plugin_id':plugin_id,'prompt':prompt,
            'target_conversation':target_conversation,'idempotency_key':idempotency_key,
            'confirmation_token':confirmation_token,'task_action':action})
    def message_receipt(self, principal, delivery_key, *, target_conversation=None):
        return self._request('tasks', {'action':'message_receipt', 'delivery_key':delivery_key, 'target_conversation':target_conversation})

    def publish_message(self, principal, content, metadata, delivery_key, *, target_conversation=None):
        return self._request('tasks', {'action':'publish_message', 'content':content,
            'metadata':metadata, 'delivery_key':delivery_key, 'target_conversation':target_conversation})

    def publish(self, principal, prompt, articles, guidance, delivery_id, *, target_conversation=None, cancel_event=None, delivery_key=None, notices=None):
        return self._request('tasks', {'action':'publish','prompt':prompt,'articles':articles,
            'guidance':guidance,'delivery_id':delivery_id,'target_conversation':target_conversation,
            'delivery_key':delivery_key,'notices':notices})


class FixedProcessesProxy:
    """No ensure(command) compatibility on the process wire."""
    def __init__(self,request):self._request=request
    def _call(self,payload):
        from .execution_scope import current_execution_cancel
        from .processes import ProcessError
        try:return self._request(payload,cancel_event=current_execution_cancel())
        except RemoteServiceError as error:
            allowed={'invalid_process_request','undeclared_process_spec','process_resource_unbound','process_resource_changed','process_not_ready','service_not_ready','process_start_failed','process_cleanup_pending'}
            raise ProcessError(str(error) if str(error) in allowed else 'process_start_failed') from None
    def ensure(self,spec_key):
        return self._call({'action':'ensure','spec_key':spec_key})
    def stop(self,spec_key,instance_ref):
        return self._call({'action':'stop','spec_key':spec_key,'instance_ref':instance_ref})

# Fixed methods of existing application providers. No worker-selected method lookup.
APPLICATION_SERVICE_NAMES=frozenset({'development_sources','navigation_catalog','file_share',
    'reading_questions',
    'resource_share','plugin_config','development_feedback','conversation_evidence','database','sql_gateway','plugin_settings','testing',
    DIRECTORY_VALIDATE_USER.descriptor.key})
_DATABASE_WRITES=frozenset({'connection_save','grant_save','grant_revoke','connection_delete','credential_migrate'})
_DATABASE_FIELDS={
    'connection_save':{'connection'},'grant_save':{'grant'},'grants':{'connection_id'},
    'connection_delete':{'connection_id'},'credential_migrate':{'connection_id'},
    'grant_revoke':{'connection_id','grantee_scope','grantee_id'},'audit':{'connection_id','limit','offset'}}

def application_service_mutates(name,payload):
    action=payload.get('action')
    return (name=='testing' and action!='health' or name=='plugin_settings' and action=='update_for_tenant'
        or name=='file_share' and action in ('share','copy','revoke')
        or name=='development_feedback' and action=='update'
        or name=='reading_questions' and action in ('consent','prepare')
        or name=='database' and action=='manage' and payload.get('operation') in _DATABASE_WRITES)

def _directory_source(context,source):
    if not isinstance(source,str) or not source.strip() or len(source)>200:raise HostError('invalid_service_payload')
    if source==context.plugin_id:return source
    client=context.manifest.metadata.get('client_access',{})
    if type(client) is not dict:raise HostError('invalid_service_payload')
    registration=client.get('registration_source');trusted=client.get('trusted_sources',[])
    if (not isinstance(registration,str) or not registration or type(trusted) is not list
            or any(not isinstance(item,str) or not item for item in trusted)
            or source!=registration or registration not in trusted):raise HostError('invalid_service_payload')
    return source


def _directory_validate_user(service, payload, principal):
    _keys(payload, DIRECTORY_VALIDATE_USER.request_fields)
    return service.validate_user(payload['account_id'], principal)


DIRECTORY_OPERATIONS = {DIRECTORY_VALIDATE_USER.action: _directory_validate_user}


def application_service_call(context,name,payload,principal,*,cancel_event=None,deadline=None):
    """Host binds identity; providers keep their original permission/transaction checks."""
    require_principal(principal)
    def check():
        if cancel_event is not None and cancel_event.is_set():raise HostError('request_cancelled')
        if deadline is not None and time.monotonic()>=deadline:raise HostError('request_timeout')
    check()
    if name not in APPLICATION_SERVICE_NAMES or type(payload) is not dict:raise HostError('unsupported_service_operation')
    service=context.services.get(name)
    if service is None:raise HostError('public_service_unavailable')
    action=payload.get('action')
    if name=='development_sources' and action in ('snapshot','rules'):
        _keys(payload,{'action'})
        result=service.snapshot(principal) if action=='snapshot' else service.rules(principal)
    elif name=='navigation_catalog' and action=='snapshot':
        _keys(payload,{'action'});result=service.snapshot(principal)
    elif name=='plugin_config' and action=='get':
        _keys(payload,{'action','plugin_id'})
        if payload['plugin_id']!=context.plugin_id:raise PermissionError('untrusted_service_scope')
        result=service(context.plugin_id,principal)
    elif name=='plugin_settings' and action=='update_for_tenant':
        _keys(payload,{'action','plugin_id','tenant_id','patch','expected_revision'});_scope(context,payload,principal)
        if type(payload['patch']) is not dict or type(payload['expected_revision']) is not int or payload['expected_revision']<0:
            raise HostError('invalid_service_payload')
        result=service.update_for_tenant(context.plugin_id,principal.tenant_id,payload['patch'],payload['expected_revision'])
    elif name==DIRECTORY_VALIDATE_USER.descriptor.key:
        if action=='list_users':
            _keys(payload,{'action','query','org_id','limit','offset'})
            if (not isinstance(payload['query'],str) or len(payload['query'])>200 or
                payload['org_id'] is not None and not isinstance(payload['org_id'],str) or
                type(payload['limit']) is not int or not 1<=payload['limit']<=100 or type(payload['offset']) is not int or payload['offset']<0):raise HostError('invalid_service_payload')
            result=service.list_users(principal,query=payload['query'],org_id=payload['org_id'],limit=payload['limit'],offset=payload['offset'])
        elif isinstance(action,str) and action in DIRECTORY_OPERATIONS:
            result=DIRECTORY_OPERATIONS[action](service,payload,principal)
        elif action=='validate_receiver_tenant':
            _keys(payload,{'action','tenant_id'});result=service.validate_receiver_tenant(payload['tenant_id'],principal)
        elif action=='list_clients':
            _keys(payload,{'action','plugin_id','limit'})
            source=_directory_source(context,payload['plugin_id'])
            if type(payload['limit']) is not int or not 1<=payload['limit']<=100:raise HostError('invalid_service_payload')
            result=service.list_clients(source,principal,limit=payload['limit'])
        elif action=='validate_receiver_assignment':
            _keys(payload,{'action','tenant_id','account_id','client_id','plugin_id'})
            source=_directory_source(context,payload['plugin_id'])
            if any(not isinstance(payload[key],str) or not payload[key].strip() or len(payload[key])>200 for key in ('tenant_id','account_id','client_id')):raise HostError('invalid_service_payload')
            result=service.validate_receiver_assignment(payload['tenant_id'],payload['account_id'],payload['client_id'],source,principal)
        else:raise HostError('unsupported_service_operation')
    elif name=='file_share':
        if action=='share':
            _keys(payload,{'action','file_id','recipient_ids'})
            if type(payload['recipient_ids']) is not list or len(payload['recipient_ids'])>100:raise HostError('invalid_service_payload')
            result=service.share(payload['file_id'],payload['recipient_ids'],principal)
        elif action in ('copy','revoke','can_access'):
            _keys(payload,{'action','file_id'})
            if action=='copy':result=service.copy(payload['file_id'],principal)
            elif action=='revoke':result=service.revoke(payload['file_id'],principal)
            else:result=service.can_access(payload['file_id'],principal)
        else:raise HostError('unsupported_service_operation')
    elif name=='resource_share' and action in ('describe','validate_grant'):
        if set(payload)-{'action','resource','recipient_id'}:raise HostError('invalid_service_payload')
        result=service.request(payload,principal,cancel_event=cancel_event,deadline=deadline)
    elif name=='development_feedback' and action in ('list','get','update'):
        _keys(payload,{'action','request'})
        if type(payload['request']) is not dict:raise HostError('invalid_service_payload')
        if action=='list':result=service.list(payload['request'],principal)
        elif action=='get':result=service.get(payload['request'],principal)
        else:result=service.update(payload['request'],principal)
    elif name=='reading_questions' and action in ('consent','prepare','read'):
        result = service.request(payload, principal, consumer=context.plugin_id)
    elif name=='conversation_evidence' and action=='capture':
        _keys(payload,{'action','request'})
        if type(payload['request']) is not dict:raise HostError('invalid_service_payload')
        result=service.capture(payload['request'],principal)
    elif name=='database' and action=='connections':
        _keys(payload,{'action','readable_only'})
        if type(payload['readable_only']) is not bool:raise HostError('invalid_service_payload')
        result=service.connections(principal,readable_only=payload['readable_only'])
    elif name=='database' and action=='manage':
        _keys(payload,{'action','operation','request'})
        operation=payload['operation'];request=payload['request']
        if operation not in _DATABASE_FIELDS or type(request) is not dict or set(request)-(_DATABASE_FIELDS[operation]|{'action'}):raise HostError('invalid_service_payload')
        result=service.manage(principal,operation,request)
    elif name=='testing':
        if action=='health':
            _keys(payload,{'action'});result=service.health()
        elif action=='run':
            _keys(payload,{'action','message','history','session','timeout_s'})
            if type(payload['session']) is not dict or type(payload['history']) is not list:raise HostError('invalid_service_payload')
            session=dict(payload['session']);timeout=_application_timeout(payload['timeout_s'],deadline)
            result={'result':service.run(principal,payload['message'],payload['history'],session=session,cancel_event=cancel_event,timeout_s=timeout),'session':session}
        elif action=='complete':
            _keys(payload,{'action','messages','timeout_s'})
            if type(payload['messages']) is not list:raise HostError('invalid_service_payload')
            result=service.complete(principal,payload['messages'],cancel_event=cancel_event,timeout_s=_application_timeout(payload['timeout_s'],deadline))
        elif action=='draft':
            _keys(payload,{'action','goal'});result=service.draft(principal,payload['goal'])
        elif action=='finish_session':
            _keys(payload,{'action','session'});result=service.finish_session(principal,payload['session'])
        else:raise HostError('unsupported_service_operation')
    elif name=='sql_gateway' and action in ('schema','execute'):
        if action=='schema':
            _keys(payload,{'action','connection_id'});value=service.schema(principal,payload['connection_id'])
        else:
            _keys(payload,{'action','connection_id','sql','purpose','export_mode','params','limit','timeout'})
            # The sole SQLGateway preserves its exact input/error and readonly policy.
            timeout=payload['timeout']
            if deadline is not None and type(timeout) in (int,float) and math.isfinite(timeout):timeout=min(timeout,max(0,deadline-time.monotonic()))
            value=service.execute(principal,payload['connection_id'],payload['sql'],purpose=payload['purpose'],export_mode=payload['export_mode'],
                params=payload['params'],limit=payload['limit'],timeout=timeout,cancelled=lambda:cancel_event is not None and cancel_event.is_set())
        result={'ok':value.ok,'rows':value.rows,'meta':value.meta,'audit_id':value.audit_id,'error_code':value.error_code,'masked':value.masked}
    else:raise HostError('unsupported_service_operation')
    # Writes retain their actual committed result even if cancellation races after commit.
    if name == 'testing' or not application_service_mutates(name,payload):check()
    return plain_result(result)

class DevelopmentSourcesProxy:
    def __init__(self,request):self.request=request
    def snapshot(self,principal):return self.request('development_sources',{'action':'snapshot'})
    def rules(self,principal):return self.request('development_sources',{'action':'rules'})
class NavigationCatalogProxy:
    def __init__(self,request):self.request=request
    def snapshot(self,principal):return self.request('navigation_catalog',{'action':'snapshot'})
class DirectoryProxy:
    def __init__(self,request):self.request=request
    def list_users(self,principal,query='',org_id=None,limit=100,offset=0):return self.request('directory',dict(action='list_users',query=query,org_id=org_id,limit=limit,offset=offset))
    def validate_user(self,account_id,principal):return self.request(DIRECTORY_VALIDATE_USER.descriptor.key,dict(action=DIRECTORY_VALIDATE_USER.action,account_id=account_id))
    def validate_receiver_tenant(self,tenant_id,principal):return self.request('directory',dict(action='validate_receiver_tenant',tenant_id=tenant_id))
    def list_clients(self,plugin_id,principal,limit=100):return self.request('directory',dict(action='list_clients',plugin_id=plugin_id,limit=limit))
    def validate_receiver_assignment(self,tenant_id,account_id,client_id,plugin_id,principal):return self.request('directory',dict(action='validate_receiver_assignment',tenant_id=tenant_id,account_id=account_id,client_id=client_id,plugin_id=plugin_id))
class FileShareProxy:
    def __init__(self,request):self.request=request
    def share(self,file_id,recipient_ids,principal):return self.request('file_share',dict(action='share',file_id=file_id,recipient_ids=recipient_ids))
    def copy(self,file_id,principal):return self.request('file_share',dict(action='copy',file_id=file_id))
    def revoke(self,file_id,principal):return self.request('file_share',dict(action='revoke',file_id=file_id))
    def can_access(self,file_id,principal):return self.request('file_share',dict(action='can_access',file_id=file_id))
class ResourceShareProxy:
    def __init__(self,request):self._request=request
    def request(self,payload,principal,*,cancel_event=None,deadline=None):return self._request('resource_share',payload,cancel_event=cancel_event)
class PluginConfigProxy:
    def __init__(self,request):self.request=request
    def __call__(self,plugin_id,principal):return self.request('plugin_config',dict(action='get',plugin_id=plugin_id))
class DevelopmentFeedbackProxy:
    def __init__(self,request):self.request=request
    def list(self,payload,principal):return self.request('development_feedback',dict(action='list',request=payload))
    def get(self,payload,principal):return self.request('development_feedback',dict(action='get',request=payload))
    def update(self,payload,principal):return self.request('development_feedback',dict(action='update',request=payload))
class ReadingQuestionsProxy:
    def __init__(self, request):
        self._request = request

    def request(self, payload, principal):
        return self._request('reading_questions', dict(payload))


class ConversationEvidenceProxy:
    def __init__(self,request):self.request=request
    def capture(self,payload,principal):return self.request('conversation_evidence',dict(action='capture',request=payload))
class DatabaseProxy:
    def __init__(self,request):self.request=request
    def connections(self,principal,*,readable_only=False):return self.request('database',dict(action='connections',readable_only=readable_only))
    def manage(self,principal,action,payload):return self.request('database',dict(action='manage',operation=action,request=payload))
class SQLGatewayProxy:
    def __init__(self,request):self.request=request
    def schema(self,principal,connection_id):
        from types import SimpleNamespace
        return SimpleNamespace(**self.request('sql_gateway',dict(action='schema',connection_id=connection_id)))
    def execute(self,principal,connection_id,sql,purpose,export_mode,*,params,limit,timeout,cancelled=None):
        from types import SimpleNamespace
        class Cancel:
            def is_set(self):return bool(cancelled and cancelled())
        return SimpleNamespace(**self.request('sql_gateway',dict(action='execute',connection_id=connection_id,sql=sql,purpose=purpose,
            export_mode=export_mode,params=params,limit=limit,timeout=timeout),cancel_event=Cancel() if cancelled else None))

APPLICATION_PROXY_FACTORIES={'development_sources':DevelopmentSourcesProxy,'navigation_catalog':NavigationCatalogProxy,
        'reading_questions':ReadingQuestionsProxy,
        DIRECTORY_VALIDATE_USER.descriptor.key:DirectoryProxy,'file_share':FileShareProxy,'resource_share':ResourceShareProxy,
        'plugin_config':PluginConfigProxy,'development_feedback':DevelopmentFeedbackProxy,
        'conversation_evidence':ConversationEvidenceProxy,'database':DatabaseProxy,'sql_gateway':SQLGatewayProxy}
def validate_directory_process_binding():
    """Inspect the very constructors and handlers used by the actual pipe."""
    contract = DIRECTORY_VALIDATE_USER
    factory = APPLICATION_PROXY_FACTORIES.get(contract.descriptor.key)
    if (contract.descriptor.key not in APPLICATION_SERVICE_NAMES
            or not callable(factory)
            or not callable(getattr(factory, 'validate_user', None))
            or not callable(DIRECTORY_OPERATIONS.get(contract.action))):
        raise ServiceContractError('service_transport_unsupported:' + contract.descriptor.interface)


def application_service_proxies(services,request):
    # Explicit trusted constructors; the request cannot select a Python method.
    if DIRECTORY_VALIDATE_USER.descriptor.key in services:
        validate_directory_process_binding()
    for name,factory in APPLICATION_PROXY_FACTORIES.items():
        if name in services:services[name]=factory(request)

class MemorySourceAccessProxy:
    def __init__(self,request):self.request=request
    def __call__(self,principal,source):
        if type(source) is not dict or set(source)!={'project_id'} or not isinstance(source['project_id'],str) or not 1<=len(source['project_id'])<=200:raise ValueError('invalid_memory_source')
        result=self.request('memory_source_access',{'source':source})
        if type(result) is not bool:raise ValueError('invalid_service_result')
        return result
class StorageBudgetProxy:
    def __init__(self,request):self._request=request
    def request(self,payload,principal,*,cancel_event=None):return self._request('storage_budget',payload,cancel_event=cancel_event)


def _application_timeout(value,deadline):
    if type(value) not in (int,float) or not math.isfinite(value) or value<=0:raise HostError('invalid_service_payload')
    return value if deadline is None else min(value,max(0,deadline-time.monotonic()))

class TestingProxy:
    def __init__(self,request):self.request=request
    def health(self):return self.request('testing',{'action':'health'})
    def run(self,principal,message,history,*,session,cancel_event=None,timeout_s):
        response=self.request('testing',dict(action='run',message=message,history=history,session=session,timeout_s=timeout_s),cancel_event=cancel_event)
        if type(response) is not dict or set(response)!={'result','session'} or type(response['session']) is not dict:raise ValueError('invalid_service_result')
        session.clear();session.update(response['session']);return response['result']
    def complete(self,principal,messages,*,cancel_event=None,timeout_s):return self.request('testing',dict(action='complete',messages=messages,timeout_s=timeout_s),cancel_event=cancel_event)
    def draft(self,principal,goal):return self.request('testing',dict(action='draft',goal=goal))
    def finish_session(self,principal,session):return self.request('testing',dict(action='finish_session',session=session))

class FileAccessProxy:
    """Read only bytes authorized afresh by the current parent request grant."""
    def __init__(self,request):self._request=request
    def request(self,payload,*,cancel_event=None):return self._request('file_access',payload,cancel_event=cancel_event)
    def authorize(self,payload,principal,*,cancel_event=None):
        return self.request(payload,cancel_event=cancel_event)
    def invoke(self,payload,principal,*,cancel_event=None):return self.request(payload,cancel_event=cancel_event)
    def read_bytes(self,path,principal,*,cancel_event=None):
        import base64
        offset=0;size=None;parts=[]
        while True:
            result=self.request({'action':'read','path':path,'offset':offset,'max_bytes':262144},cancel_event=cancel_event)
            if (type(result) is not dict or set(result)!={'content_base64','size','eof'} or type(result['size']) is not int
                or result['size']<0 or type(result['eof']) is not bool or not isinstance(result['content_base64'],str)
                or len(result['content_base64'])>349528):raise ValueError('invalid_service_result')
            try:part=base64.b64decode(result['content_base64'],validate=True)
            except (ValueError,TypeError):raise ValueError('invalid_service_result') from None
            if size is None:size=result['size']
            if size!=result['size'] or len(part)>262144 or offset+len(part)>size:raise ValueError('file_source_changed')
            parts.append(part);offset+=len(part)
            if result['eof']:
                if offset!=size:raise ValueError('file_source_changed')
                return b''.join(parts)
            if not part or offset>=size:raise ValueError('invalid_service_result')


def resource_context_call(context,payload,principal):
    """Project only the current formal public config, never caller-selected authority."""
    require_principal(principal)
    _keys(payload,('action','resource_id','operation'))
    if payload['action']!='resolve' or payload['operation']!='query':raise HostError('invalid_service_payload')
    rid=payload['resource_id']
    if rid is not None and (not isinstance(rid,str) or not 1<=len(rid)<=200):raise HostError('invalid_service_payload')
    service=context.services.get('resource_context')
    if service is None:raise HostError('public_service_unavailable')
    try:value=service.resolve(context.plugin_id,principal,resource_id=rid,operation='query')
    except PermissionError:return {'error':'forbidden'}
    except HostError as exc:
        if exc.args==('not_found',):return {'error':'not_found'}
        raise
    if not isinstance(value,dict) or not isinstance(value.get('config'),dict):raise HostError('invalid_service_result')
    schema=context.manifest.metadata.get('config_schema') or {}
    forbidden=('secret','password','credential','token','access_key','private_key')
    public={key:value['config'][key] for key in schema if key in value['config'] and not any(word in key.lower() for word in forbidden)}
    path=value['config'].get('db_path')
    from pathlib import Path
    if not isinstance(path,str) or not Path(path).is_absolute():raise HostError('invalid_service_result')
    public['db_path']=path
    if not isinstance(value.get('resource_id'),str) or type(value.get('formal_version_no')) is not int or value['formal_version_no']<1:raise HostError('invalid_service_result')
    # Config fields are declared public scalars; nested credentials are never projected.
    if any(not isinstance(v,(str,int,float,bool,type(None))) for v in public.values()):raise HostError('invalid_service_result')
    return {'resource_id':value['resource_id'],'formal_version_no':value['formal_version_no'],'config':public}


class ResourceContextProxy:
    def __init__(self,request,plugin_id):self.request=request;self.plugin_id=plugin_id
    def resolve(self,plugin_id,principal,*,resource_id=None,operation='query'):
        if plugin_id!=self.plugin_id:raise PermissionError('untrusted_service_scope')
        result=self.request('resource_context',{'action':'resolve','resource_id':resource_id,'operation':operation})
        if result=={'error':'not_found'}:raise HostError('not_found')
        if result=={'error':'forbidden'}:raise PermissionError('forbidden')
        if not isinstance(result,dict) or set(result)!={'resource_id','formal_version_no','config'}:raise HostError('invalid_service_result')
        return result


class BackupCipherProxy:
    def __init__(self, request): self.request=request
    def _crypt(self, mode, raw, binding):
        import base64,hashlib
        from .backup import BACKUP_RPC_CHUNK
        rpc=lambda payload:self.request('backup_cipher',payload)
        handle=rpc({'action':'begin','mode':mode,'binding':binding})['handle']
        try:
            for offset in range(0,len(raw),BACKUP_RPC_CHUNK):
                rpc({'action':'append_chunk','handle':handle,'offset':offset,
                     'content_base64':base64.b64encode(raw[offset:offset+BACKUP_RPC_CHUNK]).decode()})
            receipt=rpc({'action':'seal','handle':handle,'sha256':hashlib.sha256(raw).hexdigest()})
            result=bytearray(); offset=0
            while offset<receipt['size']:
                chunk=rpc({'action':'read_chunk','handle':handle,'offset':offset,'max_bytes':BACKUP_RPC_CHUNK})
                value=base64.b64decode(chunk['content_base64'],validate=True)
                if not value or chunk['next_offset']!=offset+len(value):raise ValueError('backup_transfer_invalid')
                result.extend(value);offset+=len(value)
            if len(result)!=receipt['size'] or hashlib.sha256(result).hexdigest()!=receipt['sha256']:
                raise ValueError('backup_digest_mismatch')
            return bytes(result)
        finally:
            try:rpc({'action':'release','handle':handle})
            except (ValueError,PermissionError,TimeoutError):pass
    def encrypt(self,raw,binding):return self._crypt('encrypt',raw,binding)
    def decrypt(self,raw,binding):return self._crypt('decrypt',raw,binding)


class BackupProviderProxy:
    provider_version='1'
    def __init__(self,request,target):self.request=request;self.target_id=target
    def _call(self,p,action,**payload):
        return self.request('backup_registry',dict(payload,action=action,provider_id=self.target_id,
            data_scope=getattr(p,'data_scope','account')))
    def describe(self,p):return self._call(p,'describe')
    def current_revision(self,p):return self._call(p,'revision')['revision']
    def restore_revision(self,p):return self._call(p,'revision',restore=True)['revision']
    def _read(self,handle,target,*,kind,name=None,size,sha,budget=None):
        import base64,hashlib
        from .backup import BACKUP_RPC_CHUNK
        offset=0;digest=hashlib.sha256()
        while offset<size:
            if budget:budget.check()
            chunk=self.request('backup_registry',{'action':'read_chunk','handle':handle,
                'kind':kind,'relative_name':name,'offset':offset,'max_bytes':BACKUP_RPC_CHUNK})
            raw=base64.b64decode(chunk['content_base64'],validate=True)
            if not raw or chunk['next_offset']!=offset+len(raw):raise ValueError('backup_transfer_invalid')
            target.write(raw);digest.update(raw);offset+=len(raw)
        if offset!=size or digest.hexdigest()!=sha:raise ValueError('backup_digest_mismatch')
    def _snapshot(self,p,destination,budget,protection=False):
        import io,json
        from pathlib import Path
        from .backup import _backup_relative
        import math,time
        limits={}
        if budget:
            budget.check()
            if math.isfinite(budget.max_bytes):limits['max_bytes']=budget.max_bytes
            limits['timeout_seconds']=max(.001,budget.deadline-time.monotonic())
        receipt=self._call(p,'open_snapshot',protection=protection,**limits);handle=receipt['handle']
        try:
            metadata=io.BytesIO();self._read(handle,metadata,kind='metadata',size=receipt['metadata_bytes'],sha=receipt['metadata_sha256'],budget=budget)
            document=json.loads(metadata.getvalue());root=Path(destination);root.mkdir(parents=True,exist_ok=True)
            if len(document['files'])!=receipt['file_count']:raise ValueError('backup_digest_mismatch')
            names=set()
            for row in document['files']:
                name=_backup_relative(row['name'])
                if name in names:raise ValueError('backup_digest_mismatch')
                names.add(name);path=root/name
                if path.exists() or path.is_symlink():raise ValueError('backup_destination_exists')
                path.parent.mkdir(parents=True,exist_ok=True)
                with path.open('xb') as target:self._read(handle,target,kind='file',name=name,size=row['size'],sha=row['sha256'],budget=budget)
            if set(document['result']['files'])!=names:raise ValueError('backup_digest_mismatch')
            return document['result']
        finally:
            try:self.request('backup_registry',{'action':'release','handle':handle})
            except (ValueError,PermissionError,TimeoutError):pass
    def snapshot_with_limits(self,p,destination,budget):return self._snapshot(p,destination,budget)
    def protection_snapshot_with_limits(self,p,destination,budget):return self._snapshot(p,destination,budget,True)
    def snapshot(self,p,destination):return self._snapshot(p,destination,None)
    def _restore(self,p,staged,manifest,expected=None,budget=None,commit=False):
        import base64,hashlib,json,io
        from pathlib import Path
        from .backup import BACKUP_RPC_CHUNK,_backup_relative
        root=Path(staged); files=[]
        # Original restore stage is provider-owned material, never a parent path.
        for path in sorted(root.rglob('*')):
            if path.is_symlink():raise ValueError('backup_original_outside_scope')
            if not path.is_file():continue
            name=_backup_relative(path.relative_to(root).as_posix());digest=hashlib.sha256()
            with path.open('rb') as stream:
                while raw:=stream.read(BACKUP_RPC_CHUNK):digest.update(raw)
            files.append({'name':name,'size':path.stat().st_size,'sha256':digest.hexdigest()})
        import math,time
        limits={}
        if budget:
            budget.check()
            if math.isfinite(budget.max_bytes):limits['max_bytes']=budget.max_bytes
            limits['timeout_seconds']=max(.001,budget.deadline-time.monotonic())
        control={key:manifest[key] for key in ('provider_version','scope') if key in manifest}
        handle=self._call(p,'open_restore',control=control,**limits)['handle']
        def send(stream,kind,name=None):
            offset=0;digest=hashlib.sha256()
            while raw:=stream.read(BACKUP_RPC_CHUNK):
                if budget:budget.check()
                self.request('backup_registry',{'action':'append_chunk','handle':handle,'kind':kind,
                    'relative_name':name,'offset':offset,'content_base64':base64.b64encode(raw).decode()})
                digest.update(raw);offset+=len(raw)
            return digest.hexdigest()
        try:
            for row in files:
                with (root/row['name']).open('rb') as stream:send(stream,'file',row['name'])
                self.request('backup_registry',{'action':'seal_file','handle':handle,'kind':'file',
                    'relative_name':row['name'],'size':row['size'],'sha256':row['sha256']})
            self.request('backup_registry',{'action':'seal','handle':handle})
            return self.request('backup_registry',{'action':'restore' if commit else 'validate','handle':handle,'expected_revision':expected})
        finally:
            try:self.request('backup_registry',{'action':'release','handle':handle})
            except (ValueError,PermissionError,TimeoutError):pass
    def validate_restore(self,p,staged,manifest):return self._restore(p,staged,manifest)
    def restore(self,p,staged,expected_revision,budget=None):return self._restore(p,staged,{},expected_revision,budget,True)


class BackupRegistryProxy:
    def __init__(self,request):self.request=request
    @property
    def providers(self):
        result={};offset=0
        while True:
            page=self.request('backup_registry',{'action':'list','offset':offset})
            result.update({key:BackupProviderProxy(self.request,key) for key in page['items']})
            offset=page['next_offset']
            if offset is None:return result
    def bind_executor(self,*args,**kwargs):raise PermissionError('backup_process_admission_required')


def authority_receipt_call(context,payload,principal,*,cancel_event=None,deadline=None):
    """Fixed central owner only; keys, arbitrary bytes and caller identity stay out."""
    from .public_services import require_service_declaration
    require_principal(principal)
    require_service_declaration(context.manifest.metadata,'authority_receipts')
    def check():
        if cancel_event is not None and cancel_event.is_set():raise HostError('request_cancelled')
        if deadline is not None and time.monotonic()>=deadline:raise HostError('request_timeout')
    check()
    if type(payload) is not dict:raise HostError('invalid_service_payload')
    action=payload.get('action')
    keys={'binding':{'action'},'bootstrap':{'action'},'public':{'action'},'rotate':{'action','key_id'},'sign':{'action','payload'}}
    if action=='resolve_subject':
        if set(payload)-{'action','subject','allow_login'} or set(payload.get('subject',{}))!={'tenant_id','account_id','client_id','conversation'} or any(type(v) is not str or len(v)>500 for v in payload['subject'].values()) or ('allow_login' in payload and type(payload['allow_login']) is not bool):raise HostError('invalid_service_payload')
    elif action not in keys or set(payload)!=keys[action]:raise HostError('unsupported_service_operation')
    if len(json.dumps(payload,ensure_ascii=False,allow_nan=False).encode())>131072:raise HostError('invalid_service_payload')
    service=context.services.get('authority_receipts')
    if service is None:raise HostError('public_service_unavailable')
    if context.plugin_id!=service.owner_plugin_id:raise PermissionError('authority_owner_required')
    value=plain_result(service.request(payload,principal,plugin_id=context.plugin_id))
    check();return value

class AuthorityReceiptProxy:
    def __init__(self,request):self._request=request
    def request(self,payload,principal=None):return self._request('authority_receipts',payload)
