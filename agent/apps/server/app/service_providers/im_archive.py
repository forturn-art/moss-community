"""Archive only the private conversation and delivery facts seen by the bound IM gateway."""
from __future__ import annotations

import time


class ChannelArchive:
    def __init__(self, archive):
        self.archive = archive

    @staticmethod
    def _links(scope, channel, row, key, source=None):
        links = {'channel': channel, 'scenario': 'external_bot', 'instance_id': scope[2],
                 'bot_id': row['bot_id'], 'connection_id': row['id'], 'job_id': key}
        if source is not None:
            links['message_id'] = source
        if row.get('session_id'):
            links['session_id'] = row['session_id']
        return links

    def received(self, scope, channel, row, key, source, content):
        if self.archive is None:
            return {}
        receipt = self.archive.receive(tenant=scope[0], account_id=scope[1],
            source='external_bot.' + channel, request_id=key, input=content,
            links=self._links(scope, channel, row, key, source))
        return {'receipt_id': receipt}

    def previous_delivery(self, scope, channel, key):
        # The operational queue may evict its old tombstone before a vendor replay.
        if self.archive is None:
            return None
        rows = self.archive.page(tenant=scope[0], account_id=scope[1], source='external_bot.' + channel,
                                 request_id=key, limit=1)['items']
        if rows and rows[0]['status'] in ('completed', 'delivery_unknown', 'cancelled', 'timeout'):
            return rows[0]['links'].get('parent_receipt_id') or rows[0]['receipt_id']
        return None

    def event(self, job, kind, data, event_id=None):
        if self.archive is not None and job.get('receipt_id'):
            try:
                self.archive.event(job['receipt_id'], kind=kind, data=data, event_id=event_id)
            except OSError as exc:
                # A storage fault at the send boundary is not a vendor response.
                raise RuntimeError('channel_archive_write_failed') from exc

    def session(self, job, session_id):
        if self.archive is not None and job.get('receipt_id'):
            self.archive.bind(job['receipt_id'], session_id=session_id)
            self.event(job, 'bot_session', {'session_id': session_id}, 'session')

    def finish(self, job, row, status, output):
        if self.archive is not None and job.get('receipt_id'):
            links = {'session_id': row['session_id']} if row.get('session_id') else None
            self.archive.finish(job['receipt_id'], status=status, output=output, links=links)

    def duplicate(self, job, row, previous):
        if self.archive is not None and previous:
            self.archive.bind(job['receipt_id'], parent_receipt_id=previous)
        data = {'delivery_state': 'duplicate', 'original_receipt_id': previous}
        self.event(job, 'duplicate_delivery', data, 'duplicate')
        self.finish(job, row, 'completed', data)

    @staticmethod
    def compact(job, state):
        result = {'at': job['at'], 'state': state}
        if job.get('receipt_id'):
            result['receipt_id'] = job['receipt_id']
        return result

    def terminal(self, job, state, status, **facts):
        result = self.compact(job, state)
        if result.get('receipt_id'):
            # Persist confirmed facts before finishing in the separate archive.
            # A retry can repair this write without recovering a capability or sending again.
            result['archive_pending'] = {'status': status, 'output': {'delivery_state': state, **facts}}
        return result

    def flush(self, job, row):
        pending = job.get('archive_pending')
        if not pending or self.archive is None:
            return False
        self.finish(job, row, pending['status'], pending['output'])
        del job['archive_pending']
        return True

    def reconcile(self, scope, channel, row, *, max_age, sending=(), close_reason=None):
        changed = False
        for key, job in row.get('jobs', {}).items():
            state = job['state']
            active = state in ('queued', 'working')
            if self.archive is not None and active and not job.get('receipt_id'):
                # Old queues know their bound participant and input, but lost the vendor message ID.
                content = {'text': job['text'], 'peer_id': row.get('peer'), 'chat_id': row.get('chat'),
                           'capture': 'existing_queue', 'voice_without_transcript': bool(job.get('voice_notice'))}
                job.update(self.received(scope, channel, row, key, None, content))
                changed = True
            terminal = None
            if state == 'sending' and (key not in sending or close_reason):
                terminal = self.terminal(job, 'unknown', 'delivery_unknown', reason=close_reason or 'sender_interrupted')
            elif active and close_reason:
                terminal = self.terminal(job, 'ignored', 'cancelled', reason=close_reason)
            elif active and time.time() - job['at'] >= max_age:
                terminal = self.terminal(job, 'ignored', 'timeout', reason='job_expired')
            if terminal is not None:
                job = row['jobs'][key] = terminal
                changed = True
            if self.flush(job, row):
                changed = True
        return changed
