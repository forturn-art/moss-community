"""Protocol adapters for root-approved file work, with the existing sole writer."""
from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor
from dsh_plugin_runtime.request_services import RequestUploadService
from .library_files import HostedFileAccessService

DESCRIPTORS=(
    ServiceDescriptor('platform.files.upload.v1','library_uploads','platform.files','request','library'),
    ServiceDescriptor('platform.files.library.v1','library_files','platform.files','request','library'),
    ServiceDescriptor('platform.files.cache.v1','attachment_cache','platform.files','request','self'),
)


def _upload(request,principal,*,cancel_event=None,deadline=None):
    from ._resource_library_bridge import _host,_result
    from ..trusted_actions import trusted_call
    payload={'action':'upload','request':request}
    if deadline is not None:payload['deadline']=deadline
    host=_host()
    if request['action']=='status':
        reply=host.call('resource-library','query',payload,principal,cancel_event=cancel_event)
    else:
        reply=trusted_call(host,'resource-library','upload.'+request['action'],payload,principal,
                           cancel_event=cancel_event,deadline=deadline)
    return _result(reply)


class AttachmentCacheService:
    supports_cancellation=True

    def invoke(self,payload,principal,*,cancel_event=None,deadline=None):
        import time
        require_principal(principal)
        if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
        if deadline is not None and time.monotonic()>=deadline:raise ValueError('request_timeout')
        if type(payload) is not dict or set(payload)!={'action','file_refs'} or payload['action']!='invalidate':
            raise ValueError('invalid_cache_request')
        from ..attachments import clear_owned_extract_cache
        return {'cleared':clear_owned_extract_cache(payload['file_refs'],principal)}


def create(options):
    return {'library_uploads':RequestUploadService(_upload),
            'library_files':HostedFileAccessService(), 'attachment_cache':AttachmentCacheService()}
