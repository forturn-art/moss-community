"""Short-lived cleanup receiver; release authority remains exclusively in Host."""
import hashlib
import json
import uuid


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'),
                      allow_nan=False).encode()


class DeferredRelease(ValueError):
    def __init__(self):
        super().__init__('cleanup_release_deferred')


class ReleaseCollector:
    def __init__(self):
        self.intents = {}
        self.attempts = []
        self.origin = None
        self.overflow = False
        self.wire_bytes = 2

    def release_deleted(self, reservation_id=None, resource_id=None, expected_revision=None,
                        idempotency_key=None, *, reserve_request=None):
        request = dict(reservation_id=reservation_id, resource_id=resource_id,
                       expected_revision=expected_revision, idempotency_key=idempotency_key)
        # Omission differs from explicit None; preserve each old helper's call shape.
        if reserve_request is not None or self.origin == 'uploads':
            request['reserve_request'] = reserve_request
        raw = canonical(request)
        digest = hashlib.sha256(raw).hexdigest()
        intent = {'intent_digest': digest, 'request': request}
        if digest not in self.intents:
            if len(self.intents) >= 1000 or self.wire_bytes + len(canonical(intent)) + 1 > 16*1024*1024 - 4096:
                self.overflow = True
                raise ValueError('cleanup_batch_pending')
            self.intents[digest] = intent
            self.wire_bytes += len(canonical(intent)) + 1
        self.attempts.append((self.origin, digest))
        raise DeferredRelease()


class ReceiptRelease:
    def __init__(self, request, receipt):
        self.request, self.receipt = request, receipt

    def release_deleted(self, reservation_id=None, resource_id=None, expected_revision=None,
                        idempotency_key=None, **kwargs):
        actual = dict(reservation_id=reservation_id, resource_id=resource_id,
                      expected_revision=expected_revision, idempotency_key=idempotency_key, **kwargs)
        if canonical(actual) != canonical(self.request):
            raise PermissionError('cleanup_intent_mismatch')
        return self.receipt


class CleanupReceiver:
    def __init__(self, plugin):
        self.plugin = plugin
        self.batch = None

    def prepare(self, payload):
        if self.batch is not None:
            raise PermissionError('cleanup_batch_already_prepared')
        p = self.plugin
        collector = ReleaseCollector()
        batch = {'batch_id': uuid.uuid4().hex, 'collector': collector, 'payload': payload,
                 'receipts': {}, 'result': None}
        self.batch = batch
        if payload['mode'] == 'uncommitted_asset':
            collector.origin = 'exact_asset'
            try:
                result = p._assets.cleanup_uncommitted(
                    tenant=payload['tenant'], owner=payload['owner'], asset_ref=payload['asset_ref'],
                    expected_begin_key=payload['expected_begin_key'], maintenance=collector)
            except DeferredRelease:
                resource = next(iter(collector.intents.values()))['request']['resource_id']
                with p._assets._db() as db:
                    row = db.execute('SELECT * FROM asset_transaction WHERE asset_ref=?', (resource,)).fetchone()
                result = dict(asset_ref=row['asset_ref'], file_ref=row['file_ref'],
                              state=row['state'], budget_released=False)
        else:
            collector.origin = 'datasets'
            result = p._datasets._datasets.cleanup_expired(maintenance=collector, limit=payload['limit'])
            collector.origin = 'scan'
            p._datasets._scan.maintain(maintenance=collector)
            for origin, service in (('uploads', p._uploads), ('assets', p._assets)):
                if service is None:
                    continue
                collector.origin = origin
                extra = service.cleanup_expired(maintenance=collector, limit=payload['limit'])
                for key in ('expired', 'released', 'errors'):
                    value = extra.get(key, 0)
                    count = value if type(value) is int else len(value) if isinstance(value, list) else 0
                    result[key] = result.get(key, 0) + count
        batch['result'] = result
        # Errors include deferred release, exactly as the old helpers report pending.
        return {'batch_id': batch['batch_id'], 'result': result,
                'intents': list(collector.intents.values()),
                **({'pending': True} if collector.overflow else {})}

    def _batch(self, payload):
        batch = self.batch
        if batch is None or payload['batch_id'] != batch['batch_id']:
            raise PermissionError('cleanup_batch_mismatch')
        return batch

    def verify(self, payload):
        batch = self._batch(payload)
        intent = batch['collector'].intents.get(payload['intent_digest'])
        if intent is None or intent['request']['resource_id'] != payload['resource_id']:
            raise PermissionError('cleanup_intent_mismatch')
        return self.plugin.verify_deleted(payload['resource_id']) is True

    def finalize(self, payload):
        batch = self._batch(payload)
        collector = batch['collector']
        # Validate the whole frame before any local receipt write.
        seen = set()
        for item in payload['receipts']:
            digest = item['intent_digest']
            intent = collector.intents.get(digest)
            if (digest in seen or intent is None or canonical(item['request']) != canonical(intent['request'])
                    or not isinstance(item['receipt'], dict)):
                raise PermissionError('cleanup_intent_mismatch')
            prior = batch['receipts'].get(digest)
            if prior is not None and canonical(prior) != canonical(item['receipt']):
                raise PermissionError('cleanup_receipt_mismatch')
            seen.add(digest)
        p = self.plugin
        for item in payload['receipts']:
            digest = item['intent_digest']
            if digest in batch['receipts']:
                continue
            request = item['request']
            resource = request['resource_id']
            if p.verify_deleted(resource) is not True:
                raise ValueError('cleanup_delete_unverified')
            replay = ReceiptRelease(request, item['receipt'])
            origins = {origin for origin, key in collector.attempts if key == digest}
            if 'assets' in origins or 'exact_asset' in origins:
                p._assets._asset_release_maintenance(resource, replay)
            elif 'uploads' in origins:
                with p._uploads._db() as db:
                    row = db.execute('SELECT * FROM upload_transaction WHERE resource_id=?', (resource,)).fetchone()
                if row is None:
                    raise ValueError('upload_budget_unmapped')
                p._uploads._release_maintenance(replay, row)
                from .uploads import _stamp
                with p._uploads._db() as db:
                    db.execute("UPDATE upload_cleanup_operation SET state='released',updated_at=? WHERE resource_id=? AND state='deleted'", (_stamp(), resource))
            else:
                p._datasets._datasets._maintenance_release(resource, replay)
            batch['receipts'][digest] = item['receipt']
        result = dict(batch['result'])
        complete = not collector.overflow and len(batch['receipts']) == len(collector.intents)
        if batch['payload']['mode'] == 'uncommitted_asset':
            result['budget_released'] = complete
        else:
            for origin, digest in collector.attempts:
                if digest not in batch['receipts'] or origin == 'scan':
                    continue
                result['errors'] -= 1
                if origin in ('assets', 'uploads'):
                    result['released'] += 1
                if origin == 'assets':
                    resource = collector.intents[digest]['request']['resource_id']
                    with p._assets._db() as db:
                        row = db.execute('SELECT state FROM asset_transaction WHERE asset_ref=?', (resource,)).fetchone()
                    if row is not None and row['state'] == 'expired':
                        result['expired'] += 1
        if not complete:
            result['pending'] = True
        return result
