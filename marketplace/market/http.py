"""HTTP boundary: trusted Django sessions, CSRF and bounded JSON errors."""
import json
import hashlib
from ipaddress import ip_address
from urllib.parse import urlencode
from django.http import JsonResponse,HttpResponse,HttpResponseForbidden
from django.conf import settings
from django.views.decorators.http import require_GET
from django.shortcuts import redirect, render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.core.exceptions import RequestDataTooBig
from . import federation


class LanIngress:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        network = settings.MARKET_LAN_NETWORK
        if network is not None:
            try:
                peer = ip_address(request.META.get('REMOTE_ADDR', ''))
            except ValueError:
                return HttpResponseForbidden()
            if not peer.is_loopback and (peer not in network or request.get_host() not in settings.MARKET_LAN_APPS):
                return HttpResponseForbidden()
        return self.get_response(request)

class SecurityHeaders:
    def __init__(self,get_response):self.get_response=get_response
    def __call__(self,request):
        response=self.get_response(request)
        response['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'"
        frame_sources = getattr(response, 'market_status_frame_sources', '')
        if frame_sources:
            response['Content-Security-Policy'] += '; frame-src ' + frame_sources
        response.setdefault('Referrer-Policy','same-origin')
        if request.path_info.startswith('/api/v1/'):
            response['Cache-Control'] = 'no-store'
        return response

BACKSTAGE_ROLES = {
    'workspace': ('publishers',),
    'publish': ('publishers',),
    'edit': ('publishers',),
    'operations': ('reviewers',),
    'reviews': ('reviewers',),
    'review': ('reviewers',),
    'developers': ('publishers', 'reviewers'),
}


@ensure_csrf_cookie
def home(request):
    from .services import has_role

    page = request.path_info.strip('/').split('/', 1)[0]
    rp = federation.authenticate(request)
    if rp.enabled and page in {'login','register','forgot-password'}:
        return federation.start(request)
    roles = BACKSTAGE_ROLES.get(page)
    if roles and hasattr(request,'federation_error'):
        return federation.message(request.federation_error)
    if roles and not request.user.is_authenticated:
        response = redirect('/login?' + urlencode({'next': request.get_full_path()}))
    else:
        permitted = not roles or any(has_role(request.user, role) for role in roles)
        response = render(request, 'index.html', {
            'asset_base': '/assets/' + settings.MARKET_SOURCE_SHA256 + '/',
        }, status=200 if permitted else 403)
    response['Cache-Control'] = 'no-store'
    binding = federation.host_app_binding(request, rp)
    origins = dict.fromkeys(filter(None, [binding.get('host_app_origin'), *binding.get('host_app_aliases', [])]))
    response.market_status_frame_sources = ' '.join(origins)
    response['X-Market-Build'] = settings.MARKET_SOURCE_SHA256
    return response

@require_GET
def asset(request,revision,name):
    def unavailable(message,status):
        response=HttpResponse(message,status=status,content_type='text/plain; charset=utf-8')
        response['Cache-Control']='no-store'
        return response
    if revision!=settings.MARKET_SOURCE_SHA256:
        return unavailable('页面版本已更新，请重新打开市场。',410)
    key = 'market/static/' + name
    expected = settings.MARKET_SOURCE_MANIFEST.get(key)
    if name.endswith('.js'):
        content_type = 'text/javascript; charset=utf-8'
    elif name.endswith('.css'):
        content_type = 'text/css; charset=utf-8'
    elif name == 'moss-icon.png':
        content_type = 'image/png'
    elif name.startswith('product-screenshots/') and name.endswith('.webp'):
        content_type = 'image/webp'
    else:
        return unavailable('资源不存在。', 404)
    if not expected:
        return unavailable('资源不存在。', 404)
    data = (settings.ROOT / 'market/static' / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        return unavailable('页面资源正在更新，请稍后重新打开市场。', 503)
    response = HttpResponse(data, content_type=content_type)
    response['Cache-Control']='public, max-age=31536000, immutable'
    response['X-Market-Build']=revision
    return response

def api(request,route):
    from .api import dispatch
    from .validation import ValidationError
    from .services import MarketError
    rp = federation.authenticate(request)
    if hasattr(request,'federation_error'):
        public_read = request.method == 'GET' and (
            route in {'catalog','contract','vocabulary','session'} or route.startswith('items/')
            or route.startswith('versions/') and route.endswith('/download'))
        independent_auth = request.method == 'POST' and (route=='logout' or (route=='session' and not rp.enabled))
        if not public_read and not independent_auth:
            return JsonResponse({'ok':False,'error':{'code':'identity_provider_unavailable',
                                'message':'统一身份服务暂不可用，请稍后重试。'}},status=503)
    try:
        return dispatch(request,route.strip('/'))
    except MarketError as e:return JsonResponse({'ok':False,'error':{'code':e.code,'message':e.message,'fields':e.fields}},status=e.status)
    except ValidationError as e:return JsonResponse({'ok':False,'error':{'code':'validation','message':str(e),'fields':e.fields}},status=400)
    except (json.JSONDecodeError,UnicodeError,RequestDataTooBig):return JsonResponse({'ok':False,'error':{'code':'invalid_request','message':'请求格式错误或超过24MiB上限'}},status=400)
