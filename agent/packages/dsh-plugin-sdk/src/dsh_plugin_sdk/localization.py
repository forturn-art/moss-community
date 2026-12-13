"""Versioned language data only; identity, policy and lifecycle stay with the host."""
from dataclasses import asdict, dataclass, fields
from typing import Protocol
from types import MappingProxyType
import math
import re

SUPPORTED_LOCALES = ("zh-Hans", "zh-Hant", "en", "es", "fr", "de", "pt-BR", "ja", "ru", "ar", "ko")
BASE_LOCALE = "zh-Hans"
_MESSAGE_NAMESPACE = re.compile(r"[a-z][a-z0-9_.-]{0,63}", re.ASCII)
_MESSAGE_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,127}", re.ASCII)
_PARAMETER = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}", re.ASCII)
_PLACEHOLDER = re.compile(r"{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}", re.ASCII)
_DANGEROUS = frozenset({"__proto__", "prototype", "constructor"})
_CODE = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z]{4})?(?:-(?:[A-Za-z]{2}|[0-9]{3}))?(?:-[A-Za-z0-9]{5,8})*", re.ASCII)


def canonical_locale(value: str) -> str:
    if not isinstance(value, str) or len(value) > 64 or not _CODE.fullmatch(value):
        raise ValueError("invalid_locale_code")
    parts = value.split("-")
    return "-".join([parts[0].lower(), *(part.title() if len(part) == 4 else part.upper() if len(part) == 2 else part.lower() for part in parts[1:])])


def normalize_supported_locale(value: str) -> str:
    """Normalize a writable preference to one of the eleven supported options."""
    code = canonical_locale(value)
    parts = code.split("-")
    if parts[0] == "zh":
        traditional = "Hant" in parts or (
            "Hans" not in parts and any(region in parts for region in ("TW", "HK", "MO"))
        )
        return "zh-Hant" if traditional else BASE_LOCALE
    if parts[0] == "pt":
        return "pt-BR"
    if parts[0] in SUPPORTED_LOCALES:
        return parts[0]
    raise ValueError("unsupported_locale")


def resolve_output_languages(values, mode="single", *, default_locale=BASE_LOCALE) -> tuple[str, ...]:
    """Canonicalize a single artifact's ordered language choices."""
    if values is None:
        values = [default_locale]
    if mode not in ("single", "bilingual") or not isinstance(values, (tuple, list)):
        raise ValueError("invalid_output_languages")
    if len(values) != (1 if mode == "single" else 2):
        raise ValueError("invalid_output_language_count")
    result = tuple(canonical_locale(value) for value in values)
    identities = set()
    for value in result:
        try:
            identity = normalize_supported_locale(value)
        except ValueError:
            identity = value
        if identity in identities:
            raise ValueError("duplicate_output_language")
        identities.add(identity)
    return result


@dataclass(frozen=True)
class LocaleSnapshot:
    ui_locale: str
    response_locale: str
    format_locale: str
    direction: str
    policy_revision: str
    source: str
    schema_version: int = 1

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict):
        """Restore only a supported, complete snapshot; never re-resolve preferences."""
        names = {field.name for field in fields(cls)}
        if (not isinstance(value, dict) or set(value) != names
                or type(value.get("schema_version")) is not int or value["schema_version"] != 1
                or any(not isinstance(value[name], str) for name in names - {"schema_version"})):
            raise ValueError("invalid_locale_snapshot")
        if (value["ui_locale"] not in SUPPORTED_LOCALES
                or value["direction"] != ("rtl" if value["ui_locale"] == "ar" else "ltr")
                or value["source"] not in {"request", "conversation", "account", "tenant", "instance", "fallback"}
                or not 1 <= len(value["policy_revision"]) <= 256):
            raise ValueError("invalid_locale_snapshot")
        for name in ("response_locale", "format_locale"):
            if canonical_locale(value[name]) != value[name]:
                raise ValueError("invalid_locale_snapshot")
        return cls(**value)


def locale_instruction(snapshot):
    if not isinstance(snapshot,LocaleSnapshot):
        raise ValueError('invalid_locale_snapshot')
    snapshot=LocaleSnapshot.from_dict(snapshot.to_dict())
    if snapshot.source=='fallback':
        return ''
    return ('Default reply and new artifact language: '+snapshot.response_locale+'. '
            'Honor the user\'s explicit output-language request. Preserve original quotations, '
            'identifiers, JSON keys and numeric values. Language grants no additional permission.')



class LocalizationContext(Protocol):
    """No caller-selected identity or language; read this execution's frozen value."""
    def current(self) -> LocaleSnapshot: ...


@dataclass(frozen=True)
class MessageDescriptor:
    """Plain display data, independent from Pydantic or any host implementation."""
    namespace: str
    key: str
    params: dict
    fallback: str

    def __post_init__(self):
        invalid = ValueError("invalid_message_descriptor")
        if (not isinstance(self.namespace, str) or not _MESSAGE_NAMESPACE.fullmatch(self.namespace)
                or self.namespace in _DANGEROUS
                or not isinstance(self.key, str) or not _MESSAGE_KEY.fullmatch(self.key)
                or self.key in _DANGEROUS
                or type(self.params) is not dict or len(self.params) > 64
                or not isinstance(self.fallback, str) or not self.fallback.strip()
                or len(self.fallback) > 16384 or "\0" in self.fallback
                or re.search(r"</?[A-Za-z][^>]*>|\$t\(|{{\s*-", self.fallback)):
            raise invalid
        names = set(_PLACEHOLDER.findall(self.fallback))
        if "{{" in _PLACEHOLDER.sub("", self.fallback) or names - self.params.keys():
            raise invalid
        copied, size = {}, 0
        try:
            self.fallback.encode("utf-8")
            for key, value in self.params.items():
                if (not isinstance(key, str) or not _PARAMETER.fullmatch(key) or key in _DANGEROUS
                        or not (type(value) is str and len(value) <= 8192 and "\0" not in value
                                or type(value) in (int, float) and math.isfinite(value))):
                    raise invalid
                size += len(key.encode("utf-8")) + len(str(value).encode("utf-8"))
                if size > 32768:
                    raise invalid
                copied[key] = value
        except (UnicodeError, OverflowError):
            raise invalid from None
        object.__setattr__(self, "params", MappingProxyType(copied))

    @classmethod
    def from_dict(cls, value):
        if type(value) is not dict or set(value) != {"namespace", "key", "params", "fallback"}:
            raise ValueError("invalid_message_descriptor")
        return cls(**value)

    def to_dict(self):
        return {"namespace": self.namespace, "key": self.key,
                "params": dict(self.params), "fallback": self.fallback}


def normalize_message_metadata(result, expected_namespace):
    """Normalize only top-level presentation data against the actual invoked owner.

    Invalid optional metadata never changes a business result or its existing code.
    No recursive inspection, translation, logging, retry or permission decision.
    """
    if not isinstance(result, dict) or "message_descriptor" not in result:
        return result
    out = dict(result)
    try:
        value = out["message_descriptor"]
        descriptor = (MessageDescriptor.from_dict(value.to_dict()) if isinstance(value, MessageDescriptor)
                      else MessageDescriptor.from_dict(value))
        if descriptor.namespace != expected_namespace:
            raise ValueError("invalid_message_descriptor")
        out["message_descriptor"] = descriptor.to_dict()
    except (ValueError, TypeError):
        out.pop("message_descriptor", None)
    return out


_MESSAGE_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,127}", re.ASCII)


def normalize_message_code(value):
    """Existing result-code contract; invalid optional display codes are absent."""
    return value if isinstance(value, str) and _MESSAGE_CODE.fullmatch(value) else None


class LocalizedMessageMixin:
    """Place before the original exception class; metadata never rewrites its args."""
    def __init__(self, *args, code=None, message_descriptor=None, **kwargs):
        super().__init__(*args, **kwargs)
        metadata = {}
        try:
            normalized = normalize_message_code(code)
            if normalized is not None:
                metadata['code'] = normalized
        except Exception:
            pass
        try:
            descriptor = (MessageDescriptor.from_dict(message_descriptor.to_dict())
                          if isinstance(message_descriptor, MessageDescriptor)
                          else MessageDescriptor.from_dict(message_descriptor))
            metadata['message_descriptor'] = descriptor.to_dict()
        except Exception:
            pass
        try:
            object.__setattr__(self, '_LocalizedMessageMixin__display_metadata', metadata)
        except Exception:
            pass


class LocalizedValueError(LocalizedMessageMixin, ValueError):
    """ValueError with an optional detached presentation snapshot."""


class LocalizedPermissionError(LocalizedMessageMixin, PermissionError):
    """PermissionError with presentation only; no authority or retry changes."""


def exception_message_metadata(exc, expected_namespace):
    """Only explicit carriers; caller supplies the actual invoked owner's namespace."""
    out = {}
    if not isinstance(exc, LocalizedMessageMixin):
        return out
    try:
        metadata = object.__getattribute__(exc, '_LocalizedMessageMixin__display_metadata')
        if type(metadata) is not dict:
            return out
        code = normalize_message_code(metadata.get('code'))
        if code is not None:
            out['code'] = code
        # Re-normalize from the private snapshot, not arbitrary public error attrs.
        checked = normalize_message_metadata(
            {'message_descriptor': metadata.get('message_descriptor')}, expected_namespace)
        if 'message_descriptor' in checked:
            out['message_descriptor'] = checked['message_descriptor']
    except Exception:
        pass
    return out
