"""Fixed-process navigation owner; input facts arrive only via its host export."""
from navigation import snapshot


class Navigation:
    def __init__(self,context):self.context=context;self._ready=False
    def start(self):self._ready=True
    def health(self):return {'state':'ready' if self._ready else 'failed'}
    def close(self):self._ready=False
    def call(self,operation,payload,principal,config=None,*,cancel_event=None):
        if not self._ready:raise RuntimeError('navigation_stopped')
        if (operation!='query' or not isinstance(payload,dict)
                or set(payload)!={'action','manifest_facts'} or payload['action']!='snapshot'):
            raise ValueError('invalid_navigation_request')
        if cancel_event is not None and cancel_event.is_set():raise RuntimeError('request_cancelled')
        return snapshot(payload['manifest_facts'],principal)


def create_navigation(context):return Navigation(context)
