"""Owner-authorized, provider-owned snapshots for complete deterministic scans.

Snapshots are separate inodes under the platform data directory. They are
bounded by the existing dataset temporary quota and the chosen input's lease.
An explicitly selected archive has its own version and retention. The plugin receives only a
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

from .datasets import LibraryQuotaLease, MAX_DATASET_ROWS, stamp, digest

_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_TOKEN = re.compile(r"[0-9a-f]{48}\Z")
_MAX_LEASE_SECONDS = 3600
_MAX_ROWS = MAX_DATASET_ROWS
_MAX_LINE_BYTES = 1024 * 1024
_ARCHIVE_PURPOSE = 'archived_dataset_analysis'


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
            if "cleanup_target" not in columns:
                db.execute("ALTER TABLE scan_grant ADD COLUMN cleanup_target TEXT")
            if "idempotency_key" not in columns:
                db.execute("ALTER TABLE scan_grant ADD COLUMN idempotency_key TEXT NOT NULL DEFAULT ''")
                db.execute("UPDATE scan_grant SET idempotency_key='legacy-'||scan_ref WHERE idempotency_key=''")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS scan_owner_idempotency ON scan_grant(tenant,owner,idempotency_key)")
            db.execute("""CREATE TABLE IF NOT EXISTS scan_set_grant(
              scan_ref TEXT PRIMARY KEY, tenant TEXT NOT NULL, owner TEXT NOT NULL,
              idempotency_key TEXT NOT NULL, request_fingerprint TEXT NOT NULL,
              set_digest TEXT NOT NULL, members_json TEXT NOT NULL,
              expires_at TEXT NOT NULL, state TEXT NOT NULL, cleanup_target TEXT,
              UNIQUE(tenant,owner,idempotency_key))""")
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
        if not self.datasets._active_account(principal.account_id, principal):
            raise ValueError("dataset_not_found")

    def _dataset_row(self, dataset_ref, principal, *, prepared=False):
        path = self.root / "index.sqlite"
        if path.is_symlink() or not path.is_file():
            raise ValueError("dataset_not_found")
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                row = self.datasets._owned(db, dataset_ref, principal, asset=not prepared)
                if row['state'] != ('prepared' if prepared else 'committed'):
                    raise ValueError('dataset_not_found')
                evidence = db.execute("SELECT length,hash FROM dataset_bytes WHERE tx=?", (row["id"],)).fetchone()
                if evidence is None:
                    raise ValueError("dataset_content_changed")
                return dict(row), dict(evidence)
        except sqlite3.Error:
            raise ValueError("dataset_not_found") from None

    def _source(self, row, principal, expected_hash, cancel_event, deadline):
        source_ref = json.loads(row["source_ref"])
        info = self.datasets._source(source_ref,expected_hash,principal,row=row,
                                     cancel_event=cancel_event,deadline=deadline)
        if row["source_hash"] != expected_hash:
            raise ValueError("source_changed")
        return info

    def _archive_input(self, ref, version, source_sha, principal, cancel_event, deadline):
        """Authorize an existing saved object by its own owner, lifetime and seal."""
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        row, evidence = self._dataset_row(ref, principal)
        self._dataset_expiry(row, False)
        if row['digest'] != version:
            raise ValueError('dataset_version_changed')
        if (not isinstance(source_sha, str) or not _SHA256.fullmatch(source_sha)
                or row['source_hash'] != source_sha):
            raise ValueError('source_changed')
        body = json.loads(row['body'])
        origin = json.loads(row['source_ref'])
        schema = body.get('schema')
        if (not isinstance(schema, list) or not schema or not _SHA256.fullmatch(evidence['hash'])
                or evidence['length'] < 0 or not 0 <= row['row_count'] <= _MAX_ROWS):
            raise ValueError('dataset_content_changed')
        if origin.get('kind') == 'source_set':
            manifest, count = self.datasets._manifest(origin.get('sources'), schema)
            if manifest != origin or digest(manifest) != source_sha or count != row['row_count']:
                raise ValueError('dataset_content_changed')
            source_version = source_sha
        elif origin.get('kind') == 'library_dataset_snapshot':
            # Independently received copies have their own durable receipt and byte identity.
            source_version = self._source(row, principal, source_sha, cancel_event, deadline)['version']
        elif (origin.get('kind') == 'library_file' and set(origin) == {'kind', 'fid'}
              and isinstance(origin['fid'], str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', origin['fid'])):
            # The original file revision was not recorded by early single-file imports.
            source_version = 'archive:' + version
        else:
            raise ValueError('invalid_source_ref')
        return row, evidence, body, source_version

    def archive_definition(self, request, principal, cancel_event, deadline):
        fields = {'action', 'purpose', 'include_definition', 'dataset_ref', 'expected_version', 'expected_source_sha256'}
        if set(request) != fields or request['include_definition'] is not True:
            raise ValueError('invalid_dataset_status')
        row, _, body, _ = self._archive_input(request['dataset_ref'], request['expected_version'],
            request['expected_source_sha256'], principal, cancel_event, deadline)
        return {'input_kind': 'archived_dataset', 'state': row['state'], 'dataset_ref': row['dataset_id'],
                'digest': row['digest'], 'source_sha256': row['source_hash'], 'row_count': row['row_count'],
                'expires_at': row['expires_at'], 'schema': body['schema'],
                'save_plan': {'name': body.get('save_plan', {}).get('name')}}

    def _source_expiry(self, source_ref, principal, *, cancel_event=None, deadline=None):
        if not isinstance(source_ref,dict):return None
        if source_ref.get('kind') == 'source_set':
            expiries = []
            for member in source_ref['sources']:
                self._check(cancel_event, deadline)
                expires = self._source_expiry(member['source_ref'], principal,
                                              cancel_event=cancel_event, deadline=deadline)
                if expires is not None:
                    expiries.append(expires)
            return min(expiries) if expiries else None
        if source_ref.get('kind')=='library_dataset_snapshot':
            row,evidence=self._dataset_row(source_ref['dataset_id'],principal)
            info=self.datasets._source(source_ref,evidence['hash'],principal,row=row,cancel_event=cancel_event,deadline=deadline)
        elif source_ref.get('kind')=='library_file':
            info=self.datasets.sources.invoke({'action':'describe','source_ref':source_ref},principal,cancel_event=cancel_event,deadline=deadline)
        else:return None
        if info.get('lifecycle') not in ('saved','temporary'):
            raise ValueError('source_not_found')
        expires=info.get('expires_at')
        return self._parse_time(expires) if expires else None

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

    def _maintain_locked(self, db, principal):
        collections = db.execute("SELECT * FROM scan_set_grant WHERE tenant=? AND owner=? AND "
                                 "(state IN ('preparing','cleanup_pending') OR (state IN ('open') AND expires_at<=?))",
                                 (principal.tenant_id, principal.account_id, stamp())).fetchall()
        for collection in collections:
            target = collection['cleanup_target'] or ('closed' if collection['state'] == 'preparing' else 'expired')
            self._close_set_locked(db, collection, principal, target)
        with self.datasets._budget_db() as journal:
            allocations=journal.execute("SELECT * FROM allocation WHERE purpose='dataset-scan' AND tenant=? AND owner=?",(principal.tenant_id,principal.account_id)).fetchall()
        for allocation in allocations:
            receipt=json.loads(allocation['receipt'])
            if allocation['pending_request']:
                try:receipt=self.datasets._budget_request(json.loads(allocation['pending_request']),principal)
                except ValueError:continue
                with self.datasets._budget_db() as journal:
                    journal.execute("UPDATE allocation SET receipt=?,pending_request='' WHERE resource_id=?",(json.dumps(receipt),allocation['resource_id']))
            if not receipt:continue
            if receipt['state']=='released':continue
            grant=db.execute('SELECT * FROM scan_grant WHERE scan_ref=?',(allocation['resource_id'],)).fetchone()
            if grant is None:
                if allocation['termination']!='failed':continue
                try:self._path(allocation['resource_id']).unlink(missing_ok=True)
                except OSError:
                    self.datasets._budget_transition(principal,allocation['resource_id'],'cleanup_pending')
                    continue
                self.datasets._budget_transition(principal,allocation['resource_id'],'release')
            elif grant['state'] in ('closed','expired') and grant['reserved_bytes']==0:
                self.datasets._budget_transition(principal,allocation['resource_id'],'release')
        now = stamp()
        rows = db.execute("SELECT * FROM scan_grant WHERE state='preparing' OR "
                          "(state IN ('open','cleanup_pending') AND expires_at<=?)", (now,)).fetchall()
        rows=[r for r in rows if r['tenant']==principal.tenant_id and r['owner']==principal.account_id]
        for row in rows:
            removed = self._remove_snapshot(row)
            self.datasets._budget_transition(principal,row['scan_ref'],'release' if removed else 'cleanup_pending')
            db.execute("UPDATE scan_grant SET state=?,reserved_bytes=? WHERE scan_ref=?",
                       (("closed" if row["state"] == "preparing" else "expired") if removed else "cleanup_pending",
                        0 if removed else row["size_bytes"], row["scan_ref"]))
        pending = db.execute("SELECT * FROM scan_grant WHERE state='cleanup_pending'").fetchall()
        pending=[r for r in pending if r['tenant']==principal.tenant_id and r['owner']==principal.account_id]
        for row in pending:
            if self._remove_snapshot(row):
                self.datasets._budget_transition(principal,row['scan_ref'],'release')
                db.execute("UPDATE scan_grant SET state='expired',reserved_bytes=0 WHERE scan_ref=?", (row["scan_ref"],))

    def maintain(self, principal=None, *, maintenance=None, cancel_event=None, deadline=None):
        if principal is None:
            if maintenance is None:raise ValueError("maintenance_unavailable")
            return self._maintenance_cleanup(maintenance,cancel_event,deadline)
        from dsh_plugin_runtime.host import require_principal
        require_principal(principal)
        with self._lease(cancel_event, deadline):
            with self._grant_db() as db:
                self._maintain_locked(db, principal)

    def _read_dataset(self, row, evidence, target, schema, cancel_event, deadline):
        source_path = self.datasets._path(row["id"], final=row['state']=='committed')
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

    @staticmethod
    def _fingerprint(principal, payload):
        value = {"tenant": principal.tenant_id, "owner": principal.account_id,
                 "dataset_ref": payload["dataset_ref"], "expected_version": payload["expected_version"],
                 "expected_source_sha256": payload["expected_source_sha256"], "purpose": payload["purpose"],
                 "lease_seconds": payload["lease_seconds"]}
        if payload['action']=='scan_prepared_open':
            value['input_kind']='prepared'
        return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _response(self, row, dataset):
        reference={'dataset_ref':row['dataset_ref']}
        if row['purpose'] == _ARCHIVE_PURPOSE:
            reference['input_kind'] = 'archived_dataset'
        scope=json.loads(dataset['body']).get('plan',{}).get('scope',{})
        if isinstance(scope,dict) and all(isinstance(scope.get(k),str) and scope[k] for k in ('sheet','range')):
            reference['source_scope']={k:scope[k] for k in ('sheet','range')}
        if row['purpose']=='prepared_deterministic_analysis':
            reference.pop('dataset_ref')
            reference.update(transaction_ref=row['dataset_ref'],input_kind='prepared')
        return {"scan_ref": row["scan_ref"], **reference,
                "version": row["dataset_version"], "source_sha256": row["source_sha256"],
                "source_version": row["source_version"], "schema": json.loads(row["schema_json"]),
                "row_count": row["row_count"], "content_sha256": row["content_sha256"],
                "snapshot_path": str(self._path(row["scan_ref"])), "expires_at": row["expires_at"],
                **self.datasets._source_metadata(dataset)}

    def _dataset_expiry(self,row,prepared):
        if row['state']!=('prepared' if prepared else 'committed'):
            raise ValueError('dataset_not_found')
        expiry=self.datasets._prepared_expiry(row) if prepared else self._parse_time(row['expires_at'])
        if expiry is None or expiry<=datetime.now(timezone.utc):
            raise ValueError('dataset_not_found')
        return expiry

    def _validate_row(self, grant, principal, cancel_event, deadline):
        self._active_owner(principal)
        if grant["state"] != "open" or grant["expires_at"] <= stamp():
            raise ValueError("scan_expired")
        prepared=grant['purpose']=='prepared_deterministic_analysis'
        row, evidence = self._dataset_row(grant["dataset_ref"], principal, prepared=prepared)
        self._dataset_expiry(row,prepared)
        if (row["digest"] != grant["dataset_version"] or row["source_hash"] != grant["source_sha256"]):
            raise ValueError("dataset_not_found")
        archived = grant['purpose'] == _ARCHIVE_PURPOSE
        if not archived:
            source = self._source(row, principal, grant["source_sha256"], cancel_event, deadline)
            if str(source["version"]) != grant["source_version"]:
                raise ValueError("source_changed")
        schema = json.loads(grant["schema_json"])
        original = self.datasets._path(row["id"], final=not prepared)
        snapshot = self._path(grant["scan_ref"])
        try:
            original_stat = os.stat(original, follow_symlinks=False)
            snapshot_stat = os.stat(snapshot, follow_symlinks=False)
            if (not stat.S_ISREG(snapshot_stat.st_mode) or snapshot_stat.st_nlink != 1
                    or (original_stat.st_dev, original_stat.st_ino) == (snapshot_stat.st_dev, snapshot_stat.st_ino)):
                raise ValueError("scan_content_changed")
            source_length, source_count, source_hash, _ = self._read_hash(original, schema, cancel_event, deadline)
            copy_length, copy_count, copy_hash, _ = self._read_hash(snapshot, schema, cancel_event, deadline)
        except OSError:
            raise ValueError("scan_content_changed") from None
        if (source_length != evidence["length"] or copy_length != source_length
                or source_count != row["row_count"] or copy_count != source_count
                or source_hash != evidence["hash"] or copy_hash != grant["content_sha256"]
                or copy_hash != source_hash):
            raise ValueError("scan_content_changed")
        self._check(cancel_event, deadline)
        if archived:
            fresh, seal, _, source_version = self._archive_input(grant['dataset_ref'], grant['dataset_version'],
                grant['source_sha256'], principal, cancel_event, deadline)
            if (str(source_version) != grant['source_version'] or fresh['row_count'] != source_count
                    or seal != evidence or json.loads(fresh['body'])['schema'] != schema):
                raise ValueError('scan_content_changed')
            if grant['expires_at'] <= stamp():
                raise ValueError('scan_expired')
        if prepared:
            self._active_owner(principal)
            self._dataset_expiry(row,True)
            if str(self._source(row,principal,grant['source_sha256'],cancel_event,deadline)['version'])!=grant['source_version']:
                raise ValueError('source_changed')
            expiry=self._source_expiry(json.loads(row['source_ref']),principal,cancel_event=cancel_event,deadline=deadline)
            if ((expiry is not None and expiry<=datetime.now(timezone.utc)) or grant['expires_at']<=stamp()):
                raise ValueError('scan_expired')
        return {"ok": True, **self._response(grant, row)}

    def _read_hash(self, path, schema, cancel_event, deadline):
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
                        self.datasets._rows([json.loads(line)], schema)
                    except (ValueError, TypeError, json.JSONDecodeError):
                        raise ValueError("scan_content_changed") from None
                    digest.update(line)
                    length += len(line)
                    count += 1
                    if count > _MAX_ROWS:
                        raise ValueError("scan_content_changed")
                after = os.fstat(stream.fileno())
                identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
                if (identity(before) != identity(after) or identity(after) != identity(os.stat(path, follow_symlinks=False))
                        or length != after.st_size):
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
        if action == "scan_set_open":
            self._set_request(payload)
            return self._open_set(payload, principal, cancel_event, deadline)
        if action in ("scan_set_validate", "scan_set_close"):
            if set(payload) != {"action", "scan_ref"} or not isinstance(payload.get("scan_ref"), str) or not _TOKEN.fullmatch(payload["scan_ref"]):
                raise ValueError("invalid_scan_request")
            return self._access_set(payload["scan_ref"], principal, action == "scan_set_close", cancel_event, deadline)
        if action in ('scan_open','scan_prepared_open'):
            reference='transaction_ref' if action=='scan_prepared_open' else 'dataset_ref'
            expected = {"action", reference, "expected_version", "expected_source_sha256", "purpose", "lease_seconds", "idempotency_key"}
            if set(payload) != expected:
                raise ValueError("invalid_scan_request")
            if (not isinstance(payload[reference], str) or not payload[reference]
                    or not isinstance(payload["expected_version"], str) or not _SHA256.fullmatch(payload["expected_version"])
                    or not isinstance(payload["expected_source_sha256"], str) or not _SHA256.fullmatch(payload["expected_source_sha256"])
                    or type(payload["lease_seconds"]) is not int or not 1 <= payload["lease_seconds"] <= _MAX_LEASE_SECONDS
                    or not isinstance(payload["idempotency_key"], str) or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", payload["idempotency_key"])):
                if type(payload.get("lease_seconds")) is not int or not 1 <= payload.get("lease_seconds", 0) <= _MAX_LEASE_SECONDS:
                    raise ValueError("invalid_scan_lease")
                raise ValueError("invalid_scan_request")
            if (payload['purpose'] != 'deterministic_analysis'
                    and not (action == 'scan_open' and payload['purpose'] == _ARCHIVE_PURPOSE)):
                raise ValueError('invalid_scan_purpose')
            normalized={**payload,'dataset_ref':payload[reference]}
            return self._open(normalized, principal, cancel_event, deadline)
        if action in ("scan_validate", "scan_close"):
            if set(payload) != {"action", "scan_ref"} or not isinstance(payload.get("scan_ref"), str) or not _TOKEN.fullmatch(payload["scan_ref"]):
                raise ValueError("invalid_scan_request")
            if action == "scan_validate":
                return self._validate(payload["scan_ref"], principal, cancel_event, deadline)
            return self._close(payload["scan_ref"], principal, cancel_event, deadline)
        raise ValueError("unsupported_dataset_action")

    @staticmethod
    def _set_request(payload):
        expected = {"action", "members", "expected_set_digest", "purpose", "lease_seconds", "idempotency_key"}
        if set(payload) != expected:
            raise ValueError("invalid_scan_request")
        if payload['purpose'] not in ('deterministic_analysis', _ARCHIVE_PURPOSE):
            raise ValueError("invalid_scan_purpose")
        if type(payload['lease_seconds']) is not int or not 1 <= payload['lease_seconds'] <= _MAX_LEASE_SECONDS:
            raise ValueError("invalid_scan_lease")
        if not isinstance(payload['idempotency_key'], str) or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", payload['idempotency_key']):
            raise ValueError("invalid_scan_request")
        members = payload['members']
        if not isinstance(members, list) or not 2 <= len(members) <= 64:
            raise ValueError("invalid_dataset_set")
        refs = set()
        for member in members:
            if (not isinstance(member, dict) or set(member) != {'dataset_ref', 'expected_version', 'expected_source_sha256'}
                    or not isinstance(member['dataset_ref'], str) or not member['dataset_ref']
                    or not isinstance(member['expected_version'], str) or not _SHA256.fullmatch(member['expected_version'])
                    or not isinstance(member['expected_source_sha256'], str) or not _SHA256.fullmatch(member['expected_source_sha256'])
                    or member['dataset_ref'] in refs):
                raise ValueError("invalid_dataset_set")
            refs.add(member['dataset_ref'])
        if payload['expected_set_digest'] != digest(members):
            raise ValueError("dataset_set_changed")

    @staticmethod
    def _set_member_key(scan_ref, index):
        # This unguessable namespace is generated by the provider, never reused
        # from a caller's unrelated scan idempotency key.
        return 'set-' + scan_ref + '-' + str(index)

    def _set_grants(self, db, collection):
        members = json.loads(collection['members_json'])
        grants = []
        for index, member in enumerate(members):
            row = db.execute("SELECT * FROM scan_grant WHERE tenant=? AND owner=? AND idempotency_key=?",
                             (collection['tenant'], collection['owner'], self._set_member_key(collection['scan_ref'], index))).fetchone()
            if row is not None:
                grants.append((member, row))
        return members, grants

    def _close_set_locked(self, db, collection, principal, target='closed'):
        _, grants = self._set_grants(db, collection)
        pending = False
        for _, grant in grants:
            if grant['state'] in ('closed', 'expired') and grant['reserved_bytes'] == 0:
                continue
            removed = self._remove_snapshot(grant)
            self.datasets._budget_transition(principal, grant['scan_ref'], 'release' if removed else 'cleanup_pending')
            db.execute("UPDATE scan_grant SET state=?,reserved_bytes=?,cleanup_target=? WHERE scan_ref=?",
                       (target if removed else 'cleanup_pending', 0 if removed else grant['reserved_bytes'], target, grant['scan_ref']))
            pending = pending or not removed
        state = 'cleanup_pending' if pending else target
        db.execute("UPDATE scan_set_grant SET state=?,cleanup_target=? WHERE scan_ref=? AND tenant=? AND owner=?",
                   (state, target, collection['scan_ref'], collection['tenant'], collection['owner']))
        return {'scan_ref': collection['scan_ref'], 'state': state}

    def _check_set_sources(self, members, cancel_event, deadline):
        """Reject overlapping original rows, retaining repeated business values.

        A plain source has no trusted row mapping, so another member using the
        same original is conservatively incompatible with it. Mapped members
        may share a file when their sheet/row intervals are disjoint.
        """
        originals = {}
        for member_index, member in enumerate(members):
            self._check(cancel_event, deadline)
            ref = member['source_ref']
            mapped = ref.get('kind') == 'source_set'
            sources = ref['sources'] if mapped else [{'source_ref': ref, 'source_sha256': member['source_sha256']}]
            for source in sources:
                self._check(cancel_event, deadline)
                if mapped and not source['row_spans']:
                    continue
                key = (digest(source['source_ref']), source['source_sha256'])
                original = originals.setdefault(key, {'members': set(), 'unknown_rows': False, 'sheets': {}})
                original['members'].add(member_index)
                if not mapped:
                    original['unknown_rows'] = True
                    continue
                intervals = original['sheets'].setdefault(source['sheet'], [])
                intervals.extend((lo, hi, member_index) for lo, hi in source['row_spans'])
        for original in originals.values():
            self._check(cancel_event, deadline)
            if len(original['members']) < 2:
                continue
            if original['unknown_rows']:
                raise ValueError('dataset_set_source_overlap')
            for intervals in original['sheets'].values():
                furthest, owner = -1, None
                for lo, hi, member_index in sorted(intervals):
                    self._check(cancel_event, deadline)
                    if lo <= furthest and member_index != owner:
                        raise ValueError('dataset_set_source_overlap')
                    if hi > furthest:
                        furthest, owner = hi, member_index

    def _set_response(self, db, collection, principal, cancel_event, deadline):
        if collection['state'] != 'open' or collection['expires_at'] <= stamp():
            raise ValueError('scan_closed' if collection['state'] == 'closed' else 'scan_expired')
        expected, grants = self._set_grants(db, collection)
        if len(grants) != len(expected) or digest(expected) != collection['set_digest']:
            raise ValueError('scan_content_changed')
        members = []
        total = 0
        schema = None
        for requested, grant in grants:
            self._check(cancel_event, deadline)
            if (grant['dataset_ref'] != requested['dataset_ref'] or grant['dataset_version'] != requested['expected_version']
                    or grant['source_sha256'] != requested['expected_source_sha256']):
                raise ValueError('scan_content_changed')
            member = self._validate_row(grant, principal, cancel_event, deadline)
            member.pop('ok')
            dataset, _ = self._dataset_row(grant['dataset_ref'], principal)
            member.update(self.datasets._source_metadata(dataset))
            member['source_ref'] = json.loads(dataset['source_ref'])
            if schema is not None and member['schema'] != schema:
                raise ValueError('dataset_set_schema_mismatch')
            schema = member['schema']
            total += member['row_count']
            if total > _MAX_ROWS:
                raise ValueError('dataset_set_row_limit')
            members.append(member)
        self._check_set_sources(members, cancel_event, deadline)
        manifest = [{key: member[key] for key in ('dataset_ref', 'version', 'content_sha256', 'row_count')} for member in members]
        value = collection['set_digest']
        return {'scan_ref': collection['scan_ref'], 'source_kind': 'dataset_set', 'set_digest': value,
                'dataset_ref': 'set:' + value, 'version': value, 'source_sha256': value, 'source_version': value,
                'members': members, 'row_count': total, 'schema': schema,
                'expires_at': min(collection['expires_at'], *(member['expires_at'] for member in members)),
                'content_sha256': digest(manifest), 'content_digest_kind': 'member_manifest_sha256'}

    def _open_set(self, payload, principal, cancel_event, deadline):
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        fingerprint = digest({'tenant': principal.tenant_id, 'owner': principal.account_id,
                              **{k: v for k, v in payload.items() if k not in ('action', 'idempotency_key')}})
        new_ref = None
        try:
            with self.datasets._db(cancel_event, deadline) as transaction:
                with self._grant_db() as db:
                    self._maintain_locked(db, principal)
                with self._grant_db() as db:
                    prior = db.execute("SELECT * FROM scan_set_grant WHERE tenant=? AND owner=? AND idempotency_key=?",
                                       (principal.tenant_id, principal.account_id, payload['idempotency_key'])).fetchone()
                    if prior is not None:
                        if prior['request_fingerprint'] != fingerprint:
                            raise ValueError('idempotency_conflict')
                        return self._set_response(db, prior, principal, cancel_event, deadline)
                    new_ref = secrets.token_hex(24)
                    expires = (datetime.now(timezone.utc) + timedelta(seconds=payload['lease_seconds'])).isoformat()
                    db.execute("INSERT INTO scan_set_grant VALUES(?,?,?,?,?,?,?,?,?,NULL)",
                               (new_ref, principal.tenant_id, principal.account_id, payload['idempotency_key'],
                                fingerprint, payload['expected_set_digest'], json.dumps(payload['members'], ensure_ascii=False,
                                sort_keys=True, separators=(',', ':')), expires, 'preparing'))
                schema = None
                total = 0
                expires = None
                for index, member in enumerate(payload['members']):
                    self._check(cancel_event, deadline)
                    member_payload = {'action': 'scan_open', **member, 'purpose': payload['purpose'],
                                      'lease_seconds': payload['lease_seconds'], 'idempotency_key': self._set_member_key(new_ref, index)}
                    opened = self._open_locked(transaction, member_payload, principal,
                                               self._fingerprint(principal, member_payload), cancel_event, deadline)
                    if schema is not None and schema != opened['schema']:
                        raise ValueError('dataset_set_schema_mismatch')
                    schema = opened['schema']
                    total += opened['row_count']
                    if total > _MAX_ROWS:
                        raise ValueError('dataset_set_row_limit')
                    expires = min(expires, opened['expires_at']) if expires is not None else opened['expires_at']
                self._check(cancel_event, deadline)
                with self._grant_db() as db:
                    db.execute("UPDATE scan_set_grant SET state='open',expires_at=? WHERE scan_ref=?", (expires, new_ref))
                    collection = db.execute('SELECT * FROM scan_set_grant WHERE scan_ref=?', (new_ref,)).fetchone()
                    result = self._set_response(db, collection, principal, cancel_event, deadline)
                self._check(cancel_event, deadline)
                return result
        except BaseException:
            if new_ref is not None:
                # Cleanup must run despite cancellation and survive process restart.
                with self._lease():
                    with self._grant_db() as db:
                        collection = db.execute('SELECT * FROM scan_set_grant WHERE scan_ref=?', (new_ref,)).fetchone()
                        if collection is not None:
                            self._close_set_locked(db, collection, principal)
            raise

    def _access_set(self, scan_ref, principal, close, cancel_event, deadline):
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        with self._lease(cancel_event, deadline):
            # Cleanup commits even when validation subsequently rejects expiry.
            with self._grant_db() as db:
                self._maintain_locked(db, principal)
            with self._grant_db() as db:
                collection = db.execute('SELECT * FROM scan_set_grant WHERE scan_ref=? AND tenant=? AND owner=?',
                                        (scan_ref, principal.tenant_id, principal.account_id)).fetchone()
                if collection is None:
                    raise ValueError('scan_not_found')
                if close:
                    if collection['state'] in ('closed', 'expired'):
                        return {'scan_ref': scan_ref, 'state': collection['state']}
                    return self._close_set_locked(db, collection, principal)
                return {'ok': True, **self._set_response(db, collection, principal, cancel_event, deadline)}

    def _open(self, payload, principal, cancel_event, deadline):
        self._check(cancel_event, deadline)
        self._active_owner(principal)
        fingerprint = self._fingerprint(principal, payload)
        with self.datasets._db(cancel_event, deadline) as dataset_db:
            with self._grant_db() as db:
                self._maintain_locked(db, principal)
            return self._open_locked(dataset_db, payload, principal, fingerprint, cancel_event, deadline)

    def _open_locked(self, dataset_db, payload, principal, fingerprint, cancel_event, deadline):
        prepared=payload['action']=='scan_prepared_open'
        archived = payload['purpose'] == _ARCHIVE_PURPOSE
        with self._grant_db() as db:
                prior = db.execute("SELECT * FROM scan_grant WHERE tenant=? AND owner=? AND idempotency_key=?",
                                   (principal.tenant_id, principal.account_id, payload["idempotency_key"])).fetchone()
                if prior is not None:
                    if prior["request_fingerprint"] != fingerprint:
                        raise ValueError("idempotency_conflict")
                    if prior["state"] != "open":
                        raise ValueError("scan_expired" if prior["state"] == "expired" else "scan_closed")
                    verified = self._validate_row(prior, principal, cancel_event, deadline)
                    verified.pop("ok")
                    return verified
                row, evidence = self._dataset_row(payload["dataset_ref"], principal, prepared=prepared)
                dataset_expiry=self._dataset_expiry(row,prepared)
                if row["digest"] != payload["expected_version"]:
                    raise ValueError("dataset_version_changed")
                if row["source_hash"] != payload["expected_source_sha256"]:
                    raise ValueError("source_changed")
                if evidence["length"] < 0:
                    raise ValueError("dataset_content_changed")
                if archived:
                    _, _, _, source_version = self._archive_input(payload['dataset_ref'], row['digest'],
                        row['source_hash'], principal, cancel_event, deadline)
                else:
                    source_version = self._source(row, principal, payload["expected_source_sha256"], cancel_event, deadline)['version']
                body = json.loads(row["body"])
                schema = body.get("schema")
                if not isinstance(schema, list) or not schema:
                    raise ValueError("dataset_content_changed")
                expires = min(datetime.now(timezone.utc) + timedelta(seconds=payload["lease_seconds"]),dataset_expiry)
                if not archived:
                    source_deadline = self._source_expiry(json.loads(row["source_ref"]), principal, cancel_event=cancel_event, deadline=deadline)
                    if source_deadline is not None:
                        expires = min(expires, source_deadline)
                if expires <= datetime.now(timezone.utc):
                    raise ValueError("dataset_not_found")
                scan_ref = secrets.token_hex(24)
                target = self._path(scan_ref)
                dataset_db.new_resources.append(scan_ref)
                self.datasets._budget_update(principal,scan_ref,'dataset-scan',evidence['length'],0,evidence['length'])
                dataset_db.undo.append(lambda:self._rollback_scan(scan_ref,principal))
                db.execute("""INSERT INTO scan_grant
                  (scan_ref,tenant,owner,idempotency_key,request_fingerprint,dataset_ref,dataset_version,
                   source_sha256,source_version,purpose,schema_json,row_count,content_sha256,size_bytes,
                   snapshot_name,expires_at,state,reserved_bytes,created_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                    scan_ref, principal.tenant_id, principal.account_id, payload["idempotency_key"], fingerprint,
                    payload['dataset_ref'], row["digest"], row["source_hash"], source_version,
                    'prepared_deterministic_analysis' if prepared else payload['purpose'],
                    json.dumps(schema, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                    row["row_count"], evidence["hash"], evidence["length"], scan_ref + ".jsonl",
                    expires.isoformat(), "preparing", evidence["length"], stamp()))
        try:
            length, count, original_hash, copy_hash = self._read_dataset(
                row, evidence, target, schema, cancel_event, deadline)
            if archived:
                fresh, seal, fresh_body, version_after = self._archive_input(payload['dataset_ref'], row['digest'],
                    row['source_hash'], principal, cancel_event, deadline)
                if seal != evidence or fresh['row_count'] != count or fresh_body['schema'] != schema:
                    raise ValueError('dataset_content_changed')
                expires = min(expires, self._dataset_expiry(fresh, False))
            else:
                version_after = self._source(row, principal, payload["expected_source_sha256"], cancel_event, deadline)['version']
            if version_after != source_version or original_hash != evidence["hash"] or copy_hash != original_hash:
                raise ValueError("source_changed")
            self._check(cancel_event, deadline)
            if prepared:
                self._active_owner(principal)
                source_expiry=self._source_expiry(json.loads(row['source_ref']),principal,cancel_event=cancel_event,deadline=deadline)
                if source_expiry is not None:
                    expires=min(expires,source_expiry)
                if expires<=datetime.now(timezone.utc):
                    raise ValueError('scan_expired')
            if archived and expires <= datetime.now(timezone.utc):
                raise ValueError('scan_expired')
            with self._grant_db() as db:
                db.execute("""UPDATE scan_grant SET row_count=?,content_sha256=?,size_bytes=?,expires_at=?,state='open'
                  WHERE scan_ref=? AND tenant=? AND owner=? AND state='preparing'""",
                           (count, copy_hash, length, expires.isoformat(), scan_ref, principal.tenant_id, principal.account_id))
                grant = db.execute("SELECT * FROM scan_grant WHERE scan_ref=? AND tenant=? AND owner=?",
                                   (scan_ref, principal.tenant_id, principal.account_id)).fetchone()
                if grant is None or grant["state"] != "open":
                    raise ValueError("scan_expired")
                return self._response(grant, row)
        except BaseException:
            try:
                target.unlink(missing_ok=True)
                removed = not target.exists()
            except OSError:
                removed = False
            self.datasets._budget_transition(principal,scan_ref,'release' if removed else 'cleanup_pending')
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
                self._maintain_locked(db, principal)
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
                self._maintain_locked(db, principal)
                grant = db.execute("SELECT * FROM scan_grant WHERE scan_ref=? AND tenant=? AND owner=?",
                                   (scan_ref, principal.tenant_id, principal.account_id)).fetchone()
                if grant is None:
                    raise ValueError("scan_not_found")
                if grant["state"] in ("closed", "expired"):
                    return {"scan_ref": scan_ref, "state": grant["state"]}
                removed = self._remove_snapshot(grant)
                self.datasets._budget_transition(principal,scan_ref,'release' if removed else 'cleanup_pending')
                state = "closed" if removed else "cleanup_pending"
                db.execute("UPDATE scan_grant SET state=?,reserved_bytes=? WHERE scan_ref=?",
                           (state, 0 if removed else grant["size_bytes"], scan_ref))
                return {"scan_ref": scan_ref, "state": state}


    def _rollback_scan(self, scan_ref, principal):
        with self._grant_db() as db:
            row=db.execute('SELECT * FROM scan_grant WHERE scan_ref=?',(scan_ref,)).fetchone()
            if row is None:return
            removed=self._remove_snapshot(row)
            self.datasets._budget_transition(principal,scan_ref,'release' if removed else 'cleanup_pending')
            db.execute("UPDATE scan_grant SET state=?,reserved_bytes=?,cleanup_target='closed' WHERE scan_ref=?",('closed' if removed else 'cleanup_pending',0 if removed else row['reserved_bytes'],scan_ref))

    def verify_deleted(self, resource_id):
        """Fixed-provider internal proof; no user-selected owner or filesystem path."""
        if not isinstance(resource_id,str) or not _TOKEN.fullmatch(resource_id):return False
        if self.root.is_symlink() or self.root.resolve()!=self.root or self.grant_root.is_symlink() or self.objects.is_symlink():return False
        index=self.grant_root/'index.sqlite'
        if index.is_symlink():return False
        state=None
        if index.exists():
            with closing(sqlite3.connect(index.as_uri()+'?mode=ro',uri=True)) as db:
                row=db.execute('SELECT state FROM scan_grant WHERE scan_ref=?',(resource_id,)).fetchone()
                state=row[0] if row else None
        if state is not None and state not in ('closed','expired','cleanup_pending'):return False
        if os.path.lexists(self.objects/(resource_id+'.jsonl')):return False
        with self.datasets._budget_db() as db:
            journal=db.execute('SELECT purpose,termination FROM allocation WHERE resource_id=?',(resource_id,)).fetchone()
        return journal is not None and journal[0]=='dataset-scan' and (state in ('closed','expired','cleanup_pending') or journal[1]=='failed')

    def _maintenance_cleanup(self, maintenance, cancel_event=None, deadline=None):
        if not callable(getattr(maintenance,'release_deleted',None)):raise ValueError('maintenance_unavailable')
        result={'expired':0,'errors':0,'released':0}
        with self._lease(cancel_event,deadline):
            # Commit an access barrier before attempting any physical unlink.
            with self._grant_db() as db:
                collections = db.execute("SELECT * FROM scan_set_grant WHERE state IN ('preparing','cleanup_pending') "
                                         "OR (state='open' AND expires_at<=?)", (stamp(),)).fetchall()
                for collection in collections:
                    target = collection['cleanup_target'] or ('closed' if collection['state'] == 'preparing' else 'expired')
                    db.execute("UPDATE scan_set_grant SET state='cleanup_pending',cleanup_target=? WHERE scan_ref=?",
                               (target, collection['scan_ref']))
                    _, grants = self._set_grants(db, collection)
                    for _, grant in grants:
                        if grant['state'] in ('closed', 'expired') and grant['reserved_bytes'] == 0:
                            continue
                        db.execute("UPDATE scan_grant SET state='cleanup_pending',cleanup_target=? WHERE scan_ref=?",
                                   (target, grant['scan_ref']))
                rows=db.execute("SELECT * FROM scan_grant WHERE state='preparing' OR (state='open' AND expires_at<=?) OR state='cleanup_pending'",(stamp(),)).fetchall()
                for row in rows:
                    target=row['cleanup_target'] or ('closed' if row['state']=='preparing' else 'expired')
                    db.execute("UPDATE scan_grant SET state='cleanup_pending',cleanup_target=? WHERE scan_ref=?",(target,row['scan_ref']))
            with self._grant_db() as db:
                pending=db.execute("SELECT * FROM scan_grant WHERE state='cleanup_pending'").fetchall()
                for row in pending:
                    self._check(cancel_event,deadline)
                    if not self._remove_snapshot(row):result['errors']+=1;continue
                    db.execute('UPDATE scan_grant SET state=?,reserved_bytes=0 WHERE scan_ref=?',(row['cleanup_target'] or 'expired',row['scan_ref']))
                    result['expired']+=1
                for collection in db.execute("SELECT * FROM scan_set_grant WHERE state='cleanup_pending'").fetchall():
                    _, grants = self._set_grants(db, collection)
                    if all(grant['state'] in ('closed', 'expired') and grant['reserved_bytes'] == 0 for _, grant in grants):
                        db.execute("UPDATE scan_set_grant SET state=? WHERE scan_ref=?",
                                   (collection['cleanup_target'] or 'expired', collection['scan_ref']))
            with self.datasets._budget_db() as db:
                journal=db.execute("SELECT * FROM allocation WHERE purpose='dataset-scan'").fetchall()
            # Failed new-resource intents prove provider ownership even when its
            # snapshot/grant insert never committed. Unknown missing IDs do not.
            for allocation in journal:
                if allocation['termination']!='failed':continue
                with self._grant_db() as db:
                    exists=db.execute('SELECT 1 FROM scan_grant WHERE scan_ref=?',(allocation['resource_id'],)).fetchone()
                if exists:continue
                try:self._path(allocation['resource_id']).unlink(missing_ok=True)
                except OSError:result['errors']+=1
        for allocation in journal:
            if not self.verify_deleted(allocation['resource_id']):continue
            try:self.datasets._maintenance_release(allocation['resource_id'],maintenance)
            except (OSError,ValueError):result['errors']+=1
            else:result['released']+=1
        return result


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
        if isinstance(payload, dict) and payload.get("action") in ("scan_open", "scan_prepared_open", "scan_validate", "scan_close", "scan_set_open", "scan_set_validate", "scan_set_close"):
            return self._scan.invoke(payload, principal, cancel_event=cancel_event, deadline=deadline)
        # Expired snapshots also release quota when callers use the legacy
        # dataset methods, not only when they start another calculation.
        self._scan.maintain(principal, cancel_event=cancel_event, deadline=deadline)
        if (isinstance(payload, dict) and payload.get('action') == 'status'
                and payload.get('purpose') == _ARCHIVE_PURPOSE):
            return self._scan.archive_definition(payload, principal, cancel_event, deadline)
        return self._datasets.invoke(payload, principal, cancel_event=cancel_event, deadline=deadline)
