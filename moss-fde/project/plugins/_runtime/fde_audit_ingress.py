"""Authenticated HTTP adapter for committed audit records; no business caller."""
import hashlib
import hmac
import json
import re
from types import MappingProxyType

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

PATH = '/api/v1/operations/audit-deliveries/v1'
MAX_BODY = 65536
SHA256 = re.compile(r'[a-f0-9]{64}')
IDENTIFIER = re.compile(r'[A-Za-z0-9_.:-]{1,128}')


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def mount_audit_ingress(app, *, sender_token_sha256, tenant_map, bind_receiver, tenant_live=None):
    if not SHA256.fullmatch(sender_token_sha256) or not tenant_map or any(
        not IDENTIFIER.fullmatch(k) or not IDENTIFIER.fullmatch(v) for k, v in tenant_map.items()
    ):
        raise ValueError('invalid audit ingress deployment')
    tenant_map = MappingProxyType(dict(tenant_map))

    @app.post(PATH, include_in_schema=False)
    async def deliver(request: Request):
        auth = request.headers.getlist('authorization')
        if len(auth) != 1 or not re.fullmatch(r'Bearer [A-Za-z0-9_-]{40,100}', auth[0]) or not hmac.compare_digest(
            hashlib.sha256(auth[0][7:].encode('ascii')).hexdigest(), sender_token_sha256
        ):
            raise HTTPException(401, 'audit_sender_required')
        if request.headers.get('content-type','').split(';',1)[0].strip().lower() != 'application/json':
            raise HTTPException(415, 'audit_json_required')
        raw = bytearray()
        try:
            async for chunk in request.stream():
                if len(raw) + len(chunk) > MAX_BODY:
                    raise HTTPException(413, 'audit_delivery_limit')
                raw.extend(chunk)
            payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
        except (ValueError, RecursionError, ClientDisconnect):
            raise HTTPException(400, 'invalid_audit_delivery') from None
        if type(payload) is not dict or set(payload) != {'source', 'facts'}:
            raise HTTPException(400, 'invalid_audit_delivery')
        source, facts = payload['source'], payload['facts']
        if (source not in ('authenticated', 'platform_system') or type(facts) is not dict
                or any(type(v) is not str for v in facts.values())
                or not IDENTIFIER.fullmatch(facts.get('event_id','')) or not facts.get('occurred_at')
                or 'actor_tenant_id' in facts):
            raise HTTPException(400, 'invalid_audit_delivery')
        target = tenant_map.get(facts.get('tenant_id'))
        if not target or (tenant_live is not None and not tenant_live(target)):
            raise HTTPException(403, 'audit_source_outside_mapping')
        mapped = {**facts, 'tenant_id': target}
        expected = hashlib.sha256(json.dumps({'source':source,'facts':mapped},sort_keys=True,
            ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

        def commit():
            return bind_receiver().deliver(mapped, source=source)

        try:
            reply = await run_in_threadpool(commit)
        except ValueError as error:
            code = str(error)
            if code in {'audit_idempotency_conflict','audit_delivery_content_conflict'}:
                raise HTTPException(409, 'audit_event_conflict') from None
            if code.startswith(('invalid_', 'missing_audit_')) or code == 'unconfirmed_audit_outcome':
                raise HTTPException(400, 'invalid_audit_delivery') from None
            raise HTTPException(503, 'audit_receipt_unconfirmed') from None
        except (PermissionError, OSError, RuntimeError):
            raise HTTPException(503, 'audit_receipt_unconfirmed') from None
        if reply != {'recorded':True,'event_id':facts['event_id'],'fingerprint':expected}:
            raise HTTPException(503, 'audit_receipt_unconfirmed')
        return reply
