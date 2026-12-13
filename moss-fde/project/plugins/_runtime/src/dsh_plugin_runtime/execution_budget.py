"""One monotonic execution budget; idle human wait never grants new work time."""
from contextlib import contextmanager
import math
import threading
import time


class ExecutionBudget:
    """Trusted host clock, shared by its native transport and model scope.

    Work overlapping a question still counts. The object is never a model/tool
    argument; callers bind wait contexts only after validating the native RPC.
    """
    def __init__(self, timeout_s, *, clock=time.monotonic, categories=None, config_revision=None):
        if (isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float))
                or not math.isfinite(timeout_s) or not 0 < timeout_s <= 3600):
            raise ValueError('invalid_execution_budget')
        frozen = dict(categories) if categories is not None else {'query': timeout_s}
        if (set(frozen) - {'query','text','office'} or 'query' not in frozen
                or frozen['query'] != timeout_s or any(isinstance(v,bool) or not isinstance(v,(int,float))
                or not math.isfinite(v) or not 0 < v <= 3600 for v in frozen.values())):
            raise ValueError('invalid_execution_budget')
        self._categories = frozen
        self.maximum = max(frozen.values())
        self._initial = self._total = float(timeout_s)
        self._config_revision = config_revision
        self._selection = None
        self._clock = clock
        self._started = self._last = clock()
        self._used = 0.0
        self._remaining = float(timeout_s)
        self._excluded = 0.0
        self._waiters = 0
        self._workers = 0
        self._lock = threading.RLock()

    def _advance(self):
        now = self._clock()
        elapsed = max(0.0, now - self._last)
        self._last = max(now, self._last)
        if self._waiters and not self._workers:
            self._excluded += elapsed
        else:
            self._used += elapsed
            self._remaining = max(0.0, self._total - self._used)
        return now

    @property
    def remaining(self):
        with self._lock:
            self._advance()
            return self._remaining

    @property
    def deadline(self):
        with self._lock:
            self._advance()
            return self._started + self._total + self._excluded

    @property
    def excluded(self):
        with self._lock:
            self._advance()
            return self._excluded

    def receipt(self):
        with self._lock:
            self._advance()
            selection = self._selection or {}
            return {'config_revision': self._config_revision,
                'selected_category': selection.get('category','query'),
                'selection_basis': 'frozen_targets' if selection else 'default_query',
                'target_version': selection.get('target_version'),
                'target_digest': selection.get('target_digest'),
                'initial_budget_s': self._initial, 'selected_budget_s': self._total,
                'execution_used_s': self._used, 'budget_used_s':self._used,
                'timing_basis':'native_execution_excluding_user_wait',
                'excluded_wait_s': self._excluded, 'remaining_s': self._remaining,
                'budget_revision': 1 if selection else 0}

    def select_once(self, category, *, target_version, target_digest):
        with self._lock:
            self._advance()
            selection = {'category':category,'target_version':target_version,'target_digest':target_digest}
            if self._selection is not None:
                if selection != self._selection:raise ValueError('execution_budget_selection_frozen')
                return self.receipt()
            key = 'office' if category == 'operation' else category
            if (key not in self._categories or type(target_version) is not int or target_version < 1
                    or not isinstance(target_digest,str) or len(target_digest)!=64
                    or any(c not in '0123456789abcdef' for c in target_digest)):
                raise ValueError('invalid_execution_budget_selection')
            if self._remaining <= 0:raise ValueError('execution_budget_exhausted')
            used = self._used
            self._total = float(self._categories[key])
            self._remaining = max(0., self._total-used)
            self._selection = selection
            return self.receipt()

    def transport_receipt(self):
        with self._lock:
            self._advance()
            if self._selection is None:return None
            return {'revision':1,'total_ms':self._total*1000,'remaining_ms':self._remaining*1000}

    @contextmanager
    def wait_for_user(self):
        with self._lock:
            self._advance()
            if self._remaining <= 0:
                raise ValueError('execution_budget_exhausted')
            self._waiters += 1
        try:
            yield
        finally:
            with self._lock:
                self._advance()
                self._waiters -= 1

    @contextmanager
    def work(self):
        with self._lock:
            self._advance()
            if self._remaining <= 0:
                raise ValueError('execution_budget_exhausted')
            self._workers += 1
        try:
            yield
        finally:
            with self._lock:
                self._advance()
                self._workers -= 1
