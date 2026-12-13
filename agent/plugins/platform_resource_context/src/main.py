"""Original fixed process entry, with one finite directory rule action."""
from resource_context import decide
from dsh_plugin_runtime.host import require_principal

class Rules:
    def __init__(self,context):self.context=context;self._ready=False
    def start(self):self._ready=True
    def health(self):return {'state':'ready' if self._ready else 'failed'}
    def close(self):self._ready=False
    def call(self,operation,payload,principal,config=None,*,cancel_event=None):
        require_principal(principal)
        if not self._ready:raise RuntimeError('resource_context_rules_stopped')
        if operation!='query':raise ValueError('invalid_resource_context_operation')
        if cancel_event is not None and cancel_event.is_set():raise RuntimeError('request_cancelled')
        result=decide(payload)
        if cancel_event is not None and cancel_event.is_set():raise RuntimeError('request_cancelled')
        return result

def create_rules(context):return Rules(context)
