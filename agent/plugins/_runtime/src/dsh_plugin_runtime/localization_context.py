"""Private host scopes; public service is a local, stateless, read-only getter."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from dsh_plugin_sdk.localization import LocaleSnapshot, BASE_LOCALE
from dsh_plugin_sdk.identity import require_principal
from dsh_plugin_sdk.services import ServiceDescriptor

DESCRIPTORS=(ServiceDescriptor('localization.context.v1','localization_context','platform.localization','request','none'),)

@dataclass
class _BoundLocale:
    snapshot: LocaleSnapshot
    actor: tuple[str,str]
    closed: bool=False

_current=ContextVar('host_frozen_locale',default=None)

def _fallback():
    return LocaleSnapshot(BASE_LOCALE,BASE_LOCALE,BASE_LOCALE,'ltr','compat-v1','fallback')

def _actor(principal):
    principal=require_principal(principal)
    return principal.tenant_id,principal.account_id

def _checked(bound):
    if bound is not None and bound.closed:raise RuntimeError('locale_request_expired')
    return bound

def _capture_locale():
    return _checked(_current.get())

@contextmanager
def _locale_scope(snapshot,principal):
    # Scope input is a host-produced DTO/private parent frame, never business input.
    bound=_capture_locale()
    value=LocaleSnapshot.from_dict(snapshot.to_dict() if isinstance(snapshot,LocaleSnapshot) else snapshot) if snapshot is not None else None
    if bound is not None:
        if _actor(principal)!=bound.actor:raise PermissionError('locale_identity_mismatch')
        if value is not None and value!=bound.snapshot:raise ValueError('locale_snapshot_already_frozen')
        yield
        return
    if value is None:
        yield
        return
    state=_BoundLocale(value,_actor(principal))
    token=_current.set(state)
    try:yield
    finally:
        state.closed=True
        _current.reset(token)

def _run_with_locale(bound,function):
    # Deliberately copy only language, never unrelated authorization ContextVars.
    bound=_checked(bound)
    token=_current.set(bound)
    try:return function()
    finally:_current.reset(token)

def _locale_frame(principal):
    if principal is None:return None
    bound=_capture_locale()
    if bound is None:return None
    if _actor(principal)!=bound.actor:raise PermissionError('locale_identity_mismatch')
    return bound.snapshot.to_dict()

class LocalizationContextService:
    def current(self) -> LocaleSnapshot:
        bound=_capture_locale()
        return LocaleSnapshot.from_dict(bound.snapshot.to_dict()) if bound is not None else _fallback()
