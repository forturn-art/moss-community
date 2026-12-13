"""Public, owner-scoped file archival through the platform FileStore.

The service stages bounded chunks as hidden temporary FileStore records, then
publishes only after a trusted user-originated confirmation of the sealed
version and its provider-generated preview digest. It never accepts a path or
identity from the plugin payload.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time

from dsh_plugin_runtime.call_source import get_call_source
from dsh_plugin_runtime.host import require_principal
from .library_dataset_scan import DatasetScanService

MAX_ASSET_BYTES = 64 * 1024 * 1024
MAX_CHUNK_BYTES = 256 * 1024
MAX_READ_BYTES = 1024 * 1024
MAX_LEASE_SECONDS = 3600
_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_IDEMPOTENCY = re.compile(r"[A-Za-z0-9._:-]{8,128}\Z")
_FILE_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")


def _stamp():
    return datetime.now(timezone.utc).isoformat()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _sha(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


class LibraryAssetService:
    supports_cancellation = True

    def __init__(self, datasets, files, files_root):
        self.datasets = datasets
        self.files = files
        self._files_root_input = Path(files_root)
        self.files_root = self._files_root_input.resolve()
        self.root = datasets.root
        self.asset_root = self.root / "managed-assets"
        self.scan_grants = DatasetScanService(datasets)

    @staticmethod
    def _check(cancel_event, deadline):
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError("request_cancelled")
        if deadline is not None and time.monotonic() >= deadline:
            raise ValueError("request_timeout")

    def _prepare_root(self):
        self.asset_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.asset_root.is_symlink() or self.asset_root.resolve().parent != self.root:
            raise ValueError("asset_store_unavailable")
        self.asset_root.chmod(0o700)
        if (self._files_root_input.is_symlink()
                or self._files_root_input.resolve() != self.files_root):
            raise ValueError("asset_store_unavailable")
        self.files_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.files_root.is_symlink():
            raise ValueError("asset_store_unavailable")

    @contextmanager
    def _db(self):
        self._prepare_root()
        path = self.asset_root / "index.sqlite"
        if path.is_symlink():
            raise ValueError("asset_store_unavailable")
        db = sqlite3.connect(path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA busy_timeout=15000")
            db.execute("""CREATE TABLE IF NOT EXISTS asset_transaction(
              asset_ref TEXT PRIMARY KEY, tenant TEXT NOT NULL, owner TEXT NOT NULL,
              idempotency_key TEXT NOT NULL, fingerprint TEXT NOT NULL, file_ref TEXT NOT NULL,
              name TEXT NOT NULL, content_type TEXT NOT NULL, folder_id TEXT,
              expected_size INTEGER NOT NULL, expected_sha256 TEXT NOT NULL,
              received INTEGER NOT NULL, state TEXT NOT NULL, version INTEGER NOT NULL,
              seal_from_version INTEGER, sealed_version INTEGER, preview_digest TEXT,
              file_version INTEGER, expires_at TEXT NOT NULL, failure_code TEXT,
              created_at TEXT NOT NULL, UNIQUE(tenant,owner,idempotency_key), UNIQUE(file_ref))""")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _active_owner(self, principal):
        if not self.datasets._active_account(principal.tenant_id, principal.account_id):
            raise ValueError("asset_not_found")

    def _path(self, row):
        if (not _TOKEN.fullmatch(row["asset_ref"])
                or not isinstance(row["file_ref"], str) or not _FILE_ID.fullmatch(row["file_ref"])):
            raise ValueError("asset_not_found")
        if (not isinstance(row["name"], str) or Path(row["name"]).name != row["name"]
                or "/" in row["name"] or "\\" in row["name"] or "\x00" in row["name"]):
            raise ValueError("asset_content_changed")
        path = self.files_root / (row["file_ref"] + "_" + row["name"])
        if path.parent.resolve() != self.files_root:
            raise ValueError("asset_content_changed")
        return path

    def _remove_file(self, row):
        path = self._path(row)
        try:
            # unlink removes a symlink entry itself; it never follows its target.
            path.unlink(missing_ok=True)
        except OSError:
            return False
        try:
            status = self.files.file_status(row["file_ref"])
            if status and status.get("tenant") == row["tenant"] and status.get("owner_account_id") == row["owner"]:
                self.files.delete(row["file_ref"])
            return self.files.file_status(row["file_ref"]) is None
        except Exception:
            return False

    def _maintain(self, cancel_event=None, deadline=None):
        # Quota and FileStore reservations share the same lease as dataset writes.
        self.scan_grants.maintain(cancel_event=cancel_event, deadline=deadline)
        with self.datasets._db(cancel_event, deadline) as _:
            with self._db() as db:
                rows = db.execute("SELECT * FROM asset_transaction WHERE state IN ('uploading','sealed','committing','cleanup_pending') AND expires_at<=?",
                                  (_stamp(),)).fetchall()
                for row in rows:
                    self._check(cancel_event, deadline)
                    if row["state"] == "committing" and self._reconcile(row, db):
                        continue
                    removed = self._remove_file(row)
                    db.execute("UPDATE asset_transaction SET state=?,failure_code=? WHERE asset_ref=?",
                               ("expired" if removed else "cleanup_pending", None if removed else "asset_cleanup_pending", row["asset_ref"]))
                pending = db.execute("SELECT * FROM asset_transaction WHERE state='cleanup_pending'").fetchall()
                for row in pending:
                    self._check(cancel_event, deadline)
                    if self._remove_file(row):
                        db.execute("UPDATE asset_transaction SET state='expired',failure_code=NULL WHERE asset_ref=?", (row["asset_ref"],))

    def _owned(self, db, asset_ref, principal):
        if not isinstance(asset_ref, str) or not _TOKEN.fullmatch(asset_ref):
            raise ValueError("asset_not_found")
        row = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=? AND tenant=? AND owner=?",
                         (asset_ref, principal.tenant_id, principal.account_id)).fetchone()
        if row is None:
            raise ValueError("asset_not_found")
        return row

    def _status(self, row):
        value = {"asset_ref": row["asset_ref"], "state": row["state"], "version": row["version"],
                 "received_bytes": row["received"], "size_bytes": row["expected_size"],
                 "content_sha256": row["expected_sha256"], "expires_at": row["expires_at"],
                 "folder_id": row["folder_id"]}
        if row["preview_digest"]:
            value.update(preview=self._preview(row), preview_digest=row["preview_digest"])
        if row["state"] == "committed":
            value.update(file_ref=row["file_ref"], file_version=row["file_version"])
        if row["failure_code"]:
            value["failure_code"] = row["failure_code"]
        return value

    @staticmethod
    def _preview(row):
        return {"name": row["name"], "content_type": row["content_type"],
                "size_bytes": row["expected_size"], "content_sha256": row["expected_sha256"],
                "folder_id": row["folder_id"]}

    def _file_status(self, row):
        value = self.files.file_status(row["file_ref"])
        if (not value or value.get("tenant") != row["tenant"]
                or value.get("owner_account_id") != row["owner"]):
            return None
        return value

    def _reconcile(self, row, db):
        file = self._file_status(row)
        if file is None:
            return False
        if (file.get("lifecycle") == "saved" and file.get("size_bytes") == row["expected_size"]
                and file.get("content_hash") == row["expected_sha256"]):
            db.execute("UPDATE asset_transaction SET state='committed',file_version=?,failure_code=NULL WHERE asset_ref=?",
                       (file.get("version", 1), row["asset_ref"]))
            return True
        return False

    def _verify_file(self, row, cancel_event, deadline, *, read_range=None):
        path = self._path(row)
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                        or before.st_size != row["expected_size"]):
                    raise ValueError("asset_content_changed")
                digest = hashlib.sha256()
                length = 0
                selected = bytearray() if read_range is not None else None
                range_start, range_end = read_range if read_range is not None else (0, 0)
                while True:
                    self._check(cancel_event, deadline)
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    if selected is not None:
                        start = max(range_start, length)
                        end = min(range_end, length + len(chunk))
                        if start < end:
                            selected.extend(chunk[start - length:end - length])
                    digest.update(chunk)
                    length += len(chunk)
                after = os.fstat(stream.fileno())
                current = os.stat(path, follow_symlinks=False)
                identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
                if identity(before) != identity(after) or identity(after) != identity(current):
                    raise ValueError("asset_content_changed")
        except OSError:
            raise ValueError("asset_content_changed") from None
        actual = digest.hexdigest()
        if length != row["expected_size"] or actual != row["expected_sha256"]:
            raise ValueError("asset_content_changed")
        return (path, actual, bytes(selected)) if selected is not None else (path, actual)

    @staticmethod
    def _validate_name(name):
        if (not isinstance(name, str) or not name or len(name) > 240 or Path(name).name != name
                or name in (".", "..") or "/" in name or "\\" in name
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in name)):
            raise ValueError("invalid_asset_request")

    def _validate_begin(self, payload):
        allowed = {"action", "name", "content_type", "size_bytes", "content_sha256", "idempotency_key", "folder_id"}
        if set(payload) - allowed or not {"action", "name", "content_type", "size_bytes", "content_sha256", "idempotency_key"}.issubset(payload):
            raise ValueError("invalid_asset_request")
        self._validate_name(payload["name"])
        if (not isinstance(payload["content_type"], str) or not re.fullmatch(r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+", payload["content_type"])
                or len(payload["content_type"]) > 100):
            raise ValueError("invalid_asset_request")
        if type(payload["size_bytes"]) is not int or not 1 <= payload["size_bytes"] <= MAX_ASSET_BYTES:
            raise ValueError("invalid_asset_request")
        if not isinstance(payload["content_sha256"], str) or not _SHA256.fullmatch(payload["content_sha256"]):
            raise ValueError("invalid_asset_request")
        if not isinstance(payload["idempotency_key"], str) or not _IDEMPOTENCY.fullmatch(payload["idempotency_key"]):
            raise ValueError("invalid_asset_request")
        folder = payload.get("folder_id")
        if folder is not None and (not isinstance(folder, str) or not folder or len(folder) > 100):
            raise ValueError("invalid_asset_request")

    def _begin(self, payload, principal, cancel_event, deadline):
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        fingerprint_value = {key: payload.get(key) for key in ("name", "content_type", "size_bytes", "content_sha256", "folder_id")}
        fingerprint = _sha(fingerprint_value)
        with self.datasets._db(cancel_event, deadline) as dsdb:
            with self._db() as db:
                existing = db.execute("SELECT * FROM asset_transaction WHERE tenant=? AND owner=? AND idempotency_key=?",
                                      (principal.tenant_id, principal.account_id, payload["idempotency_key"])).fetchone()
                if existing:
                    if existing["fingerprint"] != fingerprint:
                        raise ValueError("idempotency_conflict")
                    return self._receipt(existing, cancel_event, deadline, durable_commit=True) if existing["state"] == "committed" else self._status(existing)
                if payload.get("folder_id") is not None:
                    folder = self.files.get_folder(payload["folder_id"])
                    if (folder is None or folder.get("tenant") != principal.tenant_id
                            or folder.get("owner_account_id") != principal.account_id):
                        raise ValueError("folder_not_found")
                cfg = self.datasets._configuration(principal)
                self.datasets._quota(dsdb, principal, cfg, payload["size_bytes"], 1,
                                     new_temporary_bytes=payload["size_bytes"])
                asset_ref = secrets.token_hex(16)
                file = self.files.define(payload["name"], payload["content_type"], "…",
                                         "public_service:library_assets", principal.tenant_id,
                                         principal.account_id, size_bytes=payload["size_bytes"])
                path = self.files_root / (file["id"] + "_" + payload["name"])
                try:
                    self.files.mark_temporary(file["id"], "library_asset")
                    self.files.protect_file(file["id"])
                    if payload.get("folder_id") is not None and self.files.set_file_folder(
                            file["id"], payload["folder_id"], principal.tenant_id, principal.account_id) is None:
                        raise ValueError("folder_not_found")
                    expires = datetime.now(timezone.utc) + timedelta(seconds=MAX_LEASE_SECONDS)
                    db.execute("""INSERT INTO asset_transaction
                      (asset_ref,tenant,owner,idempotency_key,fingerprint,file_ref,name,content_type,folder_id,
                       expected_size,expected_sha256,received,state,version,expires_at,created_at)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                        asset_ref, principal.tenant_id, principal.account_id, payload["idempotency_key"],
                        fingerprint, file["id"], payload["name"], payload["content_type"], payload.get("folder_id"),
                        payload["size_bytes"], payload["content_sha256"], 0, "uploading", 1,
                        expires.isoformat(), _stamp()))
                    row = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (asset_ref,)).fetchone()
                    self._check(cancel_event, deadline)
                    return self._status(row)
                except BaseException:
                    path.unlink(missing_ok=True)
                    self.files.delete(file["id"])
                    raise

    def _append(self, payload, principal, cancel_event, deadline):
        if set(payload) != {"action", "asset_ref", "offset", "content_base64"}:
            raise ValueError("invalid_asset_request")
        if type(payload["offset"]) is not int or payload["offset"] < 0:
            raise ValueError("invalid_asset_request")
        encoded = payload["content_base64"]
        if not isinstance(encoded, str) or len(encoded) > ((MAX_CHUNK_BYTES + 2) // 3) * 4:
            raise ValueError("invalid_asset_request")
        try:
            chunk = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("invalid_asset_request") from None
        if not chunk or len(chunk) > MAX_CHUNK_BYTES:
            raise ValueError("invalid_asset_request")
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self._db() as db:
            row = self._owned(db, payload["asset_ref"], principal)
            if row["state"] != "uploading" or row["expires_at"] <= _stamp():
                raise ValueError("asset_not_uploading")
            if payload["offset"] < row["received"] and payload["offset"] + len(chunk) <= row["received"]:
                path = self._path(row)
                try:
                    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(fd, "rb") as source:
                        before = os.fstat(source.fileno())
                        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                            raise ValueError("asset_content_changed")
                        source.seek(payload["offset"])
                        prior = source.read(len(chunk))
                        after = os.fstat(source.fileno())
                        if (before.st_dev, before.st_ino, before.st_size) != (after.st_dev, after.st_ino, after.st_size):
                            raise ValueError("asset_content_changed")
                except OSError:
                    raise ValueError("asset_content_changed") from None
                if prior != chunk:
                    raise ValueError("asset_offset_conflict")
                return self._status(row)
            if payload["offset"] != row["received"] or row["received"] + len(chunk) > row["expected_size"]:
                raise ValueError("asset_offset_conflict")
            path = self._path(row)
            fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
            try:
                with os.fdopen(fd, "r+b") as target:
                    before = os.fstat(target.fileno())
                    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                        raise ValueError("asset_content_changed")
                    if before.st_size < row["received"]:
                        raise ValueError("asset_content_changed")
                    if before.st_size != row["received"]:
                        target.truncate(row["received"])
                    self._check(cancel_event, deadline)
                    target.seek(row["received"])
                    target.write(chunk)
                    target.flush()
                    os.fsync(target.fileno())
                    self._check(cancel_event, deadline)
            except BaseException:
                # A write before the SQLite update is recoverable from the committed offset.
                try:
                    with path.open("r+b") as target:
                        target.truncate(row["received"])
                except OSError:
                    pass
                raise
            db.execute("UPDATE asset_transaction SET received=received+?,version=version+1 WHERE asset_ref=?",
                       (len(chunk), row["asset_ref"]))
            updated = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
            return self._status(updated)

    def _seal(self, payload, principal, cancel_event, deadline):
        if set(payload) != {"action", "asset_ref", "expected_version"} or type(payload["expected_version"]) is not int:
            raise ValueError("invalid_asset_request")
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self._db() as db:
            row = self._owned(db, payload["asset_ref"], principal)
            if row["state"] in ("sealed", "committing", "committed") and payload["expected_version"] == row["seal_from_version"]:
                return self._receipt(row, cancel_event, deadline, durable_commit=True) if row["state"] == "committed" else self._status(row)
            if row["state"] != "uploading":
                raise ValueError("asset_not_uploading")
            if row["version"] != payload["expected_version"]:
                raise ValueError("asset_version_changed")
            if row["received"] != row["expected_size"]:
                raise ValueError("asset_size_mismatch")
            path, actual = self._verify_file(row, cancel_event, deadline)
            if actual != row["expected_sha256"]:
                raise ValueError("asset_content_changed")
            os.chmod(path, 0o400, follow_symlinks=False)
            preview = self._preview(row)
            preview_digest = _sha(preview)
            version = row["version"] + 1
            db.execute("UPDATE asset_transaction SET state='sealed',seal_from_version=?,sealed_version=?,version=?,preview_digest=? WHERE asset_ref=?",
                       (row["version"], version, version, preview_digest, row["asset_ref"]))
            sealed = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
            return self._status(sealed)

    def _receipt(self, row, cancel_event=None, deadline=None, *, durable_commit=False):
        value = self._status(row)
        if row["state"] != "committed":
            return value
        file = self._file_status(row)
        if (file is None or file.get("lifecycle") != "saved"
                or file.get("size_bytes") != row["expected_size"]
                or file.get("content_hash") != row["expected_sha256"]):
            raise ValueError("asset_commit_uncertain")
        try:
            # A durable save has to return its authoritative receipt so the
            # process transport can preserve it across caller cancellation.
            self._verify_file(row, None if durable_commit else cancel_event,
                              None if durable_commit else deadline)
        except ValueError as exc:
            if str(exc) in ("request_cancelled", "request_timeout"):
                raise
            raise ValueError("asset_commit_uncertain") from None
        file_version = file.get("version", row["file_version"] or 1)
        if type(file_version) is not int or file_version < 1:
            raise ValueError("asset_commit_uncertain")
        value.update(file_ref=row["file_ref"], file_version=file_version,
                     content_sha256=file.get("content_hash"))
        return value

    def _commit(self, payload, principal, cancel_event, deadline):
        # The shared quota lease is still held through publication, but a
        # cancellation arriving after FileStore has durably saved the asset
        # must not replace the authoritative commit receipt.
        with self.datasets._db(cancel_event, deadline, check_after_yield=False):
            return self._commit_locked(payload, principal, cancel_event, deadline)

    def _commit_locked(self, payload, principal, cancel_event, deadline):
        if set(payload) != {"action", "asset_ref", "expected_version", "preview_digest"} or type(payload["expected_version"]) is not int:
            raise ValueError("invalid_asset_request")
        source = get_call_source(principal)
        if source is None or source.kind != "user":
            raise ValueError("user_confirmation_required")
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self._db() as db:
            row = self._owned(db, payload["asset_ref"], principal)
            expected_version = row["sealed_version"]
            if (expected_version is None or payload["expected_version"] != expected_version
                    or payload["preview_digest"] != row["preview_digest"]):
                raise ValueError("asset_preview_changed")
            if row["state"] == "committed":
                return self._receipt(row, cancel_event, deadline, durable_commit=True)
            if row["state"] not in ("sealed", "committing"):
                raise ValueError("asset_not_sealed")
            self._verify_file(row, cancel_event, deadline)
            if row["state"] == "sealed":
                self._check(cancel_event, deadline)
                db.execute("UPDATE asset_transaction SET state='committing',failure_code=NULL WHERE asset_ref=?", (row["asset_ref"],))
                row = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
        try:
            self._check(cancel_event, deadline)
            size_label = f"{row['expected_size'] / 1024:.1f} KB"
            self.files.update_size(row["file_ref"], size_label, row["expected_size"], row["expected_sha256"])
            self._check(cancel_event, deadline)
            saved = self.files.save_file(row["file_ref"])
            if saved is None:
                raise ValueError("asset_commit_failed")
            file_version = saved.get("version", 1)
            with self._db() as db:
                current = self._owned(db, row["asset_ref"], principal)
                db.execute("UPDATE asset_transaction SET state='committed',file_version=?,failure_code=NULL WHERE asset_ref=?",
                           (file_version, row["asset_ref"]))
                committed = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
                return self._receipt(committed, cancel_event, deadline, durable_commit=True)
        except (ValueError, OSError) as exc:
            with self._db() as db:
                current = self._owned(db, row["asset_ref"], principal)
                if self._reconcile(current, db):
                    committed = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
                    return self._receipt(committed, cancel_event, deadline, durable_commit=True)
                code = str(exc) if str(exc) in ("request_cancelled", "request_timeout") else "asset_commit_failed"
                db.execute("UPDATE asset_transaction SET failure_code=? WHERE asset_ref=?", (code, row["asset_ref"]))
            if str(exc) in ("request_cancelled", "request_timeout"):
                raise ValueError(str(exc)) from None
            raise ValueError("asset_commit_failed") from None

    def _status_action(self, payload, principal, cancel_event, deadline):
        if set(payload) != {"action", "asset_ref"}:
            raise ValueError("invalid_asset_request")
        self._active_owner(principal)
        with self._db() as db:
            row = self._owned(db, payload["asset_ref"], principal)
            if row["state"] == "committing" and self._reconcile(row, db):
                row = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
            return self._receipt(row, cancel_event, deadline) if row["state"] == "committed" else self._status(row)

    def _cancel(self, payload, principal, cancel_event, deadline):
        if set(payload) != {"action", "asset_ref"}:
            raise ValueError("invalid_asset_request")
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self.datasets._db(cancel_event, deadline):
            with self._db() as db:
                row = self._owned(db, payload["asset_ref"], principal)
                if row["state"] == "committing" and self._reconcile(row, db):
                    row = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
                if row["state"] == "committed":
                    return self._receipt(row, cancel_event, deadline, durable_commit=True)
                if row["state"] in ("cancelled", "expired"):
                    return self._status(row)
                removed = self._remove_file(row)
                state = "cancelled" if removed else "cleanup_pending"
                db.execute("UPDATE asset_transaction SET state=?,failure_code=? WHERE asset_ref=?",
                           (state, None if removed else "asset_cleanup_pending", row["asset_ref"]))
                result = db.execute("SELECT * FROM asset_transaction WHERE asset_ref=?", (row["asset_ref"],)).fetchone()
                return self._status(result)

    def _read(self, payload, principal, cancel_event, deadline):
        if set(payload) != {"action", "asset_ref", "offset", "max_bytes"}:
            raise ValueError("invalid_asset_request")
        if (type(payload["offset"]) is not int or payload["offset"] < 0
                or type(payload["max_bytes"]) is not int or not 1 <= payload["max_bytes"] <= MAX_READ_BYTES):
            raise ValueError("invalid_asset_request")
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self._db() as db:
            row = self._owned(db, payload["asset_ref"], principal)
            if row["state"] != "committed":
                raise ValueError("asset_not_found")
            file = self._file_status(row)
            if (file is None or file.get("lifecycle") != "saved"
                    or file.get("size_bytes") != row["expected_size"]
                    or file.get("content_hash") != row["expected_sha256"]):
                raise ValueError("asset_commit_uncertain")
            file_version = file.get("version", row["file_version"] or 1)
            if type(file_version) is not int or file_version < 1:
                raise ValueError("asset_commit_uncertain")
            if payload["offset"] > row["expected_size"]:
                raise ValueError("invalid_asset_range")
            _, _, value = self._verify_file(row, cancel_event, deadline,
                                            read_range=(payload["offset"], payload["offset"] + payload["max_bytes"]))
            return {"asset_ref": row["asset_ref"], "file_ref": row["file_ref"],
                    "file_version": file_version, "content_sha256": file["content_hash"],
                    "offset": payload["offset"], "next_offset": payload["offset"] + len(value),
                    "eof": payload["offset"] + len(value) >= row["expected_size"],
                    "content_base64": base64.b64encode(value).decode("ascii")}

    def invoke(self, payload, principal, *, cancel_event=None, deadline=None):
        require_principal(principal)
        self._active_owner(principal)
        if not isinstance(payload, dict):
            raise ValueError("invalid_asset_request")
        self._check(cancel_event, deadline)
        action = payload.get("action")
        self._maintain(cancel_event, deadline)
        if action == "begin":
            self._validate_begin(payload)
            return self._begin(payload, principal, cancel_event, deadline)
        if action == "append":
            return self._append(payload, principal, cancel_event, deadline)
        if action == "seal":
            return self._seal(payload, principal, cancel_event, deadline)
        if action == "commit":
            return self._commit(payload, principal, cancel_event, deadline)
        if action == "status":
            if set(payload) != {"action", "asset_ref"}:
                raise ValueError("invalid_asset_request")
            return self._status_action(payload, principal, cancel_event, deadline)
        if action == "read":
            return self._read(payload, principal, cancel_event, deadline)
        if action == "cancel":
            return self._cancel(payload, principal, cancel_event, deadline)
        raise ValueError("unsupported_asset_action")
