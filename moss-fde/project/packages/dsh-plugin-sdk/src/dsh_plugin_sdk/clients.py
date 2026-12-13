"""Thin current-identity client; injected provider owns execution and cancellation."""
from .identity import require_principal

def project_current_identity(row,principal):
    """Validate a supplied identity projection; this never authenticates its input."""
    actor=require_principal(principal)
    if (type(row) is not dict or row.get('disabled') or
            (row.get('tenant_id'),row.get('account_id'))!=(actor.tenant_id,actor.account_id)):
        raise PermissionError('identity_inactive')
    values=row.get('permissions')
    if not isinstance(values,(list,tuple,set,frozenset)) or not all(type(v) is str for v in values):
        raise ValueError('invalid_current_identity')
    result={'tenant_id':actor.tenant_id,'account_id':actor.account_id,
            'permissions':sorted(set(values)&actor.permissions)}
    if (row.get('personal_superadmin') is True and getattr(actor,'client_context',None) is None
            and 'platform:admin' in result['permissions']):
        result['personal_superadmin']=True
    return result


class CurrentIdentityClient:
    """Plugin adapter for direct or request-bound Process service supply."""
    def __init__(self,service):
        if not (callable(getattr(service,'current',None)) or callable(getattr(service,'request',None))):
            raise ValueError('current_identity_supply_required')
        self._service=service
    def current(self,principal):
        actor=require_principal(principal)
        current=getattr(self._service,'current',None)
        row=current(actor) if callable(current) else self._service.request({'action':'current'})
        return project_current_identity(row,actor)

