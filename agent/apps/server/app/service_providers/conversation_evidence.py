"""Account-scoped, minimal conversation evidence for in-process plugins."""
from __future__ import annotations

import base64
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import threading

from dsh_plugin_runtime.host import HostError, require_principal
from dsh_plugin_runtime.public_services import ServiceDescriptor

from .source_files import MAX_CHUNK_BYTES, MAX_SOURCE_BYTES, FileSourceService


CORDIS_OWNER = 'platform-conversation-evidence'
DEPENDENCIES = ('platform.files.source.v1',)
DESCRIPTORS = (
    ServiceDescriptor(
        "platform.conversation.evidence.v1",
        "conversation_evidence",
        "platform.conversation",
        "request",
    ),
)

MAX_CAPTURE_MATERIAL_BYTES = 128 * 1024
MAX_CAPTURE_MATERIAL_COUNT = 50
MAX_CONTEXT_JSON_BYTES = 48 * 1024
MAX_EXTRACTION_ITEMS = 20
MAX_EXTRACTION_BYTES = 16 * 1024
MAX_CAPTURE_EXTRACTION_RESULTS = 8
_FILE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}\Z")
_SHA256 = re.compile(r"[a-fA-F0-9]{64}\Z")
_SAFE_SOURCE_ERRORS = {
    "source_not_found",
    "source_not_ready",
    "source_unavailable",
    "source_changed",
    "source_too_large",
    "request_timeout",
    "request_cancelled",
    "invalid_source_ref",
}


def _utc_iso(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")
    except (OverflowError, OSError, ValueError):
        return None


def _run_id_from_meta(meta):
    try:
        value = json.loads(meta or "{}")
    except (TypeError, ValueError):
        return None
    return value.get("run_id") if isinstance(value, dict) else None


def _json_object(value):
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return None
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _sha256(value):
    return value.lower() if isinstance(value, str) and _SHA256.fullmatch(value) else None


class ConversationEvidenceService:
    """Return bounded messages and materials tied to the authenticated account."""

    def __init__(self, db_path=None, files_root=None, file_sources=None):
        from ..store import DB_PATH, FILES_DIR

        self._db_path = Path(db_path or DB_PATH).resolve()
        root = files_root or (FILES_DIR if self._db_path == Path(DB_PATH).resolve()
                              else self._db_path.parent / "files")
        self._file_sources = file_sources if file_sources is not None else FileSourceService(self._db_path, root)
        self._owns_file_sources = file_sources is None
        self._lifetime_lock = threading.RLock()
        self._closed = False
        self._source_closed = False

    def close(self):
        with self._lifetime_lock:
            self._closed = True
            if self._source_closed:return
            if self._owns_file_sources:self._file_sources.close()
            self._source_closed = True

    def capture(self, request, principal):
        from dsh_plugin_runtime.execution_scope import require_execution_active
        with self._lifetime_lock:
            if self._closed:raise ValueError('evidence_service_closed')
            require_execution_active()
            result=self._capture(request,principal)
            require_execution_active()
            return result

    def _capture(self, request, principal):
        """Return a bounded evidence package; caller identity always comes from the host."""
        require_principal(principal)
        allowed = {"conversation_id", "run_id", "message_id", "context_turns", "material_mode"}
        if (not isinstance(request, dict)
                or set(request) - allowed
                or "conversation_id" not in request):
            raise ValueError("invalid_evidence_request")

        conversation_id = request.get("conversation_id")
        run_supplied = "run_id" in request
        run_id = request.get("run_id") if run_supplied else None
        message_id = request.get("message_id")
        context_turns = request.get("context_turns", 1)
        material_mode = request.get("material_mode", "inline")
        if (not self._valid_id(conversation_id)
                or (run_supplied and not self._valid_id(run_id))
                or (message_id is not None and not self._valid_id(message_id))
                or (not run_supplied and message_id is None)
                or type(context_turns) is not int or context_turns not in (1, 2, 3)
                or material_mode not in ("inline", "references")):
            raise ValueError("invalid_evidence_request")

        extended = (not run_supplied or "context_turns" in request or "material_mode" in request)
        try:
            records = self._read_records(
                conversation_id, run_id, message_id, run_supplied, context_turns,
                extended, principal
            )
        except ValueError:
            raise
        except sqlite3.Error:
            raise ValueError("evidence_unavailable") from None

        run = records["run"]
        owner_verified = records["owner_verified"]
        missing = [
            {"item": "ocr_process", "reason": "not_provided"},
            {"item": "complete_execution_log", "reason": "not_provided"},
        ]
        raw_messages = records["messages"] if owner_verified else []
        if not owner_verified:
            missing.append({"item": "messages", "reason": "conversation_owner_unverified"})

        context = None
        if extended:
            messages, context = self._public_context_messages(
                raw_messages, context_turns, records["context"]
            )
        else:
            # Preserve the legacy capture contract, including its complete message body.
            messages = [self._public_message(row) for row in raw_messages]

        if extended and context is not None:
            if context["earlier_messages_omitted"]:
                missing.append({"item": "conversation_context", "reason": "earlier_messages_omitted"})
            if context["message_cap_reached"]:
                missing.append({"item": "conversation_context", "reason": "message_cap"})
            if context["content_truncated"]:
                missing.append({"item": "conversation_content", "reason": "content_truncated"})
        if run is None:
            missing.append({"item": "run", "reason": "run_not_available"})
        elif owner_verified and records["reply"] is None:
            reason = ("ambiguous_persisted_reply"
                      if message_id is None and run.get("reply_ambiguous")
                      else "not_persisted")
            missing.append({"item": "assistant_reply", "reason": reason})

        refs = []
        if owner_verified:
            refs, ref_missing = self._material_refs_for_capture(records, raw_messages)
            missing.extend(ref_missing)
            if material_mode == "references":
                materials, material_missing = self._describe_materials(refs, principal)
            else:
                materials, material_missing = self._read_materials(
                    refs, principal, verify_execution=extended
                )
            missing.extend(material_missing)
        else:
            materials = []

        if material_mode == "references" and extended and owner_verified:
            if not any(item.get("extraction_results") for item in materials):
                missing.append({
                    "item": "historical_extraction_results",
                    "reason": "not_available",
                })

        if not run_supplied and owner_verified:
            source = {
                "conversation_id": conversation_id,
                "run_id": None,
                "message_id": records["reply"]["id"],
                "relation": ("assistant_reply_with_adjacent_user"
                             if len(raw_messages) > 1 and raw_messages[-2]["role"] == "user"
                             else "assistant_reply"),
            }
        else:
            source = {
                "conversation_id": conversation_id,
                "run_id": run_id,
                "message_id": records["reply"]["id"] if records["reply"] is not None else None,
                "relation": ("assistant_reply_with_adjacent_user"
                             if records["reply"] is not None and len(raw_messages) > 1
                             and raw_messages[-2]["role"] == "user"
                             else "assistant_reply" if records["reply"] is not None else "run_only"),
            }

        package = {
            "source": source,
            "messages": messages,
            "run_summary": self._run_summary(run) if run is not None else None,
            "materials": materials,
            "missing": self._dedupe_missing(missing),
            "captured_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        if extended:
            package["context"] = context
        package["digest"] = hashlib.sha256(
            json.dumps(package, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return package

    @staticmethod
    def _valid_id(value):
        return isinstance(value, str) and bool(value.strip()) and len(value) <= 200

    @staticmethod
    def _dedupe_missing(items):
        result, seen = [], set()
        for item in items:
            if not isinstance(item, dict):
                continue
            key = (item.get("item"), item.get("reason"))
            if key in seen:
                continue
            seen.add(key)
            result.append(item)
        return result

    def _read_records(self, conversation_id, run_id, message_id, run_supplied,
                      context_turns, extended, principal):
        uri = self._db_path.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            conversation = db.execute(
                "SELECT id, tenant, owner_account_id FROM conversation WHERE id=? AND tenant=?",
                (conversation_id, principal.tenant_id),
            ).fetchone()
            if conversation is None:
                raise ValueError("evidence_not_found")

            run = None
            if run_supplied:
                row = db.execute(
                    "SELECT id, conversation_id, tenant, account_id, started, finished, status "
                    "FROM conversation_run WHERE id=? AND conversation_id=? AND tenant=? AND account_id=?",
                    (run_id, conversation_id, principal.tenant_id, principal.account_id),
                ).fetchone()
                if row is None:
                    raise ValueError("evidence_not_found")
                run = dict(row)

            owner_account_id = conversation["owner_account_id"]
            if not owner_account_id:
                if run_supplied:
                    return {
                        "run": run,
                        "owner_verified": False,
                        "reply": None,
                        "messages": [],
                        "context": {},
                        "runs": {},
                    }
                raise ValueError("evidence_not_found")
            if owner_account_id != principal.account_id:
                raise ValueError("evidence_not_found")

            if run_supplied:
                output_row = db.execute(
                    "SELECT output FROM conversation_run "
                    "WHERE id=? AND conversation_id=? AND tenant=? AND account_id=?",
                    (run_id, conversation_id, principal.tenant_id, principal.account_id),
                ).fetchone()
                if output_row is None:
                    raise ValueError("evidence_not_found")
                run["output"] = output_row["output"]

            reply_id = message_id
            if run_supplied and reply_id is None:
                candidates = db.execute(
                    "SELECT id, meta FROM message WHERE conversation_id=? AND role='assistant' ORDER BY rowid",
                    (conversation_id,),
                ).fetchall()
                matching = [row["id"] for row in candidates
                            if _run_id_from_meta(row["meta"]) == run_id]
                if len(matching) > 1:
                    run["reply_ambiguous"] = True
                    reply_id = None
                else:
                    reply_id = matching[0] if matching else None

            reply = None
            messages = []
            context = {}
            if reply_id is not None:
                row = db.execute(
                    "SELECT rowid AS position, id, role, content, created_at, meta FROM message "
                    "WHERE conversation_id=? AND id=?",
                    (conversation_id, reply_id),
                ).fetchone()
                if (row is None or row["role"] != "assistant"
                        or (run_supplied and _run_id_from_meta(row["meta"]) != run_id)):
                    raise ValueError("evidence_not_found")
                reply = dict(row)
                if extended:
                    messages, context = self._select_context_rows(
                        db, conversation_id, row, context_turns
                    )
                else:
                    preceding = db.execute(
                        "SELECT rowid AS position, id, role, content, created_at, meta FROM message "
                        "WHERE conversation_id=? AND rowid<? "
                        "ORDER BY rowid DESC LIMIT 1",
                        (conversation_id, row["position"]),
                    ).fetchone()
                    selected = [dict(preceding)] if preceding is not None and preceding["role"] == "user" else []
                    messages = selected + [reply]

            if not run_supplied and reply is None:
                raise ValueError("evidence_not_found")

            runs = {run_id: run} if run_supplied else {}
            for item in messages:
                if item["role"] != "assistant":
                    continue
                linked_run = _run_id_from_meta(item.get("meta"))
                if not self._valid_id(linked_run) or linked_run in runs:
                    continue
                linked = db.execute(
                    "SELECT id, conversation_id, tenant, account_id, started, finished, status, output "
                    "FROM conversation_run WHERE id=? AND conversation_id=? AND tenant=? AND account_id=?",
                    (linked_run, conversation_id, principal.tenant_id, principal.account_id),
                ).fetchone()
                if linked is not None:
                    runs[linked_run] = dict(linked)

            return {
                "run": run,
                "owner_verified": True,
                "reply": reply,
                "messages": messages,
                "context": context,
                "runs": runs,
            }

    @staticmethod
    def _select_context_rows(db, conversation_id, reply, context_turns):
        """Select complete user-started rounds without reading unselected message bodies."""
        target_position = reply["position"]
        user_rows = db.execute(
            "SELECT rowid AS position, id FROM message "
            "WHERE conversation_id=? AND role='user' AND rowid<? "
            "ORDER BY rowid DESC LIMIT ?",
            (conversation_id, target_position, context_turns),
        ).fetchall()
        users = list(reversed([dict(row) for row in user_rows]))
        selected = []
        selected_turns = []
        partial_turn_user_ids = []
        incomplete_turn_user_ids = []
        message_cap_reached = False

        def _turn_count(start_position, end_position):
            return db.execute(
                "SELECT COUNT(*) FROM message WHERE conversation_id=? AND rowid>=? AND rowid<? "
                "AND role IN ('user','assistant')",
                (conversation_id, start_position, end_position),
            ).fetchone()[0]

        def _turn_rows(start_position, end_position):
            rows = db.execute(
                "SELECT rowid AS position, id, role FROM message "
                "WHERE conversation_id=? AND rowid>=? AND rowid<? "
                "AND role IN ('user','assistant') ORDER BY rowid",
                (conversation_id, start_position, end_position),
            ).fetchall()
            return [dict(row) for row in rows]

        round_specs = []
        for index, user in enumerate(users):
            end_position = users[index + 1]["position"] if index + 1 < len(users) else target_position
            round_specs.append((user, end_position, _turn_count(user["position"], end_position)))

        if round_specs:
            target_user, _, target_count = round_specs[-1]
            if target_count + 1 <= 6:
                target_rows = _turn_rows(target_user["position"], target_position)
                selected.extend(target_rows)
                selected_turns.append(target_user["id"])
            else:
                # Preserve the user boundary and the most recent replies before the target.
                assistants = db.execute(
                    "SELECT rowid AS position, id, role FROM message "
                    "WHERE conversation_id=? AND rowid>=? AND rowid<? AND role='assistant' "
                    "ORDER BY rowid DESC LIMIT 4",
                    (conversation_id, target_user["position"], target_position),
                ).fetchall()
                selected.extend([{
                    "position": target_user["position"],
                    "id": target_user["id"],
                    "role": "user",
                }])
                selected.extend(reversed([dict(row) for row in assistants]))
                selected_turns.append(target_user["id"])
                partial_turn_user_ids.append(target_user["id"])
                message_cap_reached = True

            if not partial_turn_user_ids:
                for user, end_position, turn_count in reversed(round_specs[:-1]):
                    if len(selected) + turn_count + 1 > 6:
                        message_cap_reached = True
                        break
                    turn_rows = _turn_rows(user["position"], end_position)
                    selected = turn_rows + selected
                    selected_turns.insert(0, user["id"])

        # Mark persisted user-started rounds with no assistant reply as incomplete.
        if selected_turns:
            for index, user in enumerate(users):
                if user["id"] not in selected_turns:
                    continue
                end_position = users[index + 1]["position"] if index + 1 < len(users) else target_position
                assistant_count = db.execute(
                    "SELECT COUNT(*) FROM message WHERE conversation_id=? AND rowid>=? AND rowid<? "
                    "AND role='assistant'",
                    (conversation_id, user["position"], end_position),
                ).fetchone()[0]
                is_target_round = index == len(users) - 1
                if not assistant_count and not is_target_round:
                    incomplete_turn_user_ids.append(user["id"])

        total_prior = db.execute(
            "SELECT COUNT(*) FROM message WHERE conversation_id=? AND rowid<? "
            "AND role IN ('user','assistant')",
            (conversation_id, target_position),
        ).fetchone()[0]
        selected_prior_ids = {item["id"] for item in selected}
        omitted_count = max(0, total_prior - len(selected_prior_ids))
        message_cap_reached = message_cap_reached or bool(partial_turn_user_ids)

        selected_ids = [item["id"] for item in selected] + [reply["id"]]
        placeholders = ",".join("?" for _ in selected_ids)
        content_rows = db.execute(
            "SELECT rowid AS position, id, role, content, created_at, meta FROM message "
            f"WHERE conversation_id=? AND id IN ({placeholders}) ORDER BY rowid",
            (conversation_id, *selected_ids),
        ).fetchall()
        context = {
            "requested_turns": context_turns,
            "included_turn_count": len(selected_turns),
            "fully_included_turn_count": len(selected_turns) - len(partial_turn_user_ids),
            "partial_turn_user_ids": partial_turn_user_ids,
            "incomplete_turn_user_ids": incomplete_turn_user_ids,
            "message_cap_reached": message_cap_reached,
            "omitted_message_count": omitted_count,
            "earlier_messages_omitted": omitted_count > 0,
        }
        return [dict(row) for row in content_rows], context

    @staticmethod
    def _public_message(row):
        return {
            "message_id": row["id"],
            "role": row["role"],
            "content": row["content"] if isinstance(row["content"], str) else "",
            "created_at": row["created_at"],
        }

    @staticmethod
    def _public_context_messages(rows, context_turns, source_context):
        messages = [ConversationEvidenceService._public_message(row) for row in rows]
        if not rows:
            return messages, {
                "requested_turns": context_turns,
                "included_turn_count": 0,
                "fully_included_turn_count": 0,
                "partial_turn_user_ids": [],
                "incomplete_turn_user_ids": [],
                "message_cap_reached": False,
                "omitted_message_count": source_context.get("omitted_message_count", 0),
                "start_message_id": None,
                "end_message_id": None,
                "included_message_ids": [],
                "earlier_messages_omitted": bool(source_context.get("earlier_messages_omitted")),
                "content_truncated": False,
                "truncated_message_ids": [],
            }

        # Reserve the bounded envelope for messages and metadata; prioritize the target.
        blank = [dict(item, content="") for item in messages]
        budgeted = list(blank)
        truncated = []
        for index in range(len(messages) - 1, -1, -1):
            content = messages[index]["content"]
            low, high, best = 0, len(content), 0
            while low <= high:
                middle = (low + high) // 2
                budgeted[index]["content"] = content[:middle]
                size = len(json.dumps(
                    budgeted, ensure_ascii=False, separators=(",", ":")
                ).encode("utf-8"))
                if size <= MAX_CONTEXT_JSON_BYTES:
                    best = middle
                    low = middle + 1
                else:
                    high = middle - 1
            budgeted[index]["content"] = content[:best]
            if best < len(content):
                truncated.append(messages[index]["message_id"])
        truncated.reverse()
        context = {
            **source_context,
            "start_message_id": budgeted[0]["message_id"],
            "end_message_id": budgeted[-1]["message_id"],
            "included_message_ids": [item["message_id"] for item in budgeted],
            "content_truncated": bool(truncated),
            "truncated_message_ids": truncated,
        }
        return budgeted, context

    @staticmethod
    def _run_summary(run):
        if run is None:
            return None
        started = run.get("started")
        finished = run.get("finished")
        elapsed = None
        if (not isinstance(started, bool) and isinstance(started, (int, float))
                and not isinstance(finished, bool) and isinstance(finished, (int, float))):
            elapsed = round(max(0, finished - started), 3)
        allowed_status = {"running", "ok", "done", "needs_input", "partial", "failed", "cancelled", "interrupted"}
        status = run.get("status")
        return {
            "status": status if status in allowed_status else "unknown",
            "started_at": _utc_iso(started),
            "finished_at": _utc_iso(finished),
            "elapsed": elapsed,
        }

    @staticmethod
    def _safe_position(value):
        if not isinstance(value, dict):
            return {}
        result = {}
        for key in ("page", "start", "end", "offset", "row", "column", "slide", "shape",
                    "image", "image_index", "body_index"):
            item = value.get(key)
            if isinstance(item, bool):
                continue
            if isinstance(item, int) and item >= 0:
                result[key] = item
        for key in ("sheet", "range", "part", "scope", "cell", "kind"):
            item = value.get(key)
            if isinstance(item, str) and item and len(item) <= 200:
                result[key] = item
        bbox = value.get("bbox")
        if isinstance(bbox, dict):
            safe_bbox = {}
            for key in ("x0", "top", "x1", "bottom"):
                item = bbox.get(key)
                if (not isinstance(item, bool) and isinstance(item, (int, float))
                        and math.isfinite(item)):
                    safe_bbox[key] = item
            if safe_bbox:
                result["bbox"] = safe_bbox
        return result

    @classmethod
    def _safe_extraction(cls, value):
        if (not isinstance(value, dict) or type(value.get("schema_version")) is not int
                or value.get("schema_version") != 1
                or value.get("status") not in ("complete", "partial", "needs_ocr", "failed")):
            return None
        engine, validation = value.get("engine"), value.get("validation")
        if (not isinstance(engine, dict) or not all(
                isinstance(engine.get(key), str) and engine[key] and len(engine[key]) <= 200
                for key in ("name", "version"))
                or not isinstance(validation, dict)
                or any(validation.get(key) not in ("performed", "not_performed")
                       for key in ("structure", "human"))):
            return None
        warnings, omitted, coverage = (
            value.get("warnings"), value.get("omitted"), value.get("coverage")
        )
        if (not all(isinstance(items, list) for items in (warnings, omitted, coverage))
                or any(len(items) > MAX_EXTRACTION_ITEMS for items in (warnings, omitted, coverage))):
            return None

        safe_warnings = []
        for item in warnings:
            if (not isinstance(item, dict)
                    or not all(isinstance(item.get(key), str) and item[key] and len(item[key]) <= 500
                               for key in ("code", "reason", "next_step"))
                    or not isinstance(item.get("position"), dict)):
                return None
            safe_warnings.append({
                "code": item["code"],
                "reason": item["reason"],
                "next_step": item["next_step"],
                "position": cls._safe_position(item["position"]),
            })
        safe_omitted = []
        for item in omitted:
            if (not isinstance(item, dict) or not isinstance(item.get("kind"), str)
                    or not item["kind"] or len(item["kind"]) > 200
                    or not isinstance(item.get("position"), dict)):
                return None
            safe_omitted.append({
                "kind": item["kind"],
                "position": cls._safe_position(item["position"]),
            })
        safe_coverage = []
        for item in coverage:
            if (not isinstance(item, dict) or not isinstance(item.get("unit"), str)
                    or not item["unit"] or len(item["unit"]) > 100
                    or type(item.get("truncated")) is not bool
                    or any(type(item.get(key)) is not int or item[key] < 0
                           for key in ("total", "returned"))
                    or any(key not in item or (item[key] is not None
                                               and (type(item[key]) is not int or item[key] < 0))
                           for key in ("start", "end", "next"))):
                return None
            coverage_item = {
                "unit": item["unit"],
                "total": item["total"],
                "returned": item["returned"],
                "start": item["start"],
                "end": item["end"],
                "next": item["next"],
                "truncated": item["truncated"],
            }
            for key in ("sheet", "scope"):
                if key in item:
                    coverage_value = item[key]
                    if not isinstance(coverage_value, str) or not coverage_value or len(coverage_value) > 200:
                        return None
                    coverage_item[key] = coverage_value
            for key in ("formula_count", "unresolved_formula_count"):
                if key in item:
                    coverage_value = item[key]
                    if type(coverage_value) is not int or coverage_value < 0:
                        return None
                    coverage_item[key] = coverage_value
            if "pending" in item:
                pending = item["pending"]
                if not isinstance(pending, list) or len(pending) > MAX_EXTRACTION_ITEMS:
                    return None
                safe_pending = []
                for pending_item in pending:
                    safe_pending_item = cls._safe_position(pending_item)
                    if not safe_pending_item:
                        return None
                    safe_pending.append(safe_pending_item)
                coverage_item["pending"] = safe_pending
            safe_coverage.append(coverage_item)
        safe = {
            "schema_version": 1,
            "status": value["status"],
            "engine": {"name": engine["name"], "version": engine["version"]},
            "validation": {
                "structure": validation["structure"],
                "human": validation["human"],
            },
            "warnings": safe_warnings,
            "omitted": safe_omitted,
            "coverage": safe_coverage,
        }
        try:
            if len(json.dumps(safe, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_EXTRACTION_BYTES:
                return None
        except (TypeError, ValueError, UnicodeError, RecursionError):
            return None
        return safe

    def _material_refs(self, output):
        value = _json_object(output)
        if value is None:
            return [], [{"item": "run_material_manifest", "reason": "unavailable"}]
        if not isinstance(value.get("input_files", []), list):
            return [], [{"item": "run_material_manifest", "reason": "invalid_manifest"}]
        if "input_files" not in value:
            return [], [{"item": "run_material_manifest", "reason": "not_recorded"}]

        refs, missing, seen = [], [], set()
        read_sources = {}
        source_entries = value.get("read_sources", [])
        if isinstance(source_entries, list):
            if len(source_entries) > MAX_CAPTURE_MATERIAL_COUNT * 2:
                missing.append({"item": "historical_extraction_results", "reason": "result_count_limit"})
            for source in source_entries[:MAX_CAPTURE_MATERIAL_COUNT * 2]:
                if not isinstance(source, dict):
                    continue
                fid = source.get("file_id")
                if isinstance(fid, str) and _FILE_ID.fullmatch(fid):
                    read_sources.setdefault(fid, []).append(source)

        extraction_result_count = 0
        extraction_result_bytes = 0
        items = value.get("input_files", [])
        for item in items[:MAX_CAPTURE_MATERIAL_COUNT]:
            if not isinstance(item, dict):
                missing.append({"item": "run_material_manifest", "reason": "invalid_entry"})
                continue
            fid, name = item.get("file_id"), item.get("name")
            if not isinstance(fid, str) or not _FILE_ID.fullmatch(fid):
                missing.append({"item": "run_material_manifest", "reason": "invalid_file_reference"})
                continue
            if fid in seen:
                continue
            seen.add(fid)

            hashes = []
            versions = []
            supplied_hashes = [item.get(key) for key in ("source_sha256", "content_hash", "sha256")
                               if item.get(key) is not None]
            for digest in supplied_hashes:
                normalized = _sha256(digest)
                if normalized is None:
                    missing.append({"item": "material:" + fid, "reason": "invalid_execution_hash"})
                else:
                    hashes.append(normalized)
            for version_key in ("source_version", "version"):
                version = item.get(version_key)
                if type(version) is int and version > 0:
                    versions.append(version)
            extraction_results = []
            for source in read_sources.get(fid, []):
                digest = _sha256(source.get("content_hash") or source.get("source_sha256"))
                if digest:
                    hashes.append(digest)
                version = source.get("version") or source.get("source_version")
                if type(version) is int and version > 0:
                    versions.append(version)
                extraction = self._safe_extraction(source.get("extraction"))
                if extraction is not None and digest:
                    extraction_size = len(json.dumps(
                        extraction, ensure_ascii=False, separators=(",", ":")
                    ).encode("utf-8"))
                    if (extraction_result_count < MAX_CAPTURE_EXTRACTION_RESULTS
                            and extraction_result_bytes + extraction_size <= 64 * 1024):
                        scope = source.get("scope")
                        extraction_results.append({
                            "source_sha256": digest,
                            "scope": scope if isinstance(scope, str) and len(scope) <= 200 else "not_reported",
                            "extraction": extraction,
                        })
                        extraction_result_count += 1
                        extraction_result_bytes += extraction_size
                    else:
                        missing.append({
                            "item": "historical_extraction_results",
                            "reason": "result_budget_exceeded",
                        })
                elif source.get("extraction") is not None:
                    missing.append({
                        "item": "historical_extraction_results",
                        "reason": "invalid_or_too_large",
                    })
            refs.append({
                "file_id": fid,
                "name": str(name or "")[:200],
                "execution_hashes": hashes,
                "execution_versions": versions,
                "execution_conflict": len(set(hashes)) > 1 or len(set(versions)) > 1,
                "extraction_results": extraction_results,
            })
        if len(items) > MAX_CAPTURE_MATERIAL_COUNT:
            missing.append({"item": "materials", "reason": "material_count_limit"})
        return refs, missing

    @staticmethod
    def _message_attachment_refs(row):
        """Read only the server-persisted attachment allowlist, never message text."""
        if row.get("role") != "user":
            return []
        meta = _json_object(row.get("meta"))
        entries = meta.get("attachment_refs") if meta else None
        if not isinstance(entries, list):
            return []
        refs = []
        for item in entries[:MAX_CAPTURE_MATERIAL_COUNT]:
            if not isinstance(item, dict):
                continue
            source_ref = item.get("source_ref")
            if source_ref is not None:
                if (not isinstance(source_ref, dict) or set(source_ref) != {"kind", "fid"}
                        or source_ref.get("kind") != "library_file"):
                    continue
                fid = source_ref.get("fid")
            else:
                fid = item.get("file_id")
            if not isinstance(fid, str) or not _FILE_ID.fullmatch(fid):
                continue
            digest = _sha256(item.get("source_sha256") or item.get("content_hash") or item.get("sha256"))
            version = item.get("source_version") or item.get("version")
            refs.append({
                "file_id": fid,
                "name": str(item.get("name") or "")[:200],
                "execution_hashes": [digest] if digest else [],
                "execution_versions": [version] if type(version) is int and version > 0 else [],
                "execution_conflict": False,
                "extraction_results": [],
                "related_message_ids": [row["id"]],
                "related_run_ids": [],
            })
        return refs

    @staticmethod
    def _run_message_relations(messages):
        relations, user_runs = {}, {}
        for index, row in enumerate(messages):
            if row.get("role") != "assistant":
                continue
            run_id = _run_id_from_meta(row.get("meta"))
            if not isinstance(run_id, str) or not _FILE_ID.fullmatch(run_id):
                continue
            related = [row["id"]]
            if index > 0 and messages[index - 1].get("role") == "user":
                related.insert(0, messages[index - 1]["id"])
                user_runs.setdefault(messages[index - 1]["id"], []).append(run_id)
            relations.setdefault(run_id, [])
            relations[run_id].extend(identifier for identifier in related
                                     if identifier not in relations[run_id])
        return relations, user_runs

    @staticmethod
    def _merge_ref(refs_by_id, incoming, *, relation_key=None, message_ids=None, run_ids=None):
        fid = incoming["file_id"]
        ref = refs_by_id.get(fid)
        if ref is None:
            if len(refs_by_id) >= MAX_CAPTURE_MATERIAL_COUNT:
                return False
            ref = {
                "file_id": fid,
                "name": incoming.get("name", ""),
                "execution_hashes": [],
                "execution_versions": [],
                "execution_conflict": False,
                "extraction_results": [],
                "related_message_ids": [],
                "related_run_ids": [],
                "evidence_keys": {},
            }
            refs_by_id[fid] = ref
        if not ref.get("name") and incoming.get("name"):
            ref["name"] = incoming["name"]
        hashes = incoming.get("execution_hashes", [])
        versions = incoming.get("execution_versions", [])
        ref["execution_hashes"].extend(value for value in hashes if value not in ref["execution_hashes"])
        ref["execution_versions"].extend(value for value in versions if value not in ref["execution_versions"])
        if incoming.get("execution_conflict") or len(set(ref["execution_hashes"])) > 1 \
                or len(set(ref["execution_versions"])) > 1:
            ref["execution_conflict"] = True
        key = relation_key or "capture"
        ref["evidence_keys"][key] = {
            "has_hash": bool(hashes),
            "has_version": bool(versions),
        }
        for key, values in (("related_message_ids", message_ids or []),
                            ("related_run_ids", run_ids or []),
                            ("related_message_ids", incoming.get("related_message_ids", [])),
                            ("related_run_ids", incoming.get("related_run_ids", []))):
            for value in values:
                if isinstance(value, str) and value not in ref[key]:
                    ref[key].append(value)
        for item in incoming.get("extraction_results", []):
            if not any(existing.get("run_id") == item.get("run_id")
                       and existing.get("source_sha256") == item.get("source_sha256")
                       for existing in ref["extraction_results"]):
                ref["extraction_results"].append(item)
        return True

    def _material_refs_for_capture(self, records, messages):
        refs_by_id, missing = {}, []
        run_relations, user_runs = self._run_message_relations(messages)
        for run_id, run in records["runs"].items():
            run_refs, run_missing = self._material_refs(run.get("output"))
            missing.extend(run_missing)
            linked_messages = run_relations.get(run_id, [])
            for item in run_refs:
                for extraction in item.get("extraction_results", []):
                    extraction["run_id"] = run_id
                    extraction["message_id"] = linked_messages[-1] if linked_messages else None
                merged = self._merge_ref(
                    refs_by_id, item, relation_key="run:" + run_id,
                    message_ids=linked_messages, run_ids=[run_id],
                )
                if not merged:
                    missing.append({"item": "materials", "reason": "material_count_limit"})
                    break

        for row in messages:
            if row.get("role") != "user":
                continue
            for item in self._message_attachment_refs(row):
                linked_runs = user_runs.get(row["id"], [])
                merged = self._merge_ref(
                    refs_by_id, item, relation_key="message:" + row["id"],
                    message_ids=[row["id"]], run_ids=linked_runs,
                )
                if not merged:
                    missing.append({"item": "materials", "reason": "material_count_limit"})
                    break

        refs = []
        extraction_result_count = 0
        extraction_result_bytes = 0
        for ref in refs_by_id.values():
            kept_extractions = []
            for extraction in ref["extraction_results"]:
                size = len(json.dumps(extraction, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                if (extraction_result_count < MAX_CAPTURE_EXTRACTION_RESULTS
                        and extraction_result_bytes + size <= 64 * 1024):
                    kept_extractions.append(extraction)
                    extraction_result_count += 1
                    extraction_result_bytes += size
                else:
                    missing.append({
                        "item": "historical_extraction_results",
                        "reason": "result_budget_exceeded",
                    })
            ref["extraction_results"] = kept_extractions
            ref["related_message_ids"].sort()
            ref["related_run_ids"].sort()
            ref["execution_hashes"] = sorted(set(ref["execution_hashes"]))
            ref["execution_versions"] = sorted(set(ref["execution_versions"]))
            evidence = list(ref["evidence_keys"].values())
            ref["execution_hash_missing"] = any(not item["has_hash"] for item in evidence) or not evidence
            ref.pop("evidence_keys", None)
            refs.append(ref)
        return refs, missing

    def _describe_materials(self, refs, principal):
        materials, missing = [], []
        for ref in refs:
            fid, name = ref["file_id"], ref["name"]
            fallback = {
                "file_id": fid,
                "name": name,
                "access": "metadata_only",
                "related_message_ids": ref["related_message_ids"],
                "related_run_ids": ref["related_run_ids"],
            }
            if ref["extraction_results"]:
                fallback["extraction_results"] = ref["extraction_results"]
            source_ref = {"kind": "library_file", "fid": fid}
            try:
                described = self._file_sources.invoke(
                    {"action": "describe", "source_ref": source_ref}, principal
                )
                size = described.get("size")
                version = described.get("version")
                digest = _sha256(described.get("source_sha256"))
                if (type(size) is not int or size < 0 or size > MAX_SOURCE_BYTES
                        or type(version) is not int or version < 1 or digest is None):
                    raise ValueError("invalid_source_metadata")
                expected_hashes = ref["execution_hashes"]
                expected_versions = ref["execution_versions"]
                changed = (
                    ref["execution_conflict"]
                    or len(expected_hashes) > 1
                    or len(expected_versions) > 1
                    or bool(expected_hashes and digest not in expected_hashes)
                    or bool(expected_versions and version not in expected_versions)
                )
                version_basis = "execution" if expected_hashes and not ref["execution_hash_missing"] else "capture_time"
                item = {
                    **fallback,
                    "name": described.get("name") or name,
                    "access": "source_changed" if changed else "reference",
                    "source_ref": source_ref,
                    "version": version,
                    "source_sha256": digest,
                    "size": size,
                    "version_basis": version_basis,
                }
                if expected_hashes:
                    item["execution_source_sha256"] = expected_hashes[0]
                if ref["extraction_results"]:
                    item["extraction_results"] = ref["extraction_results"]
                materials.append(item)
                if changed:
                    missing.append({"item": "material:" + fid, "reason": "source_changed"})
                elif ref["execution_hash_missing"]:
                    missing.append({
                        "item": "material:" + fid,
                        "reason": "execution_version_unverified",
                    })
            except Exception as exc:
                reason = (str(exc) if isinstance(exc, (ValueError, HostError))
                          and str(exc) in _SAFE_SOURCE_ERRORS else "source_unavailable")
                if isinstance(exc, ValueError) and str(exc) == "invalid_source_metadata":
                    reason = "invalid_source_metadata"
                materials.append(fallback)
                missing.append({"item": "material:" + fid, "reason": reason})
        return materials, missing

    def _read_materials(self, refs, principal, *, verify_execution=False):
        materials, missing = [], []
        total_bytes = 0
        for ref in refs:
            fid, name = ref["file_id"], ref["name"]
            fallback = {"file_id": fid, "name": name, "access": "metadata_only"}
            try:
                source_ref = {"kind": "library_file", "fid": fid}
                described = self._file_sources.invoke(
                    {"action": "describe", "source_ref": source_ref}, principal
                )
                size, version, digest = described.get("size"), described.get("version"), described.get("source_sha256")
                if (type(size) is not int or size < 0 or size > MAX_SOURCE_BYTES
                        or type(version) is not int or version < 1
                        or not isinstance(digest, str) or not _SHA256.fullmatch(digest)):
                    raise ValueError("invalid_source_metadata")
                normalized_digest = digest.lower()
                if verify_execution and (
                        ref.get("execution_conflict")
                        or len(ref.get("execution_hashes", [])) > 1
                        or len(ref.get("execution_versions", [])) > 1
                        or bool(ref.get("execution_hashes")
                                and normalized_digest not in ref["execution_hashes"])
                        or bool(ref.get("execution_versions")
                                and version not in ref["execution_versions"])):
                    materials.append(fallback)
                    missing.append({"item": "material:" + fid, "reason": "source_changed"})
                    continue
                if size > MAX_CAPTURE_MATERIAL_BYTES - total_bytes:
                    materials.append({
                        **fallback,
                        "name": described.get("name") or name,
                        "version": version,
                        "source_sha256": normalized_digest,
                        "size": size,
                    })
                    missing.append({"item": "material:" + fid, "reason": "capture_material_budget_exceeded"})
                    continue
                chunks = []
                offset = 0
                if size == 0:
                    part = self._file_sources.invoke({
                        "action": "read", "source_ref": source_ref, "offset": 0, "max_bytes": 1,
                        "expected_source_sha256": digest, "expected_version": version,
                    }, principal)
                    raw = base64.b64decode(part.get("content_base64", ""), validate=True)
                    if (part.get("source_sha256") != digest or part.get("version") != version
                            or part.get("next_offset") != 0 or raw or part.get("eof") is not True):
                        raise ValueError("source_changed")
                while offset < size:
                    limit = min(MAX_CHUNK_BYTES, size - offset)
                    part = self._file_sources.invoke({
                        "action": "read",
                        "source_ref": source_ref,
                        "offset": offset,
                        "max_bytes": limit,
                        "expected_source_sha256": digest,
                        "expected_version": version,
                    }, principal)
                    raw = base64.b64decode(part.get("content_base64", ""), validate=True)
                    next_offset = part.get("next_offset")
                    if (part.get("source_sha256") != digest or part.get("version") != version
                            or type(next_offset) is not int or next_offset != offset + len(raw)
                            or not raw or len(raw) > limit or part.get("eof") is not (next_offset >= size)):
                        raise ValueError("source_changed")
                    chunks.append(raw)
                    offset = next_offset
                content = b"".join(chunks)
                if len(content) != size or hashlib.sha256(content).hexdigest() != normalized_digest:
                    raise ValueError("source_changed")
                materials.append({
                    "file_id": fid,
                    "name": described.get("name") or name,
                    "access": "readable",
                    "version": version,
                    "source_sha256": normalized_digest,
                    "size": size,
                    "content_base64": base64.b64encode(content).decode("ascii"),
                })
                total_bytes += len(content)
            except Exception as exc:
                reason = (str(exc) if isinstance(exc, (ValueError, HostError))
                          and str(exc) in _SAFE_SOURCE_ERRORS else "source_unavailable")
                if isinstance(exc, ValueError) and str(exc) == "invalid_source_metadata":
                    reason = "invalid_source_metadata"
                materials.append(fallback)
                missing.append({"item": "material:" + fid, "reason": reason})
        return materials, missing


def create(options):
    from ..store import DB_PATH, FILES_DIR

    db_path = Path(options.get("db_path") or DB_PATH)
    files_root = options.get("files_root") or (
        FILES_DIR if db_path.resolve() == Path(DB_PATH).resolve() else db_path.parent / "files"
    )
    services = options.get("services")
    file_sources = services["file_sources"] if services is not None else options.get("file_sources")
    return {"conversation_evidence": ConversationEvidenceService(db_path, files_root, file_sources=file_sources)}
