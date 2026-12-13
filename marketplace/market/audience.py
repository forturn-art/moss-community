"""Customer visibility for the registered APP, using independent proofs per purpose."""
import base64
import binascii
import hashlib
import hmac
import json
import re
import time
from uuid import UUID

from django.db import transaction

from . import federation, services
from .models import Item

HEADER = 'X-App-Market-Customer'
DOMAIN = b'app-market-customer-v1\0'
TOKEN = re.compile(r'([A-Za-z0-9_-]+)\.([a-f0-9]{64})')


def proof_claims(token, purpose):
    if not isinstance(token, str) or len(token) > 12000:
        return {}
    match = TOKEN.fullmatch(token)
    if not match:
        return {}
    try:
        encoded, signature = match.groups()
        config = federation.client().config()
        raw = base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4))
        expected = hmac.new(config['client_secret'].encode(), DOMAIN + raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return {}
        claims = json.loads(raw)
        expiry = claims.get('expires_at')
        if (claims.get('scope') != purpose or claims.get('issuer') != config['issuer']
                or type(expiry) is not int or not 0 < expiry - time.time() <= 90):
            return {}
        return claims
    except (federation.FederationError, ValueError, TypeError, AttributeError, binascii.Error):
        return {}


def tenant_from_request(request, purpose):
    claims = proof_claims(request.headers.get(HEADER), purpose)
    if purpose == 'install' and claims.get('path') != request.get_full_path():
        return None
    return claims.get('tenant')


def includes(item, tenant=None):
    return item.customer_access is None or bool(tenant and tenant in item.customer_access)


def customer_id(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def projection(item):
    return {'mode': 'public' if item.customer_access is None else 'customers',
            'customers': item.customer_access or [], 'revision': item.audience_revision}


def read(actor, item_id):
    services.require_role(actor, 'reviewers')
    item = Item.objects.filter(pk=item_id, kind='plugin').first()
    if item is None:
        raise services.MarketError('not_found', '插件商品不存在', 404)
    return item


@transaction.atomic
def change(actor, identifier, payload):
    item = read(actor, identifier)
    revision = payload.get('revision')
    if type(revision) is not int or revision != item.audience_revision:
        raise services.MarketError('revision_conflict', '客户范围已变化，请刷新后重试', 409)
    mode, tenants = payload.get('mode'), payload.get('customers')
    if (mode not in ('public', 'customers') or not isinstance(tenants, list) or len(tenants) > 100
            or any(not customer_id(tenant) for tenant in tenants) or len(set(tenants)) != len(tenants)
            or mode == 'public' and tenants):
        raise services.MarketError('validation', '请选择有效的发布范围和客户')
    if tenants:
        directory = proof_claims(payload.get('directory'), 'directory').get('customers', [])
        if not set(tenants).issubset(directory):
            raise services.MarketError('forbidden', '请从主站重新读取可选客户', 403)
    if (mode == 'public' and item.customer_access is not None
            and item.versions.filter(state__in=('published', 'withdrawn')).exists()):
        raise services.MarketError('audience_requires_review', '已有专享发行。公开版须另行审核。', 409)
    before = projection(item)
    target = None if mode == 'public' else sorted(tenants)
    if item.customer_access == target:
        return before
    if not Item.objects.filter(pk=identifier, audience_revision=revision).update(
            customer_access=target, audience_revision=revision + 1):
        raise services.MarketError('revision_conflict', '客户范围已变化，请刷新后重试', 409)
    item.refresh_from_db(fields=['customer_access', 'audience_revision'])
    after = projection(item)
    latest = item.versions.order_by('-pk').first()
    if latest:
        services.record(latest, actor, 'audience_changed', {'before': before, 'after': after})
    return after
