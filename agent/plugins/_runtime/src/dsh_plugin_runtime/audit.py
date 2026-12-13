"""Public metadata-only audit bridge for either hosted execution mode."""
from .host import require_principal
from .public_services import require_service_declaration

AUDIT_ERRORS=frozenset({'invalid_audit_event','audit_unavailable','audit_write_failed','audit_identity_revoked','audit_permission_revoked','audit_plugin_disabled','untrusted_audit_scope'})

AUDIT_RECEIPT_ERRORS=frozenset({'audit_receipt_storage_unavailable','invalid_audit_receipt_reason','invalid_audit_receipt_request','invalid_audit_receipt_fields',
    'invalid_audit_receipt_identifier','invalid_audit_receipt_outcome','invalid_audit_receipt',
    'audit_receipt_too_large','audit_receipt_unavailable','audit_receipt_identity_revoked',
    'audit_fixed_binding_required','untrusted_audit_installation','audit_installation_retired'})

def emit_audit(context, payload, principal, *, cancel_event=None, deadline=None):
    principal=require_principal(principal)
    service=context.services.get('audit')
    if service is None:raise ValueError('audit_unavailable')
    emit=getattr(service,'emit',None)
    if callable(emit):
        require_service_declaration(context.manifest.metadata,'audit')
        return emit(payload,principal,plugin_id=context.plugin_id,cancel_event=cancel_event,deadline=deadline)
    # Workers receive only declared proxies. The parent rechecks the declaration
    # and binds its own plugin/caller; worker context deliberately has no Manifest.
    if getattr(service,'name',None)!='audit' or not callable(getattr(service,'request',None)):
        raise ValueError('audit_unavailable')
    return service.invoke(payload,principal)



def prepare_audit(context, candidate, principal, *, installation=None, cancel_event=None, deadline=None):
    """Sealed candidate only. The provider must enqueue it in its own transaction."""
    principal = require_principal(principal)
    service = context.services.get('audit_receipts')
    if service is None: raise ValueError('audit_receipt_unavailable')
    payload = {'action': 'prepare', 'candidate': candidate}
    method = getattr(service, 'prepare', None)
    if callable(method):
        require_service_declaration(context.manifest.metadata, 'audit_receipts')
        return method(payload, principal, plugin_id=context.plugin_id, installation=installation,
                      cancel_event=cancel_event, deadline=deadline)
    if getattr(service, 'name', None) != 'audit_receipts' or not callable(getattr(service, 'request', None)):
        raise ValueError('audit_receipt_unavailable')
    return service.invoke(payload, principal)


def queue_withdrawal(context, connection, candidate, principal, *, installation=None, cancel_event=None, deadline=None):
    """Pure withdrawal only: prefer sealed, otherwise enqueue a local transaction fact."""
    from .audit_outbox import enqueue, enqueue_withdrawal
    principal = require_principal(principal)
    try:
        prepared = prepare_audit(context, candidate, principal, installation=installation,
                                 cancel_event=cancel_event, deadline=deadline)
    except ValueError as exc:
        if str(exc) != 'audit_receipt_storage_unavailable': raise
    else:
        return enqueue(connection, prepared)
    service = context.services.get('audit_receipts')
    payload = {'action':'withdrawal_binding'}
    method = getattr(service, 'request', None)
    if callable(method) and callable(getattr(service, 'prepare', None)):
        require_service_declaration(context.manifest.metadata, 'audit_receipts')
        binding = method(payload, principal, plugin_id=context.plugin_id, installation=installation,
                         cancel_event=cancel_event, deadline=deadline)
    elif getattr(service, 'name', None) == 'audit_receipts' and callable(getattr(service, 'invoke', None)):
        binding = service.invoke(payload, principal)
    else:
        raise ValueError('audit_receipt_unavailable')
    return enqueue_withdrawal(connection, candidate, principal, binding)
