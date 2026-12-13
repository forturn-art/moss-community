"""Owner-scoped ordinary file uploads using the resource library's managed writer.

The HTTP adapter may pre-scan a bounded spool and pass its exact size/hash here;
all staged bytes are still re-hashed before publication. This constructor-only
service is not an invoke endpoint and never accepts a filesystem path or owner.
"""
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from contextvars import ContextVar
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
from uuid import uuid4

from dsh_plugin_runtime.host import require_principal

from .file_access import FileAccessService

MAX_UPLOAD_CHUNK_BYTES = 256 * 1024
MAX_EXCEL_SOURCE_BYTES = 2 * 1024**3
EXCEL_RETENTION_DAYS = 30
STAGING_LEASE_SECONDS = 60 * 60
UPLOAD_SOURCE = "public_service:library_uploads"
UPLOAD_PURPOSE = "library-upload"
_UPLOAD_ID = re.compile(r"[0-9a-f]{32}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_IDEMPOTENCY = re.compile(r"[A-Za-z0-9._:-]{8,128}\Z")
_FILE_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_CONTENT_TYPE = re.compile(r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+\Z")


def _stamp(value=None):
    value=value or datetime.now(timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _parse_time(value):
    parsed=datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class UploadService:
    """Persistent upload, publish, save, restore and cleanup facade."""

    supports_cancellation=True

    def __init__(self, files, assets, storage_budget=None, *, file_access=None):
        self.files=files
        self.assets=assets
        self.assets._managed_uploads=self
        self.datasets=assets.datasets
        self.storage_budget=storage_budget or assets.storage_budget
        self.file_access=file_access or FileAccessService(files,assets)
        self.root=Path(assets.root)
        self.upload_root=self.root/"managed-uploads"
        self.db_path=self.upload_root/"index.sqlite"
        self._copy_context=ContextVar("resource_library_copy",default=None)
        self.copy_publication=None
        self._office_context=ContextVar("resource_library_office",default=None)
        self.office_publication=None
        self._preprocessing_expiry=ContextVar("resource_library_preprocessing_expiry",default=None)

    @staticmethod
    def _check(cancel_event,deadline):
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError("request_cancelled")
        if deadline is not None and time.monotonic()>=deadline:
            raise ValueError("request_timeout")

    def _prepare_root(self):
        self.assets._prepare_root()
        if self.upload_root.is_symlink():
            raise ValueError("upload_store_unavailable")
        self.upload_root.mkdir(parents=True,exist_ok=True,mode=0o700)
        if self.upload_root.is_symlink() or self.upload_root.resolve()!=self.upload_root:
            raise ValueError("upload_store_unavailable")
        self.upload_root.chmod(0o700)

    @contextmanager
    def _db(self):
        self._prepare_root()
        if self.db_path.is_symlink():
            raise ValueError("upload_store_unavailable")
        fd=os.open(self.db_path,os.O_RDWR|os.O_CREAT|getattr(os,"O_NOFOLLOW",0),0o600)
        os.fchmod(fd,0o600);os.close(fd)
        db=sqlite3.connect(self.db_path,timeout=15,isolation_level=None)
        db.row_factory=sqlite3.Row
        try:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA busy_timeout=15000")
            db.execute("""CREATE TABLE IF NOT EXISTS upload_transaction(
                upload_ref TEXT PRIMARY KEY,resource_id TEXT NOT NULL UNIQUE,
                tenant TEXT NOT NULL,owner TEXT NOT NULL,idempotency_key TEXT NOT NULL,
                fingerprint TEXT NOT NULL,file_ref TEXT UNIQUE,result_file_ref TEXT,
                name TEXT NOT NULL,content_type TEXT NOT NULL,folder_id TEXT,
                purpose TEXT NOT NULL,save_original INTEGER NOT NULL,
                expected_size INTEGER NOT NULL,expected_sha256 TEXT NOT NULL,
                received INTEGER NOT NULL,state TEXT NOT NULL,version INTEGER NOT NULL,
                seal_from_version INTEGER,stage_expires_at TEXT NOT NULL,
                retention_expires_at TEXT,file_version INTEGER,
                reserve_request TEXT NOT NULL,failure_code TEXT,termination_reason TEXT,
                cleanup_idempotency_key TEXT,cleanup_fingerprint TEXT,
                expected_file_version INTEGER,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
                UNIQUE(tenant,owner,idempotency_key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS upload_save_operation(
                operation_id TEXT PRIMARY KEY,resource_id TEXT NOT NULL,tenant TEXT NOT NULL,owner TEXT NOT NULL,
                file_ref TEXT NOT NULL,idempotency_key TEXT NOT NULL,fingerprint TEXT NOT NULL,
                expected_version INTEGER NOT NULL,operation TEXT NOT NULL,state TEXT NOT NULL,
                created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
                UNIQUE(tenant,owner,idempotency_key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS upload_publish_operation(
                upload_ref TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,fingerprint TEXT NOT NULL,
                expected_version INTEGER NOT NULL,state TEXT NOT NULL,
                created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
                UNIQUE(tenant,owner,idempotency_key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS upload_cleanup_operation(
                resource_id TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,
                file_ref TEXT NOT NULL,idempotency_key TEXT NOT NULL,fingerprint TEXT NOT NULL,
                expected_version INTEGER NOT NULL,reason TEXT NOT NULL,state TEXT NOT NULL,
                file_name TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
                UNIQUE(tenant,owner,idempotency_key))""")
            cleanup_columns={r[1] for r in db.execute("PRAGMA table_info(upload_cleanup_operation)")}
            if "file_name" not in cleanup_columns:
                db.execute("ALTER TABLE upload_cleanup_operation ADD COLUMN file_name TEXT NOT NULL DEFAULT ''")
            columns={r[1] for r in db.execute("PRAGMA table_info(upload_transaction)")}
            if "copy_binding" not in columns:
                db.execute("ALTER TABLE upload_transaction ADD COLUMN copy_binding TEXT")
            if "office_binding" not in columns:
                db.execute("ALTER TABLE upload_transaction ADD COLUMN office_binding TEXT")
            if "restore_binding" not in columns:
                db.execute("ALTER TABLE upload_transaction ADD COLUMN restore_binding TEXT")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback();raise
        finally:
            db.close()

    @staticmethod
    def _validate(name,content_type,size_bytes,content_sha256,idempotency_key,purpose,save_original,folder_id):
        if (not isinstance(name,str) or not name.strip() or len(name)>240 or name in (".","..")
                or Path(name).name!=name or "/" in name or "\\" in name or "\x00" in name
                or any(ord(ch)<32 or ord(ch)==127 for ch in name)):
            raise ValueError("invalid_upload_request")
        if (not isinstance(content_type,str) or len(content_type)>100
                or not _CONTENT_TYPE.fullmatch(content_type)):
            raise ValueError("invalid_upload_request")
        if type(size_bytes) is not int or size_bytes<0:
            raise ValueError("invalid_upload_request")
        if not isinstance(content_sha256,str) or not _SHA256.fullmatch(content_sha256):
            raise ValueError("invalid_upload_request")
        if not isinstance(idempotency_key,str) or not _IDEMPOTENCY.fullmatch(idempotency_key):
            raise ValueError("invalid_upload_request")
        if purpose not in ("ordinary","excel-intake","file-intake") or type(save_original) is not bool:
            raise ValueError("invalid_upload_request")
        if purpose=="excel-intake" and (Path(name).suffix.lower() not in (".xlsx",".csv")
                or size_bytes>MAX_EXCEL_SOURCE_BYTES):
            raise ValueError("excel_upload_not_supported")
        if purpose=="file-intake" and size_bytes>MAX_EXCEL_SOURCE_BYTES:
            raise ValueError("intake_file_too_large")
        if folder_id is not None and (not isinstance(folder_id,str) or not folder_id or len(folder_id)>100):
            raise ValueError("invalid_upload_request")

    def _resource_id(self,upload_ref):
        return "upload:"+upload_ref

    def _reserve_request(self,resource_id,size_bytes):
        return {"action":"reserve","resource_id":resource_id,
            "idempotency_key":_digest({"resource":resource_id,"action":"reserve","prior":0,
                "size":size_bytes,"count":1,"temporary":size_bytes}),
            "purpose":UPLOAD_PURPOSE,"size_bytes":size_bytes,"count":1,
            "temporary_bytes":size_bytes}

    def _owned(self,db,upload_ref,principal):
        if not isinstance(upload_ref,str) or not _UPLOAD_ID.fullmatch(upload_ref):
            raise ValueError("upload_not_found")
        row=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=? AND tenant=? AND owner=?",
                       (upload_ref,principal.tenant_id,principal.account_id)).fetchone()
        if (row is None or row["copy_binding"]!=self._copy_context.get()
                or row["office_binding"]!=self._office_context.get()):raise ValueError("upload_not_found")
        return row

    def _file_status(self,principal,file_ref):
        try:
            status=self.files.file_status(principal,file_ref)
        except Exception as exc:
            if getattr(exc,"status_code",None)==404: return None
            raise
        if (status.get("tenant")!=principal.tenant_id
                or status.get("owner_account_id")!=principal.account_id):
            return None
        return status

    def _readable_duplicate(self,principal,content_sha256,size_bytes,*,exclude_file_ref=None,
                            cancel_event=None,deadline=None,upload_db=None,folder_id=None):
        # A directed upload must create an item in its chosen directory. Reusing
        # an unrelated root object would discard that placement and its lock.
        if folder_id is not None:return None
        if exclude_file_ref is not None:
            with self.files.catalog._lock:
                if self.files.catalog._protection()._policy('file',exclude_file_ref,
                        principal.tenant_id,principal.account_id):return None
        for candidate in self.files.find_by_hash(principal,content_sha256,size_bytes):
            file_ref=candidate.get("id")
            if file_ref==exclude_file_ref or not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref):
                continue
            if candidate.get("source")==UPLOAD_SOURCE:
                if self.files.is_access_barred(principal,file_ref):continue
                if upload_db is not None:
                    office=upload_db.execute("SELECT 1 FROM upload_transaction WHERE file_ref=? AND office_binding IS NOT NULL",(file_ref,)).fetchone()
                else:
                    with self._db() as db:office=db.execute("SELECT 1 FROM upload_transaction WHERE file_ref=? AND office_binding IS NOT NULL",(file_ref,)).fetchone()
                if office:continue
            try:
                described=self.file_access.invoke({"action":"describe","file_ref":file_ref},principal,
                    cancel_event=cancel_event,deadline=deadline)
            except (ValueError,OSError):
                continue
            if (described.get("sha256")==content_sha256
                    and described.get("total_bytes")==size_bytes
                    and described.get("lifecycle") in ("saved","temporary")):
                return {**described,"source":candidate.get("source")}
        return None

    def _status(self,row,principal,*,include_storage=False):
        value={"upload_ref":row["upload_ref"],"state":row["state"],"version":row["version"],
            "received_bytes":row["received"],"size_bytes":row["expected_size"],
            "content_sha256":row["expected_sha256"],"expires_at":row["stage_expires_at"]}
        if include_storage:
            # The allocation receipt is the provider's last acknowledged budget operation.
            # Pending reconciliation must never be presented as zero current occupancy.
            with self.assets._budget_db() as db:
                allocation=db.execute("SELECT receipt,pending_request FROM allocation WHERE resource_id=? AND tenant=? AND owner=? AND purpose=?",
                    (row["resource_id"],principal.tenant_id,principal.account_id,UPLOAD_PURPOSE)).fetchone()
            charge={"state":"unknown","pending":True}
            if allocation and not allocation["pending_request"]:
                receipt=json.loads(allocation["receipt"] or '{}')
                if (receipt.get("state") in ("reserved","committed","cleanup_pending","released")
                        and all(type(receipt.get(k)) is int and receipt[k]>=0 for k in ("size_bytes","temporary_bytes"))):
                    released=receipt["state"]=="released"
                    charge={"state":receipt["state"],"size_bytes":0 if released else receipt["size_bytes"],
                        "temporary_bytes":0 if released else receipt["temporary_bytes"],"pending":False}
            value["storage_charge"]=charge
        if row["failure_code"]:value["failure_code"]=row["failure_code"]
        if row["state"]=="deduplicated":
            file=self.file_access.invoke({"action":"describe","file_ref":row["result_file_ref"]},principal)
            return {**value,"file_ref":row["result_file_ref"],"deduplicated":True,
                    "lifecycle":file.get("lifecycle"),"file_version":file.get("version"),
                    "expires_at":file.get("expires_at")}
        if row["state"] in ("published","published_temporary"):
            file=self.file_access.invoke({"action":"describe","file_ref":row["file_ref"]},principal)
            value.update(file_ref=row["file_ref"],file_version=file.get("version"),
                         lifecycle=file.get("lifecycle"),expires_at=file.get("expires_at"))
        return value

    def _ensure_placeholder(self,row,principal):
        key="upload-publish:"+row["upload_ref"]
        fingerprint=_digest({"upload_ref":row["upload_ref"],"file_ref":row["file_ref"],
            "size_bytes":row["expected_size"],"content_sha256":row["expected_sha256"],
            "purpose":row["purpose"],"save_original":bool(row["save_original"])})
        self.files.define_upload_placeholder(principal,row["file_ref"],row["name"],
            row["content_type"],row["folder_id"],expected_size=row["expected_size"],
            content_hash=row["expected_sha256"],operation_key=key,fingerprint=fingerprint)
        self.assets._ensure_managed_file(row["file_ref"],row["name"])

    @contextmanager
    def _for_copy(self,binding):
        """Constructor-only access to a durable receive operation, never an RPC option."""
        if not isinstance(binding,str) or not _UPLOAD_ID.fullmatch(binding):
            raise ValueError("file_copy_not_found")
        token=self._copy_context.set(binding)
        try:yield self
        finally:self._copy_context.reset(token)

    @contextmanager
    def _for_office(self,binding):
        if not isinstance(binding,str) or not _UPLOAD_ID.fullmatch(binding):
            raise ValueError("office_operation_not_found")
        if self._copy_context.get() is not None:raise ValueError("invalid_upload_request")
        token=self._office_context.set(binding)
        try:yield self
        finally:self._office_context.reset(token)

    @contextmanager
    def _for_preprocessing(self,expires_at):
        # Only the same-owner mechanical processor receives this binding. It is
        # deliberately absent from every public upload request.
        value=_parse_time(expires_at)
        if value<=datetime.now(timezone.utc):raise ValueError('source_not_found')
        token=self._preprocessing_expiry.set(_stamp(value))
        try:yield self
        finally:self._preprocessing_expiry.reset(token)

    def begin(self,principal,*,name,content_type,size_bytes,content_sha256,idempotency_key,
              folder_id=None,purpose="ordinary",save_original=False,
              cancel_event=None,deadline=None):
        p=require_principal(principal);self._check(cancel_event,deadline)
        binding=self._copy_context.get()
        office_binding=self._office_context.get()
        if office_binding and (binding or purpose!="ordinary" or save_original):
            raise ValueError("invalid_upload_request")
        self.assets._active_owner(p)
        self._validate(name,content_type,size_bytes,content_sha256,idempotency_key,
                       purpose,save_original,folder_id)
        if self.storage_budget is None:raise ValueError("storage_budget_unavailable")
        if folder_id is not None:self.files.get_folder(p,folder_id)
        fingerprint=_digest({"name":name,"content_type":content_type,"size_bytes":size_bytes,
            "content_sha256":content_sha256,"folder_id":folder_id,"purpose":purpose,
            "save_original":save_original,**({"copy_binding":binding} if binding else {}),
            **({"office_binding":office_binding} if office_binding else {})})
        with self.assets.datasets._db(cancel_event,deadline):
            with self._db() as db:
                prior=db.execute("SELECT * FROM upload_transaction WHERE tenant=? AND owner=? AND idempotency_key=?",
                                 (p.tenant_id,p.account_id,idempotency_key)).fetchone()
                if prior is not None:
                    if prior["copy_binding"]!=binding or prior["office_binding"]!=office_binding:
                        raise ValueError("upload_not_found")
                    if prior["fingerprint"]!=fingerprint:raise ValueError("idempotency_conflict")
                    if prior["state"] in ("uploading","sealed","publishing","published","published_temporary",
                                           "save_pending","cancel_pending","cleanup_pending","cancelled",
                                           "expired","deduplicated"):
                        return self._status(prior,p)
                    row=prior
                else:
                    duplicate=None if binding or office_binding else self._readable_duplicate(p,content_sha256,size_bytes,
                        cancel_event=cancel_event,deadline=deadline,upload_db=db,folder_id=folder_id)
                    if duplicate is not None:
                        upload_ref=secrets.token_hex(16);stamp=_stamp()
                        db.execute("""INSERT INTO upload_transaction(upload_ref,resource_id,tenant,owner,
                            idempotency_key,fingerprint,file_ref,result_file_ref,name,content_type,folder_id,
                            purpose,save_original,expected_size,expected_sha256,received,state,version,
                            stage_expires_at,reserve_request,created_at,updated_at)
                            VALUES(?,?,?,?,?,?,NULL,?,?,?,?,?,?,?, ?,0,'deduplicated',1,?,'{}',?,?)""",
                            (upload_ref,self._resource_id(upload_ref),p.tenant_id,p.account_id,idempotency_key,
                             fingerprint,duplicate["file_ref"],name,content_type,folder_id,purpose,
                             int(save_original),size_bytes,content_sha256,
                             _stamp(datetime.now(timezone.utc)+timedelta(seconds=STAGING_LEASE_SECONDS)),
                             stamp,stamp))
                        saved=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=?",(upload_ref,)).fetchone()
                        return self._status(saved,p)
                    upload_ref=secrets.token_hex(16);resource_id=self._resource_id(upload_ref)
                    file_ref=str(uuid4());stamp=_stamp()
                    reserve_request=self._reserve_request(resource_id,size_bytes)
                    db.execute("""INSERT INTO upload_transaction(upload_ref,resource_id,tenant,owner,
                        idempotency_key,fingerprint,file_ref,result_file_ref,name,content_type,folder_id,
                        purpose,save_original,expected_size,expected_sha256,received,state,version,
                        stage_expires_at,reserve_request,created_at,updated_at)
                        VALUES(?,?,?,?,?,?,?,NULL,?,?,?,?,?,?,?,0,'reserving',1,?,?,?,?)""",
                        (upload_ref,resource_id,p.tenant_id,p.account_id,idempotency_key,fingerprint,
                         file_ref,name,content_type,folder_id,purpose,int(save_original),size_bytes,
                         content_sha256,_stamp(datetime.now(timezone.utc)+timedelta(seconds=STAGING_LEASE_SECONDS)),
                         _canonical(reserve_request).decode(),stamp,stamp))
                    db.execute("UPDATE upload_transaction SET copy_binding=? WHERE upload_ref=?",(binding,upload_ref))
                    db.execute("UPDATE upload_transaction SET office_binding=? WHERE upload_ref=?",(office_binding,upload_ref))
                    row=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=?",(upload_ref,)).fetchone()
            if row["state"]=="quota_denied":
                duplicate=None if binding or office_binding else self._readable_duplicate(p,row["expected_sha256"],row["expected_size"],
                    cancel_event=cancel_event,deadline=deadline,folder_id=row["folder_id"])
                if duplicate is not None:
                    with self._db() as db:
                        db.execute("UPDATE upload_transaction SET state='deduplicated',result_file_ref=?,updated_at=? WHERE upload_ref=?",
                                   (duplicate["file_ref"],_stamp(),row["upload_ref"]))
                        updated=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=?",(row["upload_ref"],)).fetchone()
                    return self._status(updated,p)
            try:
                self.assets._budget_update(p,row["resource_id"],size_bytes,size_bytes,purpose=UPLOAD_PURPOSE)
            except (ValueError,OSError) as exc:
                code=str(exc)
                if code.startswith(("quota_exceeded","configuration_","storage_usage_","account_")):
                    with self._db() as db:
                        db.execute("UPDATE upload_transaction SET state='quota_denied',failure_code=?,updated_at=? WHERE upload_ref=?",
                                   (code,_stamp(),row["upload_ref"]))
                raise
            with self._db() as db:
                current=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=? AND tenant=? AND owner=?",
                                   (row["upload_ref"],p.tenant_id,p.account_id)).fetchone()
                if current is None:raise ValueError("upload_not_found")
            self._ensure_placeholder(current,p)
            if size_bytes==0:self.assets._ensure_managed_file(current["file_ref"],current["name"])
            with self._db() as db:
                db.execute("UPDATE upload_transaction SET state='uploading',failure_code=NULL,updated_at=? WHERE upload_ref=?",
                           (_stamp(),current["upload_ref"]))
                updated=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=?",(current["upload_ref"],)).fetchone()
            return self._status(updated,p)

    @staticmethod
    def _publish_barrier(row):
        key="upload-publish:"+row["upload_ref"]
        fingerprint=_digest({"upload_ref":row["upload_ref"],"file_ref":row["file_ref"],
            "size_bytes":row["expected_size"],"content_sha256":row["expected_sha256"],
            "purpose":row["purpose"],"save_original":bool(row["save_original"])})
        return key,fingerprint

    def _verify_staged_file(self,row,cancel_event=None,deadline=None):
        self._check(cancel_event,deadline)
        self.assets._prepare_root()
        path=self.assets._managed_path(row["file_ref"],row["name"])
        root_fd=os.open(self.assets.files_root,os.O_RDONLY|getattr(os,"O_DIRECTORY",0)|getattr(os,"O_NOFOLLOW",0))
        try:
            fd=os.open(path.name,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0),dir_fd=root_fd)
            with os.fdopen(fd,"rb") as stream:
                before=os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size!=row["expected_size"]:
                    raise ValueError("upload_content_changed")
                digest=hashlib.sha256();length=0
                while True:
                    self._check(cancel_event,deadline)
                    block=stream.read(1024*1024)
                    if not block:break
                    digest.update(block);length+=len(block)
                    if length>row["expected_size"]:raise ValueError("upload_content_changed")
                after=os.fstat(stream.fileno())
                current=os.stat(path.name,dir_fd=root_fd,follow_symlinks=False)
            ident=lambda value:(value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns)
            if (length!=row["expected_size"] or ident(before)!=ident(after) or ident(after)!=ident(current)
                    or digest.hexdigest()!=row["expected_sha256"]):
                raise ValueError("upload_content_changed")
            return path
        except OSError:
            raise ValueError("upload_content_changed") from None
        finally:
            os.close(root_fd)

    def _chunk_matches(self,row,offset,chunk):
        path=self.assets._managed_path(row["file_ref"],row["name"])
        root_fd=None
        try:
            root_fd=os.open(self.assets.files_root,os.O_RDONLY|getattr(os,"O_DIRECTORY",0)|getattr(os,"O_NOFOLLOW",0))
            fd=os.open(path.name,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0),dir_fd=root_fd)
            with os.fdopen(fd,"rb") as stream:
                before=os.fstat(stream.fileno())
                if (not stat.S_ISREG(before.st_mode) or before.st_nlink!=1
                        or before.st_size<row["received"] or before.st_size>row["expected_size"]):
                    raise ValueError("upload_content_changed")
                stream.seek(offset);prior=stream.read(len(chunk));after=os.fstat(stream.fileno())
                current=os.stat(path.name,dir_fd=root_fd,follow_symlinks=False)
            ident=lambda value:(value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns)
            if ident(before)!=ident(after) or ident(after)!=ident(current):raise ValueError("upload_content_changed")
            return prior==chunk
        except OSError:
            raise ValueError("upload_content_changed") from None
        finally:
            if root_fd is not None:os.close(root_fd)

    def append(self,principal,*,upload_ref,offset,content_base64,cancel_event=None,deadline=None):
        p=require_principal(principal);self._check(cancel_event,deadline);self.assets._active_owner(p)
        if (not isinstance(upload_ref,str) or not _UPLOAD_ID.fullmatch(upload_ref)
                or type(offset) is not int or offset<0 or not isinstance(content_base64,str)
                or len(content_base64)>((MAX_UPLOAD_CHUNK_BYTES+2)//3)*4):
            raise ValueError("invalid_upload_request")
        try:chunk=base64.b64decode(content_base64,validate=True)
        except (binascii.Error,ValueError):raise ValueError("invalid_upload_request") from None
        if not chunk or len(chunk)>MAX_UPLOAD_CHUNK_BYTES:raise ValueError("invalid_upload_request")
        with self.datasets._db(cancel_event,deadline):
            with self._db() as db:
                row=self._owned(db,upload_ref,p)
                if row["state"]!="uploading":raise ValueError("upload_not_open")
                if _parse_time(row["stage_expires_at"])<=datetime.now(timezone.utc):
                    raise ValueError("upload_expired")
                if offset<row["received"] and offset+len(chunk)<=row["received"]:
                    if not self._chunk_matches(row,offset,chunk):raise ValueError("upload_offset_conflict")
                    return self._status(row,p)
                if offset!=row["received"] or row["received"]+len(chunk)>row["expected_size"]:
                    raise ValueError("upload_offset_conflict")
                self.assets._append_managed_chunk(row["file_ref"],row["name"],row["received"],chunk,
                                                  cancel_event,deadline)
                db.execute("UPDATE upload_transaction SET received=received+?,version=version+1,updated_at=? WHERE upload_ref=?",
                           (len(chunk),_stamp(),upload_ref))
                updated=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=?",(upload_ref,)).fetchone()
                return self._status(updated,p)

    def seal(self,principal,*,upload_ref,expected_version,cancel_event=None,deadline=None):
        p=require_principal(principal);self._check(cancel_event,deadline);self.assets._active_owner(p)
        if (not isinstance(upload_ref,str) or not _UPLOAD_ID.fullmatch(upload_ref)
                or type(expected_version) is not int or expected_version<1):
            raise ValueError("invalid_upload_request")
        with self.datasets._db(cancel_event,deadline):
            with self._db() as db:
                row=self._owned(db,upload_ref,p)
                if row["state"] in ("sealed","publishing","published","published_temporary"):
                    if row["seal_from_version"]==expected_version:return self._status(row,p)
                    raise ValueError("upload_version_changed")
                if row["state"]!="uploading":raise ValueError("upload_not_open")
                if row["version"]!=expected_version:raise ValueError("upload_version_changed")
                if row["received"]!=row["expected_size"]:raise ValueError("upload_size_mismatch")
                path=self._verify_staged_file(row,cancel_event,deadline)
                os.chmod(path,0o400,follow_symlinks=False)
                next_version=row["version"]+1
                db.execute("UPDATE upload_transaction SET state='sealed',seal_from_version=?,version=?,updated_at=? WHERE upload_ref=?",
                           (row["version"],next_version,_stamp(),upload_ref))
                sealed=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=?",(upload_ref,)).fetchone()
                return self._status(sealed,p)

    def _operation_fingerprint(self,operation,file_ref,expected_version,size_bytes,content_sha256):
        return _digest({"operation":operation,"file_ref":file_ref,"expected_version":expected_version,
            "size_bytes":size_bytes,"content_sha256":content_sha256})

    def _recorded_names(self,tenant,owner,file_ref,*extra):
        names={value for value in extra if isinstance(value,str)}
        names.update(self.files.file_operation_names(tenant,owner,file_ref))
        names={name for name in names if self.files._safe_managed_name(name)}
        if not names:raise ValueError("upload_recovery_conflict")
        return names

    def _unlink_paths(self,file_ref,names,*,expected_size=None,expected_sha256=None,
                      allow_partial=False,cancel_event=None,deadline=None):
        if not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref):
            raise ValueError("upload_recovery_conflict")
        names={name for name in names if isinstance(name,str) and self.files._safe_managed_name(name)}
        if not names:raise ValueError("upload_recovery_conflict")
        self.assets._prepare_root()
        root_fd=os.open(self.assets.files_root,os.O_RDONLY|getattr(os,"O_DIRECTORY",0)|getattr(os,"O_NOFOLLOW",0))
        try:
            for name in sorted(names):
                self._check(cancel_event,deadline)
                try:before=os.stat(file_ref+"_"+name,dir_fd=root_fd,follow_symlinks=False)
                except FileNotFoundError:continue
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:
                    raise ValueError("upload_cleanup_pending")
                try:
                    fd=os.open(file_ref+"_"+name,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0),dir_fd=root_fd)
                    with os.fdopen(fd,"rb") as stream:
                        initial=os.fstat(stream.fileno())
                        if (not stat.S_ISREG(initial.st_mode) or initial.st_nlink!=1
                                or (initial.st_dev,initial.st_ino)!=(before.st_dev,before.st_ino)):
                            raise ValueError("upload_cleanup_pending")
                        if allow_partial:
                            if type(expected_size) is not int or initial.st_size>expected_size:
                                raise ValueError("upload_cleanup_pending")
                        else:
                            if type(expected_size) is not int or initial.st_size!=expected_size:
                                raise ValueError("upload_content_changed")
                            digest=hashlib.sha256();length=0
                            while True:
                                self._check(cancel_event,deadline)
                                block=stream.read(1024*1024)
                                if not block:break
                                digest.update(block);length+=len(block)
                            if length!=expected_size or digest.hexdigest()!=expected_sha256:
                                raise ValueError("upload_content_changed")
                        after=os.fstat(stream.fileno())
                    current=os.stat(file_ref+"_"+name,dir_fd=root_fd,follow_symlinks=False)
                    identity=lambda value:(value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns)
                    if identity(initial)!=identity(after) or identity(after)!=identity(current):
                        raise ValueError("upload_content_changed")
                except OSError:
                    raise ValueError("upload_cleanup_pending") from None
                self._check(cancel_event,deadline)
                os.unlink(file_ref+"_"+name,dir_fd=root_fd)
                os.fsync(root_fd)
        except OSError:
            raise ValueError("upload_cleanup_pending") from None
        finally:os.close(root_fd)

    def _ensure_cleanup_journal(self,row,*,reason,idempotency_key,expected_version,fingerprint,file_name):
        now=_stamp()
        with self._db() as db:
            current=db.execute("SELECT * FROM upload_cleanup_operation WHERE resource_id=?",
                               (row["resource_id"],)).fetchone()
            if current is not None:
                if (current["tenant"]!=row["tenant"] or current["owner"]!=row["owner"]
                        or current["file_ref"]!=row["file_ref"] or current["reason"]!=reason
                        or current["idempotency_key"]!=idempotency_key
                        or current["fingerprint"]!=fingerprint
                        or current["expected_version"]!=expected_version
                        or current["file_name"] not in ("",file_name)):
                    raise ValueError("idempotency_conflict")
                if not current["file_name"]:
                    db.execute("UPDATE upload_cleanup_operation SET file_name=?,updated_at=? WHERE resource_id=?",
                               (file_name,now,row["resource_id"]))
                    current=db.execute("SELECT * FROM upload_cleanup_operation WHERE resource_id=?",
                                       (row["resource_id"],)).fetchone()
                return dict(current)
            duplicate=db.execute("SELECT * FROM upload_cleanup_operation WHERE tenant=? AND owner=? AND idempotency_key=?",
                                 (row["tenant"],row["owner"],idempotency_key)).fetchone()
            if duplicate is not None:raise ValueError("idempotency_conflict")
            db.execute("INSERT INTO upload_cleanup_operation(resource_id,tenant,owner,file_ref,idempotency_key,fingerprint,expected_version,reason,state,file_name,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,'pending',?,?,?)",
                (row["resource_id"],row["tenant"],row["owner"],row["file_ref"],idempotency_key,
                 fingerprint,expected_version,reason,file_name,now,now))
            db.execute("UPDATE upload_transaction SET state='cleanup_pending',termination_reason=?,cleanup_idempotency_key=?,cleanup_fingerprint=?,expected_file_version=?,updated_at=? WHERE resource_id=?",
                (reason,idempotency_key,fingerprint,expected_version,now,row["resource_id"]))
            return dict(db.execute("SELECT * FROM upload_cleanup_operation WHERE resource_id=?",
                                   (row["resource_id"],)).fetchone())

    def _file_operation(self,row,operation,expected_version,*,name,idempotency_key,fingerprint):
        return self.files.begin_file_operation_for_owner(row["tenant"],row["owner"],row["file_ref"],
            operation,expected_version,old_name=name,size_bytes=row["expected_size"],
            content_hash=row["expected_sha256"],idempotency_key=idempotency_key,
            fingerprint=fingerprint)

    def _promote_temporary_file(self,file_ref,principal,*,idempotency_key,cancel_event=None,
                                deadline=None,lock_held=False):
        p=require_principal(principal);self.assets._active_owner(p)
        status=self._file_status(p,file_ref)
        if not status or status.get("source")!=UPLOAD_SOURCE:
            return status
        with self._db() as db:
            upload=db.execute("SELECT * FROM upload_transaction WHERE file_ref=? AND tenant=? AND owner=?",
                              (file_ref,p.tenant_id,p.account_id)).fetchone()
            if upload is None or upload["state"] not in ("published_temporary","restored_temporary","save_pending","published"):
                raise ValueError("upload_not_found")
        if status.get("lifecycle")=="saved" and upload["state"]=="published":return status
        if status.get("lifecycle") not in ("saved","temporary"):raise ValueError("file_not_available")
        version=status.get("version",1);name=status.get("name")
        fingerprint=self._operation_fingerprint("save",file_ref,version,upload["expected_size"],upload["expected_sha256"])
        operation_key="upload-save:"+idempotency_key
        with self._db() as db:
            old=db.execute("SELECT * FROM upload_save_operation WHERE tenant=? AND owner=? AND idempotency_key=?",
                           (p.tenant_id,p.account_id,idempotency_key)).fetchone()
            if old is not None and (old["file_ref"]!=file_ref or old["fingerprint"]!=fingerprint or old["operation"]!="save"):
                raise ValueError("idempotency_conflict")
            if old is None:
                db.execute("INSERT INTO upload_save_operation(operation_id,resource_id,tenant,owner,file_ref,idempotency_key,fingerprint,expected_version,operation,state,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,'pending',?,?)",
                    (secrets.token_hex(16),upload["resource_id"],p.tenant_id,p.account_id,file_ref,idempotency_key,
                     fingerprint,version,"save",_stamp(),_stamp()))
                db.execute("UPDATE upload_transaction SET state='save_pending',updated_at=? WHERE upload_ref=?",
                           (_stamp(),upload["upload_ref"]))
        with (nullcontext() if lock_held else
              self.datasets._db(cancel_event,deadline,check_after_yield=False)):
            self.files.begin_file_operation(p,file_ref,"save",version,old_name=name,
                size_bytes=upload["expected_size"],content_hash=upload["expected_sha256"],
                idempotency_key=operation_key,fingerprint=fingerprint)
            self.files.set_published_lifecycle(p,file_ref,version,"saved")
            self.assets._budget_update(p,upload["resource_id"],upload["expected_size"],0,purpose=UPLOAD_PURPOSE)
            self.assets._budget_transition(p,upload["resource_id"],"commit",purpose=UPLOAD_PURPOSE)
            self.files.finish_file_operation(p,file_ref,"save",version,idempotency_key=operation_key,
                fingerprint=fingerprint,state="complete")
            with self._db() as db:
                db.execute("UPDATE upload_save_operation SET state='complete',updated_at=? WHERE tenant=? AND owner=? AND idempotency_key=?",
                           (_stamp(),p.tenant_id,p.account_id,idempotency_key))
                db.execute("UPDATE upload_transaction SET state='published',retention_expires_at=NULL,updated_at=? WHERE upload_ref=?",
                           (_stamp(),upload["upload_ref"]))
        return self.file_access.invoke({"action":"describe","file_ref":file_ref},p,
            cancel_event=cancel_event,deadline=deadline)

    def publish(self,principal,*,upload_ref,expected_version,idempotency_key,
                cancel_event=None,deadline=None):
        p=require_principal(principal);self._check(cancel_event,deadline);self.assets._active_owner(p)
        if (not isinstance(upload_ref,str) or not _UPLOAD_ID.fullmatch(upload_ref)
                or type(expected_version) is not int or expected_version<1
                or not isinstance(idempotency_key,str) or not _IDEMPOTENCY.fullmatch(idempotency_key)):
            raise ValueError("invalid_upload_request")
        fingerprint=_digest({"upload_ref":upload_ref,"expected_version":expected_version,**({"derived_expires_at":self._preprocessing_expiry.get()} if self._preprocessing_expiry.get() else {})})
        with self.datasets._db(cancel_event,deadline,check_after_yield=False):
            with self._db() as db:
                row=self._owned(db,upload_ref,p)
                prior=db.execute("SELECT * FROM upload_publish_operation WHERE upload_ref=?",
                                 (upload_ref,)).fetchone()
                if prior is not None and (prior["idempotency_key"]!=idempotency_key
                        or prior["fingerprint"]!=fingerprint):
                    raise ValueError("idempotency_conflict")
                if row["state"] in ("published","published_temporary","deduplicated"):
                    return self._status(row,p)
                if row["state"] not in ("sealed","publishing"):
                    raise ValueError("upload_not_sealed")
                if row["version"]!=expected_version:
                    raise ValueError("upload_version_changed")
                if prior is None:
                    stamp=_stamp()
                    db.execute("INSERT INTO upload_publish_operation(upload_ref,tenant,owner,idempotency_key,fingerprint,expected_version,state,created_at,updated_at) VALUES(?,?,?,?,?,?, 'pending',?,?)",
                        (upload_ref,p.tenant_id,p.account_id,idempotency_key,fingerprint,
                         expected_version,stamp,stamp))
                db.execute("UPDATE upload_transaction SET state='publishing',updated_at=? WHERE upload_ref=?",
                           (_stamp(),upload_ref))
                row=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=?",(upload_ref,)).fetchone()
            if row['state']=='publishing' and self._recover_published(row):
                with self._db() as db:recovered=self._owned(db,upload_ref,p)
                return self._status(recovered,p)
            if _parse_time(row["stage_expires_at"])<=datetime.now(timezone.utc):
                raise ValueError("upload_expired")
            self._verify_staged_file(row,cancel_event,deadline)
            duplicate=None if row["copy_binding"] or row["office_binding"] else self._readable_duplicate(p,row["expected_sha256"],row["expected_size"],
                exclude_file_ref=row["file_ref"],cancel_event=cancel_event,deadline=deadline,folder_id=row["folder_id"])
            if duplicate is not None:
                if row["purpose"]=="ordinary" or row["save_original"]:
                    duplicate_status=self._file_status(p,duplicate["file_ref"])
                    if (duplicate_status and duplicate_status.get("lifecycle")=="temporary"
                            and duplicate.get("source")==UPLOAD_SOURCE):
                        promote_key="promote-"+_digest({"upload_ref":upload_ref,
                            "file_ref":duplicate["file_ref"],"version":duplicate_status.get("version")})
                        duplicate=self._promote_temporary_file(duplicate["file_ref"],p,
                            idempotency_key=promote_key,cancel_event=cancel_event,deadline=deadline,
                            lock_held=True)
                self._cleanup_resource(row,reason="deduplicated",idempotency_key="cleanup-"+_digest({
                    "resource_id":row["resource_id"],"reason":"deduplicated"}),expected_version=1,
                    fingerprint=_digest({"resource_id":row["resource_id"],"reason":"deduplicated",
                        "file_ref":row["file_ref"]}),final_state="deduplicated",principal=p,
                    cancel_event=cancel_event,deadline=deadline)
                with self._db() as db:
                    db.execute("UPDATE upload_transaction SET result_file_ref=?,state='deduplicated',updated_at=? WHERE upload_ref=?",
                               (duplicate["file_ref"],_stamp(),upload_ref))
                    db.execute("UPDATE upload_publish_operation SET state='complete',updated_at=? WHERE upload_ref=?",
                               (_stamp(),upload_ref))
                    updated=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=?",(upload_ref,)).fetchone()
                return self._status(updated,p)

            key,barrier_fingerprint=self._publish_barrier(row)
            self.files.begin_file_operation(p,row["file_ref"],"publish",1,
                old_name=row["name"],size_bytes=row["expected_size"],
                content_hash=row["expected_sha256"],idempotency_key=key,
                fingerprint=barrier_fingerprint)
            self.files.update_size(p,row["file_ref"],f"{row['expected_size']/1024:.1f} KB",
                row["expected_size"],row["expected_sha256"])
            temporary=bool(row["office_binding"]) or (row["purpose"] in ("excel-intake","file-intake") and not row["save_original"])
            expiry=None
            if row["office_binding"]:
                if self.office_publication is None:raise ValueError("office_service_not_ready")
            elif temporary:
                expiry=_stamp(datetime.now(timezone.utc)+timedelta(days=EXCEL_RETENTION_DAYS))
                if self._preprocessing_expiry.get():expiry=min(expiry,self._preprocessing_expiry.get())
                if _parse_time(expiry)<=datetime.now(timezone.utc):raise ValueError("source_not_found")
                self.files.publish_excel_temporary(p,row["file_ref"],EXCEL_RETENTION_DAYS,1,expiry)
            else:
                self.files.set_published_lifecycle(p,row["file_ref"],1,"saved")
                self.assets._budget_update(p,row["resource_id"],row["expected_size"],0,
                                          purpose=UPLOAD_PURPOSE)
                self.assets._budget_transition(p,row["resource_id"],"commit",purpose=UPLOAD_PURPOSE)
            check=None
            if row["copy_binding"]:
                if self.copy_publication is None:raise ValueError("file_copy_service_not_ready")
                check=lambda db:self.copy_publication(db,row,p,cancel_event=cancel_event,deadline=deadline)
            elif row["office_binding"]:
                check=lambda db:self.office_publication(db,row,p,cancel_event=cancel_event,deadline=deadline)
            if row["office_binding"] or row["copy_binding"]:
                self.files.finish_catalog_publication(p,row["file_ref"],1,
                    idempotency_key=key,fingerprint=barrier_fingerprint,publication_check=check)
            else:
                self.files.finish_file_operation(p,row["file_ref"],"publish",1,
                    idempotency_key=key,fingerprint=barrier_fingerprint,state="complete",publication_check=check)
            with self._db() as db:
                state="published_temporary" if temporary else "published"
                db.execute("UPDATE upload_transaction SET state=?,file_version=1,retention_expires_at=?,failure_code=NULL,updated_at=? WHERE upload_ref=?",
                           (state,expiry,_stamp(),upload_ref))
                db.execute("UPDATE upload_publish_operation SET state='complete',updated_at=? WHERE upload_ref=?",
                           (_stamp(),upload_ref))
                updated=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=?",(upload_ref,)).fetchone()
            return self._status(updated,p)

    def save(self,principal,*,file_ref,expected_version,idempotency_key,
             cancel_event=None,deadline=None):
        p=require_principal(principal);self._check(cancel_event,deadline);self.assets._active_owner(p)
        if (not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref)
                or type(expected_version) is not int or expected_version<1
                or not isinstance(idempotency_key,str) or not _IDEMPOTENCY.fullmatch(idempotency_key)):
            raise ValueError("invalid_upload_request")
        status=self._file_status(p,file_ref)
        if not status or status.get("source")!=UPLOAD_SOURCE:raise ValueError("file_not_found")
        if status.get("version")!=expected_version:raise ValueError("file_version_changed")
        with self._db() as db:
            upload=db.execute("SELECT state FROM upload_transaction WHERE file_ref=? AND tenant=? AND owner=?",
                              (file_ref,p.tenant_id,p.account_id)).fetchone()
        if status.get("lifecycle")=="saved" and upload is not None and upload["state"]=="published":return status
        return self._promote_temporary_file(file_ref,p,idempotency_key=idempotency_key,
            cancel_event=cancel_event,deadline=deadline)

    def restore(self,principal,*,file_ref,expected_version,idempotency_key,
                cancel_event=None,deadline=None):
        with self.datasets._db(cancel_event,deadline,check_after_yield=False):
            return self._restore_locked(principal,file_ref=file_ref,expected_version=expected_version,
                idempotency_key=idempotency_key,cancel_event=cancel_event,deadline=deadline)

    def _restore_locked(self,principal,*,file_ref,expected_version,idempotency_key,
                        cancel_event=None,deadline=None):
        p=require_principal(principal);self._check(cancel_event,deadline);self.assets._active_owner(p)
        if (not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref)
                or type(expected_version) is not int or expected_version<1
                or not isinstance(idempotency_key,str) or not _IDEMPOTENCY.fullmatch(idempotency_key)):
            raise ValueError("invalid_upload_request")
        status=self._file_status(p,file_ref)
        if not status or status.get("source")!=UPLOAD_SOURCE:raise ValueError("file_not_found")
        if status.get("version")!=expected_version:raise ValueError("file_version_changed")
        if status.get("lifecycle") not in ("temporary","trashed"):raise ValueError("file_not_available")
        with self._db() as db:
            upload=db.execute("SELECT * FROM upload_transaction WHERE file_ref=? AND tenant=? AND owner=?",
                              (file_ref,p.tenant_id,p.account_id)).fetchone()
        if (upload is None or upload["state"] not in ("published","restored_temporary","published_temporary","restore_pending")
                or (upload["state"]=="published_temporary" and not upload['office_binding'])):
            raise ValueError("upload_not_found")
        fingerprint=self._operation_fingerprint("restore",file_ref,expected_version,
            upload["expected_size"],upload["expected_sha256"])
        operation_key="upload-restore:"+idempotency_key
        with self._db() as db:
            old=db.execute("SELECT * FROM upload_save_operation WHERE tenant=? AND owner=? AND idempotency_key=?",
                           (p.tenant_id,p.account_id,idempotency_key)).fetchone()
            if old is not None and (old["file_ref"]!=file_ref or old["fingerprint"]!=fingerprint or old["operation"]!="restore"):
                raise ValueError("idempotency_conflict")
            if upload['state']=='restore_pending':
                if old is None:raise ValueError('restore_operation_pending')
                if upload['restore_binding'] is not None:
                    if upload['restore_binding']!=old['operation_id']:raise ValueError('restore_operation_pending')
                else:
                    # Recover a pre-binding journal only from this exact current barrier.
                    with self.files._engine._lifecycle_read_db() as catalog:
                        current=catalog.execute('SELECT o.* FROM file_access_barrier b JOIN file_access_operation o ON o.operation_id=b.operation_id WHERE b.file_id=? AND b.tenant=? AND b.owner_account_id=?',
                                                (file_ref,p.tenant_id,p.account_id)).fetchone()
                        if (current is None or current['operation']!='restore' or current['idempotency_key']!=operation_key or current['fingerprint']!=fingerprint):
                            raise ValueError('restore_operation_pending')
            if status['lifecycle']=='temporary' and upload['state']!='restore_pending':
                if self.files.is_access_barred(p,file_ref):raise ValueError('file_operation_pending')
                return self.file_access.invoke({'action':'describe','file_ref':file_ref},p,cancel_event=cancel_event,deadline=deadline)
            if old is None:
                db.execute("INSERT INTO upload_save_operation(operation_id,resource_id,tenant,owner,file_ref,idempotency_key,fingerprint,expected_version,operation,state,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,'pending',?,?)",
                    (secrets.token_hex(16),upload["resource_id"],p.tenant_id,p.account_id,file_ref,
                     idempotency_key,fingerprint,expected_version,"restore",_stamp(),_stamp()))
                current=db.execute('SELECT operation_id FROM upload_save_operation WHERE tenant=? AND owner=? AND idempotency_key=?',(p.tenant_id,p.account_id,idempotency_key)).fetchone()
                db.execute("UPDATE upload_transaction SET state='restore_pending',restore_binding=?,updated_at=? WHERE upload_ref=?",
                           (current['operation_id'],_stamp(),upload["upload_ref"]))
        with nullcontext():
            self.files.begin_file_operation(p,file_ref,"restore",expected_version,
                old_name=status["name"],size_bytes=upload["expected_size"],
                content_hash=upload["expected_sha256"],idempotency_key=operation_key,
                fingerprint=fingerprint)
            restored=self.files.restore_file(p,file_ref,expected_version)
            if restored is None:raise ValueError("file_not_available")
            self.assets._budget_update(p,upload["resource_id"],upload["expected_size"],
                                       upload["expected_size"],purpose=UPLOAD_PURPOSE)
            self.files.finish_file_operation(p,file_ref,"restore",expected_version,
                idempotency_key=operation_key,fingerprint=fingerprint,state="complete")
            with self._db() as db:
                db.execute("UPDATE upload_save_operation SET state='complete',updated_at=? WHERE tenant=? AND owner=? AND idempotency_key=?",
                           (_stamp(),p.tenant_id,p.account_id,idempotency_key))
                db.execute("UPDATE upload_transaction SET state='restored_temporary',retention_expires_at=?,updated_at=? WHERE upload_ref=?",
                           (restored.get("lease_until"),_stamp(),upload["upload_ref"]))
        return self.file_access.invoke({"action":"describe","file_ref":file_ref},p,
            cancel_event=cancel_event,deadline=deadline)

    def _release_maintenance(self,maintenance,row):
        with self.assets._budget_db() as db:
            allocation=db.execute("SELECT * FROM allocation WHERE resource_id=? AND tenant=? AND owner=? AND purpose=?",
                (row["resource_id"],row["tenant"],row["owner"],UPLOAD_PURPOSE)).fetchone()
        if allocation is None:raise ValueError("upload_budget_unmapped")
        receipt=json.loads(allocation["receipt"]) if allocation["receipt"] else None
        if receipt and receipt.get("state")=="released":return receipt
        reserve_request=None
        if not receipt or not receipt.get("reservation_id"):
            pending=json.loads(allocation["pending_request"]) if allocation["pending_request"] else None
            if not isinstance(pending,dict) or pending.get("action")!="reserve":
                raise ValueError("upload_budget_unmapped")
            reserve_request=pending
            reservation_id=None;revision=1
        else:
            reservation_id=receipt["reservation_id"];revision=receipt["revision"]
        key="upload-maintenance-release-"+_digest({"resource_id":row["resource_id"],
            "cleanup_key":row["cleanup_idempotency_key"] or row["resource_id"]})
        result=maintenance.release_deleted(reservation_id,row["resource_id"],revision,key,
                                             reserve_request=reserve_request)
        if (not isinstance(result,dict) or result.get("ok") is not True
                or result.get("state")!="released" or result.get("resource_id")!=row["resource_id"]
                or result.get("provider_id")!="resource-library" or result.get("purpose")!=UPLOAD_PURPOSE
                or result.get("revision")!=revision+1):
            raise ValueError(result.get("error","invalid_budget_receipt") if isinstance(result,dict) else "invalid_budget_receipt")
        with self.assets._budget_db() as db:
            db.execute("UPDATE allocation SET receipt=?,pending_request='' WHERE resource_id=? AND tenant=? AND owner=?",
                (_canonical(result).decode(),row["resource_id"],row["tenant"],row["owner"]))
        return result

    def _cleanup_resource(self,row,*,reason,idempotency_key,expected_version,fingerprint,
                          final_state,principal=None,maintenance=None,cancel_event=None,deadline=None):
        if (reason not in ("cancelled","expired","deduplicated","deleted")
                or final_state not in ("cancelled","expired","deduplicated","deleted")
                or (principal is None)==(maintenance is None)):
            raise ValueError("upload_cleanup_unavailable")
        tenant=row["tenant"];owner=row["owner"];file_ref=row["file_ref"]
        if (row['resource_id'].startswith('upload-')
                and self.files.migrated_upload_for_owner(tenant, owner, file_ref) is None):
            raise ValueError('upload_recovery_conflict')
        if (reason in ("cancelled","expired","deduplicated")
                and row["file_version"] is None):
            operation_key,publish_fingerprint=self._publish_barrier(row)
            op_state=self.files.file_operation_state_for_owner(tenant,owner,file_ref,"publish",1,
                operation_key=operation_key,fingerprint=publish_fingerprint)
            # Check before any physical deletion, while holding the allocation lease.
            if op_state not in (None,'pending','deleted'):
                raise ValueError('upload_already_published')
            if op_state is None and self.files.file_status_for_owner(tenant,owner,file_ref) is not None:
                raise ValueError('upload_recovery_conflict')
            names=self._recorded_names(tenant,owner,file_ref,row["name"])
            cleanup=self._ensure_cleanup_journal(row,reason=reason,idempotency_key=idempotency_key,
                expected_version=1,fingerprint=fingerprint,file_name=row["name"])
            self._unlink_paths(file_ref,names,expected_size=row["expected_size"],allow_partial=True,
                               cancel_event=cancel_event,deadline=deadline)
            operation_key,publish_fingerprint=self._publish_barrier(row)
            op_state=self.files.file_operation_state_for_owner(tenant,owner,file_ref,"publish",1,
                operation_key=operation_key,fingerprint=publish_fingerprint)
            if op_state is not None:
                self.files.remove_upload_pending_metadata_for_owner(tenant,owner,file_ref,1,
                    name=row["name"],operation_key=operation_key,fingerprint=publish_fingerprint)
            elif self.files.file_status_for_owner(tenant,owner,file_ref) is not None:
                raise ValueError("upload_recovery_conflict")
        else:
            status=self.files.file_status_for_owner(tenant,owner,file_ref)
            file_name=(status.get("name") if status else None)
            if not file_name:
                with self._db() as db:
                    prior=db.execute("SELECT file_name FROM upload_cleanup_operation WHERE resource_id=?",
                                     (row["resource_id"],)).fetchone()
                file_name=prior["file_name"] if prior else row["name"]
            self.files.begin_file_operation_for_owner(tenant,owner,file_ref,"delete",expected_version,
                old_name=file_name,size_bytes=row["expected_size"],content_hash=row["expected_sha256"],
                idempotency_key=idempotency_key,fingerprint=fingerprint,_principal=principal)
            cleanup=self._ensure_cleanup_journal(row,reason=reason,idempotency_key=idempotency_key,
                expected_version=expected_version,fingerprint=fingerprint,file_name=file_name)
            names=self._recorded_names(tenant,owner,file_ref,file_name,row["name"])
            self._unlink_paths(file_ref,names,expected_size=row["expected_size"],
                expected_sha256=row["expected_sha256"],allow_partial=False,
                cancel_event=cancel_event,deadline=deadline)
            self.files.remove_delete_pending_metadata_for_owner(tenant,owner,file_ref,expected_version,
                                                                name=file_name)
            self.files.finish_file_operation_for_owner(tenant,owner,file_ref,"delete",expected_version,
                idempotency_key=idempotency_key,fingerprint=fingerprint,state="deleted")
        with self._db() as db:
            db.execute("UPDATE upload_cleanup_operation SET state='deleted',updated_at=? WHERE resource_id=?",
                       (_stamp(),row["resource_id"]))
            db.execute("UPDATE upload_transaction SET state=?,termination_reason=?,updated_at=? WHERE upload_ref=?",
                       (final_state,reason,_stamp(),row["upload_ref"]))
            current=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=?",(row["upload_ref"],)).fetchone()
        if not self.verify_deleted(row["resource_id"]):raise ValueError("upload_delete_unverified")
        if principal is not None:
            p=require_principal(principal)
            try:self._release_public(p,row)
            except (ValueError,OSError):
                try:self.assets._budget_transition(p,row["resource_id"],"cleanup_pending",purpose=UPLOAD_PURPOSE)
                except (ValueError,OSError):pass
                raise ValueError("upload_budget_release_pending") from None
        else:
            self._release_maintenance(maintenance,current)
            with self._db() as db:
                db.execute("UPDATE upload_cleanup_operation SET state='released',updated_at=? WHERE resource_id=?",
                           (_stamp(),row["resource_id"]))
        return current

    def cancel(self,principal,*,upload_ref,expected_version,idempotency_key,
               cancel_event=None,deadline=None):
        p=require_principal(principal);self._check(cancel_event,deadline);self.assets._active_owner(p)
        if (not isinstance(upload_ref,str) or not _UPLOAD_ID.fullmatch(upload_ref)
                or type(expected_version) is not int or expected_version<1
                or not isinstance(idempotency_key,str) or not _IDEMPOTENCY.fullmatch(idempotency_key)):
            raise ValueError("invalid_upload_request")
        with self.datasets._db(cancel_event,deadline,check_after_yield=False):
            with self._db() as db:row=self._owned(db,upload_ref,p)
            if row["state"] in ("cancelled","expired","deduplicated"):
                with self._db() as db:
                    cleanup=db.execute("SELECT * FROM upload_cleanup_operation WHERE resource_id=?",
                                       (row["resource_id"],)).fetchone()
                if cleanup is None or cleanup["idempotency_key"]!=idempotency_key:
                    raise ValueError("idempotency_conflict")
                return self._status(row,p)
            if row["state"] not in ("uploading","sealed","publishing","cleanup_pending"):
                raise ValueError("upload_not_open")
            if row["version"]!=expected_version:raise ValueError("upload_version_changed")
            fingerprint=_digest({"upload_ref":upload_ref,"expected_version":expected_version,"reason":"cancelled"})
            try:
                self._cleanup_resource(row,reason="cancelled",idempotency_key=idempotency_key,
                    expected_version=1,fingerprint=fingerprint,final_state="cancelled",principal=p,
                    cancel_event=cancel_event,deadline=deadline)
            except ValueError as exc:
                if str(exc)=="upload_budget_release_pending":return {**self._status(row,p),"state":"cancelled","budget_released":False}
                raise
            with self._db() as db:updated=db.execute("SELECT * FROM upload_transaction WHERE upload_ref=?",
                                                       (upload_ref,)).fetchone()
            return self._status(updated,p)

    def owns_file(self,file_ref,principal):
        """Return whether this owner has an upload journal for the file.

        This is a read-only dispatch predicate for the existing file mutation
        adapter. It deliberately includes terminal rows so retries still route
        here after FileStore metadata has been removed.
        """
        try:p=require_principal(principal)
        except (TypeError,ValueError):return False
        if not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref):return False
        with self._db() as db:
            return db.execute("SELECT 1 FROM upload_transaction WHERE file_ref=? AND tenant=? AND owner=? LIMIT 1",
                (file_ref,p.tenant_id,p.account_id)).fetchone() is not None

    def _assert_released(self,row):
        with self.assets._budget_db() as db:
            allocation=db.execute("SELECT * FROM allocation WHERE resource_id=? AND tenant=? AND owner=? AND purpose=?",
                (row["resource_id"],row["tenant"],row["owner"],UPLOAD_PURPOSE)).fetchone()
        if allocation is None or not allocation["receipt"]:
            raise ValueError("upload_budget_release_pending")
        receipt=json.loads(allocation["receipt"])
        if (receipt.get("provider_id")!="resource-library"
                or receipt.get("resource_id")!=row["resource_id"]
                or receipt.get("purpose")!=UPLOAD_PURPOSE
                or receipt.get("state")!="released"):
            raise ValueError("upload_budget_release_pending")
        return receipt

    def _release_public(self,principal,row):
        self.assets._budget_transition(principal,row["resource_id"],"release",purpose=UPLOAD_PURPOSE)
        receipt=self._assert_released(row)
        with self._db() as db:
            db.execute("UPDATE upload_cleanup_operation SET state='released',updated_at=? WHERE resource_id=?",
                       (_stamp(),row["resource_id"]))
        return receipt

    def delete(self,principal,*,file_ref,expected_version,idempotency_key,
               cancel_event=None,deadline=None):
        p=require_principal(principal);self._check(cancel_event,deadline);self.assets._active_owner(p)
        if (not isinstance(file_ref,str) or not _FILE_ID.fullmatch(file_ref)
                or type(expected_version) is not int or expected_version<1
                or not isinstance(idempotency_key,str) or not _IDEMPOTENCY.fullmatch(idempotency_key)):
            raise ValueError("invalid_upload_request")
        with self.datasets._db(cancel_event,deadline,check_after_yield=False):
            with self._db() as db:
                row=db.execute("SELECT * FROM upload_transaction WHERE file_ref=? AND tenant=? AND owner=?",
                               (file_ref,p.tenant_id,p.account_id)).fetchone()
                cleanup=(db.execute("SELECT * FROM upload_cleanup_operation WHERE resource_id=?",
                                    (row["resource_id"],)).fetchone() if row is not None else None)
            if row is None:
                raise ValueError("file_not_found")
            migrated = (self.files.migrated_upload_for_owner(p.tenant_id, p.account_id, file_ref)
                        if row['resource_id'].startswith('upload-') else None)
            if row['resource_id'].startswith('upload-') and migrated is None:
                raise ValueError('file_not_found')
            fingerprint=_digest({"file_ref":file_ref,"expected_version":expected_version,"reason":"deleted"})
            if row["state"] in ("cleanup_pending","deleted") and cleanup is not None and cleanup["reason"]=="deleted":
                if (cleanup["idempotency_key"]!=idempotency_key
                        or cleanup["fingerprint"]!=fingerprint
                        or cleanup["expected_version"]!=expected_version):
                    raise ValueError("idempotency_conflict")
                if cleanup["state"] in ("deleted","released"):
                    if not self.verify_deleted(row["resource_id"]):raise ValueError("upload_delete_unverified")
                    try:self._release_public(p,row)
                    except (ValueError,OSError):
                        return {"file_ref":file_ref,"resource_id":row["resource_id"],
                                "state":"deleted","budget_released":False}
                    return {"file_ref":file_ref,"resource_id":row["resource_id"],
                            "state":"deleted","budget_released":True}
                # A prior attempt durably installed its own barrier but failed
                # before removing every owned path. Replay that exact intent.
                try:
                    self._cleanup_resource(row,reason="deleted",idempotency_key=idempotency_key,
                        expected_version=expected_version,fingerprint=fingerprint,final_state="deleted",
                        principal=p,cancel_event=cancel_event,deadline=deadline)
                except ValueError as exc:
                    if str(exc)=="upload_budget_release_pending":
                        return {"file_ref":file_ref,"resource_id":row["resource_id"],
                                "state":"deleted","budget_released":False}
                    raise
                return {"file_ref":file_ref,"resource_id":row["resource_id"],
                        "state":"deleted","budget_released":True}
            if row["state"] not in ("published","published_temporary","restored_temporary"):
                raise ValueError("file_not_found")
            status=self._file_status(p,file_ref)
            if (not status or (status.get("source") != UPLOAD_SOURCE and
                    (migrated is None or status.get('source') == 'public_service:library_assets'))):
                raise ValueError("file_not_found")
            if status.get("version")!=expected_version:raise ValueError("file_version_changed")
            try:
                self._cleanup_resource(row,reason="deleted",idempotency_key=idempotency_key,
                    expected_version=expected_version,fingerprint=fingerprint,final_state="deleted",
                    principal=p,cancel_event=cancel_event,deadline=deadline)
            except ValueError as exc:
                if str(exc)=="upload_budget_release_pending":
                    return {"file_ref":file_ref,"resource_id":row["resource_id"],
                            "state":"deleted","budget_released":False}
                raise
            return {"file_ref":file_ref,"resource_id":row["resource_id"],
                    "state":"deleted","budget_released":True}

    def verify_deleted(self,resource_id):
        if not isinstance(resource_id,str) or not re.fullmatch(r"upload[:-][0-9a-f]{32}",resource_id):return False
        try:
            with self._db() as db:
                row=db.execute("SELECT * FROM upload_transaction WHERE resource_id=?",(resource_id,)).fetchone()
                cleanup=db.execute("SELECT * FROM upload_cleanup_operation WHERE resource_id=?",(resource_id,)).fetchone()
            if (row is not None and resource_id.startswith('upload-')
                    and self.files.migrated_upload_for_owner(row['tenant'], row['owner'], row['file_ref']) is None):
                return False
            if (row is None or cleanup is None or row["state"] not in
                    ("cancelled","expired","deduplicated","deleted")
                    or cleanup["state"] not in ("deleted","released")
                    or cleanup["tenant"]!=row["tenant"] or cleanup["owner"]!=row["owner"]
                    or cleanup["file_ref"]!=row["file_ref"]):return False
            names=self._recorded_names(row["tenant"],row["owner"],row["file_ref"],row["name"],cleanup["file_name"])
            if any(self.files._path_exists_no_follow(row["file_ref"],name) for name in names):return False
            if self.files.file_status_for_owner(row["tenant"],row["owner"],row["file_ref"]) is not None:return False
            if (cleanup["reason"] in ("cancelled","expired","deduplicated")
                    and row["file_version"] is None):
                key,fingerprint=self._publish_barrier(row)
                state=self.files.file_operation_state_for_owner(row["tenant"],row["owner"],row["file_ref"],
                    "publish",1,operation_key=key,fingerprint=fingerprint)
                history=self.files.file_operation_names(row["tenant"],row["owner"],row["file_ref"])
                return state=="deleted" or (state is None and not history)
            return self.files.verify_terminal_file_operation_for_owner(row["tenant"],row["owner"],
                row["file_ref"],"delete",cleanup["expected_version"],
                operation_key=cleanup["idempotency_key"],fingerprint=cleanup["fingerprint"])
        except (OSError,ValueError,sqlite3.Error):return False

    def _recover_published(self,row):
        """Catalog publication wins over a failed upload-index write; caller holds allocation lease."""
        if row['file_version'] is not None:return False
        key,fingerprint=self._publish_barrier(row)
        proof=self.files.file_operation_state_for_owner(row['tenant'],row['owner'],row['file_ref'],
                    'publish',1,operation_key=key,fingerprint=fingerprint)
        if proof!='complete':return False
        if row['copy_binding']:
            with self.files._engine._lifecycle_read_db() as db:
                exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_copy_operation'").fetchone()
                op=db.execute('SELECT * FROM file_copy_operation WHERE id=? AND tenant=? AND recipient=?',
                              (row['copy_binding'],row['tenant'],row['owner'])).fetchone() if exists else None
                if op is None or op['state']!='complete' or op['upload_ref']!=row['upload_ref']:
                    raise ValueError('upload_recovery_conflict')
                try:receipt=json.loads(op['receipt'])
                except (TypeError,ValueError):raise ValueError('upload_recovery_conflict') from None
                if (receipt.get('file_ref'),receipt.get('sha256'),receipt.get('total_bytes'),receipt.get('lifecycle'))!=(
                        row['file_ref'],row['expected_sha256'],row['expected_size'],'saved'):
                    raise ValueError('upload_recovery_conflict')
        if row['office_binding']:
            with self.files._engine._lifecycle_read_db() as db:
                exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='office_operation'").fetchone()
                office=db.execute("SELECT * FROM office_operation WHERE id=? AND tenant=? AND owner=?",(row['office_binding'],row['tenant'],row['owner'])).fetchone() if exists else None
                if office is None or office['state']!='complete' or office['upload_ref']!=row['upload_ref']:
                    raise ValueError('upload_recovery_conflict')
                receipt=json.loads(office['receipt'])
                if (receipt.get('file_ref'),receipt.get('sha256'),receipt.get('size_bytes'))!=(row['file_ref'],row['expected_sha256'],row['expected_size']):
                    raise ValueError('upload_recovery_conflict')
        status=self.files.file_status_for_owner(row['tenant'],row['owner'],row['file_ref'])
        if row['office_binding'] and (status is None or status.get('policy')!='office'):
            raise ValueError('upload_recovery_conflict')
        if (status is None or status.get('source')!=UPLOAD_SOURCE
                or status.get('size_bytes')!=row['expected_size'] or status.get('content_hash')!=row['expected_sha256']
                or not self.files._verify_managed_bytes(row['file_ref'],status['name'],row['expected_size'],row['expected_sha256'])):
            raise ValueError('upload_recovery_conflict')
        temporary=bool(row['office_binding']) or (row['purpose'] in ('excel-intake','file-intake') and not row['save_original'])
        state='published_temporary' if temporary else 'published'
        with self._db() as db:
            db.execute("UPDATE upload_transaction SET state=?,file_version=?,retention_expires_at=?,failure_code=NULL,updated_at=? WHERE upload_ref=? AND file_version IS NULL",
                       (state,status.get('version',1),status.get('expires_at') if temporary else None,_stamp(),row['upload_ref']))
            db.execute("UPDATE upload_publish_operation SET state='complete',updated_at=? WHERE upload_ref=?",(_stamp(),row['upload_ref']))
        return True

    @staticmethod
    def _due_upload(row,moment):
        if row['state'] in ('uploading','sealed','publishing','reserving'):
            value=row['stage_expires_at']
        elif row['state'] in ('published_temporary','restored_temporary'):
            value=row['retention_expires_at']
            if not value:return False
        else:return False
        try:return _parse_time(value)<=moment
        except (TypeError,ValueError):return True

    def cleanup_expired(self,*,maintenance,limit=100,now=None):
        """Expire staged uploads and temporary originals with a fixed platform handle."""
        if not callable(getattr(maintenance,"release_deleted",None)):
            raise ValueError("upload_maintenance_required")
        if type(limit) is not int or not 1<=limit<=1000:
            raise ValueError("invalid_cleanup_limit")
        if now is None:moment=datetime.now(timezone.utc)
        elif isinstance(now,datetime):moment=now if now.tzinfo else now.replace(tzinfo=timezone.utc)
        else:raise ValueError("invalid_cleanup_time")
        moment=moment.astimezone(timezone.utc)
        with self._db() as db:
            rows=db.execute("SELECT * FROM upload_transaction ORDER BY updated_at,upload_ref").fetchall()
            cleanup_rows={r["resource_id"]:r for r in db.execute("SELECT * FROM upload_cleanup_operation")}
        selected=[]
        for row in rows:
            prior=cleanup_rows.get(row["resource_id"])
            if prior is not None and prior["state"] not in ("released",):
                selected.append((row,prior));continue
            if row["state"] in ("uploading","sealed","publishing","reserving"):
                try:expired=_parse_time(row["stage_expires_at"])<=moment
                except (TypeError,ValueError):expired=True
                if expired:selected.append((row,None));continue
            if row["state"] in ("published_temporary","restored_temporary"):
                with self.files.catalog._lock:
                    if self.files.catalog._protection()._policy('file',row['file_ref'],row['tenant'],row['owner']):
                        continue
                if row['office_binding']:
                    action=self.files.office_retention_for_owner(row['tenant'],row['owner'],row['file_ref'],moment)
                    if action:selected.append((row,None))
                    continue
                value=row["retention_expires_at"]
                if value:
                    try:expired=_parse_time(value)<=moment
                    except (TypeError,ValueError):expired=True
                    if expired:selected.append((row,None));continue
            if row["state"] in ("cancelled","expired","deduplicated","deleted") and prior is not None:
                if prior["state"]!="released":selected.append((row,prior))
        selected=selected[:limit]
        result={"processed":0,"released":0,"pending":0,"errors":[]}
        for snapshot,prior in selected:
            row=dict(snapshot)
            try:
                with self.datasets._db(check_after_yield=False):
                    # Candidate selection happened outside the allocation lease. Re-read both journals.
                    with self._db() as db:
                        fresh=db.execute('SELECT * FROM upload_transaction WHERE upload_ref=?',(snapshot['upload_ref'],)).fetchone()
                        prior=db.execute('SELECT * FROM upload_cleanup_operation WHERE resource_id=?',(snapshot['resource_id'],)).fetchone()
                    if fresh is None:continue
                    row=dict(fresh)
                    if self._recover_published(row):
                        result['processed']+=1;result['recovered']=result.get('recovered',0)+1
                        continue
                    if prior is None:
                        office_action=None
                        if row['office_binding'] and row['file_version'] is not None:
                            office_action=self.files.office_retention_for_owner(row['tenant'],row['owner'],row['file_ref'],moment,apply=True)
                            if office_action=='trashed':
                                result['processed']+=1;result['trashed']=result.get('trashed',0)+1
                                with self._db() as db:db.execute('UPDATE upload_transaction SET updated_at=? WHERE upload_ref=?',(_stamp(),row['upload_ref']))
                                continue
                            if office_action!='expired':continue
                        elif not self._due_upload(row,moment):continue
                        status=self.files.file_status_for_owner(row['tenant'],row['owner'],row['file_ref'])
                        is_stage=row['file_version'] is None
                        reason='expired'
                        expected_version=1 if is_stage else (status.get('version',1) if status else 1)
                        fingerprint=_digest({'resource_id':row['resource_id'],'file_ref':row['file_ref'],
                            'reason':reason,'expected_version':expected_version})
                        idempotency_key='upload-expire-'+_digest({'resource_id':row['resource_id'],
                            'reason':reason,'expected_version':expected_version})
                        final_state='expired'
                    else:
                        if prior['state']=='released':continue
                        reason=prior['reason'];expected_version=prior['expected_version']
                        fingerprint=prior['fingerprint'];idempotency_key=prior['idempotency_key']
                        final_state={'cancelled':'cancelled','deduplicated':'deduplicated',
                            'deleted':'deleted','expired':'expired'}.get(reason,'deleted')
                    current=self._cleanup_resource(row,reason=reason,idempotency_key=idempotency_key,
                        expected_version=expected_version,fingerprint=fingerprint,
                        final_state=final_state,maintenance=maintenance)
                result['processed']+=1;result['released']+=1
            except (OSError,ValueError,PermissionError,sqlite3.Error) as exc:
                result['processed']+=1;result['pending']+=1
                result['errors'].append({'resource_id':row['resource_id'],'error':str(exc) or 'cleanup_pending'})
        return result

    def invoke(self,payload,principal,*,cancel_event=None,deadline=None):
        """Fixed package dispatcher; the Host adapter owns action authorization."""
        self._check(cancel_event,deadline)
        if not isinstance(payload,dict) or not isinstance(payload.get("action"),str):
            raise ValueError("invalid_upload_request")
        action=payload["action"]
        fields={
            "begin":{"action","name","content_type","size_bytes","content_sha256","idempotency_key","folder_id","purpose","save_original"},
            "append":{"action","upload_ref","offset","content_base64"},
            "seal":{"action","upload_ref","expected_version"},
            "publish":{"action","upload_ref","expected_version","idempotency_key"},
            "status":{"action","upload_ref"},
            "cancel":{"action","upload_ref","expected_version","idempotency_key"},
            "save":{"action","file_ref","expected_version","idempotency_key"},
            "restore":{"action","file_ref","expected_version","idempotency_key"},
            "delete":{"action","file_ref","expected_version","idempotency_key"},
        }
        if action not in fields or set(payload)-fields[action]:raise ValueError("invalid_upload_request")
        if action!="begin" and not fields[action].issubset(payload):raise ValueError("invalid_upload_request")
        args={key:value for key,value in payload.items() if key!="action"}
        args.update(cancel_event=cancel_event,deadline=deadline)
        if action=="begin":args.setdefault("purpose","ordinary");args.setdefault("save_original",False)
        if action=="status":
            p=require_principal(principal);self._check(cancel_event,deadline);self.assets._active_owner(p)
            with self._db() as db:return self._status(self._owned(db,args["upload_ref"],p),p,include_storage=True)
        return getattr(self,action)(principal,**args)
