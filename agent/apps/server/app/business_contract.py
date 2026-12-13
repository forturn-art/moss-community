"""Stable service/action declarations shared by governance, execution and upgrade review."""
import hashlib
import json
import re

IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9._-]{0,95}")
OBJECT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
EFFECTS = {"read", "trace", "detail", "export", "report", "manage", "write"}
ACTION_FIELDS = {
    "id", "label", "entry", "operation", "effect", "resource", "granularity", "purpose",
    "recipient", "semantic", "authority", "object_field", "credential_use", "subject", "when",
}


def signature(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def _id(value):
    return isinstance(value, str) and bool(IDENTIFIER.fullmatch(value))


def _label(value):
    return isinstance(value, str) and 0 < len(value.strip()) <= 120


def contract(metadata):
    """Only explicit service declarations participate. Presentation and package version do not grant."""
    spec = metadata.get("business_service")
    if spec is None:
        return None
    if (not isinstance(spec, dict) or set(spec) != {"id", "label", "actions"}
            or not _id(spec["id"]) or not _label(spec["label"])
            or not isinstance(spec["actions"], list) or not 1 <= len(spec["actions"]) <= 48):
        raise ValueError("invalid_business_service")
    actions = {}
    routes = {}
    for item in spec["actions"]:
        if not isinstance(item, dict) or set(item) - ACTION_FIELDS or not _label(item.get("label")):
            raise ValueError("invalid_business_action")
        strings = ACTION_FIELDS - {"label", "when"}
        if not all(_id(item.get(key)) for key in strings):
            raise ValueError("invalid_business_action")
        if (item["effect"] not in EFFECTS or item["operation"] not in ("query", "invoke")
                or item["subject"] != "account"
                or item["recipient"] not in ("self", "designated")
                or (item["effect"] == "report") != (item["recipient"] == "designated")
                or item["id"] in actions):
            raise ValueError("invalid_business_action")
        when = item.get("when", {})
        if not isinstance(when, dict) or len(when) > 1 or any(
                not _id(k) or type(v) is not bool for k, v in when.items()):
            raise ValueError("invalid_business_selector")
        # Discriminators partition one entry completely; a broad fallback would mask a sensitive operation.
        route = routes.setdefault((item["operation"], item["entry"]), [])
        if any(not when or not prior or set(prior) != set(when) or prior == when for prior in route):
            raise ValueError("ambiguous_business_action")
        route.append(when)
        semantics = {k: v for k, v in item.items() if k not in {"label", "id"}}
        actions[item["id"]] = {**item, "digest": signature(semantics)}
    return {"id": spec["id"], "label": spec["label"], "actions": actions}


def difference(previous, candidate):
    old = previous["actions"] if previous else {}
    new = candidate["actions"] if candidate else {}
    same_service = bool(previous and candidate and previous["id"] == candidate["id"])
    same = sorted(k for k in old.keys() & new.keys() if same_service and old[k]["digest"] == new[k]["digest"])
    changed = sorted((old.keys() & new.keys()) - set(same))
    return {"retained": same, "added": sorted(new.keys() - old.keys()), "removed": sorted(old.keys() - new.keys()),
            "changed": changed, "service_changed": bool(previous and (not candidate or not same_service))}


def select_request(spec, operation, payload):
    if not isinstance(payload, dict):
        raise PermissionError("business_action_unknown")
    entry = payload.get("action", operation)
    matches = [a for a in spec["actions"].values() if a["operation"] == operation and a["entry"] == entry
               and all(payload.get(k, False) is v for k, v in a.get("when", {}).items())]
    if len(matches) != 1:
        raise PermissionError("business_action_unknown")
    action = matches[0]
    objects = payload.get(action["object_field"])
    if (not isinstance(objects, list) or not 1 <= len(objects) <= 100
            or any(not isinstance(v, str) or not OBJECT_ID.fullmatch(v) for v in objects)
            or len(set(objects)) != len(objects)):
        raise PermissionError("business_object_scope_required")
    recipient = payload.get("recipient")
    if action["recipient"] == "designated":
        if not isinstance(recipient, str) or not OBJECT_ID.fullmatch(recipient):
            raise PermissionError("business_recipient_required")
    elif recipient is not None:
        raise PermissionError("business_recipient_denied")
    if "purpose" in payload and payload["purpose"] != action["purpose"]:
        raise PermissionError("business_purpose_denied")
    return action, objects, recipient


