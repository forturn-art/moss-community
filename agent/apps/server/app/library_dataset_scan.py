"""Owner-authorized, provider-owned snapshots for complete deterministic scans.

Snapshots are separate inodes under the platform data directory. They are
bounded by the existing dataset temporary quota and a lease no longer than
either the committed dataset or its source. The plugin receives only a
provider-generated read path; all authority is recovered from the current
trusted Principal on each synchronous public-service call.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import time

from .library_datasets import LibraryQuotaLease, MAX_DATASET_ROWS, stamp

_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_TOKEN = re.compile(r"[0-9a-f]{48}\Z")
_MAX_LEASE_SECONDS = 3600
_MAX_ROWS = MAX_DATASET_ROWS
_MAX_LINE_BYTES = 1024 * 1024


class DatasetScanService:
    supports_cancellation = True

    def __init__(self, datasets):
        self.datasets = datasets
        self.root = datasets.root
        self.grant_root = self.root / "calculation-grants"
        self.objects = self.grant_root / "objects"

    @staticmethod
    def _check(cancel_event, deadline):
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError("request_cancelled")
        if deadline is not None and time.monotonic() >= deadline:
            raise ValueError("request_timeout")

    @contextmanager
    def _lease(self, cancel_event=None, deadline=None):
        lease = LibraryQuotaLease(self.root)
        until = min(deadline or time.monotonic() + 15, time.monotonic() + 15)
        try:
            while True:
                self._check(cancel_event, deadline)
                try:
                    lease.acquire()
                    break
                except BlockingIOError:
                    if time.monotonic() >= until:
                        raise ValueError("library_busy")
                    time.sleep(.025)
            yield
        finally:
            lease.close()

    def _prepare_dirs(self):
        self.grant_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.grant_root.is_symlink() or self.grant_root.resolve().parent != self.root:
            raise ValueError("dataset_store_unavailable")
        self.grant_root.chmod(0o700)
        self.objects.mkdir(mode=0o700, exist_ok=True)
        if self.objects.is_symlink() or self.objects.resolve().parent != self.grant_root:
            raise ValueError("dataset_store_unavailable")
        self.objects.chmod(0o700)

    @contextmanager
    def _grant_db(self):
        self._prepare_dirs()
        path = self.grant_root / "index.sqlite"
        if path.is_symlink():
            raise ValueError("dataset_store_unavailable")
        db = sqlite3.connect(path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA busy_timeout=15000")
            db.execute("""CREATE TABLE IF NOT EXISTS scan_grant(
              scan_ref TEXT PRIMARY KEY, tenant TEXT NOT NULL, owner TEXT NOT NULL,
              idempotency_key TEXT NOT NULL, request_fingerprint TEXT NOT NULL, dataset_ref TEXT NOT NULL,
              dataset_version TEXT NOT NULL, source_sha256 TEXT NOT NULL,
              source_version TEXT NOT NULL, purpose TEXT NOT NULL, schema_json TEXT NOT NULL,
              row_count INTEGER NOT NULL, content_sha256 TEXT NOT NULL, size_bytes INTEGER NOT NULL,
              snapshot_name TEXT NOT NULL, expires_at TEXT NOT NULL, state TEXT NOT NULL,
              reserved_bytes INTEGER NOT NULL, created_at TEXT NOT NULL)""")
            columns = {row[1] for row in db.execute("PRAGMA table_info(scan_grant)")}
            if "source_manifest" not in columns:
                db.execute("ALTER TABLE scan_grant ADD COLUMN source_manifest TEXT")
            if "idempotency_key" not in columns:
                db.execute("ALTER TABLE scan_grant ADD COLUMN idempotency_key TEXT NOT NULL DEFAULT ''")
                db.execute("UPDATE scan_grant SET idempotency_key='legacy-'||scan_ref WHERE idempotency_key=''")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS scan_owner_idempotency ON scan_grant(tenant,owner,idempotency_key)")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _parse_time(value):
        try:
            result = datetime.fromisoformat(value)
            if result.tzinfo is None:
                result = result.replace(tzinfo=timezone.utc)
            return result.astimezone(timezone.utc)
        except (TypeError, ValueError):
            raise ValueError("dataset_not_found") from None

    def _active_owner(self, principal):
        if not self.datasets._active_account(principal.tenant_id, principal.account_id):
            raise ValueError("dataset_not_found")

    def _dataset_row(self, dataset_ref, principal):
        path = self.root / "index.sqlite"
        if path.is_symlink() or not path.is_file():
            raise ValueError("dataset_not_found")
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                row = self.datasets._owned(db, dataset_ref, principal, asset=True)
                evidence = db.execute("SELECT length,hash FROM dataset_bytes WHERE tx=?", (row["id"],)).fetchone()
                if evidence is None:
                    raise ValueError("dataset_content_changed")
                return dict(row), dict(evidence)
        except sqlite3.Error:
            raise ValueError("dataset_not_found") from None

    def _source(self, row, principal, expected_hash, cancel_event, deadline):
        source_ref = json.loads(row["source_ref"])
        info = self.datasets._source(source_ref, expected_hash, principal, cancel_event, deadline)
        if row["source_hash"] != expected_hash:
            raise ValueError("source_changed")
        return info

    def _source_expiry(self, source_ref, principal):
        if isinstance(source_ref,dict) and source_ref.get('kind')=='source_set':
            deadlines=[self._source_expiry(item['source_ref'],principal) for item in source_ref['sources']]
            return min((value for value in deadlines if value is not None),default=None)
        if not isinstance(source_ref, dict) or source_ref.get("kind") != "library_file":
            return None
        fid = source_ref.get("fid")
        if not isinstance(fid, str):
            return None
        try:
            with closing(sqlite3.connect(self.datasets.db_path.as_uri() + "?mode=ro", uri=True)) as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_lifecycle'").fetchone():
                    return None
                columns = {value[1] for value in db.execute("PRAGMA table_info(file_lifecycle)")}
                if "expires_at" not in columns:
                    return None
                row = db.execute("SELECT lifecycle,expires_at FROM file_lifecycle WHERE file_id=?", (fid,)).fetchone()
                if row is None:
                    return None
                lifecycle, expires_at = row
                if lifecycle not in ("saved", "temporary"):
                    raise ValueError("source_not_found")
                if expires_at:
                    return self._parse_time(expires_at)
        except sqlite3.Error:
            raise ValueError("source_unavailable") from None
        return None

    def _path(self, scan_ref):
        if not isinstance(scan_ref, str) or not _TOKEN.fullmatch(scan_ref):
            raise ValueError("scan_not_found")
        return self.objects / (scan_ref + ".jsonl")

    def _remove_snapshot(self, row):
        path = self._path(row["scan_ref"])
        try:
            path.unlink(missing_ok=True)
            return True
        except OSError:
            return False

    def _maintain_locked(self, db):
        now = stamp()
        rows = db.execute("SELECT * FROM scan_grant WHERE state='preparing' OR "
                          "(state IN ('open','cleanup_pending') AND expires_at<=?)", (now,)).fetchall()
        for row in rows:
            removed = self._remove_snapshot(row)
            db.execute("UPDATE scan_grant SET state=?,reserved_bytes=? WHERE scan_ref=?",
                       (("closed" if row["state"] == "preparing" else "expired") if removed else "cleanup_pending",
                        0 if removed else row["size_bytes"], row["scan_ref"]))
        pending = db.execute("SELECT * FROM scan_grant WHERE state='cleanup_pending'").fetchall()
        for row in pending:
            if self._remove_snapshot(row):
                db.execute("UPDATE scan_grant SET state='expired',reserved_bytes=0 WHERE scan_ref=?", (row["scan_ref"],))

    def maintain(self, *, cancel_event=None, deadline=None):
        with self._lease(cancel_event, deadline):
            with self._grant_db() as db:
                self._maintain_locked(db)

    def _read_dataset(self, row, evidence, target, schema, cancel_event, deadline):
        source_path = self.datasets._path(row["id"], final=True)
        try:
            source_fd = os.open(source_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except OSError:
            raise ValueError("dataset_content_changed") from None
        try:
            target_fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except OSError:
            os.close(source_fd)
            raise ValueError("dataset_content_changed") from None
        length = count = 0
        source_hash = hashlib.sha256()
        copy_hash = hashlib.sha256()
        try:
            with os.fdopen(source_fd, "rb") as source, os.fdopen(target_fd, "wb") as copied:
                before = os.fstat(source.fileno())
                if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                        or before.st_size != evidence["length"]):
                    raise ValueError("dataset_content_changed")
                while True:
                    self._check(cancel_event, deadline)
                    line = source.readline(_MAX_LINE_BYTES + 1)
                    if not line:
                        break
                    if len(line) > _MAX_LINE_BYTES or not line.endswith(b"\n"):
                        raise ValueError("dataset_content_changed")
                    try:
                        values = json.loads(line)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        raise ValueError("dataset_content_changed") from None
                    self.datasets._rows([values], schema)
                    manifest=json.loads(row['source_ref'])
                    if manifest.get('kind')=='source_set':
                        self.datasets._row_location(manifest,schema,count,values)
                    length += len(line)
                    count += 1
                    if count > _MAX_ROWS:
                        raise ValueError("dataset_content_changed")
                    source_hash.update(line)
                    copy_hash.update(line)
                    copied.write(line)
                copied.flush()
                os.fsync(copied.fileno())
                after = os.fstat(source.fileno())
                current = os.stat(source_path, follow_symlinks=False)
                identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
                if identity(before) != identity(after) or identity(after) != identity(current):
                    raise ValueError("dataset_content_changed")
            if length != evidence["length"] or count != row["row_count"] or source_hash.hexdigest() != evidence["hash"]:
                raise ValueError("dataset_content_changed")
            os.chmod(target, 0o400, follow_symlinks=False)
            copied_stat = os.stat(target, follow_symlinks=False)
            if not stat.S_ISREG(copied_stat.st_mode) or copied_stat.st_nlink != 1 or copied_stat.st_size != length:
                raise ValueError("dataset_content_changed")
            return length, count, source_hash.hexdigest(), copy_hash.hexdigest()
        except BaseException:
            target.unlink(missing_ok=True)
            raise

    def _quota(self, db, principal, new_bytes):
        cfg = self.datasets._configuration(principal)
        self.datasets._quota(db, principal, cfg, new_bytes=new_bytes, new_count=0,
                             new_temporary_bytes=new_bytes)

    @staticmethod
    def _fingerprint(principal, payload):
        value = {"tenant": principal.tenant_id, "owner": principal.account_id,
                 "dataset_ref": payload["dataset_ref"], "expected_version": payload["expected_version"],
                 "expected_source_sha256": payload["expected_source_sha256"], "purpose": payload["purpose"],
                 "lease_seconds": payload["lease_seconds"]}
        return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _response(self, row):
        return {"scan_ref": row["scan_ref"], "dataset_ref": row["dataset_ref"],
                "version": row["dataset_version"], "source_sha256": row["source_sha256"],
                "source_version": row["source_version"], "schema": json.loads(row["schema_json"]),
                "row_count": row["row_count"], "content_sha256": row["content_sha256"],
                "snapshot_path": str(self._path(row["scan_ref"])), "expires_at": row["expires_at"],
                **({'source_kind':'source_set','source_manifest':json.loads(row['source_manifest'])} if row['source_manifest'] else {})}

    def _validate_row(self, grant, principal, cancel_event, deadline):
        self._active_owner(principal)
        if grant["state"] != "open" or grant["expires_at"] <= stamp():
            raise ValueError("scan_expired")
        row, evidence = self._dataset_row(grant["dataset_ref"], principal)
        if (row["state"] != "committed" or row["digest"] != grant["dataset_version"]
                or row["source_hash"] != grant["source_sha256"] or row["expires_at"] <= stamp()):
            raise ValueError("dataset_not_found")
        source = self._source(row, principal, grant["source_sha256"], cancel_event, deadline)
        if str(source["version"]) != grant["source_version"]:
            raise ValueError("source_changed")
        manifest=json.loads(row['source_ref'])
        if (manifest.get('kind')=='source_set' and grant['source_manifest']!=json.dumps(manifest,ensure_ascii=False,sort_keys=True,separators=(',',':'))):
            raise ValueError('source_changed')
        schema = json.loads(grant["schema_json"])
        original = self.datasets._path(row["id"], final=True)
        snapshot = self._path(grant["scan_ref"])
        try:
            original_stat = os.stat(original, follow_symlinks=False)
            snapshot_stat = os.stat(snapshot, follow_symlinks=False)
            if (not stat.S_ISREG(snapshot_stat.st_mode) or snapshot_stat.st_nlink != 1
                    or (original_stat.st_dev, original_stat.st_ino) == (snapshot_stat.st_dev, snapshot_stat.st_ino)):
                raise ValueError("scan_content_changed")
            source_length, source_count, source_hash, _ = self._read_hash(original, schema, cancel_event, deadline,manifest)
            copy_length, copy_count, copy_hash, _ = self._read_hash(snapshot, schema, cancel_event, deadline,manifest)
        except OSError:
            raise ValueError("scan_content_changed") from None
        if (source_length != evidence["length"] or copy_length != source_length
                or source_count != row["row_count"] or copy_count != source_count
                or source_hash != evidence["hash"] or copy_hash != grant["content_sha256"]
                or copy_hash != source_hash):
            raise ValueError("scan_content_changed")
        self._source(row,principal,grant['source_sha256'],cancel_event,deadline)
        self._check(cancel_event, deadline)
        return {"ok": True, **self._response(grant)}

    def _read_hash(self, path, schema, cancel_event, deadline,manifest=None):
        digest = hashlib.sha256()
        length = count = 0
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                    raise ValueError("scan_content_changed")
                while True:
                    self._check(cancel_event, deadline)
                    line = stream.readline(_MAX_LINE_BYTES + 1)
                    if not line:
                        break
                    if len(line) > _MAX_LINE_BYTES or not line.endswith(b"\n"):
                        raise ValueError("scan_content_changed")
                    try:
                        values=json.loads(line)
                        self.datasets._rows([values], schema)
                        if manifest and manifest.get('kind')=='source_set':
                            self.datasets._row_location(manifest,schema,count,values)
                    except (ValueError, TypeError, json.JSONDecodeError):
                        raise ValueError("scan_content_changed") from None
                    digest.update(line)
                    length += len(line)
                    count += 1
                    if count > _MAX_ROWS:
                        raise ValueError("scan_content_changed")
                after = os.fstat(stream.fileno())
                identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
                if identity(before) != identity(after) or length != after.st_size:
                    raise ValueError("scan_content_changed")
        except OSError:
            raise ValueError("scan_content_changed") from None
        value = digest.hexdigest()
        return length, count, value, value

    def invoke(self, payload, principal, *, cancel_event=None, deadline=None):
        from dsh_plugin_runtime.host import require_principal
        require_principal(principal)
        if not isinstance(payload, dict):
            raise ValueError("invalid_scan_request")
        action = payload.get("action")
        if action == "scan_open":
            expected = {"action", "dataset_ref", "expected_version", "expected_source_sha256", "purpose", "lease_seconds", "idempotency_key"}
            if set(payload) != expected:
                raise ValueError("invalid_scan_request")
            if (not isinstance(payload["dataset_ref"], str) or not payload["dataset_ref"]
                    or not isinstance(payload["expected_version"], str) or not _SHA256.fullmatch(payload["expected_version"])
                    or not isinstance(payload["expected_source_sha256"], str) or not _SHA256.fullmatch(payload["expected_source_sha256"])
                    or payload["purpose"] != "deterministic_analysis"
                    or type(payload["lease_seconds"]) is not int or not 1 <= payload["lease_seconds"] <= _MAX_LEASE_SECONDS
                    or not isinstance(payload["idempotency_key"], str) or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", payload["idempotency_key"])):
                if payload.get("purpose") != "deterministic_analysis":
                    raise ValueError("invalid_scan_purpose")
                if type(payload.get("lease_seconds")) is not int or not 1 <= payload.get("lease_seconds", 0) <= _MAX_LEASE_SECONDS:
                    raise ValueError("invalid_scan_lease")
                raise ValueError("invalid_scan_request")
            return self._open(payload, principal, cancel_event, deadline)
        if action in ("scan_validate", "scan_close"):
            if set(payload) != {"action", "scan_ref"} or not isinstance(payload.get("scan_ref"), str) or not _TOKEN.fullmatch(payload["scan_ref"]):
                raise ValueError("invalid_scan_request")
            if action == "scan_validate":
                return self._validate(payload["scan_ref"], principal, cancel_event, deadline)
            return self._close(payload["scan_ref"], principal, cancel_event, deadline)
        raise ValueError("unsupported_dataset_action")

    def _open(self, payload, principal, cancel_event, deadline):
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        fingerprint = self._fingerprint(principal, payload)
        with self.datasets._db(cancel_event, deadline) as dataset_db:
            with self._grant_db() as db:
                self._maintain_locked(db)
            return self._open_locked(dataset_db, payload, principal, fingerprint, cancel_event, deadline)

    def _open_locked(self, dataset_db, payload, principal, fingerprint, cancel_event, deadline):
        with self._grant_db() as db:
                prior = db.execute("SELECT * FROM scan_grant WHERE tenant=? AND owner=? AND idempotency_key=?",
                                   (principal.tenant_id, principal.account_id, payload["idempotency_key"])).fetchone()
                if prior is not None:
                    if prior["request_fingerprint"] != fingerprint:
                        raise ValueError("idempotency_conflict")
                    if prior["state"] != "open":
                        raise ValueError("scan_expired" if prior["state"] == "expired" else "scan_closed")
                    self._validate_row(prior, principal, cancel_event, deadline)
                    return self._response(prior)
                row, evidence = self._dataset_row(payload["dataset_ref"], principal)
                if row["state"] != "committed" or not row["expires_at"] or row["expires_at"] <= stamp():
                    raise ValueError("dataset_not_found")
                if row["digest"] != payload["expected_version"]:
                    raise ValueError("dataset_version_changed")
                if row["source_hash"] != payload["expected_source_sha256"]:
                    raise ValueError("source_changed")
                if evidence["length"] < 0:
                    raise ValueError("dataset_content_changed")
                source = self._source(row, principal, payload["expected_source_sha256"], cancel_event, deadline)
                body = json.loads(row["body"])
                schema = body.get("schema")
                if not isinstance(schema, list) or not schema:
                    raise ValueError("dataset_content_changed")
                expires = min(datetime.now(timezone.utc) + timedelta(seconds=payload["lease_seconds"]),
                              self._parse_time(row["expires_at"]))
                source_deadline = self._source_expiry(json.loads(row["source_ref"]), principal)
                if source_deadline is not None:
                    expires = min(expires, source_deadline)
                if expires <= datetime.now(timezone.utc):
                    raise ValueError("dataset_not_found")
                scan_ref = secrets.token_hex(24)
                target = self._path(scan_ref)
                self._quota(dataset_db, principal, evidence["length"])
                db.execute("""INSERT INTO scan_grant
                  (scan_ref,tenant,owner,idempotency_key,request_fingerprint,dataset_ref,dataset_version,
                   source_sha256,source_version,purpose,schema_json,row_count,content_sha256,size_bytes,
                   snapshot_name,expires_at,state,reserved_bytes,created_at,source_manifest)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    scan_ref, principal.tenant_id, principal.account_id, payload["idempotency_key"], fingerprint,
                    row["dataset_id"], row["digest"], row["source_hash"], source["version"], payload["purpose"],
                    json.dumps(schema, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                    row["row_count"], evidence["hash"], evidence["length"], scan_ref + ".jsonl",
                    expires.isoformat(), "preparing", evidence["length"], stamp(),
                    json.dumps(source['source_ref'],ensure_ascii=False,sort_keys=True,separators=(',',':')) if source['source_ref'].get('kind')=='source_set' else None))
        try:
            length, count, original_hash, copy_hash = self._read_dataset(
                row, evidence, target, schema, cancel_event, deadline)
            # The file source is independently re-read and versioned after the copy.
            source_after = self._source(row, principal, payload["expected_source_sha256"], cancel_event, deadline)
            if (source_after["version"] != source["version"] or original_hash != evidence["hash"]
                    or copy_hash != original_hash):
                raise ValueError("source_changed")
            self._check(cancel_event, deadline)
            with self._grant_db() as db:
                db.execute("""UPDATE scan_grant SET row_count=?,content_sha256=?,size_bytes=?,state='open'
                  WHERE scan_ref=? AND tenant=? AND owner=? AND state='preparing'""",
                           (count, copy_hash, length, scan_ref, principal.tenant_id, principal.account_id))
                grant = db.execute("SELECT * FROM scan_grant WHERE scan_ref=? AND tenant=? AND owner=?",
                                   (scan_ref, principal.tenant_id, principal.account_id)).fetchone()
                if grant is None or grant["state"] != "open":
                    raise ValueError("scan_expired")
                return self._response(grant)
        except BaseException:
            try:
                target.unlink(missing_ok=True)
                removed = not target.exists()
            except OSError:
                removed = False
            try:
                with self._grant_db() as db:
                    db.execute("UPDATE scan_grant SET state=?,reserved_bytes=? WHERE scan_ref=? AND tenant=? AND owner=?",
                               ("closed" if removed else "cleanup_pending",
                                0 if removed else evidence["length"], scan_ref,
                                principal.tenant_id, principal.account_id))
            except sqlite3.Error:
                pass
            raise

    def _validate(self, scan_ref, principal, cancel_event, deadline):
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self._lease(cancel_event, deadline):
            with self._grant_db() as db:
                self._maintain_locked(db)
                grant = db.execute("SELECT * FROM scan_grant WHERE scan_ref=? AND tenant=? AND owner=?",
                                   (scan_ref, principal.tenant_id, principal.account_id)).fetchone()
                if grant is None:
                    raise ValueError("scan_not_found")
                return self._validate_row(grant, principal, cancel_event, deadline)

    def _close(self, scan_ref, principal, cancel_event, deadline):
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self._lease(cancel_event, deadline):
            with self._grant_db() as db:
                self._maintain_locked(db)
                grant = db.execute("SELECT * FROM scan_grant WHERE scan_ref=? AND tenant=? AND owner=?",
                                   (scan_ref, principal.tenant_id, principal.account_id)).fetchone()
                if grant is None:
                    raise ValueError("scan_not_found")
                if grant["state"] in ("closed", "expired"):
                    return {"scan_ref": scan_ref, "state": grant["state"]}
                removed = self._remove_snapshot(grant)
                state = "closed" if removed else "cleanup_pending"
                db.execute("UPDATE scan_grant SET state=?,reserved_bytes=? WHERE scan_ref=?",
                           (state, 0 if removed else grant["size_bytes"], scan_ref))
                return {"scan_ref": scan_ref, "state": state}


class LibraryDatasetService:
    """Add scan lifecycle actions without widening the legacy dataset reader."""

    supports_cancellation = True

    def __init__(self, datasets):
        self._datasets = datasets
        self._scan = DatasetScanService(datasets)

    def __getattr__(self, name):
        return getattr(self._datasets, name)

    def invoke(self, payload, principal, *, cancel_event=None, deadline=None):
        from dsh_plugin_runtime.host import require_principal
        require_principal(principal)
        self._scan._active_owner(principal)
        if isinstance(payload, dict) and payload.get("action") in ("scan_open", "scan_validate", "scan_close"):
            return self._scan.invoke(payload, principal, cancel_event=cancel_event, deadline=deadline)
        # Expired snapshots also release quota when callers use the legacy
        # dataset methods, not only when they start another calculation.
        self._scan.maintain(cancel_event=cancel_event, deadline=deadline)
        return self._datasets.invoke(payload, principal, cancel_event=cancel_event, deadline=deadline)
