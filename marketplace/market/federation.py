"""Map a verified, client-specific APP binding to the market's existing author ID."""
from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.models import AnonymousUser, User
from django.http import HttpResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_GET

from .dsh_auth.oidc import FederationError, RelyingParty


def client():
    return RelyingParty(settings.STATE, 'plugin-market')


def host_app_binding(request, rp):
    host = request.get_host()
    lan_app = settings.MARKET_LAN_APPS.get(host)
    if lan_app:
        return {'host_app_origin': lan_app}
    result = {}
    if rp.available:
        try:
            result['host_app_origin'] = rp.config()['issuer']
        except FederationError:
            pass  # An unavailable binding cannot authenticate a customer.
    return result


def message(error):
    detail = {400:'登录请求已失效，请重新从市场登录。',403:'当前账号尚未获准访问此市场。',
              503:'统一身份服务暂不可用，请稍后重试。'}[error.status]
    if error.code == 'new_market_adoptions_paused':
        detail = '市场暂缓接入新账号。尚未采用 APP 登录的成员可以继续使用原市场账号。'
    return HttpResponse(detail,
                        status=error.status, content_type='text/plain; charset=utf-8',
                        headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})


def local_user(claims):
    local = claims['ds_local_subject']
    if not local.isascii() or not local.isdecimal() or len(local) > 18 or str(int(local)) != local:
        return None
    actor = User.objects.filter(pk=int(local), is_active=True).first()
    if actor:
        actor.market_delegated_roles = set(claims['ds_roles'])
    return actor


def authenticate(request):
    rp = client()
    token = request.COOKIES.get(rp.session_cookie)
    try:
        if token and rp.available:
            request.user = AnonymousUser()
            claims = rp.current(token)
            if claims:
                request.user = local_user(claims) or AnonymousUser()
        elif request.user.is_authenticated and rp.requires_federation(str(request.user.pk)):
            logout(request)
    except FederationError as error:
        request.user = AnonymousUser()
        request.federation_error = error
    return rp


def cookie(response, name, value, rp, seconds):
    response.set_cookie(name, value, max_age=seconds, path='/', httponly=True, samesite='Lax',
                        secure=rp.config()['redirect_uri'].startswith('https:'))
    response['Cache-Control']='no-store'
    response['Referrer-Policy']='no-referrer'
    return response


@require_GET
def start(request):
    rp = client()
    if not rp.available:
        return HttpResponse(status=404)
    try:
        target, state = rp.start(request.GET.get('next','/'))
        return cookie(redirect(target), rp.flow_cookie, state, rp, 300)
    except FederationError as error:
        return message(error)


@require_GET
def callback(request):
    rp = client()
    if not rp.available:
        return HttpResponse(status=404)
    try:
        state = request.GET.get('state')
        browser_state = request.COOKIES.get(rp.flow_cookie)
        if 'error' in request.GET:
            if request.GET.getlist('error') != ['access_denied'] or 'code' in request.GET:
                raise FederationError(400, 'invalid_login_transaction')
            rp.cancel(state, browser_state)
            response = redirect('/')
            response['Cache-Control'] = 'no-store'
            response['Referrer-Policy'] = 'no-referrer'
            response.delete_cookie(rp.flow_cookie, path='/', samesite='Lax')
            return response
        token, claims, target = rp.finish(state, browser_state, request.GET.get('code'))
        try:
            actor = local_user(claims)
            if not actor:
                raise FederationError(403,'local_account_unavailable')
            subject = str(actor.pk)
            if not rp.requires_federation(subject):
                # This marker belongs to a sealed recovery program, outside the user data directory.
                if (settings.ROOT/'market'/'oidc-existing-only.json').exists():
                    raise FederationError(403,'new_market_adoptions_paused')
                rp.adopt_local(subject)
        except FederationError:
            rp.drop(token)
            raise
        rp.drop(request.COOKIES.get(rp.session_cookie))
        logout(request)
        response = cookie(redirect(target), rp.session_cookie, token, rp, 28800)
        response.delete_cookie(rp.flow_cookie, path='/', samesite='Lax')
        return response
    except FederationError as error:
        return message(error)
