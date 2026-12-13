"""Fixed pure-rule owner; models are never a dependency or a nested request."""
from model_policy import decide
from dsh_plugin_runtime.host import require_principal

class Rules:
    def __init__(self, context): self._ready=False
    def start(self): self._ready=True
    def close(self): self._ready=False
    def health(self): return {'state':'ready' if self._ready else 'failed'}
    def call(self, operation, payload, principal, config=None, *, cancel_event=None):
        require_principal(principal)
        if not self._ready: raise RuntimeError('model_policy_unavailable')
        if operation!='query': raise ValueError('invalid_model_policy_request')
        if cancel_event is not None and cancel_event.is_set(): raise RuntimeError('request_cancelled')
        response=decide(payload)
        if cancel_event is not None and cancel_event.is_set(): raise RuntimeError('request_cancelled')
        return response

def create_rules(context): return Rules(context)
