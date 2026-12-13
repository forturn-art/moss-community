"""Web federation for the standalone FDE. Device and chat credentials stay on their own protocol."""
from contextvars import ContextVar
from html import escape
from urllib.parse import urlencode, urlsplit

from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from app.auth import ALL_PERMISSIONS, AuthProvider
from dsh_auth.oidc import FederationError, RelyingParty, internal_path


HANDLE = 'fde-browser-session'
HEADERS = {'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff'}
SCRIPT = """
(async () => {
  try {
    const handle = 'fde-browser-session';
    const result = await fetch('/auth/me', {headers:{Authorization:'Bearer '+handle},cache:'no-store'});
    if (!result.ok) throw Error();
    const account = await result.json();
    localStorage.setItem('dsh_account', JSON.stringify({...account,id:account.account_id}));
    localStorage.setItem('dsh_token', handle);
    location.replace(document.querySelector('main').dataset.next);
  } catch { document.querySelector('main').textContent='登录已失效，请重新从服务台登录。'; }
})();
"""


class BrowserIdentity(AuthProvider):
    def __init__(self, store, state):
        super().__init__(store)
        self.rp = RelyingParty(state,'fde-platform')
        self.browser = ContextVar('verified_fde_browser', default=None)
        self._personal_session = ContextVar('fde_personal_plugin_session', default=None)

    def issue_session(self, account_id, remember_days=7):
        if self.rp.requires_federation(account_id):
            raise HTTPException(403, '此账号已采用 APP 登录。')
        return super().issue_session(account_id, remember_days)

    def resolve_account(self, token):
        current = self.browser.get()
        if current and token == current[0]:
            account = super().resolve_account(token)
            return account if account and account['account_id'] == current[1]['ds_local_subject'] else None
        if self.rp.enabled:
            return None
        account = super().resolve_account(token)
        if account and self.rp.requires_federation(account['account_id']):
            return None
        return account

    def account_context(self, account_id):
        account = super().account_context(account_id)
        current = self.browser.get()
        if account and current and current[1]['ds_local_subject'] == account_id:
            if 'fde:admin' not in current[1]['ds_roles']:
                account['permissions'] = [k for k in account['permissions'] if k == 'task:manage']
        return account

    def personal_plugin_account(self, scoped_account):
        """Bind the existing personal login only for this hosted plugin request."""
        async def bound(request: Request, account=Depends(scoped_account)):
            if ('_client_access' in account or request.method != 'POST'
                    or not request.url.path.endswith('/invoke')):
                yield account
                return
            scheme, _, token = request.headers.get('authorization', '').partition(' ')
            if scheme.lower() != 'bearer' or not token:
                yield account
                return
            subject = (account['tenant_id'], account['account_id'])

            def current(principal):
                if token and subject == (principal.tenant_id, principal.account_id):
                    return self.resolve_account(token)
                return None

            handle = self._personal_session.set(current)
            try:
                yield account
            finally:
                # A callback with a copied context cannot outlive this request.
                token = None
                self._personal_session.reset(handle)
        return bound

    def personal_superadmin(self, principal):
        from dsh_plugin_runtime.call_source import get_call_source
        current = self._personal_session.get()
        if (current is None or principal.client_context is not None
                or not set(ALL_PERMISSIONS).issubset(principal.permissions)):
            return False
        source = get_call_source(principal)
        if source is None or source.kind != 'user' or source.conversation_ref:
            return False
        account = current(principal)
        if (not account or (account['tenant_id'],account['account_id']) != (principal.tenant_id,principal.account_id)
                or not set(ALL_PERMISSIONS).issubset(account['permissions'])):
            return False
        tenant = self.store.get_tenant(principal.tenant_id)
        return bool(tenant and tenant['code'] == 'standalone-fde' and tenant['status'] == 'active')


def mount_federation(app, identity, pages):
    rp = identity.rp

    def failure(error):
        messages = {400:'登录请求已失效，请重新从服务台登录。',401:'请登录服务台。',
                    403:'该身份尚未绑定或没有访问权限。',503:'统一身份服务暂不可用，请稍后重试。'}
        return JSONResponse({'detail':messages.get(error.status,'登录暂不可用。'),
                             'code':error.code},status_code=error.status,headers=HEADERS)

    def cookie(response, name, value, ttl):
        response.set_cookie(name,value,max_age=ttl,httponly=True,samesite='lax',path='/',
                            secure=rp.config()['redirect_uri'].startswith('https:'))
        return response

    def return_page(request):
        fallback = pages[0] if pages else '/workspace'
        next_page = internal_path(request.query_params.get('return_to'),fallback)
        return next_page if urlsplit(next_page).path in pages else fallback

    def login(request):
        target, state = rp.start(return_page(request),pages[0] if pages else '/workspace')
        return cookie(RedirectResponse(target,status_code=302,headers=HEADERS),rp.flow_cookie,state,300)

    @app.get('/oidc/login')
    def start(request: Request):
        if not rp.available:
            return Response(status_code=404)
        try:
            return login(request)
        except FederationError as error:
            return failure(error)

    @app.get('/oidc/callback')
    def callback(request: Request):
        if not rp.available:
            return Response(status_code=404)
        try:
            if 'error' in request.query_params:
                if request.query_params.getlist('error') != ['access_denied'] or 'code' in request.query_params:
                    raise FederationError(400,'invalid_login_transaction')
                if len(request.query_params.getlist('state')) != 1:
                    raise FederationError(400,'invalid_login_transaction')
                target = rp.cancel(request.query_params.get('state'),request.cookies.get(rp.flow_cookie))
                response = RedirectResponse('/oidc/cancelled?'+urlencode({'return_to':target}),status_code=303,headers=HEADERS)
                response.delete_cookie(rp.flow_cookie,path='/',samesite='lax')
                return response
            token, claims, target = rp.finish(request.query_params.get('state'),request.cookies.get(rp.flow_cookie),
                                              request.query_params.get('code'))
            user = identity.account_context(claims['ds_local_subject'])
            if not user or 'task:manage' not in user['permissions']:
                rp.drop(token)
                raise FederationError(403,'local_account_unavailable')
            rp.adopt_local(user['account_id'])
            previous = request.cookies.get(rp.session_cookie)
            if previous:
                identity.revoke_session(previous)
                rp.drop(previous)
            identity.store.create_session(user['account_id'],token,1)
            page = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>登录 · Moss FDE</title>'
                    '<main data-next="'+escape(target,quote=True)+'">正在返回服务台…</main>'
                    '<script src="/oidc/session.js"></script></html>')
            response = HTMLResponse(page,headers={**HEADERS,'Content-Security-Policy':
                "default-src 'none'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"})
            response.delete_cookie(rp.flow_cookie,path='/')
            return cookie(response,rp.session_cookie,token,28800)
        except FederationError as error:
            return failure(error)

    @app.get('/oidc/cancelled')
    def cancelled(request: Request):
        if not rp.available:
            return Response(status_code=404)
        query = urlencode({'return_to':return_page(request)})
        local = '' if rp.enabled else '<a class="legacy-login" href="/login?'+query+'">返回原 FDE 账号登录</a>'
        page = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" '
                'content="width=device-width,initial-scale=1"><title>登录已取消 · Moss FDE</title>'
                '<link rel="stylesheet" href="/login.css"><main class="page"><section class="cancel-card">'
                '<h1>登录已取消</h1><p>重新登录后，将返回刚才的服务台页面。</p>'
                '<a class="app-login" href="/oidc/login?'+query+'">重新使用 APP 登录</a>'+local+'</section></main></html>')
        return HTMLResponse(page,headers={**HEADERS,'Content-Security-Policy':
            "default-src 'none'; style-src 'self'; frame-ancestors 'self'; base-uri 'none'"})

    @app.get('/oidc/session.js')
    def session_script():
        return Response(SCRIPT,media_type='text/javascript',headers=HEADERS)

    @app.middleware('http')
    async def browser_requests(request, call_next):
        if not rp.available:
            return await call_next(request)
        path = request.url.path
        context = None
        try:
            if request.method == 'GET' and (path in ('/register','/forgot-password') or path == '/login' and rp.enabled):
                return await run_in_threadpool(login, request)
            federated_browser = request.headers.get('authorization','') == 'Bearer ' + HANDLE
            team_path = '/api/v1/platform-permissions/team-accounts'
            if ((rp.enabled or federated_browser) and (path == team_path or path.startswith(team_path+'/'))
                    or request.method == 'POST' and (path in ('/auth/register',team_path)
                                                     or path == '/auth/login' and rp.enabled)):
                return failure(FederationError(403,'central_login_required'))
            if not federated_browser:
                return await call_next(request)
            token = request.cookies.get(rp.session_cookie)
            if request.method not in ('GET','HEAD','OPTIONS'):
                callback_uri = urlsplit(rp.config()['redirect_uri'])
                if request.headers.get('origin') != callback_uri.scheme + '://' + callback_uri.netloc:
                    return failure(FederationError(403,'invalid_origin'))
            if path == '/auth/logout' and request.method == 'POST':
                if not token:
                    return failure(FederationError(401,'login_required'))
                identity.revoke_session(token)
                target = await run_in_threadpool(rp.logout, token)
                response = JSONResponse({'logout_url':target},headers=HEADERS)
                response.delete_cookie(rp.session_cookie,path='/')
                return response
            claims = await run_in_threadpool(rp.current,token)
            if not claims:
                return failure(FederationError(401,'login_required'))
            context = identity.browser.set((token,claims))
            # Existing native dependencies also use this local session to display and
            # revoke site sessions. The bearer stays inside this request's ASGI scope.
            request.scope['headers'] = [(k,v) for k,v in request.scope['headers'] if k.lower()!=b'authorization']
            request.scope['headers'].append((b'authorization',('Bearer '+token).encode()))
            return await call_next(request)
        except FederationError as error:
            return failure(error)
        finally:
            if context is not None:
                identity.browser.reset(context)
