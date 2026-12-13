"""APP OpenID Connect authorization-code issuer for registered first-party sites."""
import base64
from dataclasses import dataclass
import hashlib
import hmac
import ipaddress
import json
from pathlib import Path
import re
import secrets
import stat
import time
from urllib import error as http_error
from urllib import request as http_request
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.exceptions import InvalidSignature

from .federation_store import FederationError, FederationStore, digest


def encoded(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _uint(number):
    return encoded(number.to_bytes((number.bit_length()+7)//8, "big"))


def trusted_url(value):
    if not isinstance(value, str) or value.strip() != value or any(ord(c) < 33 for c in value) or "\\" in value:
        raise ValueError("invalid_web_url")
    u = urlsplit(value)
    if not u.hostname or u.username or u.password or u.fragment:
        raise ValueError("invalid_web_url")
    if u.scheme != "https":
        try:
            loopback = u.hostname == "localhost" or ipaddress.ip_address(u.hostname).is_loopback
        except ValueError:
            loopback = False
        if u.scheme != "http" or not loopback:
            raise ValueError("https_required")
    return value


@dataclass(frozen=True)
class Client:
    id: str
    entry_url: str
    redirect_uris: tuple
    logout_uris: tuple
    secret: str
    roles: tuple
    delegates: tuple
    label: str = ""
    subject_email: bool = False
    anonymous: bool = False
    logout_callback: str | None = None


@dataclass(frozen=True)
class LocalTrial:
    operator_id: str
    account_id: str
    tenant_id: str
    client_id: str
    local_subject: str
    plugin_id: str
    expires_at: int
    settings_revision: int | None = None

    @classmethod
    def from_config(cls, issuer, registration):
        if issuer != "http://127.0.0.1:8000" or not isinstance(registration, dict):
            return None
        try:
            trial = cls(**registration)
        except TypeError:
            return None
        targets = (trial.operator_id, trial.account_id, trial.tenant_id, trial.client_id,
                   trial.local_subject, trial.plugin_id)
        if not all(isinstance(value, str) and value and value == value.strip() for value in targets):
            return None
        if type(trial.expires_at) is not int or (
            trial.settings_revision is not None
            and (type(trial.settings_revision) is not int or trial.settings_revision < 1)
        ):
            return None
        return trial

    def permits(self, actor):
        return (
            self.expires_at > time.time()
            and actor["account_id"] == self.operator_id
            and "platform:admin" in actor["permissions"]
            and not actor.get("_client_access")
        )


def _private(path):
    path = Path(path)
    if not stat.S_ISREG(path.stat().st_mode) or path.stat().st_mode & 0o077:
        raise ValueError("private_file_required")
    return path.read_bytes()


def load_provider(config_path, tenant_store, account_context):
    config_path = Path(config_path)
    config = json.loads(_private(config_path))
    issuer = trusted_url(config["issuer"]).rstrip("/")
    if urlsplit(issuer).path or urlsplit(issuer).query:
        raise ValueError("issuer_must_be_origin")
    key = serialization.load_pem_private_key(_private(config_path.parent/config["private_key_file"]), password=None)
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise ValueError("rsa_key_required")
    clients = []
    for c in config["clients"]:
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,63}", c["client_id"]):
            raise ValueError("invalid_client_registration")
        if any(other.id == c["client_id"] for other in clients):
            raise ValueError("duplicate_client")
        secret = _private(config_path.parent/c["secret_file"]).decode().strip()
        if not secret.isascii() or len(secret)<32:
            raise ValueError("invalid_client_secret")
        redirects = tuple(trusted_url(url) for url in c["redirect_uris"])
        if not redirects or any(set(dict(parse_qsl(urlsplit(u).query))) & {"code","state","error"} for u in redirects):
            raise ValueError("invalid_redirect_registration")
        roles, delegates = c.get("roles", []), c.get("delegate_account_ids", [])
        if not all(isinstance(v, list) and all(isinstance(s, str) and s for s in v) for v in (roles, delegates)):
            raise ValueError("invalid_delegation")
        clients.append(Client(c["client_id"], trusted_url(c["entry_url"]), redirects,
                              tuple(trusted_url(x) for x in c.get("post_logout_redirect_uris", [])),
                              secret, tuple(roles), tuple(delegates), str(c.get("label") or c["client_id"]),
                              c.get("verified_subject_email") is True, c.get("anonymous") is True,
                              trusted_url(c["backchannel_logout_uri"]) if c.get("backchannel_logout_uri") else None))
    local_trial = LocalTrial.from_config(issuer, config.get("local_trial"))
    return Provider(issuer, clients, key, FederationStore(tenant_store.db_path), account_context,
                    local_trial=local_trial)


def response_url(uri, **params):
    u = urlsplit(uri)
    query = urlencode([*parse_qsl(u.query, keep_blank_values=True), *params.items()])
    return urlunsplit((u.scheme, u.netloc, u.path, query, ""))


class Provider:
    def __init__(self, issuer, clients, key, store, account_context, *, local_trial=None):
        self.issuer, self.key, self.store, self.account_context = issuer, key, store, account_context
        self.clients = {c.id: c for c in clients}
        self.local_trial = local_trial
        pub = key.public_key().public_numbers()
        bare = {"e": _uint(pub.e), "kty": "RSA", "n": _uint(pub.n)}
        self.kid = encoded(hashlib.sha256(json.dumps(bare, separators=(",",":"), sort_keys=True).encode()).digest())
        self.public_key = {**bare, "kid": self.kid, "alg": "RS256", "use": "sig"}

    def discovery(self):
        return dict(issuer=self.issuer, authorization_endpoint=self.issuer+"/oidc/authorize",
                    token_endpoint=self.issuer+"/oidc/token", userinfo_endpoint=self.issuer+"/oidc/userinfo",
                    end_session_endpoint=self.issuer+"/oidc/logout", jwks_uri=self.issuer+"/oidc/jwks",
                    response_types_supported=["code"], grant_types_supported=["authorization_code"],
                    subject_types_supported=["public"], id_token_signing_alg_values_supported=["RS256"],
                    scopes_supported=["openid","profile","email"], code_challenge_methods_supported=["S256"],
                    backchannel_logout_supported=True, backchannel_logout_session_supported=True,
                    token_endpoint_auth_methods_supported=["client_secret_basic", "client_secret_post"])

    def client(self, identifier):
        client = self.clients.get(identifier)
        if client is None:
            raise FederationError("invalid_client", 401)
        return client

    def begin(self, params):
        client = self.client(params.get("client_id"))
        redirect = params.get("redirect_uri")
        scopes = params.get("scope","").split()
        if redirect not in client.redirect_uris or params.get("response_type") != "code":
            raise FederationError("invalid_request")
        if "openid" not in scopes or set(scopes)-{"openid","profile","email"}:
            raise FederationError("invalid_scope")
        if (params.get("code_challenge_method") != "S256" or
                not re.fullmatch(r"[A-Za-z0-9_-]{43}",params.get("code_challenge",""))):
            raise FederationError("invalid_request")
        if not all(0 < len(params.get(k,"")) <= 1024 for k in ("nonce","state")):
            raise FederationError("invalid_request")
        if params.get("response_mode","query") != "query" or params.get("request") or params.get("request_uri"):
            raise FederationError("unsupported_request")
        if params.get("prompt") not in (None,""):
            raise FederationError("unsupported_prompt")
        browser = secrets.token_urlsafe(32)
        record = dict(client=client.id, redirect=redirect, scope=" ".join(scopes), nonce=params["nonce"],
                      state=params["state"], challenge=params["code_challenge"], browser=digest(browser))
        with self.store.transaction() as db:
            return self.store.put(db, "request", record, 480), browser

    def live(self, db, session, client_id):
        account = self.account_context(session["account_id"])
        if not account:
            raise FederationError("login_required", 401)
        binding = self.store.binding(db, client_id, session["account_id"])
        if not binding or not binding["local_subject"] or binding["tenant"] != account["tenant_id"]:
            raise FederationError("access_denied", 403)
        return account, binding

    def finish(self, ticket, browser, app_token, *, cancel=False):
        with self.store.transaction() as db:
            r = self.store.ticket(db, ticket, "request", consume=True)
            if not hmac.compare_digest(r["browser"], digest(browser)):
                raise FederationError("invalid_request")
            client = self.client(r["client"])
            if r["redirect"] not in client.redirect_uris:
                raise FederationError("invalid_request")
            if cancel:
                return response_url(r["redirect"], error="access_denied", state=r["state"])
            session = self.store.session(db, token=app_token)
            _, binding = self.live(db, session, client.id)
            data = {**r, "sid": session["federated_sid"], "revision": binding["revision"]}
            code = self.store.put(db, "code", data, 75)
            return response_url(r["redirect"], code=code, state=r["state"])

    def claims(self, db, data, client):
        session = self.store.session(db, sid=data["sid"])
        account, binding = self.live(db, session, client.id)
        if binding["revision"] != data["revision"]:
            raise FederationError("authorization_changed", 401)
        claims = {"sub": session["account_id"], "sid": data.get("site_sid", data["sid"]), "ds_tenant_id": binding["tenant"],
                  "ds_local_subject": binding["local_subject"], "ds_roles": sorted(set(binding["roles"]) & set(client.roles))}
        if "profile" in data["scope"].split():
            claims["name"] = account.get("name") or session["account_id"]
            claims["preferred_username"] = binding["local_subject"]
        if "email" in data["scope"].split() and client.subject_email:
            claims.update(email=binding["local_subject"], email_verified=True)
        return claims

    def sign(self, claims, *, token_type="JWT"):
        parts = [encoded(json.dumps(v, separators=(",",":"), ensure_ascii=False).encode())
                 for v in ({"typ":token_type,"alg":"RS256","kid":self.kid}, claims)]
        signing_input = ".".join(parts).encode("ascii")
        return signing_input.decode()+"."+encoded(self.key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256()))

    def exchange(self, client, params):
        if params.get("grant_type") != "authorization_code":
            raise FederationError("unsupported_grant_type")
        verifier = params.get("code_verifier","")
        if not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier):
            raise FederationError("invalid_grant")
        with self.store.transaction() as db:
            data = self.store.ticket(db, params.get("code",""), "code", consume=True)
            if (data["client"] != client.id or params.get("redirect_uri") != data["redirect"] or
                    data["redirect"] not in client.redirect_uris or
                    not hmac.compare_digest(data["challenge"], encoded(hashlib.sha256(verifier.encode()).digest()))):
                raise FederationError("invalid_grant")
            claims = self.claims(db, data, client)
            site_sid = self.store.register_session(db, data["sid"], claims["sub"], client.id, data["revision"], client.logout_callback)
            claims["sid"] = site_sid
            now = int(time.time())
            grant = {k:data[k] for k in ("client","scope","sid","revision")}
            access = self.store.put(db, "access", {**grant, "site_sid":site_sid}, 600)
            token = self.sign({**claims, "iss":self.issuer, "aud":client.id, "iat":now, "exp":now+300,
                               "nonce":data["nonce"], "at_hash":encoded(hashlib.sha256(access.encode()).digest()[:16])})
            return {"access_token":access, "token_type":"Bearer","expires_in":600,"scope":data["scope"],"id_token":token}

    def userinfo(self, access):
        with self.store.transaction(write=False) as db:
            data = self.store.ticket(db, access, "access")
            return self.claims(db, data, self.client(data["client"]))

    def session_identity(self, client, site_sid, subject):
        with self.store.transaction(write=False) as db:
            registration = db.execute("SELECT app_sid,revision FROM federation_relying_session "
                                      "WHERE site_sid=? AND client=? AND account=? AND revoked IS NULL",
                                      (site_sid, client.id, subject)).fetchone()
            if registration is None:
                return None
            try:
                session = self.store.session(db, sid=registration["app_sid"])
                _, binding = self.live(db, session, client.id)
            except FederationError:
                return None
            if binding["revision"] != registration["revision"]:
                return None
            return {"sub":subject, "sid":site_sid, "ds_tenant_id":binding["tenant"],
                    "ds_local_subject":binding["local_subject"],
                    "ds_roles":sorted(set(binding["roles"]) & set(client.roles))}

    def session_active(self, client, site_sid, subject):
        return self.session_identity(client, site_sid, subject) is not None

    def deliver_logouts(self, send=None):
        now = int(time.time())
        for row in self.store.claim_notices(now):
            client = self.clients.get(row["client"])
            delivered = False
            if client and client.logout_callback == row["notify_url"]:
                token = self.sign({"iss":self.issuer, "aud":client.id, "sid":row["site_sid"], "iat":now,
                                   "exp":now+120, "jti":row["event_id"],
                                   "events":{"http://schemas.openid.net/event/backchannel-logout":{}}}, token_type="logout+jwt")
                try:
                    (send or send_logout)(client.logout_callback, token)
                    delivered = True
                except (OSError, http_error.URLError):
                    pass
            self.store.acknowledge(row, int(time.time()), delivered)

    def begin_logout(self, params):
        client_id = params.get("client_id")
        sid = None
        if params.get("id_token_hint"):
            try:
                header, body, signature = params["id_token_hint"].split(".")
                def decode(v):
                    return base64.urlsafe_b64decode(v + "=" * (-len(v) % 4))
                if json.loads(decode(header)).get("alg") != "RS256":
                    raise ValueError()
                self.key.public_key().verify(decode(signature), (header+"."+body).encode("ascii"),
                                             padding.PKCS1v15(), hashes.SHA256())
                claims = json.loads(decode(body))
                if claims["iss"] != self.issuer or (client_id and client_id != claims["aud"]):
                    raise ValueError()
                client_id, sid = claims["aud"], claims["sid"]
            except (ValueError, KeyError, TypeError, UnicodeError, InvalidSignature):
                raise FederationError("invalid_logout_hint") from None
        target = params.get("post_logout_redirect_uri")
        if target and target not in self.client(client_id).logout_uris:
            raise FederationError("invalid_logout_redirect")
        state = params.get("state","")
        if len(state)>1024:
            raise FederationError("invalid_request")
        browser = secrets.token_urlsafe(32)
        with self.store.transaction() as db:
            if sid:
                audience_session = db.execute("SELECT app_sid FROM federation_relying_session WHERE client=? AND site_sid=?",
                                              (client_id, sid)).fetchone()
                # Pre-migration signed hints used the APP sid. A missing mapping
                # can only match that same unguessable id in finish_logout.
                if audience_session:
                    sid = audience_session["app_sid"]
            return self.store.put(db, "logout", {"sid":sid, "target":target, "state":state, "browser":digest(browser)}, 240), browser

    def finish_logout(self, ticket, browser, app_token, revoke):
        with self.store.transaction() as db:
            data = self.store.ticket(db, ticket, "logout")
            if not hmac.compare_digest(data["browser"], digest(browser)):
                raise FederationError("invalid_request")
            session = None
            try:
                session = self.store.session(db, token=app_token)
            except FederationError as exc:
                if exc.code != "login_required":
                    raise
                if data["sid"] and db.execute("SELECT 1 FROM session WHERE federated_sid=? "
                                              "AND julianday(expires_at)>julianday('now')", (data["sid"],)).fetchone():
                    raise
            if session and data["sid"] and session["federated_sid"] != data["sid"]:
                raise FederationError("different_session", 409)
        if session:
            revoke(app_token)
        with self.store.transaction() as db:
            db.execute("DELETE FROM federation_ticket WHERE hash=? AND kind='logout'", (digest(ticket),))
        target = data["target"] or self.issuer+"/"
        return response_url(target,state=data["state"]) if data["state"] and data["target"] else target


class _NoRedirect(http_request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send_logout(endpoint, token):
    request = http_request.Request(endpoint, data=urlencode({"logout_token":token}).encode(),
                                   headers={"Content-Type":"application/x-www-form-urlencoded"})
    opener = http_request.build_opener(http_request.ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=2) as response:
        if not 200 <= response.status < 300:
            raise OSError("logout_not_acknowledged")
