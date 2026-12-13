"""Server-side OIDC client shared by DSH web applications.

The deployment adopts a client in its private state directory. OAuthLib handles
authorization-code/PKCE parameters and PyJWT verifies the issuer's RS256 JWS.
Only an opaque, site-specific session handle reaches the browser.
"""
from contextlib import contextmanager
from contextlib import closing
from base64 import urlsafe_b64encode
from hashlib import sha256
from hmac import compare_digest
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import time
from urllib.parse import unquote, urlencode, urlsplit


class FederationError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


def internal_path(value, fallback='/'):
    if not isinstance(value, str) or len(value) > 2000:
        return fallback
    decoded = unquote(value)
    if (not value.startswith('/') or decoded.startswith('//') or '\\' in decoded
            or any(ord(c) < 32 or ord(c) == 127 for c in decoded)):
        return fallback
    path = urlsplit(decoded).path.rstrip('/')
    if path in ('/login', '/register', '/logout') or path.startswith('/oidc/'):
        return fallback
    return value


def _url(value):
    if not isinstance(value, str):
        raise ValueError()
    parsed = urlsplit(value)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.scheme != 'https' and not (
                parsed.scheme == 'http' and parsed.hostname in {'localhost','127.0.0.1','::1'})):
        raise ValueError()
    return parsed


def _identity(claims):
    fields = ('sub', 'sid', 'ds_tenant_id', 'ds_local_subject')
    if not isinstance(claims, dict) or not all(isinstance(claims.get(k), str)
                                                and 0 < len(claims[k]) <= 512 for k in fields):
        raise FederationError(403, 'binding_required')
    roles = claims.get('ds_roles', [])
    if not isinstance(roles, list) or not all(isinstance(k, str) for k in roles):
        raise FederationError(403, 'binding_required')
    return {**{k:claims[k] for k in fields}, 'ds_roles':roles}


def _digest(value):
    return sha256(value.encode()).hexdigest()


def _private_file(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        mode = os.fstat(fd).st_mode
        if not stat.S_ISREG(mode) or mode & 0o077:
            raise FederationError(503, 'identity_store_unavailable')
    finally:
        os.close(fd)


class RelyingParty:
    def __init__(self, directory, client_id):
        self.directory = Path(directory)
        self.client_id = client_id
        self.database = self.directory / 'oidc-sessions.sqlite3'
        self.adoptions = self.directory / 'oidc-adoption.sqlite3'
        self.flow_cookie = 'dsh_' + client_id.replace('-', '_') + '_flow'
        self.session_cookie = 'dsh_' + client_id.replace('-', '_') + '_session'

    @property
    def enabled(self):
        # A pre-rollout session store already represents a site-wide migration.
        # Preserve that fact when the operator promotes a partially migrated site.
        sealed = self.directory / 'oidc.full'
        if (self.directory / 'oidc.enabled').exists():
            if self.adoptions.exists() and not sealed.exists():
                _private_file(sealed)
            return True
        return sealed.exists() or (self.database.exists() and not self.adoptions.exists())

    @property
    def rollout(self):
        return self.adoptions.exists() or (self.directory / 'oidc.rollout').exists()

    @property
    def available(self):
        return self.enabled or self.rollout

    @contextmanager
    def _adoption_store(self, *, write=False):
        try:
            if self.adoptions.is_symlink():
                raise FederationError(503, 'identity_store_unavailable')
            if write:
                _private_file(self.adoptions)
            mode = 'rw' if write else 'ro'
            uri = self.adoptions.absolute().as_uri() + '?mode=' + mode
            with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection, connection:
                if write:
                    connection.execute('CREATE TABLE IF NOT EXISTS adopted (subject TEXT PRIMARY KEY NOT NULL)')
                yield connection
        except (OSError, sqlite3.Error):
            raise FederationError(503, 'identity_store_unavailable') from None

    def adopt_local(self, subject):
        """Call only after the site has verified the current APP-bound local identity."""
        if not isinstance(subject, str) or not subject or len(subject) > 512:
            raise FederationError(403, 'binding_required')
        if self.enabled:
            return
        if not self.rollout:
            raise FederationError(403, 'federation_not_adopted')
        with self._adoption_store(write=True) as connection:
            connection.execute('INSERT OR IGNORE INTO adopted(subject) VALUES (?)', (subject,))

    def requires_federation(self, subject):
        if self.enabled:
            return True
        if not self.adoptions.exists():
            return False
        with self._adoption_store() as connection:
            return connection.execute('SELECT 1 FROM adopted WHERE subject=?', (subject,)).fetchone() is not None

    def config(self):
        path = self.directory / 'oidc-client.json'
        try:
            if path.is_symlink() or path.stat().st_mode & 0o077:
                raise ValueError()
            config = json.loads(path.read_bytes())
            issuer, callback, after = (_url(config[k]) for k in
                                       ('issuer','redirect_uri','post_logout_redirect_uri'))
            if (issuer.path not in ('', '/') or config['issuer'].endswith('/')
                    or callback.path != '/oidc/callback' or callback[:2] != after[:2]
                    or config['client_id'] != self.client_id
                    or not isinstance(config['client_secret'], str) or not config['client_secret']):
                raise ValueError()
            return config
        except (OSError, ValueError, TypeError, KeyError):
            raise FederationError(503, 'identity_configuration_unavailable') from None

    @contextmanager
    def db(self):
        if not self.enabled:
            if not self.rollout:
                raise FederationError(404, 'federation_not_adopted')
            if not self.adoptions.exists():
                # Establish the rollout ledger before a session file can appear.
                with self._adoption_store(write=True):
                    pass
        if self.database.is_symlink():
            raise FederationError(503, 'identity_store_unavailable')
        fd = os.open(self.database, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        db = sqlite3.connect(self.database, timeout=5)
        try:
            with db:
                db.execute('CREATE TABLE IF NOT EXISTS flow (id TEXT PRIMARY KEY, nonce TEXT,'
                           ' verifier TEXT, next_path TEXT, expires INTEGER)')
                db.execute('CREATE TABLE IF NOT EXISTS login (id TEXT PRIMARY KEY, identity TEXT,'
                           ' access_token TEXT, expires INTEGER)')
                db.execute('CREATE TABLE IF NOT EXISTS logout_hint (id TEXT PRIMARY KEY, signed TEXT NOT NULL)')
                yield db
        finally:
            db.close()

    def _json(self, url, **kwargs):
        import requests
        try:
            with requests.request('POST' if 'data' in kwargs else 'GET', url, timeout=(3,6),
                                  allow_redirects=False, stream=True, **kwargs) as response:
                if response.status_code in (400,401,403):
                    raise FederationError(403, 'session_or_binding_invalid')
                if response.status_code != 200:
                    raise FederationError(503, 'identity_provider_unavailable')
                raw = bytearray()
                for part in response.iter_content(8192):
                    raw.extend(part)
                    if len(raw) > 262144:
                        raise ValueError()
                value = json.loads(raw)
                if not isinstance(value,dict):
                    raise ValueError()
                return value
        except (requests.RequestException, ValueError):
            raise FederationError(503, 'identity_provider_unavailable') from None

    def discovery(self, config):
        issuer = config['issuer']
        found = self._json(issuer + '/.well-known/openid-configuration')
        try:
            if found.get('issuer') != issuer:
                raise ValueError()
            for key in ('authorization_endpoint','token_endpoint','jwks_uri','userinfo_endpoint','end_session_endpoint'):
                if _url(found[key])[:2] != _url(issuer)[:2]:
                    raise ValueError()
            return found
        except (ValueError, KeyError, TypeError):
            raise FederationError(503, 'untrusted_identity_configuration') from None

    def start(self, target, fallback='/'):
        from oauthlib.oauth2 import WebApplicationClient
        config = self.config()
        metadata = self.discovery(config)
        client = WebApplicationClient(self.client_id)
        verifier = client.create_code_verifier(72)
        challenge = client.create_code_challenge(verifier, 'S256')
        state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = int(time.time())
        with self.db() as db:
            db.execute('DELETE FROM flow WHERE expires <= ?', (now,))
            db.execute('DELETE FROM login WHERE expires <= ?', (now,))
            db.execute('DELETE FROM logout_hint WHERE id NOT IN (SELECT id FROM login)')
            db.execute('INSERT INTO flow VALUES (?,?,?,?,?)',
                       (_digest(state),nonce,verifier,internal_path(target,fallback),now+300))
        # The trusted issuer is HTTPS. An explicitly configured loopback issuer
        # may be used for local development without weakening OAuthLib settings.
        args = dict(redirect_uri=config['redirect_uri'], scope=['openid','profile','email'], state=state,
                    nonce=nonce, code_challenge=challenge, code_challenge_method='S256')
        endpoint = metadata['authorization_endpoint']
        if urlsplit(endpoint).scheme == 'http':
            from oauthlib.oauth2.rfc6749.parameters import prepare_grant_uri
            location = prepare_grant_uri('https://localhost/',self.client_id,'code',**args)
            location = endpoint + '?' + urlsplit(location).query
        else:
            location = client.prepare_request_uri(endpoint, **args)
        return location, state

    def _consume_flow(self, state, browser_state):
        if (not all(isinstance(v, str) and v.isascii() and 0 < len(v) <= 2048 for v in (state, browser_state))
                or not compare_digest(state, browser_state)):
            raise FederationError(400, 'invalid_login_transaction')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            flow = db.execute('SELECT nonce,verifier,next_path,expires FROM flow WHERE id=?',
                              (_digest(state),)).fetchone()
            db.execute('DELETE FROM flow WHERE id=?', (_digest(state),))
        if not flow or flow[3] <= time.time():
            raise FederationError(400,'invalid_login_transaction')
        return flow

    def cancel(self, state, browser_state):
        """Close this browser's pending request and return its original local path."""
        return self._consume_flow(state, browser_state)[2]

    def finish(self, state, browser_state, code):
        from oauthlib.oauth2 import WebApplicationClient
        from urllib.parse import parse_qsl
        if not isinstance(code, str) or not 0 < len(code) <= 2048:
            raise FederationError(400, 'invalid_login_transaction')
        config = self.config()
        flow = self._consume_flow(state, browser_state)
        metadata = self.discovery(config)
        form = WebApplicationClient(self.client_id).prepare_request_body(
            code=code, redirect_uri=config['redirect_uri'], code_verifier=flow[1], include_client_id=False)
        reply = self._json(metadata['token_endpoint'], data=dict(parse_qsl(form)),
                           auth=(self.client_id,config['client_secret']))
        access = reply.get('access_token')
        if str(reply.get('token_type','')).lower() != 'bearer' or not isinstance(access,str) or not access:
            raise FederationError(403,'invalid_token_response')
        signed = reply.get('id_token')
        claims = self._verify_token(signed, flow[0], metadata, config)
        expected_hash = urlsafe_b64encode(sha256(access.encode()).digest()[:16]).decode().rstrip('=')
        if 'at_hash' in claims and claims['at_hash'] != expected_hash:
            raise FederationError(403,'invalid_identity_token')
        confirmed = self._userinfo(metadata, access)
        identity = _identity(claims)
        if any(confirmed[k] != v for k,v in identity.items() if k != 'ds_roles'):
            raise FederationError(403,'binding_changed')
        token = secrets.token_urlsafe(32)
        with self.db() as db:
            db.execute('INSERT INTO login VALUES (?,?,?,?)',
                       (_digest(token),json.dumps(identity),'',int(time.time())+28800))
            db.execute('INSERT INTO logout_hint VALUES (?,?)', (_digest(token),signed))
        return token, confirmed, flow[2]

    def _verify_token(self, token, nonce, metadata, config):
        import jwt
        try:
            header = jwt.get_unverified_header(token)
            if header.get('alg') != 'RS256' or not isinstance(header.get('kid'), str):
                raise ValueError()
            keys = [k for k in self._json(metadata['jwks_uri'])['keys'] if k.get('kid') == header['kid']
                    and k.get('kty') == 'RSA' and k.get('use','sig') == 'sig' and k.get('alg','RS256') == 'RS256']
            if len(keys) != 1:
                raise ValueError()
            claims = jwt.decode(token, jwt.PyJWK.from_dict(keys[0],algorithm='RS256').key,
                                algorithms=['RS256'], audience=self.client_id, issuer=config['issuer'],
                                options={'require':['exp','iat','aud','iss','sub','nonce']})
            if ((isinstance(claims['aud'],list) and len(claims['aud']) > 1 and 'azp' not in claims)
                    or claims.get('azp', self.client_id) != self.client_id
                    or not isinstance(claims['nonce'],str) or not compare_digest(claims['nonce'].encode(),nonce.encode())):
                raise ValueError()
            return claims
        except (jwt.PyJWTError, ValueError, TypeError, KeyError, AttributeError):
            raise FederationError(403, 'invalid_identity_token') from None

    def _userinfo(self, metadata, access):
        return _identity(self._json(metadata['userinfo_endpoint'],headers={'Authorization':'Bearer '+access}))

    def current(self, token):
        if not isinstance(token,str) or not token or len(token)>256:
            return None
        with self.db() as db:
            row = db.execute('SELECT identity FROM login WHERE id=? AND expires>?',
                             (_digest(token),int(time.time()))).fetchone()
        if not row:
            return None
        try:
            original = json.loads(row[0])
            config = self.config()
            status = self._json(config['issuer']+'/oidc/session/status',
                                data={'sid':original['sid'], 'sub':original['sub'], 'include':'identity'},
                                auth=(self.client_id,config['client_secret']))
            if status.get('active') is False:
                raise FederationError(403,'session_or_binding_invalid')
            if status.get('active') is not True or not isinstance(status.get('identity'),dict):
                raise FederationError(503,'identity_provider_unavailable')
            live = _identity(status['identity'])
            if any(live[k] != v for k,v in original.items() if k != 'ds_roles'):
                raise FederationError(403, 'binding_changed')
            return live
        except FederationError as error:
            if error.status != 403:
                raise
            self.drop(token)
            return None

    def drop(self, token):
        if isinstance(token,str) and token and len(token)<=256:
            with self.db() as db:
                db.execute('DELETE FROM login WHERE id=?',(_digest(token),))
                db.execute('DELETE FROM logout_hint WHERE id=?',(_digest(token),))

    def logout(self, token):
        hint = None
        if isinstance(token,str) and token and len(token)<=256:
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                key = _digest(token)
                hint = db.execute('SELECT signed FROM logout_hint WHERE id=?',(key,)).fetchone()
                db.execute('DELETE FROM login WHERE id=?',(key,))
                db.execute('DELETE FROM logout_hint WHERE id=?',(key,))
        config = self.config()
        if not hint:
            return config['post_logout_redirect_uri']
        return self.discovery(config)['end_session_endpoint'] + '?' + urlencode({
            'client_id': self.client_id, 'id_token_hint':hint[0],
            'post_logout_redirect_uri': config['post_logout_redirect_uri']})
