"""Public intake reads and bounded advancement of an already owned batch."""
from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ._resource_library_bridge import _host,_result
CORDIS_OWNER='platform-files-preprocess'
DEPENDENCIES=('resource.library.catalog.query.v1',)
DESCRIPTORS=(ServiceDescriptor('platform.files.preprocess.v1','file_intake','platform.files','request','library'),)
class HostedPreprocessingService:
    supports_cancellation=True
    def invoke(self,payload,principal,*,cancel_event=None,deadline=None):
        if not isinstance(payload,dict):raise ValueError('invalid_preprocess_request')
        p=require_principal(principal)
        if payload.get('action')=='advance':
            if set(payload)!={'action','batch_ref'}:raise ValueError('invalid_preprocess_request')
            from ..native_library_actions import advance_preprocessing_for_service
            return _result(advance_preprocessing_for_service(_host(),payload['batch_ref'],p,
                cancel_event=cancel_event,deadline=deadline))
        if payload.get('action') not in ('status','parts','list'):raise ValueError('unsupported_preprocess_read')
        return _result(_host().call('resource-library','query',{'action':'preprocess','request':payload,**({'deadline':deadline} if deadline else {})},p,cancel_event=cancel_event))
def create(options):return {'file_intake':HostedPreprocessingService()}
