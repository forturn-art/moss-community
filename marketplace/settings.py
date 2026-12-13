"""Independent market settings. No main-site database or credentials."""
import os
import secrets
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from urllib.parse import urlsplit
from django.core.exceptions import ImproperlyConfigured
from django.http.request import split_domain_port
from nextcloudappstore.settings.base import *
ROOT=Path(__file__).resolve().parent
if not os.environ.get('MARKET_STATE'):
    raise ImproperlyConfigured('Set MARKET_STATE to a private directory outside the source tree.')
STATE = Path(os.environ['MARKET_STATE']).expanduser().resolve()
if STATE == ROOT or ROOT in STATE.parents:
    raise ImproperlyConfigured('MARKET_STATE must be outside the source tree.')
STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
secret=STATE/'secret.key'
if not secret.exists():
    try:
        fd=os.open(secret,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as f:f.write(secrets.token_urlsafe(48))
    except FileExistsError:pass
SECRET_KEY=secret.read_text().strip()
DEBUG=False
ALLOWED_HOSTS=['127.0.0.1','localhost','testserver']
market_origin = os.environ.get('MARKET_PUBLIC_ORIGIN')
MARKET_LAN_NETWORK = None
MARKET_LAN_APPS = {}
lan_addresses = os.environ.get('MARKET_LAN_ADDRESSES')
lan_network = os.environ.get('MARKET_LAN_NETWORK')
if lan_addresses or lan_network:
    try:
        if market_origin or not lan_addresses or not lan_network:
            raise ValueError
        network = IPv4Network(lan_network)
        private = (IPv4Network(block) for block in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
        addresses = tuple(IPv4Address(value.strip()) for value in lan_addresses.split(','))
        market_port = int(os.environ.get('MARKET_PORT', '18741'))
        app_port = int(os.environ.get('MARKET_LAN_APP_PORT', '8000'))
        if (not any(network.subnet_of(block) for block in private)
                or not all(address in network for address in addresses)
                or not 1 <= app_port <= 65535 or not 1 <= market_port <= 65535):
            raise ValueError
    except ValueError:
        raise ImproperlyConfigured('市场局域网入口须指定私有网段、固定地址和有效端口。') from None
    MARKET_LAN_NETWORK = network
    MARKET_LAN_APPS = {f'{address}:{market_port}': f'http://{address}:{app_port}' for address in addresses}
    ALLOWED_HOSTS = [*ALLOWED_HOSTS, *(str(address) for address in addresses)]
if market_origin:
    try:
        origin = urlsplit(market_origin)
        host, port = split_domain_port(origin.netloc)
        if (origin.scheme != 'https' or not host or host.startswith('.')
                or origin.path not in ('', '/') or origin.query or origin.fragment
                or origin.port == 0):
            raise ValueError
    except ValueError as exc:
        raise ImproperlyConfigured('MARKET_PUBLIC_ORIGIN 必须是本站的精确 HTTPS 来源。') from exc
    ALLOWED_HOSTS = [*ALLOWED_HOSTS, host]
    CSRF_TRUSTED_ORIGINS = ['https://' + host + (':' + port if port else '')]
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_SECURE = True
DATABASES={'default':{'ENGINE':'django.db.backends.sqlite3','NAME':str(STATE/'market.sqlite3'),'OPTIONS':{'timeout':10}}}
INSTALLED_APPS=[*INSTALLED_APPS,'market']
ROOT_URLCONF='urls'
AUTHENTICATION_BACKENDS=['django.contrib.auth.backends.ModelBackend']
LANGUAGE_CODE='zh-hans'
LANGUAGES=[('zh-hans','简体中文'),('en','English')]
PARLER_LANGUAGES={None:({'code':'zh-hans'},{'code':'en'}),'default':{'fallbacks':['zh-hans']}}
TIME_ZONE='Asia/Shanghai'
USE_TZ=True
STATIC_URL='/static/'
STATIC_ROOT=str(STATE/'static')
MEDIA_ROOT=str(STATE/'unused-media')
EMAIL_BACKEND='django.core.mail.backends.console.EmailBackend'
LOGGING={'version':1,'disable_existing_loggers':False,'handlers':{'console':{'class':'logging.StreamHandler'}},'root':{'handlers':['console'],'level':'INFO'}}
CORS_ORIGIN_ALLOW_ALL=False
DATA_UPLOAD_MAX_MEMORY_SIZE=24*1024*1024
FILE_UPLOAD_MAX_MEMORY_SIZE=1024*1024
FILE_UPLOAD_TEMP_DIR=str(STATE)
SESSION_COOKIE_HTTPONLY=True
SESSION_COOKIE_SAMESITE='Strict'
CSRF_COOKIE_SAMESITE='Strict'
X_FRAME_OPTIONS='SAMEORIGIN'
SECURE_CONTENT_TYPE_NOSNIFF=True
DEFAULT_AUTO_FIELD='django.db.models.AutoField'
# The same UI is embeddable on a future same-origin host. No host identity is accepted.
MIDDLEWARE=[
'market.http.LanIngress','django.middleware.security.SecurityMiddleware','django.contrib.sessions.middleware.SessionMiddleware',
'django.middleware.common.CommonMiddleware','django.middleware.csrf.CsrfViewMiddleware',
'django.contrib.auth.middleware.AuthenticationMiddleware','allauth.account.middleware.AccountMiddleware','django.contrib.messages.middleware.MessageMiddleware',
'django.middleware.clickjacking.XFrameOptionsMiddleware','market.http.SecurityHeaders']
TEMPLATES[0]['DIRS']=[str(ROOT/'market/templates')]

# Process-start identity covers the exact local adapter and public interface assets.
import hashlib
import json
_source_files=[ROOT/name for name in ['manage.py','settings.py','urls.py','run.sh']]
_source_files.extend(p for p in (ROOT/'market').rglob('*') if p.is_file() and p.suffix in {'.py','.js','.css','.html'} and '__pycache__' not in p.parts)
_source_files.extend(p for p in (ROOT/'market/static/product-screenshots').glob('*.webp') if p.is_file())
_source_files.append(ROOT/'market/static/moss-icon.png')
MARKET_SOURCE_MANIFEST={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(_source_files)}
MARKET_SOURCE_SHA256=hashlib.sha256(json.dumps(MARKET_SOURCE_MANIFEST,sort_keys=True,separators=(',',':')).encode()).hexdigest()
