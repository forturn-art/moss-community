"""One frozen host default per run; no extra model, policy or plugin calls."""
import logging
from dsh_plugin_sdk import locale_instruction
from .localization import LocaleSnapshot,resolve_locale


def freeze_conversation_locale(get_snapshot,account,*,call_authorized=None):
    if account is not None:
        from dsh_plugin_sdk.identity import principal_from_account
        from dsh_plugin_runtime.localization_context import _locale_frame
        inherited=_locale_frame(principal_from_account(account))
        if inherited is not None:return LocaleSnapshot.from_dict(inherited)
    if not callable(get_snapshot) or account is None:
        return resolve_locale(None)
    try:
        if call_authorized is not None and call_authorized() is not True:
            return resolve_locale(None)
        value=get_snapshot(account)
        if not isinstance(value,LocaleSnapshot):
            raise ValueError('invalid_locale_snapshot')
        return LocaleSnapshot.from_dict(value.to_dict())
    except Exception as error:
        logging.getLogger(__name__).warning('conversation_locale_degraded error_type=%s',type(error).__name__)
        return resolve_locale(None)



def locale_call_authorized(host,plugin_id,operation,principal):
    """Read the trusted host's pure admission facts; never dispatch or create tickets."""
    describe=getattr(host,'describe_call',None)
    if callable(describe):
        if describe(plugin_id,operation,principal).get('permission',{}).get('status')!='allowed':return False
        registered=getattr(host,'manifests',{}).get(plugin_id)
        current=getattr(host,'current_manifest',None)
        selected=current(plugin_id) if callable(current) else None
        manifests=[value for value in (registered,selected) if value is not None]
        if not manifests:return False
        from dsh_plugin_sdk.identity import require_principal
        require_principal(principal,set().union(*(set(value.required_permissions) for value in manifests)))
        return True
    snapshot=getattr(host,'manifest_snapshot',None)
    if not callable(snapshot):return False
    registered,loaded,_state,_sources=snapshot(plugin_id)
    if registered is None or loaded is None:return False
    from dsh_plugin_sdk.identity import require_principal
    require_principal(principal,set(registered.required_permissions)|set(loaded.required_permissions))
    return True
