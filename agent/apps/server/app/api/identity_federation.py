"""Browser-only identity federation. Device, task and connector principals keep their own APIs."""
import asyncio
import base64
from contextlib import asynccontextmanager, suppress
from functools import lru_cache
import hmac
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.error import HTTPError
from urllib.parse import unquote_plus, urlsplit
from urllib.request import Request as SiteRequest, build_opener, HTTPRedirectHandler, ProxyHandler

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from ..identity_federation import FederationError, load_provider, response_url


# The directory is an APP administration entry. Individual sites still check their own delegates.
_ADMIN_ENTRY = frozenset({
    "platform:admin", "tenant:admin", "tenant:manage", "account:manage", "account:manage_tenant",
    "group:manage", "group:manage_tenant", "org:manage", "audit:read",
})

PLATFORMS = (
    ("app", "Moss Agent", "对话、个人空间与日常工作"),
    ("plugin-market", "Moss Marketplace", "发现插件，查看版本与发布记录"),
    ("fde-platform", "Moss FDE", "跟进本人提交或参与的任务"),
    ("data-products", "数据资产平台", "查找数据产品与获准使用的数据"),
)
PRIVATE = {"Cache-Control":"no-store","Pragma":"no-cache","Referrer-Policy":"no-referrer"}


class FlowRequest(BaseModel):
    ticket: str = Field(min_length=32, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")
    cancel: bool = False


class BindingRequest(BaseModel):
    local_subject: str | None = Field(default=None, max_length=240)
    roles: list[str] = Field(default_factory=list, max_length=60)
    expected_revision: int = Field(ge=0)


class RestoreTrialSettings(BaseModel):
    expected_revision: int = Field(strict=True, gt=0)


class RobotContribution(BaseModel):
    bot: str = Field(min_length=1, max_length=180)
    action: str = Field(pattern='^(preview|submit|status)$')
    request_id: str = Field(pattern=r'^[A-Za-z0-9_.:-]{8,72}$')
    profile_digest: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')


def _role_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()


class _NoSiteRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _market_origin(client):
    target = urlsplit(client.entry_url)
    return f'{target.scheme}://{target.netloc}'


def _market_call(target, *, data=None, headers=None):
    request = SiteRequest(target, data=data, headers=headers or {})
    try:
        with build_opener(ProxyHandler({}), _NoSiteRedirect()).open(request, timeout=6) as response:
            raw = response.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                raise FederationError('market_role_response_too_large', 502)
            return raw, response.headers
    except HTTPError as error:
        status = error.code
        error.close()
        if status in {400, 401, 403, 404, 409, 410}:
            raise FederationError('market_role_unavailable' if data is None else 'market_role_submission_rejected', status)
        raise FederationError('market_role_service_unavailable', 502) from None
    except (OSError, ValueError):
        raise FederationError('market_role_service_unavailable', 502) from None


def _token(request):
    scheme, _, value = request.headers.get("authorization","").partition(" ")
    return value if scheme.lower()=="bearer" and 0 < len(value) < 2048 else ""


def _params(pairs):
    result = {}
    for k, v in pairs:
        if k in result or not isinstance(v, str) or len(v)>8192:
            raise FederationError("invalid_request")
        result[k] = v
    return result


def _cookie(ticket):
    return "dsh_oidc_"+ticket


def _result(data):
    return JSONResponse(data, headers=PRIVATE)


def federation_error(request, error):
    headers = dict(PRIVATE)
    if error.status == 401:
        headers["WWW-Authenticate"] = "Basic" if error.code == "invalid_client" else "Bearer"
    return JSONResponse({"error":error.code},status_code=error.status,headers=headers)


def create_router(get_store, get_account, resolve_account, revoke_session, *, configuration_path=None,
                  get_plugin_settings_service=None, application=None):
    @lru_cache(maxsize=2)
    def configured(path, config_stamp, db_path):
        return load_provider(path, get_store(), resolve_account)

    def provider(optional=False):
        path = configuration_path or os.environ.get("DSH_FEDERATION_CONFIG")
        if not path:
            path = Path(get_store().db_path).parent/"identity"/"federation.json"
            if not path.exists() and optional:
                return None
        try:
            p = Path(path).resolve(strict=True)
            return configured(str(p),p.stat().st_mtime_ns,str(get_store().db_path))
        except (OSError, KeyError, TypeError, ValueError, sqlite3.Error):
            raise FederationError("identity_service_unconfigured",503) from None

    def customer_proof(origin, scope, **claims):
        op = provider(optional=True)
        if op is None:
            return None
        try:
            client = op.client('plugin-market')
        except FederationError:
            return None
        if _market_origin(client) != origin:
            return None
        value = _role_json(dict(issuer=op.issuer, scope=scope, expires_at=int(time.time()) + 45, **claims))
        signature = hmac.new(client.secret.encode(), b'app-market-customer-v1\0' + value, hashlib.sha256).hexdigest()
        return base64.urlsafe_b64encode(value).decode().rstrip('=') + '.' + signature

    if application is not None:
        application.state.market_customer_proof = customer_proof

    async def notify_sites():
        def dispatch():
            op = provider(optional=True)
            if op:
                op.deliver_logouts()
        while True:
            try:
                await asyncio.to_thread(dispatch)
            except (FederationError, OSError, sqlite3.Error):
                # No callback is lost: eligibility and acknowledgement are durable.
                pass
            await asyncio.sleep(1)

    @asynccontextmanager
    async def lifespan(app):
        worker = asyncio.create_task(notify_sites())
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker

    router = APIRouter(lifespan=lifespan)

    @router.get('/api/v1/identity/market-roles/{item}/{release}')
    async def market_role(item: str, release: int, sha256: str, actor=Depends(get_account)):
        if (actor.get('_client_access') or release < 1 or not re.fullmatch(r'[a-z0-9_.-]{2,100}', item)
                or not re.fullmatch(r'[a-f0-9]{64}', sha256)):
            raise FederationError('market_role_unavailable', 404)
        client = provider().client('plugin-market')
        target = f'{_market_origin(client)}/api/v1/versions/{release}/download'
        raw, headers = await asyncio.to_thread(_market_call, target)
        if (headers.get_content_type() != 'application/json' or headers.get('X-Artifact-SHA256') != sha256
                or not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), sha256)):
            raise FederationError('market_role_artifact_mismatch', 409)
        try:
            pack = json.loads(raw)
            if (pack['schema'] != 'dsh-robot-configuration' or pack['schema_version'] != 1
                    or pack['source']['item_id'] != item):
                raise ValueError
            role = pack['configuration']
            fields = {key: role[key] for key in ('name','identity','responsibility','instructions','avatar','skills')}
            if (not isinstance(fields['skills'], list) or len(fields['skills']) > 40
                    or any(not isinstance(fields[k], str) for k in fields if k != 'skills')
                    or not all(isinstance(s, dict) and isinstance(s.get('id'), str) for s in fields['skills'])):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise FederationError('market_role_artifact_mismatch', 409) from None
        return _result({'source': {'item': item, 'version': pack['source']['version'], 'release': release,
                                    'sha256': sha256}, 'configuration': fields})

    @router.get('/api/v1/identity/market-audience/{scope}')
    def market_audience(scope: str, request: Request, actor=Depends(get_account)):
        if actor.get('_client_access') or not _token(request):
            raise FederationError('access_denied', 403)
        op = provider()
        origin = _market_origin(op.client('plugin-market'))
        if scope == 'browse':
            return _result({'proof': customer_proof(origin, scope, tenant=actor['tenant_id'])})
        if scope != 'directory' or 'tenant:manage' not in (actor.get('permissions') or ()):
            raise FederationError('access_denied', 403)
        from uuid import UUID

        def customer(row):
            try:
                return str(UUID(row['id'])) == row['id'] and row['status'] == 'active'
            except ValueError:
                return False

        customers = [{key: row[key] for key in ('id', 'name', 'code')}
                     for row in get_store().tenant_directory(None) if customer(row)]
        if len(customers) > 200:
            raise FederationError('market_customer_directory_limit', 503)
        proof = customer_proof(origin, scope, customers=[row['id'] for row in customers])
        return _result({'customers': customers, 'proof': proof})

    @router.post('/api/v1/identity/market-roles/contributions')
    async def market_role_contribution(request: Request, payload: RobotContribution, actor=Depends(get_account)):
        token = _token(request)
        if not token or actor.get('_client_access'):
            raise FederationError('access_denied', 403)
        op = provider()
        client = op.client('plugin-market')

        def live_binding():
            with op.store.transaction(write=False) as db:
                session = op.store.session(db, token=token)
                account, binding = op.live(db, session, client.id)
                if account['tenant_id'] != actor['tenant_id']:
                    raise FederationError('access_denied', 403)
                return session['account_id'], account['tenant_id'], binding['local_subject'], binding['revision']

        identity = live_binding()
        gateway = getattr(request.app.state, 'workspace_gateway', None)
        if gateway is None:
            raise FederationError('robot_workspace_unavailable', 503)
        try:
            profile = await gateway.read_market_role(token, identity[:2], payload.bot)
        except ValueError as error:
            status = getattr(error, 'status', 503)
            raise FederationError('robot_not_found' if status == 404 else 'robot_workspace_unavailable', status) from None
        profile_digest = hashlib.sha256(_role_json(profile)).hexdigest()
        if payload.action == 'preview':
            return _result({'profile': profile, 'profile_digest': profile_digest, 'license': 'AGPL-3.0-or-later'})
        if payload.action == 'submit' and payload.profile_digest != profile_digest:
            raise FederationError('robot_profile_changed', 409)
        if live_binding() != identity:
            raise FederationError('access_denied', 403)
        account, tenant, subject, _ = identity
        signed = dict(issuer=op.issuer, account=account, tenant=tenant, subject=subject,
                      action=payload.action, bot=payload.bot, request_id=payload.request_id,
                      issued_at=int(time.time()))
        if payload.action == 'submit':
            signed['profile'] = profile
        raw = _role_json(signed)
        signature = hmac.new(client.secret.encode(), b'app-market-robot-v1\0' + raw, hashlib.sha256).hexdigest()
        result, _ = await asyncio.to_thread(
            _market_call, _market_origin(client) + '/api/v1/integration/robot-contributions',
            data=raw, headers={'Content-Type': 'application/json', 'X-App-Market-Signature': signature})
        value = json.loads(result)
        if not isinstance(value, dict) or value.get('ok') is not True:
            raise FederationError('market_role_service_unavailable', 502)
        return _result(value['result'])

    def browser_start(request, logout=False):
        op = provider()
        params = _params(request.query_params.multi_items())
        ticket, browser = op.begin_logout(params) if logout else op.begin(params)
        target = response_url(op.issuer+"/", **{"sso_logout" if logout else "sso_request":ticket})
        response = RedirectResponse(target,status_code=303,headers=PRIVATE)
        response.set_cookie(_cookie(ticket), browser, max_age=480, path="/api/v1/identity",
                            secure=op.issuer.startswith("https://"), httponly=True, samesite="lax")
        return response

    @router.get("/.well-known/openid-configuration")
    def discover():
        return _result(provider().discovery())

    @router.get("/oidc/jwks")
    def keys():
        return {"keys":[provider().public_key]}

    @router.get("/oidc/authorize")
    def authorize(request: Request):
        return browser_start(request)

    @router.get("/oidc/logout")
    def logout(request: Request):
        return browser_start(request, logout=True)

    @router.post("/api/v1/identity/continue")
    def complete(payload: FlowRequest, request: Request):
        op = provider()
        target = op.finish(payload.ticket, request.cookies.get(_cookie(payload.ticket),""),
                           _token(request),cancel=payload.cancel)
        response = _result({"redirect_uri":target})
        response.delete_cookie(_cookie(payload.ticket),path="/api/v1/identity")
        return response

    @router.post("/api/v1/identity/end")
    def end(payload: FlowRequest, request: Request):
        target = provider().finish_logout(payload.ticket, request.cookies.get(_cookie(payload.ticket),""),
                                          _token(request), revoke_session)
        response = _result({"redirect_uri":target})
        response.delete_cookie(_cookie(payload.ticket),path="/api/v1/identity")
        return response

    async def client_request(request, *, basic_only=False):
        if request.headers.get("content-type","").split(";")[0].strip() != "application/x-www-form-urlencoded":
            raise FederationError("invalid_request")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body)>16384:
                raise FederationError("invalid_request",413)
        from urllib.parse import parse_qsl
        try:
            form = _params(parse_qsl(body.decode("utf-8"),keep_blank_values=True, max_num_fields=18))
        except (ValueError, UnicodeError):
            raise FederationError("invalid_request") from None
        auth = request.headers.get("authorization")
        if auth:
            scheme, _, raw = auth.partition(" ")
            if scheme.lower()!="basic" or "client_secret" in form:
                raise FederationError("invalid_client",401)
            try:
                name, password = base64.b64decode(raw,validate=True).decode().split(":",1)
                name, password = unquote_plus(name), unquote_plus(password)
            except (ValueError, UnicodeError):
                raise FederationError("invalid_client",401) from None
            if form.get("client_id", name) != name:
                raise FederationError("invalid_client",401)
        else:
            if basic_only:
                raise FederationError("invalid_client",401)
            name, password = form.get("client_id"),form.get("client_secret","")
        op = provider()
        client = op.client(name)
        if not password or not hmac.compare_digest(password.encode(),client.secret.encode()):
            raise FederationError("invalid_client",401)
        return op, client, form

    @router.post("/oidc/token")
    async def exchange(request: Request):
        op, client, form = await client_request(request)
        return _result(op.exchange(client, form))

    @router.post("/oidc/session/status")
    async def session_status(request: Request):
        op, client, form = await client_request(request, basic_only=True)
        include = form.pop("include", None)
        if include not in (None, "identity"):
            raise FederationError("invalid_request")
        if set(form) != {"sid", "sub"} or any(not 0 < len(v) <= 256 for v in form.values()):
            raise FederationError("invalid_request")
        identity = await asyncio.to_thread(op.session_identity, client, form["sid"], form["sub"])
        result = {"active":identity is not None}
        if include and identity is not None:
            result["identity"] = identity
        return _result(result)

    @router.api_route("/oidc/userinfo",methods=["GET","POST"])
    def userinfo(request: Request):
        return _result(provider().userinfo(_token(request)))

    @router.get("/api/v1/me/platforms")
    def platforms(account=Depends(get_account)):
        if not _ADMIN_ENTRY.intersection(account["permissions"]):
            raise FederationError("access_denied", 403)
        op = provider(optional=True)
        store = get_store()
        tenant = store.get_tenant(account["tenant_id"]) or {}
        org = store.get_org(account["org_id"]) if account.get("org_id") else None
        result = []
        for identifier, label, description in PLATFORMS:
            client = op.clients.get(identifier) if op else None
            if identifier == "data-products" and client is None:
                continue
            binding = None
            if client:
                with op.store.transaction(write=False) as db:
                    binding = op.store.binding(db,identifier,account["account_id"])
                if binding and binding["tenant"] != account["tenant_id"]:
                    binding = None
            state = "current" if identifier=="app" else "unconfigured"
            if client:
                state = "bound" if binding and binding["local_subject"] else ("public" if client.anonymous else "unbound")
            result.append({"id":identifier,"label":label,"description":description,"state":state,
                           "url":client.entry_url if client and state in {"bound","public"} else None,
                           "roles":sorted(set(binding["roles"]) & set(client.roles)) if state=="bound" else []})
        manageable = [{"id":c.id,"label":c.label,"roles":c.roles}
                      for c in op.clients.values() if account["account_id"] in c.delegates] if op else []
        return _result({"platforms":result, "managed_clients":manageable,"tenant":tenant.get("name",""),
                        "org":org["name"] if org and org["tenant_id"] == account["tenant_id"] else None,
                        "member":account.get("name") or account.get("username")})

    @router.get("/api/v1/identity/clients/{client_id}/members")
    def members(client_id:str, q:str="", actor=Depends(get_account)):
        op = provider()
        if actor["account_id"] not in op.client(client_id).delegates:
            raise FederationError("access_denied",403)
        term = q.strip()
        if len(term)>120:
            raise FederationError("invalid_query")
        global_directory = bool(set(actor["permissions"]) & {"account:manage","platform:admin"})
        with op.store.transaction(write=False) as db:
            rows = db.execute("SELECT a.id,a.name,a.username,t.name AS tenant FROM account a JOIN tenant t "
                              "ON t.id=a.tenant_id WHERE (? OR a.tenant_id=?) AND "
                              "(instr(a.name,?)>0 OR instr(a.username,?)>0 OR a.id=?) "
                              "ORDER BY a.name,a.id LIMIT 21",
                              (global_directory,actor["tenant_id"],term,term,term)).fetchall()
        return _result({"members":[dict(r) for r in rows[:20]],"more":len(rows)>20})

    def managed(client_id, account_id, actor):
        op = provider()
        client = op.client(client_id)
        trial = op.local_trial
        if trial and (client_id, account_id) == (trial.client_id, trial.account_id) and trial.permits(actor):
            target = resolve_account(account_id)
            if not target or target["tenant_id"] != trial.tenant_id or _ADMIN_ENTRY.intersection(target["permissions"]):
                raise FederationError("access_denied", 403)
            return op, client, target, trial
        if actor["account_id"] not in client.delegates:
            raise FederationError("access_denied",403)
        target = get_store().get_account(account_id)
        if not target or (target["tenant_id"] != actor["tenant_id"] and "account:manage" not in actor["permissions"]
                          and "platform:admin" not in actor["permissions"]):
            raise FederationError("not_found",404)
        return op, client, target, None

    @router.get("/api/v1/identity/clients/{client_id}/accounts/{account_id}")
    def read_binding(client_id:str, account_id:str, actor=Depends(get_account)):
        op, client, target, trial = managed(client_id,account_id,actor)
        with op.store.transaction(write=False) as db:
            binding = op.store.binding(db,client.id,account_id)
            if trial:
                op.store.require_trial_binding(binding, trial.tenant_id, trial.local_subject)
        return _result({"name":target["name"],"account_id":account_id,"client":client.id,
                        "available_roles":[] if trial else client.roles,
                        "binding":binding or {"revision":0,"local_subject":None,"roles":[]}})

    @router.put("/api/v1/identity/clients/{client_id}/accounts/{account_id}")
    def update_binding(client_id:str, account_id:str, payload:BindingRequest, actor=Depends(get_account)):
        op,client,target,trial = managed(client_id,account_id,actor)
        subject = payload.local_subject
        if trial and (payload.roles or subject not in (None, trial.local_subject)):
            raise FederationError("access_denied", 403)
        if subject is not None and (not subject or subject.strip()!=subject or any(ord(c)<32 for c in subject)):
            raise FederationError("invalid_site_subject")
        if subject and client.subject_email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",subject):
            raise FederationError("verified_site_email_required")
        roles = sorted(set(payload.roles))
        if set(roles)-set(client.roles) or (not subject and roles):
            raise FederationError("role_not_delegated")
        return _result(op.store.set_binding(client.id, account_id, target["tenant_id"],subject,roles,
                                            actor["account_id"],payload.expected_revision,
                                            restricted_subject=trial.local_subject if trial else None))

    if get_plugin_settings_service is not None:
        @router.delete("/api/v1/plugins/{plugin_id}/settings")
        def restore_trial_settings(plugin_id: str, tenant_id: str, payload: RestoreTrialSettings,
                                   actor=Depends(get_account)):
            op = provider(optional=True)
            trial = op.local_trial if op else None
            if (not trial or not trial.permits(actor) or trial.settings_revision is None
                    or (tenant_id, plugin_id) != (trial.tenant_id, trial.plugin_id)):
                raise FederationError("access_denied", 403)
            service = get_plugin_settings_service()
            if (payload.expected_revision != trial.settings_revision
                    or not service.restore_unconfigured(plugin_id, tenant_id, payload.expected_revision)):
                raise FederationError("revision_conflict", 409)
            return _result({"ok": True})

    return router
