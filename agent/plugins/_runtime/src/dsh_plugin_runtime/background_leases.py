"""Host-owned draining for one trusted background run, not a scheduler/grant API.

A timer or worker result cannot prove its SQLite transaction ended. Revocation
refuses new work and acknowledges only after issued writes and callbacks settle.
"""
import math
import threading
import time
import uuid


class RunWriteLeases:
    def __init__(self, *, check, persist, grant_epoch=0, write_seconds=5, max_writes=64, max_callbacks=256):
        if not callable(check) or not callable(persist):
            raise ValueError('background_authority_required')
        if type(grant_epoch) is not int or grant_epoch<0:
            raise ValueError('invalid_grant_epoch')
        if not isinstance(write_seconds,(int,float)) or isinstance(write_seconds,bool) or not math.isfinite(write_seconds) or not 0<write_seconds<=30:
            raise ValueError('invalid_write_budget')
        if type(max_writes) is not int or not 1<=max_writes<=1024:
            raise ValueError('invalid_write_budget')
        if type(max_callbacks) is not int or not 1<=max_callbacks<=4096:
            raise ValueError('invalid_callback_budget')
        self.check,self.persist=check,persist
        self.max_callbacks=max_callbacks
        self._failure_code=''  # Trusted quota fact; never supplied by the worker.
        self.write_seconds,self.max_writes=write_seconds,max_writes
        self.cancel=threading.Event()
        self._condition=threading.Condition()
        self._state='active';self._epoch=grant_epoch
        self._writes={};self._receipts={};self._callbacks=set();self._finished_callbacks=set()
        self._revocation_started=False;self._revoking_persisted=False
        self._terminating=False;self._terminator=None

    def _snapshot(self):
        outcomes=[row['commit_outcome'] for row in self._receipts.values()]
        result=('unknown' if 'unknown' in outcomes else
                'partial_committed' if 'committed' in outcomes and 'rolled_back' in outcomes else
                'committed' if 'committed' in outcomes else 'rolled_back' if outcomes else 'none')
        return {'state':self._state,'grant_epoch':self._epoch,
                'writes':len(self._writes),'callbacks':len(self._callbacks),
                'commit_outcome':result,'committed_writes':outcomes.count('committed'),
                'unknown_writes':outcomes.count('unknown'),
                **({'failure_code':self._failure_code} if self._failure_code else {})}

    def status(self):
        with self._condition:return self._snapshot()

    def write_expired(self):
        with self._condition:
            return any(time.monotonic()>=permit['deadline'] for permit in self._writes.values())

    def _active(self):
        if self._state!='active' or self.cancel.is_set():raise ValueError('background_revoked')
        self.check()
        if self._state!='active' or self.cancel.is_set():raise ValueError('background_revoked')

    def _quota_failure(self, code):
        # Keep the first host-observed cause. Do not cancel: issued callbacks
        # and remaining short writes must still be able to settle honestly.
        if not self._failure_code:self._failure_code=code
        raise ValueError(code)

    def write_begin(self):
        with self._condition:
            self._active()
            if self._writes:raise ValueError('background_write_busy')
            if len(self._receipts)>=self.max_writes:self._quota_failure('background_write_limit')
            lease_id=uuid.uuid4().hex
            permit={'lease_id':lease_id,'grant_epoch':self._epoch,
                    'deadline':time.monotonic()+self.write_seconds}
            self._writes[lease_id]=permit
            return dict(permit)

    def write_end(self, lease_id, commit_outcome):
        """Cleanup only. A revoked caller cannot renew or acquire via this method."""
        if not isinstance(lease_id,str) or commit_outcome not in ('committed','rolled_back','unknown'):
            raise ValueError('invalid_background_receipt')
        with self._condition:
            previous=self._receipts.get(lease_id)
            if previous is not None:
                if previous['commit_outcome']!=commit_outcome:raise ValueError('background_receipt_conflict')
                return dict(previous)
            permit=self._writes.get(lease_id)
            if permit is None:raise ValueError('background_unknown_lease')
            receipt={'lease_id':lease_id,'grant_epoch':permit['grant_epoch'],'commit_outcome':commit_outcome}
            self._receipts[lease_id]=receipt;del self._writes[lease_id]
            self._condition.notify_all()
            return dict(receipt)

    def callback_begin(self):
        with self._condition:
            self._active()
            if self._failure_code:raise ValueError(self._failure_code)
            # Reserve total capacity at begin, including callbacks still in flight.
            if len(self._callbacks)+len(self._finished_callbacks)>=self.max_callbacks:
                self._quota_failure('background_callback_limit')
            if len(self._callbacks)>=8:raise ValueError('background_callback_limit')
            callback_id=uuid.uuid4().hex;self._callbacks.add(callback_id)
            return callback_id

    def callback_end(self, callback_id):
        if not isinstance(callback_id,str):raise ValueError('background_unknown_callback')
        with self._condition:
            if callback_id in self._finished_callbacks:return
            if callback_id not in self._callbacks:raise ValueError('background_unknown_callback')
            self._callbacks.remove(callback_id);self._finished_callbacks.add(callback_id)
            self._condition.notify_all()

    def _save(self, state):
        self._state=state
        try:self.persist(self._snapshot())
        except Exception:
            self._state='cleanup_pending';self.cancel.set()
            raise

    def revoke(self, *, timeout=5, terminate=None):
        if not isinstance(timeout,(int,float)) or isinstance(timeout,bool) or not math.isfinite(timeout) or not 0<=timeout<=30:
            raise ValueError('invalid_drain_timeout')
        deadline=time.monotonic()+timeout
        with self._condition:
            if self._state=='revoked':return self._snapshot()
            if not self._revocation_started:
                self._epoch+=1;self._revocation_started=True
            if not self._revoking_persisted:
                self._save('revoking');self._revoking_persisted=True
            else:self._state='revoking'
            self.cancel.set()
            while self._writes or self._callbacks:
                remaining=deadline-time.monotonic()
                if remaining<=0:break
                self._condition.wait(min(.025,remaining))
            # Another waiter may have durably acknowledged draining while this
            # Condition wait released the lock. Its terminal state is immutable.
            if self._state=='revoked':return self._snapshot()
            if not self._writes and not self._callbacks:
                self._save('revoked');return self._snapshot()
            if self._terminating:
                # The same run already has a terminator. Never target a fresh
                # worker or repeat its terminal persistence through this caller.
                while self._terminating and self._state!='revoked':
                    remaining=deadline-time.monotonic()
                    if remaining<=0:break
                    self._condition.wait(min(.025,remaining))
                return self._snapshot()
            self._save('cleanup_pending')
            if self._terminator is None and callable(terminate):self._terminator=terminate
            perform=self._terminator
            if perform is not None:self._terminating=True
        # Termination/draining must run outside the lock needed by cleanup replies.
        try:proof=perform() if perform is not None else None
        except BaseException:
            with self._condition:
                self._terminating=False;self._condition.notify_all()
            raise
        with self._condition:
            try:
                if self._state=='revoked':return self._snapshot()
                if (isinstance(proof,dict) and proof.get('process_exited') is True
                        and proof.get('callbacks_settled') is True and not self._callbacks):
                    # Exited does not establish whether its transaction committed.
                    for lease_id in list(self._writes):self.write_end(lease_id,'unknown')
                if not self._writes and not self._callbacks:self._save('revoked')
                return self._snapshot()
            finally:
                self._terminating=False;self._condition.notify_all()

    def finish(self):
        with self._condition:
            if self._state!='active':return self._snapshot()
            if self._writes or self._callbacks:
                self.cancel.set();self._save('cleanup_pending')
            else:self._save('finished')
            return self._snapshot()
