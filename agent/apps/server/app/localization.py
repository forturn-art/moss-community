"""Pure platform locale resolution; no storage, plugin, model or business dependencies.

Writers validate policies before persistence. Readers tolerate stale selections
when an ancestor closes a language. Call once at run creation and persist the
returned snapshot; recovery must reuse that snapshot rather than resolve again.
"""
from dataclasses import dataclass, replace
import hashlib
import json

from dsh_plugin_sdk.localization import (
    SUPPORTED_LOCALES, BASE_LOCALE, LocaleSnapshot, canonical_locale as _code,
    normalize_supported_locale as normalize_locale, resolve_output_languages,
)


def _read_locale(value) -> str | None:
    try:
        return normalize_locale(value)
    except ValueError:
        return None


@dataclass(frozen=True)
class LocalePolicy:
    default_locale: str | None
    available_locales: tuple[str, ...] | None
    revision: str


def validate_policy(policy: LocalePolicy, *, tenant: bool = False) -> None:
    """Validate this layer; ancestor intersection is still applied on every read."""
    if not isinstance(policy.revision, str) or not policy.revision or len(policy.revision) > 256:
        raise ValueError("invalid_policy_revision")
    if not tenant and (policy.default_locale is None or policy.available_locales is None):
        raise ValueError("instance_policy_cannot_inherit")
    default = normalize_locale(policy.default_locale) if policy.default_locale is not None else None
    if policy.available_locales is not None:
        if not isinstance(policy.available_locales, (tuple, list)) or not policy.available_locales:
            raise ValueError("invalid_available_locales")
        values = tuple(normalize_locale(value) for value in policy.available_locales)
        if BASE_LOCALE not in values or len(set(values)) != len(values):
            raise ValueError("invalid_available_locales")
        if default is not None and default not in values:
            raise ValueError("default_locale_not_available")



def _available(policy: LocalePolicy | None) -> set[str]:
    if policy is None or policy.available_locales is None:
        return set(SUPPORTED_LOCALES)
    return {BASE_LOCALE} | {normalized for value in policy.available_locales if (normalized := _read_locale(value))}


def resolve_locale(instance: LocalePolicy | None, *, tenant: LocalePolicy | None = None,
                   preference: str | None = None, enabled: bool = True,
                   request_override: str | None = None, conversation_override: str | None = None,
                   format_locale: str | None = None, provider_generation: str = "") -> LocaleSnapshot:
    """Resolve trusted inputs only. A locale never supplies identity or authority.

    None instance denotes an absent/failed optional policy provider, after the
    platform has independently enforced package integrity. This pure function
    cannot decide whether a provider is authorized or healthy.
    """
    active = enabled and instance is not None
    allowed = _available(instance) & _available(tenant) if active else {BASE_LOCALE}
    candidates = ((preference, "account"),
                  (tenant.default_locale if tenant else None, "tenant"),
                  (instance.default_locale if instance else None, "instance")) if active else ()
    chosen, source = BASE_LOCALE, "fallback"
    for value, origin in candidates:
        normalized = _read_locale(value)
        if normalized in allowed:
            chosen, source = normalized, origin
            break
    response = chosen
    override = request_override if request_override is not None else conversation_override
    if override is not None:
        response = _code(override)
        source = "request" if request_override is not None else "conversation"
    revision = hashlib.sha256(json.dumps(
        [instance.revision if instance else None, tenant.revision if tenant else None,
         provider_generation, bool(active)], ensure_ascii=True, separators=(",", ":")
    ).encode()).hexdigest()
    return LocaleSnapshot(chosen, response, _code(format_locale) if format_locale is not None else chosen,
                          "rtl" if chosen == "ar" else "ltr", revision, source)


def resolve_output_locales(snapshot: LocaleSnapshot, values: list[str] | tuple[str, ...] | None = None,
                           mode: str = "single") -> tuple[str, ...]:
    """Freeze one artifact's target languages, without mutating the run snapshot."""
    return resolve_output_languages(values, mode, default_locale=snapshot.response_locale)


def _project_locale_resolution(instance: LocalePolicy | None, *, tenant: LocalePolicy | None = None,
                          preference: str | None = None, preference_revision: str = "0",
                          authenticated: bool = False, provider_generation: str = "",
                          status: str = "active", fallback_reason: str | None = None) -> tuple[dict, LocaleSnapshot]:
    """Build the bounded public DTO from trusted host inputs, never raw config.

    The host must first bind provider lifecycle/configuration to one generation.
    This pure projection grants no access and cannot establish runtime readiness.
    Anonymous callers never consume tenant or personal values, even if supplied.
    """
    reasons = {None, "provider_absent", "provider_disabled", "provider_conflict",
               "provider_unavailable", "policy_invalid", "preference_unavailable"}
    if (type(authenticated) is not bool or status not in {"active", "disabled", "degraded"}
            or fallback_reason not in reasons):
        raise ValueError("invalid_locale_context_state")
    if not authenticated:
        tenant, preference, preference_revision = None, None, "0"
    if not isinstance(preference_revision, str) or not 1 <= len(preference_revision) <= 256:
        raise ValueError("invalid_preference_revision")
    if status == "active" and instance is None:
        status, fallback_reason = "disabled", "provider_absent"
    if status == "active":
        try:
            validate_policy(instance)
            if tenant is not None:
                validate_policy(tenant, tenant=True)
        except (ValueError, TypeError, AttributeError):
            status, fallback_reason = "degraded", "policy_invalid"
    active = status == "active"
    saved = _read_locale(preference) if preference is not None else None
    effective = resolve_locale(instance if active else None, tenant=tenant if active else None,
                               preference=saved, provider_generation=provider_generation)
    default = resolve_locale(instance if active else None, tenant=tenant if active else None,
                             provider_generation=provider_generation)
    available = _available(instance) & _available(tenant) if active else {BASE_LOCALE}
    revision = hashlib.sha256(json.dumps(
        [effective.policy_revision, preference_revision, saved, status, fallback_reason],
        ensure_ascii=True, separators=(",", ":")
    ).encode()).hexdigest()
    result = {"schema_version": 1, "effective_locale": effective.ui_locale,
              "default_locale": default.ui_locale,
              "available_locales": [value for value in SUPPORTED_LOCALES if value in available],
              "revision": revision, "status": status, "fallback_reason": fallback_reason}
    if authenticated:
        result["preference_locale"] = saved
    return result, replace(effective, policy_revision=revision)


def project_locale_context(instance: LocalePolicy | None, **kwargs) -> dict:
    """Public safe DTO, from the same resolution used to freeze a run."""
    return _project_locale_resolution(instance, **kwargs)[0]


def project_locale_snapshot(instance: LocalePolicy | None, **kwargs) -> LocaleSnapshot:
    """Host-only immutable snapshot; no second policy or preference read."""
    return _project_locale_resolution(instance, **kwargs)[1]
