"""Owner-scoped full-byte access for the Resource Library's own file catalog.

This service provides bounded chunks without inheriting the narrower 8 MiB
source-file contract. Physical deletion is deliberately not an invoke action;
the platform's trusted confirmation path calls the asset journal directly.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time

from dsh_plugin_runtime.host import require_principal

MAX_CHUNK_BYTES = 1024 * 1024
_FILE_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class FileAccessService:
    supports_cancellation = True

    def __init__(self, files, assets, *, granted_record=None):
        self.files = files
        self.assets = assets
        self._granted_record = granted_record
        self.readable_record = None
        self._root_input = Path(getattr(files, "_files_dir_input", files.files_dir))
        self.root = Path(files.files_dir).resolve()

    @staticmethod
    def _check(cancel_event, deadline):
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError("request_cancelled")
        if deadline is not None and time.monotonic() >= deadline:
            raise ValueError("request_timeout")

    @staticmethod
    def _ref(payload):
        file_ref = payload.get("file_ref")
        if not isinstance(file_ref, str) or not _FILE_ID.fullmatch(file_ref):
            raise ValueError("invalid_file_ref")
        return file_ref

    def _active(self, principal):
        try:self.assets._active_owner(principal)
        except ValueError as exc:
            if str(exc)=='asset_not_found':raise ValueError('file_not_found') from None
            raise

    def _root_fd(self):
        if (self._root_input.is_symlink() or self._root_input.resolve() != self.root
                or self.root.is_symlink()):
            raise ValueError("file_store_unavailable")
        try:
            return os.open(self.root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                           | getattr(os, "O_NOFOLLOW", 0))
        except OSError:
            raise ValueError("file_store_unavailable") from None

    def _read_own_file(self, file_ref, principal, *, offset, max_bytes,
                       expected_version=None, expected_sha256=None,
                       cancel_event=None, deadline=None, record_usage=True):
        self._check(cancel_event, deadline)
        p = require_principal(principal)
        if self.files.is_access_barred(p, file_ref):
            raise ValueError("file_not_found")
        record = self.files.file_status(p, file_ref)
        if (record is None or record.get("tenant") != p.tenant_id
                or record.get("owner_account_id") != p.account_id):
            raise ValueError("file_not_found")
        if record.get("lifecycle") not in ("saved", "temporary"):
            raise ValueError("file_not_found")
        if record.get("lifecycle") == "temporary":
            end = record.get("expires_at")
            if end:
                try:
                    expiry=datetime.fromisoformat(end)
                    if expiry.tzinfo is None:expiry=expiry.replace(tzinfo=timezone.utc)
                    if expiry <= datetime.now(timezone.utc):raise ValueError("file_not_found")
                except (TypeError,ValueError) as exc:
                    if str(exc)=="file_not_found":raise
                    raise ValueError("file_not_found") from None
        record = self.files.verified_read_metadata(record)
        if type(record.get("size_bytes")) is not int or record["size_bytes"] < 0:
            raise ValueError("file_not_found")
        version = record.get("version", 1)
        if type(version) is not int or version < 1:
            raise ValueError("file_not_found")
        if expected_version is not None and expected_version != version:
            raise ValueError("file_changed")
        if expected_sha256 is not None and (not isinstance(expected_sha256, str)
                or not _SHA256.fullmatch(expected_sha256)):
            raise ValueError("invalid_file_hash")
        if offset > record["size_bytes"]:
            raise ValueError("invalid_file_range")
        name = record.get("name")
        if (not isinstance(name, str) or not name or len(name) > 240 or name in (".", "..")
                or Path(name).name != name or "/" in name or "\\" in name or "\x00" in name):
            raise ValueError("file_not_found")
        if record_usage and not self.files.access_file(p, file_ref):
            raise ValueError("file_not_found")
        length,actual_sha256,selected=self._scan_record(record,file_ref,offset=offset,max_bytes=max_bytes,
            expected_sha256=expected_sha256,cancel_event=cancel_event,deadline=deadline)
        self._check(cancel_event, deadline)
        fresh = self.files.file_status(p, file_ref)
        if (not fresh or fresh.get("name") != name or fresh.get("version", 1) != version
                or fresh.get("lifecycle") not in ("saved", "temporary")):
            raise ValueError("file_changed")
        if record_usage and not self.files.access_file(p, file_ref):
            raise ValueError("file_not_found")
        if self.files.is_access_barred(p, file_ref):
            raise ValueError("file_not_found")
        return {
            "ref": {"kind": "library_file", "fid": file_ref},
            "file_ref": file_ref,
            "file_id": file_ref,
            "name": name,
            "content_type": record.get("type") or "application/octet-stream",
            "total_bytes": length,
            "version": version,
            "lifecycle": fresh["lifecycle"],
            "expires_at": fresh.get("expires_at"),
            "sha256": actual_sha256,
            "offset": offset,
            "next_offset": offset + len(selected),
            "eof": offset + len(selected) >= length,
            "content_base64": base64.b64encode(selected).decode("ascii"),
        }

    @staticmethod
    def _resource(info):
        version=hashlib.sha256(json.dumps({'file_id':info['file_ref'],'file_version':info['version'],
            'sha256':info['sha256']},sort_keys=True,separators=(',',':')).encode()).hexdigest()
        return {'kind':'library_file','provider':'resource-library','id':info['file_ref'],'version':version}

    def _scan_record(self,record,file_ref,*,offset,max_bytes,expected_sha256=None,
                     sink=None,chunk_bytes=1024*1024,cancel_event=None,deadline=None):
        name=record['name']
        root_fd = self._root_fd()
        leaf = file_ref + "_" + name
        try:
            try:
                fd = os.open(leaf, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=root_fd)
            except OSError:
                raise ValueError("file_not_found") from None
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                        or before.st_size != record["size_bytes"]):
                    raise ValueError("file_changed")
                digest = hashlib.sha256()
                selected = bytearray()
                length = 0
                range_end = offset + max_bytes
                while True:
                    self._check(cancel_event, deadline)
                    chunk = stream.read(chunk_bytes)
                    self._check(cancel_event, deadline)
                    if not chunk:
                        break
                    start = max(offset, length)
                    end = min(range_end, length + len(chunk))
                    if start < end:
                        selected.extend(chunk[start - length:end - length])
                    if sink is not None:sink(chunk)
                    digest.update(chunk)
                    length += len(chunk)
                    if length > record["size_bytes"]:
                        raise ValueError("file_changed")
                after = os.fstat(stream.fileno())
                try:
                    current = os.stat(leaf, dir_fd=root_fd, follow_symlinks=False)
                except OSError:
                    raise ValueError("file_changed") from None
            identity = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
            if (length != record["size_bytes"] or identity(before) != identity(after)
                    or identity(after) != identity(current)):
                raise ValueError("file_changed")
            actual_sha256 = digest.hexdigest()
            stored_hash = record.get("content_hash")
            if stored_hash is not None and stored_hash != actual_sha256:
                raise ValueError("file_changed")
            if expected_sha256 is not None and expected_sha256 != actual_sha256:
                raise ValueError("file_changed")
        finally:
            os.close(root_fd)
        return length,actual_sha256,selected

    def stream_granted_file(self,grant_ref,recipient,sink,*,cancel_event=None,deadline=None):
        """Internal one-pass stream into unpublished storage, never an invoke action.

        The constructor resolver must validate a durable grant and current owner
        metadata/journals using this actual receiver. The sink receives tentative
        bytes: its caller must complete the publication barrier separately.
        """
        p=require_principal(recipient)
        if self._granted_record is None:raise ValueError('file_share_service_not_ready')
        if not callable(sink):raise ValueError('invalid_file_sink')
        def resolve():
            self._check(cancel_event,deadline)
            row=self._granted_record(grant_ref,p,cancel_event=cancel_event,deadline=deadline)
            if (not isinstance(row,dict) or row.get('tenant')!=p.tenant_id
                    or not isinstance(row.get('owner_account_id'),str) or not row['owner_account_id']
                    or not isinstance(row.get('id'),str) or not _FILE_ID.fullmatch(row['id'])
                    or type(row.get('version')) is not int or row['version']<1
                    or type(row.get('size_bytes')) is not int or row['size_bytes']<0
                    or not isinstance(row.get('content_hash'),str) or not _SHA256.fullmatch(row['content_hash'])
                    or row.get('lifecycle') not in ('saved','temporary')):
                raise ValueError('file_share_not_found')
            name=row.get('name')
            if (not isinstance(name,str) or not name or len(name)>240 or name in ('.','..')
                    or '/' in name or '\\' in name or '\x00' in name):raise ValueError('file_share_not_found')
            if self.files.is_access_barred_for_owner(row['tenant'],row['owner_account_id'],row['id']):
                raise ValueError('file_share_not_found')
            end=row.get('expires_at')
            if end:
                try:
                    expiry=datetime.fromisoformat(end.replace('Z','+00:00'))
                    if expiry.tzinfo is None:expiry=expiry.replace(tzinfo=timezone.utc)
                except (ValueError,TypeError,AttributeError):raise ValueError('file_share_not_found') from None
                if expiry<=datetime.now(timezone.utc):raise ValueError('file_share_not_found')
            return row
        record=resolve()
        identity=lambda row:tuple(row.get(key) for key in ('id','tenant','owner_account_id','name','version','size_bytes','content_hash'))
        fingerprint=identity(record)
        def append(chunk):
            if identity(resolve())!=fingerprint:raise ValueError('file_changed')
            sink(chunk)
            self._check(cancel_event,deadline)
        length,sha,_=self._scan_record(record,record['id'],offset=0,max_bytes=0,
            expected_sha256=record['content_hash'],sink=append,chunk_bytes=256*1024,
            cancel_event=cancel_event,deadline=deadline)
        if identity(resolve())!=fingerprint:raise ValueError('file_changed')
        return {'file_ref':record['id'],'version':record['version'],'sha256':sha,'total_bytes':length}

    def _read_reference(self,payload,p,record,*,cancel_event=None,deadline=None):
        """Bounded readonly access, with current recipient authority on both sides."""
        fid=record['id'];action=payload['action']
        keys=('id','tenant','owner_account_id','name','version','size_bytes','content_hash','_read_authority')
        identity=lambda row:tuple(row.get(key) for key in keys)
        fingerprint=identity(record)
        if payload.get('expected_version',record['version'])!=record['version']:
            raise ValueError('file_changed')
        if payload.get('expected_sha256',record['content_hash'])!=record['content_hash']:
            raise ValueError('file_changed')
        offset=payload.get('offset',0);maximum=payload.get('max_bytes',1)
        if offset>record['size_bytes']:raise ValueError('invalid_file_range')
        length,sha,selected=self._scan_record(record,fid,offset=offset,max_bytes=maximum,
            expected_sha256=record['content_hash'],cancel_event=cancel_event,deadline=deadline)
        fresh=self.readable_record(fid,p,cancel_event=cancel_event,deadline=deadline)
        self._check(cancel_event,deadline);self._active(p)
        if not fresh or identity(fresh)!=fingerprint:raise ValueError('file_changed')
        result={'ref':{'kind':'library_file','fid':fid},'file_ref':fid,'file_id':fid,
            'name':record['name'],'content_type':record['type'],'total_bytes':length,
            'version':record['version'],'sha256':sha,'lifecycle':fresh['lifecycle'],
            'expires_at':fresh.get('expires_at')}
        if action=='describe':result['resource']=self._resource(result)
        else:result.update(offset=offset,next_offset=offset+len(selected),eof=offset+len(selected)>=length,
                           content_base64=base64.b64encode(selected).decode('ascii'))
        return result

    def invoke(self, payload, principal, *, cancel_event=None, deadline=None):
        return self._invoke(payload,principal,cancel_event=cancel_event,deadline=deadline)

    def describe_for_metadata(self, file_ref, principal, *, cancel_event=None, deadline=None):
        """Constructor-only byte verification that does not extend retention."""
        return self._invoke({'action':'describe','file_ref':file_ref},principal,
            cancel_event=cancel_event,deadline=deadline,record_usage=False)

    def _invoke(self, payload, principal, *, cancel_event=None, deadline=None, record_usage=True):
        if (not isinstance(payload, dict) or payload.get("action") not in ("describe", "read")
                or set(payload) - {"action", "file_ref", "offset", "max_bytes",
                                   "expected_version", "expected_sha256"}):
            raise ValueError("invalid_file_access_request")
        self._check(cancel_event,deadline)
        file_ref = self._ref(payload)
        action = payload["action"]
        if action == "describe":
            if set(payload) - {"action", "file_ref"}:
                raise ValueError("invalid_file_access_request")
            offset, maximum = 0, 1
        else:
            offset = payload.get("offset", 0)
            maximum = payload.get("max_bytes", MAX_CHUNK_BYTES)
            if (type(offset) is not int or offset < 0 or type(maximum) is not int
                    or not 1 <= maximum <= MAX_CHUNK_BYTES):
                raise ValueError("invalid_file_range")
            if type(payload.get("expected_version")) is not int:
                raise ValueError("file_version_required")
            if not isinstance(payload.get("expected_sha256"), str):
                raise ValueError("file_hash_required")
        p = require_principal(principal)
        self._active(p)
        if self.readable_record is not None:
            shared=self.readable_record(file_ref,p,cancel_event=cancel_event,deadline=deadline)
            if shared is not None:
                return self._read_reference(payload,p,shared,cancel_event=cancel_event,deadline=deadline)
        record = self.files.file_status(p, file_ref)
        if record is None:
            raise ValueError("file_not_found")
        if self.files.is_access_barred(p, file_ref):
            raise ValueError("file_not_found")
        if self.assets._rename_pending(file_ref,p):
            raise ValueError("file_not_found")
        # Managed assets have their own receipt/version and deletion barriers.
        # A missing asset row must not make an orphan look like a legacy file.
        if record.get("source") == "public_service:library_assets":
            info = self.assets.describe_managed_file(file_ref, p,cancel_event=cancel_event,deadline=deadline)
            if action == "describe":
                result={"ref": {"kind": "library_file", "fid": file_ref},
                        "file_ref": file_ref, "file_id": file_ref, **info}
            else:
                result=self.assets.read_managed_file(file_ref, p, offset=offset, max_bytes=maximum,
                    expected_version=payload["expected_version"], expected_sha256=payload["expected_sha256"],
                    cancel_event=cancel_event, deadline=deadline)
                result={"ref":{"kind":"library_file","fid":file_ref},"file_id":file_ref,**result}
            if self.files.is_access_barred(p, file_ref):
                raise ValueError("file_not_found")
            if action=='describe':result['resource']=self._resource(result)
            self._active(p)
            return result
        result = self._read_own_file(file_ref, p, offset=offset, max_bytes=maximum,
            expected_version=payload.get("expected_version"),
            expected_sha256=payload.get("expected_sha256"),
            cancel_event=cancel_event, deadline=deadline,record_usage=record_usage)
        if action == "describe":
            result.pop("content_base64", None)
            result.pop("offset", None)
            result.pop("next_offset", None)
            result.pop("eof", None)
            result["resource"]=self._resource(result)
        self._active(p)
        return result

    def rename_file(self, file_ref, name, principal, *, expected_version, expected_name,
                    idempotency_key, cancel_event=None, deadline=None):
        """Rename one owned file through the durable provider-side journal."""
        return self.assets.rename_file(file_ref, name, principal,
            expected_version=expected_version, expected_name=expected_name,
            idempotency_key=idempotency_key, cancel_event=cancel_event, deadline=deadline)
