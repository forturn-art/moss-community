"""Protocol-only stable adapters to the current declared resource-library Host.

No stores, private plugin imports or local fallback. Issuance is reachable only
from platform-owned confirmation/maintenance entry points, never service RPC.
"""
from dsh_plugin_runtime.host import require_principal


def _host():
    from ..hosting import get_host
    return get_host()


def _result(response):
    if not isinstance(response,dict) or response.get('ok') is not True:
        code=response.get('error','resource_library_invalid_response') if isinstance(response,dict) else 'resource_library_invalid_response'
        raise ValueError(code)
    return response['result']


class HostedLibraryService:
    supports_cancellation=True

    def __init__(self, family, *, host_for=None):
        if family not in ('dataset','asset'):raise ValueError('invalid_resource_family')
        self.family=family
        self._host_for=_host if host_for is None else host_for

    def invoke(self,payload,principal,*,cancel_event=None,deadline=None):
        require_principal(principal)
        action=payload.get('action') if isinstance(payload,dict) else None
        read_actions=('status','read','list','template_get','template_list','scan_validate','capacity','export_status') if self.family=='dataset' else ('status','read')
        operation='query' if action in read_actions else 'invoke'
        envelope={'action':self.family,'request':payload}
        if deadline is not None:envelope['deadline']=deadline
        return _result(self._host_for().call('resource-library',operation,envelope,principal,cancel_event=cancel_event))


class HostedDatasetService(HostedLibraryService):
    def __init__(self, *, host_for=None):super().__init__('dataset',host_for=host_for)

    def confirm(self,transaction_ref,expected_digest,principal):
        """Called by existing authenticated HTTP/human-confirmation paths only."""
        require_principal(principal)
        from ..trusted_actions import trusted_call
        payload={'action':'dataset_confirm','transaction_ref':transaction_ref,'expected_digest':expected_digest}
        return _result(trusted_call(self._host_for(),'resource-library','dataset.confirm',payload,principal))

    def delete(self,dataset_ref,expected_digest,principal):
        from ..trusted_actions import trusted_call
        payload={'action':'dataset_delete','dataset_ref':dataset_ref,'expected_digest':expected_digest}
        return _result(trusted_call(self._host_for(),'resource-library','dataset.delete',payload,principal))

    def verify_evidence(self,reference,principal,*,expected_parameters=None,mode='sealed_dataset',cancel_event=None,deadline=None):
        require_principal(principal)
        payload={'action':'dataset_evidence','reference':reference,'expected_parameters':expected_parameters,'mode':mode}
        if deadline is not None:payload['deadline']=deadline
        return _result(self._host_for().call('resource-library','query',payload,principal,cancel_event=cancel_event))

    def set_viewers(self,dataset_ref,recipient_ids,principal,*,expected_version):
        payload={'action':'dataset_viewers','dataset_ref':dataset_ref,'recipient_ids':recipient_ids,'expected_version':expected_version}
        return _result(self._host_for().call('resource-library','invoke',payload,require_principal(principal)))

    def shared_views(self,principal):
        return _result(self._host_for().call('resource-library','query',{'action':'dataset_shared'},require_principal(principal)))

    def view(self,dataset_ref,principal,*,limit=100,max_bytes=1048576):
        payload={'action':'dataset_view','dataset_ref':dataset_ref,'limit':limit,'max_bytes':max_bytes}
        return _result(self._host_for().call('resource-library','query',payload,require_principal(principal)))


def maintain_datasets(*,limit=100):
    """Fixed composition-root cleanup; never reconstruct a legacy Host."""
    from ..native_library_actions import actions_for
    return actions_for(_host()).maintain(limit=limit)
