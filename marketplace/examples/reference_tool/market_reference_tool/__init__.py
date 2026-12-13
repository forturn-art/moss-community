"""AGPL-3.0-or-later. Minimal public-SDK reference package."""
from typing import Protocol


class HostContext(Protocol):
    plugin_id: str


class ReferenceTool:
    def __init__(self,context:HostContext):self.context=context;self.started=False
    def start(self):self.started=True
    def stop(self):self.started=False
    def health(self):return {'state':'ready' if self.started else 'stopped'}
    def invoke(self,payload,principal=None):
        if not self.started:return {'ok':False,'error':'not_started'}
        if payload.get('action')=='health':return {'ok':True,'result':{'ready':True,'plugin':self.context.plugin_id,'schema_version':1}}
        if payload.get('action')=='count':return {'ok':True,'result':{'characters':len(str(payload.get('text',''))),'source':'caller-provided text'}}
        return {'ok':False,'error':'unknown_action'}

def create_plugin(context:HostContext):return ReferenceTool(context)
