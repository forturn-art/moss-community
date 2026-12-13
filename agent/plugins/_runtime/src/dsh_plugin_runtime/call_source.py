"""Read-only request source metadata supplied by the trusted host, never payload."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

@dataclass(frozen=True)
class CallSource:
    kind: str
    plugin_id: str | None = None
    label: str | None = None
    conversation_ref: str | None = None

_active = ContextVar("dsh_trusted_call_source", default=None)
_dialogue = ContextVar("dsh_trusted_dialogue_source", default=None)
_professional_user = ContextVar("dsh_trusted_professional_user_source", default=None)
_MAX_LEN = 256
_USER_CONVERSATION_LABELS = {None, "professional_work_recovery", "dialogue_personal_memory.v1", "dialogue_exact_confirmation.v1"}


def _identity(principal):
    # Import lazily to keep the public module independent of host import order.
    from .host import Principal
    if not isinstance(principal, Principal):
        return None
    return principal.tenant_id, principal.account_id


def get_call_source(principal):
    """Return immutable metadata only for the actual current trusted identity."""
    bound = _active.get()
    return bound[1] if bound is not None and bound[0] == _identity(principal) else None


@contextmanager
def _dialogue_source_scope(principal, conversation_ref):
    """Trusted platform adapter only; not a model/tool payload contract."""
    identity = _identity(principal)
    if identity is None or not isinstance(conversation_ref, str) or not conversation_ref or len(conversation_ref) > 256:
        raise ValueError("invalid_dialogue_source")
    token = _dialogue.set((identity, conversation_ref))
    try:
        yield
    finally:
        _dialogue.reset(token)


@contextmanager
def _user_conversation_source_scope(principal, conversation_ref, *, label=None):
    """Trusted host scope for an explicit user action inside an owned conversation.

    The conversation reference must come from the host's authenticated route and
    is deliberately not part of the plugin action payload.
    """
    identity = _identity(principal)
    if identity is None or not isinstance(conversation_ref, str) or not conversation_ref or len(conversation_ref) > _MAX_LEN:
        raise ValueError("invalid_user_conversation_source")
    if (label is not None and not isinstance(label, str)) or label not in _USER_CONVERSATION_LABELS:
        raise ValueError("invalid_user_conversation_source")
    token = _professional_user.set((identity, conversation_ref, label))
    try:
        yield
    finally:
        _professional_user.reset(token)


@contextmanager
def _host_source_scope(principal, parent=None, origin=None, parent_label=None):
    identity = _identity(principal)
    dialogue = _dialogue.get()
    source = None
    if identity is not None:
        if parent:
            source = CallSource("plugin", plugin_id=parent, label=parent_label or parent)
        elif dialogue is not None and dialogue[0] == identity:
            source = CallSource("dialogue", conversation_ref=dialogue[1])
        elif origin == "professional_ui":
            professional_user = _professional_user.get()
            conversation_ref = (professional_user[1] if professional_user is not None
                                and professional_user[0] == identity else None)
            label = professional_user[2] if conversation_ref is not None else None
            source = CallSource("user", conversation_ref=conversation_ref, label=label)
    token = _active.set((identity, source))
    try:
        yield
    finally:
        _active.reset(token)


_ALLOWED_KEYS = {"kind", "plugin_id", "label", "conversation_ref"}

def _source_frame(principal):
    src = get_call_source(principal)
    if src is None:
        return None
    return {
        "kind": src.kind,
        "plugin_id": src.plugin_id,
        "label": src.label,
        "conversation_ref": src.conversation_ref,
    }

def _validate_source(value):
    if not isinstance(value, dict):
        raise ValueError("invalid_call_source")
    if set(value.keys()) - _ALLOWED_KEYS:
        raise ValueError("invalid_call_source")
    kind = value.get("kind")
    if not isinstance(kind, str) or not kind:
        raise ValueError("invalid_call_source")
    if kind not in ("user", "plugin", "dialogue"):
        raise ValueError("invalid_call_source")
    for k in ("plugin_id", "label", "conversation_ref"):
        v = value.get(k)
        if v is not None:
            if not isinstance(v, str) or not v or len(v) > _MAX_LEN:
                raise ValueError("invalid_call_source")
    pid = value.get("plugin_id")
    lbl = value.get("label")
    cref = value.get("conversation_ref")
    if kind == "plugin":
        if pid is None or cref is not None:
            raise ValueError("invalid_call_source")
    elif kind == "dialogue":
        if cref is None or pid is not None or lbl is not None:
            raise ValueError("invalid_call_source")
    elif (pid is not None or lbl not in _USER_CONVERSATION_LABELS
          or (lbl is not None and cref is None)):
        raise ValueError("invalid_call_source")
    return CallSource(kind=kind, plugin_id=pid, label=lbl, conversation_ref=cref)

@contextmanager
def _process_source_scope(principal, value):
    if value is None:
        source = None
        identity = None
    else:
        identity = _identity(principal)
        if identity is None:
            raise ValueError("invalid_call_source")
        source = _validate_source(value)
    token = _active.set((identity, source))
    try:
        yield
    finally:
        _active.reset(token)


@dataclass(frozen=True)
class PeerOrigin:
    """Host-verified direct caller; consumers still enforce their own policy."""
    registration_id: str
    installation_scope: str
    instance_id: str
    generation: int
    label: str


_peer = ContextVar('dsh_trusted_peer_origin', default=None)
_PEER_KEYS = frozenset(PeerOrigin.__dataclass_fields__)


def _validate_peer_origin(value):
    if type(value) is not dict or set(value) != _PEER_KEYS:
        raise ValueError('invalid_peer_origin')
    if type(value['generation']) is not int or value['generation'] < 1:
        raise ValueError('invalid_peer_origin')
    for key in _PEER_KEYS - {'generation'}:
        if not isinstance(value[key], str) or not value[key] or len(value[key]) > _MAX_LEN:
            raise ValueError('invalid_peer_origin')
    return PeerOrigin(**value)


def get_peer_origin(principal):
    """Return current trusted peer facts, never infer them from display metadata.

    A copied context cannot extend the originating invocation's lifetime. The
    host revalidates the exact request and execution generation on every read.
    """
    bound = _peer.get()
    if bound is None or bound[0] != _identity(principal) or not bound[2][0]:
        return None
    try:
        from .execution_scope import require_execution_active
        require_execution_active()
        if not bound[3]():
            return None
    except (PermissionError, RuntimeError):
        return None
    return bound[1]


@contextmanager
def _host_peer_scope(principal, value, revalidate):
    identity = _identity(principal)
    source = _validate_peer_origin(value) if value is not None else None
    if source is not None and (identity is None or not callable(revalidate)):
        raise ValueError('invalid_peer_origin')
    live = [True]
    token = _peer.set((identity, source, live, revalidate) if source is not None else None)
    try:
        yield
    finally:
        live[0] = False
        _peer.reset(token)


def _peer_origin_frame(principal):
    origin = get_peer_origin(principal)
    return {key: getattr(origin, key) for key in _PEER_KEYS} if origin is not None else None


@contextmanager
def _process_peer_scope(principal, value, revalidate=None):
    # Only the supervising host writes this private request frame. Worker
    # lifetime/deadline is additionally checked by get_peer_origin.
    with _host_peer_scope(principal, value, revalidate or (lambda: False)):
        yield
