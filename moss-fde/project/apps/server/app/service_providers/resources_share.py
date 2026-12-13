"""Typed resource-share discovery and readonly proofs through declared providers."""
import re
import time
import math
from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ._resource_library_bridge import _result

DESCRIPTORS=(ServiceDescriptor('platform.resources.share.v1','resource_share','platform.resources','request'),)


def _target(resource, host_for=None):
    if host_for is None:
        from ..hosting import get_host as host_for
    if (not isinstance(resource,dict) or set(resource)!={'kind','provider','id','version'}
            or any(not isinstance(resource[k],str) or not resource[k] for k in resource)
            or not re.fullmatch('[a-z][a-z0-9-]*',resource['provider'])):
        raise ValueError('invalid_resource_reference')
    host=host_for();pid=resource['provider']
    manifest=host.manifests.get(pid)
    metadata=getattr(manifest,'metadata',{}) if manifest is not None else {}
    declaration=metadata.get('hosting',{}).get('resource_sharing',{})
    interfaces=metadata.get('hosting',{}).get('public_interfaces',{}).get('provides',[])
    required=declaration.get('interfaces',{})
    if (resource['kind'] not in declaration.get('kinds',[]) or not isinstance(required,dict)
            or set(required)!={'query','invoke'} or any(v not in interfaces for v in required.values())):
        raise ValueError('resource_share_unavailable')
    # Resolve current instance now; disabled/unavailable providers never fall back.
    host.get(pid)
    return host,pid


class ResourceShareService:
    supports_cancellation=True

    def __init__(self,host_for=None):
        self.host_for=host_for

    def request(self,payload,principal,*,cancel_event=None,deadline=None):
        require_principal(principal)
        if (not isinstance(payload,dict) or payload.get('action') not in ('describe','validate_grant')
                or set(payload)-{'action','resource','recipient_id'}):
            raise ValueError('explicit_user_action_required')
        host,pid=_target(payload.get('resource'),self.host_for)
        request=dict(payload)
        if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline) or time.monotonic()>=deadline):
            raise ValueError('request_timeout')
        result=_result(host.call(pid,'query',{'action':'sharing','request':request},principal,cancel_event=cancel_event))
        if deadline is not None and time.monotonic()>=deadline:raise ValueError('request_timeout')
        return result


def _dispatch_human(payload,principal,*,cancel_event=None,host_for=None):
    """Dedicated authenticated user endpoints, never exposed on the service facade."""
    from ..trusted_actions import trusted_call
    require_principal(principal)
    if not isinstance(payload,dict) or payload.get('action') not in ('share','accept_copy','revoke'):
        raise ValueError('invalid_share_action')
    host,pid=_target(payload.get('resource'),host_for)
    envelope={'action':'sharing','request':payload}
    return _result(trusted_call(host,pid,'resource.'+payload['action'],envelope,principal,
                               cancel_event=cancel_event))


def create(_options):return {'resource_share':ResourceShareService()}
