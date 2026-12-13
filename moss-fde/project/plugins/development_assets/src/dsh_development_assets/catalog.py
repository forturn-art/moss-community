"""Pure, in-memory projection of authorized development asset records.

This module validates and indexes data supplied by its caller. It does not
read files, access a database, perform network requests, or enforce access
control. Callers must provide an already-authorized and sanitized projection.
"""

from __future__ import annotations

import hashlib
import json
import math
from types import MappingProxyType
from typing import Any


_REQUIRED_FIELDS = {
    "id",
    "name",
    "category",
    "summary",
    "publicEntry",
    "source",
    "verification",
}
_OPTIONAL_FIELDS = {
    "purposeTags",
    "serviceKeys",
    "errorCodes",
    "failureModes",
    "details",
}
_ALLOWED_FIELDS = _REQUIRED_FIELDS | _OPTIONAL_FIELDS
_STRING_LIST_FIELDS = ("purposeTags", "serviceKeys", "errorCodes", "failureModes")
_SOURCE_FIELDS = {"revision", "sha256", "reference"}
_VERIFICATION_FIELDS = {"runtime"}
_SHA256_LENGTH = 64


class CatalogError(ValueError):
    """A safe, stable catalog error that never includes submitted values."""

    __slots__ = ("code", "index")

    def __init__(self, code: str, index: int | None = None) -> None:
        self.code = code
        self.index = index
        message = code if index is None else f"{code} (index={index})"
        super().__init__(message)


def _fail(code: str, index: int | None = None) -> None:
    raise CatalogError(code, index)


def _clone_json(value: Any, index: int, active: set[int] | None = None) -> Any:
    """Validate and copy JSON values without invoking custom copy hooks."""

    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            _fail("invalid_json", index)
        return value

    if type(value) not in (list, dict):
        _fail("invalid_json", index)

    if active is None:
        active = set()
    identity = id(value)
    if identity in active:
        _fail("invalid_json", index)

    active.add(identity)
    try:
        if type(value) is list:
            return [_clone_json(item, index, active) for item in value]

        copied: dict[str, Any] = {}
        for key, item in value.items():
            if type(key) is not str:
                _fail("invalid_json", index)
            copied[key] = _clone_json(item, index, active)
        return copied
    finally:
        active.remove(identity)


def _require_string(record: dict[str, Any], field: str, index: int, *, nonempty: bool = False) -> str:
    value = record.get(field)
    if type(value) is not str or (nonempty and not value):
        _fail("invalid_field_type", index)
    return value


def _normalize_record(record: Any, index: int) -> dict[str, Any]:
    if type(record) is not dict:
        _fail("invalid_record", index)

    fields = set(record)
    if not _REQUIRED_FIELDS <= fields:
        _fail("missing_field", index)
    if not fields <= _ALLOWED_FIELDS:
        _fail("unknown_field", index)

    asset_id = _require_string(record, "id", index, nonempty=True)
    name = _require_string(record, "name", index, nonempty=True)
    category = _require_string(record, "category", index, nonempty=True)
    summary = _require_string(record, "summary", index)
    public_entry = _require_string(record, "publicEntry", index)

    source = record.get("source")
    if type(source) is not dict:
        _fail("invalid_field_type", index)
    if set(source) != _SOURCE_FIELDS:
        _fail("invalid_source", index)
    source_revision = source.get("revision")
    source_sha256 = source.get("sha256")
    source_reference = source.get("reference")
    if (
        type(source_revision) is not str
        or not source_revision
        or type(source_sha256) is not str
        or len(source_sha256) != _SHA256_LENGTH
        or any(character not in "0123456789abcdef" for character in source_sha256)
        or type(source_reference) is not str
        or not source_reference
    ):
        _fail("invalid_source", index)

    verification = record.get("verification")
    if type(verification) is not dict or set(verification) != _VERIFICATION_FIELDS:
        _fail("invalid_verification", index)
    runtime = verification.get("runtime")
    if type(runtime) is not str:
        _fail("invalid_verification", index)

    normalized: dict[str, Any] = {
        "id": asset_id,
        "name": name,
        "category": category,
        "summary": summary,
        "publicEntry": public_entry,
        "source": {
            "revision": source_revision,
            "sha256": source_sha256,
            "reference": source_reference,
        },
        "verification": {"runtime": runtime},
    }

    for field in _STRING_LIST_FIELDS:
        values = record.get(field, [])
        if type(values) is not list or any(type(item) is not str for item in values):
            _fail("invalid_field_type", index)
        normalized[field] = values

    details = record.get("details", {})
    if type(details) is not dict:
        _fail("invalid_field_type", index)
    normalized["details"] = details
    return normalized


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _detail_value_strings(value: Any) -> list[str]:
    """Return textual JSON values while deliberately ignoring every key."""

    if type(value) is dict:
        result: list[str] = []
        for nested_value in value.values():
            result.extend(_detail_value_strings(nested_value))
        return result
    if type(value) is list:
        result = []
        for nested_value in value:
            result.extend(_detail_value_strings(nested_value))
        return result
    if value is None or type(value) in (str, bool, int, float):
        return [_canonical_json(value)]
    return []


class CatalogSnapshot:
    """An immutable-by-interface, searchable snapshot of catalog records."""

    __slots__ = ("_serialized", "_ids", "_categories", "_search_text", "_index", "_revision")

    def __init__(self, records: Any) -> None:
        if type(records) is not list:
            _fail("invalid_records")

        normalized: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for index, submitted_record in enumerate(records):
            try:
                copied_record = _clone_json(submitted_record, index)
            except RecursionError:
                _fail("invalid_json", index)
            item = _normalize_record(copied_record, index)
            asset_id = item["id"]
            if asset_id in seen_ids:
                _fail("duplicate_id", index)
            seen_ids.add(asset_id)
            normalized.append(item)

        try:
            canonical_snapshot = _canonical_json(normalized)
            serialized = tuple(_canonical_json(item) for item in normalized)
            search_text = tuple(
                "\n".join(
                    [
                        item["name"],
                        item["category"],
                        item["summary"],
                        item["id"],
                        item["publicEntry"],
                        *item["purposeTags"],
                        *item["serviceKeys"],
                        *item["errorCodes"],
                        *item["failureModes"],
                        *_detail_value_strings(item["details"]),
                    ]
                ).casefold()
                for item in normalized
            )
            revision = hashlib.sha256(canonical_snapshot.encode("utf-8")).hexdigest()
        except (TypeError, ValueError, RecursionError, UnicodeEncodeError):
            _fail("invalid_json")

        self._serialized = serialized
        self._ids = tuple(item["id"] for item in normalized)
        self._categories = tuple(item["category"] for item in normalized)
        self._search_text = search_text
        self._index = MappingProxyType({asset_id: index for index, asset_id in enumerate(self._ids)})
        self._revision = revision

    @property
    def revision(self) -> str:
        """SHA-256 fingerprint of the normalized projection snapshot."""

        return self._revision

    def _check_expected_revision(self, expected_revision: Any) -> None:
        if expected_revision is None:
            return
        if type(expected_revision) is not str:
            _fail("invalid_expected_revision")
        if expected_revision != self._revision:
            _fail("source_revision_changed")

    def query(
        self,
        query: str = "",
        category: str | None = None,
        page: int = 1,
        page_size: int = 20,
        expected_revision: str | None = None,
    ) -> dict[str, Any]:
        """Search and paginate the records in this snapshot."""

        if type(query) is not str:
            _fail("invalid_query")
        if category is not None and type(category) is not str:
            _fail("invalid_category")
        if type(page) is not int or page < 1:
            _fail("invalid_page")
        if type(page_size) is not int or not 1 <= page_size <= 100:
            _fail("invalid_page_size")
        self._check_expected_revision(expected_revision)

        needle = query.strip().casefold()
        matching_indices = [
            index
            for index, search_text in enumerate(self._search_text)
            if (category is None or self._categories[index] == category)
            and (not needle or needle in search_text)
        ]
        total = len(matching_indices)
        start = (page - 1) * page_size
        selected = matching_indices[start : start + page_size]
        items = [json.loads(self._serialized[index]) for index in selected]
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "revision": self._revision,
        }

    def get(self, asset_id: str, expected_revision: str | None = None) -> dict[str, Any]:
        """Return a fresh copy of a complete record from this snapshot."""

        if type(asset_id) is not str:
            _fail("invalid_id")
        self._check_expected_revision(expected_revision)
        index = self._index.get(asset_id)
        if index is None:
            _fail("asset_not_found")
        return json.loads(self._serialized[index])

    def ai_view(self, asset_id: str, expected_revision: str | None = None) -> dict[str, Any]:
        """Return the same complete record and source used by the human view."""

        return self.get(asset_id, expected_revision=expected_revision)
