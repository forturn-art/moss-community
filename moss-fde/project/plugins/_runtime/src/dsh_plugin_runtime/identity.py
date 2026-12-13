
from dsh_plugin_sdk.clients import CurrentIdentityClient
"""Public current-caller identity; no caller-selected account or permissions."""
import time
from .host import require_principal
from .public_services import ServiceDescriptor

DESCRIPTORS=(ServiceDescriptor('platform.identity.current.v1','current_identity','platform.identity','request'),)

def _check(cancel_event,deadline):
    if cancel_event is not None and cancel_event.is_set():raise ValueError('request_cancelled')
    if deadline is not None and time.monotonic()>=deadline:raise ValueError('request_timeout')

def _projection(row,principal):
    actor=require_principal(principal)
    if (type(row) is not dict or row.get('disabled') or
            (row.get('tenant_id'),row.get('account_id'))!=(actor.tenant_id,actor.account_id)):
        raise PermissionError('identity_inactive')
    values=row.get('permissions')
    if not isinstance(values,(list,tuple,set,frozenset)) or not all(type(v) is str for v in values):
        raise ValueError('invalid_current_identity')
    return {'tenant_id':actor.tenant_id,'account_id':actor.account_id,
            'permissions':sorted(set(values)&actor.permissions)}

class CurrentIdentity:
    """Trusted host provider; resolver rechecks current account and live tenant."""
    def __init__(self,resolve_account,*,personal_superadmin=None):
        if not callable(resolve_account):raise ValueError('current_identity_supply_required')
        self._resolve=resolve_account
        self._personal_superadmin=personal_superadmin
    def current(self,principal,*,cancel_event=None,deadline=None):
        actor=require_principal(principal)
        _check(cancel_event,deadline)
        result=_projection(self._resolve(actor.account_id),actor)
        if (self._personal_superadmin is not None and getattr(actor,'client_context',None) is None
                and 'platform:admin' in result['permissions'] and self._personal_superadmin(actor) is True):
            result['personal_superadmin']=True
        _check(cancel_event,deadline)
        return result

