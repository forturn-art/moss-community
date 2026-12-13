"""Account-private source bytes in the plugin-owned catalog and file root.

Algorithm retained from the original public provider; constructors are trusted
package wiring and never accepted through an invoke payload.
"""
import base64
from contextlib import ExitStack, closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import gzip
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat
import time
import threading
import uuid
import json

from dsh_plugin_runtime.host import require_principal
from .file_lifecycle import intake_expired

MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_TABULAR_BYTES = 2 * 1024**3
MAX_CHUNK_BYTES = 1024 * 1024


class FileSourceService:
    supports_cancellation = True

    @staticmethod
    def _check_request(cancel_event, deadline):
        if deadline is not None and time.monotonic() >= deadline:
            raise ValueError("request_timeout")
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError("request_cancelled")

    # Verified describe results, keyed by file id and guarded by the on-disk
    # identity. A modification changes mtime_ns/ctime_ns, so a cached entry can
    # only be reused while the file is provably the same inode and size.
    _DESCRIBE_CACHE_LIMIT = 512
    # One page of tabular cells. Bounded well below the 16 MiB transport frame so
    # a caller that accumulates many pages cannot amplify memory per request.
    # One page of a scanned part. A whole 1,000-row part in a single response was
    # ~4 MiB, which is too close to the transport/material limits to be safe; 8,000
    # cells keeps a page near 1 MiB while still turning 32 pages into 4.
    # Upper bound for one-call scan responses (a part is ~1,000 rows; the cap only
    # protects against pathological parts, which fall back to paged reads).
    SCAN_CELLS = 60000
    SCAN_PAYLOAD_BYTES = 8 * 1024 * 1024
    # A projected 1,000-row part is ~1.15 MiB, so one part fits in one page. Larger
    # parts (or unprojected reads) still split, and the payload budget below stays
    # strictly under the provider's 2 MiB plain_result limit.
    PAGE_CELLS = 60000
    PAGE_BYTES = 2 * 1024 * 1024
    # The service bridge serialises provider output with plain_result(limit=2MiB)
    # and raises invalid_service_result above it, so a page must stay under that
    # budget with room for the envelope, never at or above it.
    PAGE_PAYLOAD_BYTES = 1900 * 1024
    CELL_BYTES = 256 * 1024

    def __init__(self, db_path, files_root):
        self.db_path = Path(db_path).resolve()
        self.files_root = Path(files_root).resolve()
        self._readers = {}
        self._reader_lock = threading.RLock()
        self._describe_cache = {}
        self._bound_source_cache = {}
        self._description_connections = ContextVar('description_connections', default=None)

    @contextmanager
    def _description_db(self, path):
        scope = self._description_connections.get()
        if scope is None:
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                yield db
            return
        stack, connections = scope
        if path not in connections:
            connections[path] = stack.enter_context(closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)))
        yield connections[path]

    def _record_for_owner(self, ref, owner_tenant, owner_account_id):
        if (not isinstance(ref, dict) or set(ref) != {'kind','fid'} or ref['kind'] != 'library_file'
                or not isinstance(ref['fid'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', ref['fid'])):
            raise ValueError('invalid_source_ref')
        if (not isinstance(owner_tenant,str) or not owner_tenant
                or not isinstance(owner_account_id,str) or not owner_account_id):
            raise ValueError('source_not_found')
        try:
            with self._description_db(self.db_path) as db:
                db.row_factory = sqlite3.Row
                row = db.execute('SELECT * FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                                 (ref['fid'],owner_tenant,owner_account_id)).fetchone()
                if not row:
                    raise ValueError('source_not_found')
                operation_table=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_access_barrier'").fetchone()
                if operation_table:
                    barrier=db.execute('''SELECT o.state FROM file_access_barrier b
                        JOIN file_access_operation o ON o.operation_id=b.operation_id
                        WHERE b.file_id=? AND b.tenant=? AND b.owner_account_id=?''',
                        (ref['fid'],owner_tenant,owner_account_id)).fetchone()
                    if barrier and barrier['state'] in ('pending','deleted'):
                        raise ValueError('source_not_found')
                life = db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',
                                  (ref['fid'],)).fetchone() if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='file_lifecycle'").fetchone() else None
                if life and (life['lifecycle'] not in ('saved','temporary') or intake_expired(dict(life))):
                    raise ValueError('source_not_found')
                life_item=dict(life) if life else {'lifecycle':'saved','version':1}
                if life_item.get('lifecycle')=='temporary':
                    expires=life_item.get('expires_at') or life_item.get('lease_until')
                    if expires:
                        try:
                            deadline=datetime.fromisoformat(expires)
                            if deadline.tzinfo is None:deadline=deadline.replace(tzinfo=timezone.utc)
                            if deadline<=datetime.now(timezone.utc):raise ValueError('source_not_found')
                        except (TypeError,ValueError) as exc:
                            if str(exc)=='source_not_found':raise
                            raise ValueError('source_not_found') from None
                item = dict(row)
                # FileStore's existing upload placeholder is not a published
                # source, even when the first chunks form a readable ZIP.
                if item.get('size')=='…':
                    raise ValueError('source_not_ready')
                item['version'] = life_item['version']
                item['lifecycle'] = life_item['lifecycle']
                item['expires_at'] = ((life_item.get('expires_at') or life_item.get('lease_until'))
                                      if life_item['lifecycle'] == 'temporary' else None)
                return item
        except sqlite3.Error:
            raise ValueError('source_unavailable') from None

    def _record(self, ref, principal):
        p=require_principal(principal)
        return self._record_for_owner(ref,p.tenant_id,p.account_id)

    def _snapshot_record(self, ref, record, *, reload_record, cancel_event=None, deadline=None):
        self._check_request(cancel_event, deadline)
        name = record['name']
        if not isinstance(name,str) or Path(name).name != name or '/' in name or '\\' in name or '\x00' in name:
            raise ValueError('source_not_found')
        path = self.files_root / (ref['fid'] + '_' + name)
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
            with os.fdopen(fd, 'rb') as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise ValueError('source_not_found')
                if before.st_size > MAX_SOURCE_BYTES:
                    raise ValueError('source_too_large')
                chunks = []
                size = 0
                while size <= MAX_SOURCE_BYTES:
                    self._check_request(cancel_event, deadline)
                    chunk = stream.read(min(64 * 1024, MAX_SOURCE_BYTES + 1 - size))
                    self._check_request(cancel_event, deadline)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                raw = b''.join(chunks)
                after = os.fstat(stream.fileno())
                current = os.stat(path, follow_symlinks=False)
            if len(raw) > MAX_SOURCE_BYTES:
                raise ValueError('source_too_large')
            identity = lambda s: (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
            if identity(before) != identity(after) or identity(after) != identity(current):
                raise ValueError('source_changed')
        except OSError:
            raise ValueError('source_not_found') from None
        # Recheck metadata after the read: a revoke must not disclose a late chunk.
        fresh = reload_record()
        if fresh['name'] != name or fresh['version'] != record['version']:
            raise ValueError('source_changed')
        return raw, {'source_ref':ref,'name':name,'filename':name,'size':len(raw),
                     'version':record['version'],'lifecycle':fresh['lifecycle'],
                     'expires_at':fresh['expires_at'],'folder_id':fresh.get('folder_id'),'source_sha256':hashlib.sha256(raw).hexdigest()}

    def _file_identity_of(self, path):
        """Stable identity of a regular file; any write changes mtime/ctime."""
        try:
            status=os.stat(path,follow_symlinks=False)
        except OSError:
            raise ValueError('source_not_found') from None
        if not stat.S_ISREG(status.st_mode):
            raise ValueError('source_not_found')
        return (status.st_dev,status.st_ino,status.st_size,status.st_mtime_ns,status.st_ctime_ns)

    PROJECTION_CELL_ROWS = 'cell_rows/1'
    # Same lossless payload, but constant-per-page fields are hoisted once instead of
    # being repeated in every cell row. A real 1,000-row CSV part is ~all
    # type=s/xml_type=str/number_format=General/raw_value==value, so repeating them
    # 31,000 times is pure overhead.
    PROJECTION_CELL_COLUMNS = 'cell_columns/1'
    PROJECTION_CSV_ROWS = 'csv_rows/1'

    # xml_type is NOT derivable from type. An xlsx shared-string cell has type='s'
    # with xml_type='s' and the shared-string index in raw_value, while a plain
    # string cell has type='s' with xml_type='str'. Conflating them would change
    # what raw_value means, so those are always written explicitly.
    _XML_TYPE_CONFLICTS = frozenset({'s'})

    @classmethod
    def _compact_columns(cls, cells):
        """Columnar projection: constant fields hoisted to the page header.

        Returns ``(columns, constants)`` where ``columns`` is
        ``{'cell': [...], 'value': [...], 'raw_value': [...], 'number_format': [...],
        'type': [...], 'xml_type': [...]}`` with a *single* value stored once when
        every cell in the page shares it, and a per-cell list otherwise.
        """
        if not cells:
            return {k: [] for k in ('cell', 'value', 'raw_value', 'number_format',
                                    'type', 'xml_type')}, {}, 0
        fields = ('cell', 'value', 'raw_value', 'number_format', 'type', 'xml_type')
        columns = {}
        constants = {}
        for name in fields:
            values = [cell.get(name) for cell in cells]
            first = values[0]
            if all(v == first for v in values):
                constants[name] = first
            else:
                columns[name] = values
        return columns, constants, len(cells)

    @classmethod
    def _expand_columns(cls, columns, constants, count=None):
        """Exact inverse of :meth:`_compact_columns`.

        ``count`` is required when every field is constant (a one-cell page has no
        per-cell column to take the row count from).
        """
        if not isinstance(columns, dict) or not isinstance(constants, dict):
            raise ValueError('invalid_rows_file')
        if set(columns) | set(constants) != {'cell', 'value', 'raw_value',
                                             'number_format', 'type', 'xml_type'}:
            raise ValueError('invalid_rows_file')
        if set(columns) & set(constants):
            raise ValueError('invalid_rows_file')
        if columns:
            derived = len(next(iter(columns.values())))
            if count is not None and count != derived:
                raise ValueError('invalid_rows_file')
            count = derived
        elif count is None:
            raise ValueError('invalid_rows_file')
        if count == 0:
            return []
        for name, values in columns.items():
            if not isinstance(values, list) or len(values) != count:
                raise ValueError('invalid_rows_file')
        cells = []
        for index in range(count):
            cells.append({name: (columns[name][index] if name in columns else constants[name])
                          for name in ('cell', 'value', 'raw_value',
                                       'number_format', 'type', 'xml_type')})
        return cells

    @classmethod
    def _compact_cells(cls, cells):
        """Versioned lossless projection of cell dicts.

        Row layout is fixed and fully positional:
        ``[cell, value, type, raw_value, number_format, xml_type]``.

        Every slot is written even when it equals its neutral default. Eliding a
        slot was measured to be unsafe: with variable-length rows a decoder reads
        the next field in the elided slot's place, so a shared-string index could
        be reinterpreted as a display value, and a literal None could be confused
        with "absent". Writing every slot keeps the projection a provable
        round-trip while still halving the payload (136 -> 69 bytes per cell on a
        real 1,000-row part).
        """
        return [[cell['cell'], cell.get('value'), cell.get('type'),
                 cell.get('raw_value'), cell.get('number_format'),
                 cell.get('xml_type')] for cell in cells]

    @classmethod
    def _expand_cells(cls, rows):
        """Exact inverse of :meth:`_compact_cells`; never guesses a missing field."""
        cells = []
        for row in rows:
            if not isinstance(row, list) or len(row) != 6:
                raise ValueError('invalid_rows_file')
            cells.append({'cell': row[0], 'value': row[1], 'type': row[2],
                          'raw_value': row[3], 'number_format': row[4],
                          'xml_type': row[5]})
        return cells

    def _project(self, result, projection):
        """Apply a requested versioned projection; unknown versions are refused."""
        if projection is None:
            return result
        if projection == self.PROJECTION_CELL_ROWS:
            return {**result, 'cells': self._compact_cells(result['cells']),
                    'projection': projection}
        if projection == self.PROJECTION_CELL_COLUMNS:
            columns, constants, count = self._compact_columns(result['cells'])
            page = {k: v for k, v in result.items() if k != 'cells'}
            return {**page, 'cell_columns': columns, 'cell_constants': constants,
                    'cell_count': count, 'projection': projection}
        raise ValueError('invalid_source_request')

    def _fitted_prefix(self, cells, result, projection, oversize):
        """Largest prefix that fits, using the already-measured page size as a guide.

        The old implementation binary-searched by re-projecting and re-serialising
        a candidate page on every probe (~15 full serialisations of a 31k-cell part,
        about 2s). One measurement is enough to estimate the scale, then a short
        shrink loop guarantees correctness without repeating the whole search.
        """
        def page_size(n):
            return len(json.dumps(self._project({**result, 'cells': cells[:n]}, projection),
                                  ensure_ascii=False).encode())
        # Start below the proportional estimate and verify: a single cell that is
        # itself over budget must yield 0 so the caller can refuse explicitly.
        for probe in (1,):
            if page_size(probe)>self.PAGE_PAYLOAD_BYTES:
                return 0
        estimate=int(len(cells) * self.PAGE_PAYLOAD_BYTES / max(oversize, 1))
        lo=max(1, min(estimate, len(cells)))
        # Shrink until it fits; the estimate is proportional so this converges fast.
        while lo>1 and page_size(lo)>self.PAGE_PAYLOAD_BYTES:
            lo=int(lo*0.85)
        if lo<=1 and page_size(1)>self.PAGE_PAYLOAD_BYTES:
            return 0
        # Grow while there is headroom, so a conservative estimate never wastes space.
        step=max(1, lo//10)
        while lo+step<=len(cells) and page_size(lo+step)<=self.PAGE_PAYLOAD_BYTES:
            lo+=step
        return lo

    def _page_prefix(self, cells, result):
        """Largest prefix of ``cells`` whose page still fits the payload budget.

        Returns 0 when even a single cell does not fit, so the caller can refuse
        explicitly instead of truncating a value or dropping a cell.
        """
        lo, hi = 0, len(cells)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            size = len(json.dumps({**result, 'cells': cells[:mid]}, ensure_ascii=False).encode())
            if size <= self.PAGE_PAYLOAD_BYTES:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def _describe_snapshot(self, ref, record, *, reload_record, cancel_event=None, deadline=None):
        """describe without re-reading and re-hashing an unchanged file.

        A long import revalidates every source of a group on each turn. Reading
        and hashing each part again for that made the check cost grow with the
        group size times the number of turns. The bytes only need to be hashed
        when the file could have changed, which the on-disk identity answers:
        any write or replace changes mtime_ns/ctime_ns (or the inode/size), so a
        matching identity proves the previously verified digest still applies.
        """
        self._check_request(cancel_event,deadline)
        name=record['name']
        if not isinstance(name,str) or Path(name).name!=name or '/' in name or '\\' in name or '\x00' in name:
            raise ValueError('source_not_found')
        path=self.files_root/(ref['fid']+'_'+name)
        identity=self._file_identity_of(path)
        # Key by owner as well as file id: a record is already owner-filtered, and
        # this keeps a reused id from ever answering with another owner's metadata.
        cache_key=(record.get('tenant'), record.get('owner_account_id'), ref['fid'])
        cached=self._describe_cache.get(cache_key)
        if cached is not None and cached[0]==identity and cached[1]==record['version']:
            self._check_request(cancel_event,deadline)
            fresh=reload_record()
            if fresh['name']!=name or fresh['version']!=record['version']:
                raise ValueError('source_changed')
            info=dict(cached[2])
            info['lifecycle']=fresh['lifecycle']
            info['expires_at']=fresh['expires_at']
            info['folder_id']=fresh.get('folder_id')
            return info
        raw,info=self._snapshot_record(ref,record,reload_record=reload_record,
                                       cancel_event=cancel_event,deadline=deadline)
        if len(self._describe_cache)>=self._DESCRIBE_CACHE_LIMIT:
            self._describe_cache.pop(next(iter(self._describe_cache)),None)
        self._describe_cache[cache_key]=(identity,info['version'],dict(info))
        return info

    def _snapshot(self, ref, principal, *, cancel_event=None, deadline=None):
        p=require_principal(principal)
        record=self._record(ref,p)
        return self._snapshot_record(ref,record,
            reload_record=lambda:self._record(ref,p),
            cancel_event=cancel_event,deadline=deadline)

    def validate_granted_source(self, source_ref, source_sha256, owner_tenant, owner_account_id,
                                recipientPrincipal, *, cancel_event=None, deadline=None):
        """Revalidate a persisted same-tenant grant without impersonating its owner.

        This constructor-only helper is intentionally absent from ``invoke``. The
        caller must already have authenticated a durable grant; this method only
        confirms its fixed owner, source version/hash, current lifecycle and bytes.
        """
        recipient=require_principal(recipientPrincipal)
        if owner_tenant != recipient.tenant_id:
            raise ValueError('source_not_found')
        if not isinstance(source_sha256,str) or not re.fullmatch(r'[0-9a-f]{64}',source_sha256):
            raise ValueError('source_changed')
        record=self._record_for_owner(source_ref,owner_tenant,owner_account_id)
        raw,info=self._snapshot_record(source_ref,record,
            reload_record=lambda:self._record_for_owner(source_ref,owner_tenant,owner_account_id),
            cancel_event=cancel_event,deadline=deadline)
        if hashlib.sha256(raw).hexdigest() != source_sha256 or info['source_sha256'] != source_sha256:
            raise ValueError('source_changed')
        return info

    @staticmethod
    def _file_identity(value):
        return (value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns)

    def _verified_stream(self, ref, principal, *, cancel_event=None, deadline=None):
        self._check_request(cancel_event,deadline)
        record=self._record(ref,principal);name=record['name']
        if not isinstance(name,str) or Path(name).name!=name or '/' in name or '\\' in name or '\x00' in name:
            raise ValueError('source_not_found')
        path=self.files_root/(ref['fid']+'_'+name)
        stream=None
        try:
            stream=os.fdopen(os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)),'rb')
            before=os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):raise ValueError('source_not_found')
            if before.st_size>MAX_TABULAR_BYTES:raise ValueError('source_too_large')
            digest=hashlib.sha256()
            while chunk:=stream.read(1024*1024):
                self._check_request(cancel_event,deadline);digest.update(chunk)
            identity=self._file_identity(before)
            if identity!=self._file_identity(os.fstat(stream.fileno())) or identity!=self._file_identity(os.stat(path,follow_symlinks=False)):
                raise ValueError('source_changed')
            fresh=self._record(ref,principal)
            if fresh['name']!=name or fresh['version']!=record['version']:raise ValueError('source_changed')
            stream.seek(0)
            info={'source_ref':ref,'name':name,'filename':name,'size':before.st_size,'version':record['version'],'source_sha256':digest.hexdigest(),'folder_id':record.get('folder_id'),'lifecycle':record['lifecycle'],'expires_at':record['expires_at']}
            return stream,info,identity,path
        except OSError:
            if stream is not None:stream.close()
            raise ValueError('source_not_found') from None
        except BaseException:
            if stream is not None:stream.close()
            raise

    def _validate_bound_source(self, source, principal, *, cancel_event=None, deadline=None):
        """Reprove an existing content binding after a physical-only change.

        File identities accelerate verification; they are not permanent content
        versions. Never rewrite the saved journal or reuse a proof across owners.
        """
        self._check_request(cancel_event,deadline)
        if (not isinstance(source,dict) or not isinstance(source.get('name'),str)
                or type(source.get('version')) is not int or source['version']<1
                or type(source.get('size')) is not int or not 0<=source['size']<=MAX_TABULAR_BYTES
                or not isinstance(source.get('source_sha256'),str)
                or not re.fullmatch(r'[0-9a-f]{64}',source['source_sha256'])):
            raise ValueError('source_changed')
        ref=source.get('source_ref');fresh=self._record(ref,principal)
        if fresh['name']!=source['name'] or fresh['version']!=source['version']:
            raise ValueError('source_changed')
        path=self.files_root/(ref['fid']+'_'+source['name'])
        identity=self._file_identity_of(path)
        key=(principal.tenant_id,principal.account_id,ref['fid'],source['name'],
             source['version'],source['size'],source['source_sha256'])
        if identity==tuple(source.get('file_identity') or ()) or self._bound_source_cache.get(key)==identity:
            fresh=self._record(ref,principal)
            if fresh['name']!=source['name'] or fresh['version']!=source['version']:
                raise ValueError('source_changed')
            self._check_request(cancel_event,deadline)
            return
        stream,info,verified_identity,_=self._verified_stream(ref,principal,cancel_event=cancel_event,deadline=deadline)
        try:
            if any(info[field]!=source[field] for field in ('name','version','size','source_sha256')):
                raise ValueError('source_changed')
            self._check_request(cancel_event,deadline)
            if len(self._bound_source_cache)>=self._DESCRIBE_CACHE_LIMIT:
                self._bound_source_cache.pop(next(iter(self._bound_source_cache)),None)
            self._bound_source_cache[key]=verified_identity
        finally:stream.close()

    def _managed_part(self, info, principal, *, cancel_event=None, deadline=None):
        """Only journalled derived objects acquire the typed-format interpretation."""
        index=self.db_path.parent/'datasets/managed-uploads/index.sqlite'
        if index.is_symlink() or not index.is_file():raise ValueError('unmanaged_rows_file')
        with self._description_db(index) as db:
            db.row_factory=sqlite3.Row
            try:
                row=db.execute("SELECT p.*,b.source,b.inspection FROM intake_part p JOIN intake_batch b ON b.batch_ref=p.batch_ref WHERE p.file_ref=? AND b.tenant=? AND b.owner=?",(info['source_ref']['fid'],principal.tenant_id,principal.account_id)).fetchone()
            except sqlite3.Error:raise ValueError('unmanaged_rows_file') from None
        if row is None or row['sha256']!=info['source_sha256']:raise ValueError('unmanaged_rows_file')
        self._validate_bound_source(json.loads(row['source']),principal,cancel_event=cancel_event,deadline=deadline)
        return dict(row)

    def _managed_headers(self, managed, rows, p, cancel_event, deadline):
        if not isinstance(rows,list) or len(rows)>1000 or any(type(r) is not int or r<1 for r in rows):raise ValueError('invalid_header_rows')
        wanted=[r for r in rows if r<managed['start_row']]
        if not wanted:return []
        index=self.db_path.parent/'datasets/managed-uploads/index.sqlite'
        with closing(sqlite3.connect(index.as_uri()+'?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            first=db.execute('SELECT * FROM intake_part WHERE batch_ref=? AND sheet=? ORDER BY start_row LIMIT 1',(managed['batch_ref'],managed['sheet'])).fetchone()
        if first is None or min(wanted)<first['start_row'] or max(wanted)>first['end_row']:raise ValueError('managed_header_unavailable')
        stream,info,identity,path=self._verified_stream({'kind':'library_file','fid':first['file_ref']},p,cancel_event=cancel_event,deadline=deadline)
        try:
            from .preprocessing import ManagedRowsStream
            record=self._managed_part(info,p,cancel_event=cancel_event,deadline=deadline)
            reader=ManagedRowsStream(stream,record,{'mode':'scan','cancel_check':lambda:self._check_request(cancel_event,deadline) or False})
            try:
                from openpyxl.utils.cell import coordinate_to_tuple
                wanted=set(wanted)
                last_header=max(wanted)
                cells=[]
                # The part's entire byte digest was verified above. Records
                # are ordered by row, so only the header prefix needs decoding.
                for cell in reader.cells():
                    header_row=coordinate_to_tuple(cell['cell'])[0]
                    if header_row>last_header:
                        break
                    if header_row in wanted:
                        cells.append(cell)
            finally:reader.close()
            fresh=self._record(info['source_ref'],p)
            if fresh['version']!=info['version'] or self._file_identity(os.stat(path,follow_symlinks=False))!=identity:raise ValueError('source_changed')
            return cells
        finally:stream.close()

    def _close_reader(self, reader_ref):
        entry=self._readers.pop(reader_ref,None)
        if entry:
            if entry.get('timer'):entry['timer'].cancel()
            try:entry['iterator'].close()
            finally:
                try:entry['reader'].close()
                finally:entry['stream'].close()

    def _expire_reader(self, reader_ref):
        with self._reader_lock:self._close_reader(reader_ref)

    def close(self):
        with self._reader_lock:
            for ref in list(self._readers):self._close_reader(ref)

    def _csv_page_rows(self, entry, cancel_event, deadline):
        rows=[]
        budget=self.PAGE_PAYLOAD_BYTES-len(json.dumps(
            {**entry['info'],'metadata':entry['reader'].metadata},ensure_ascii=False).encode())-256
        for _ in range(5000):
            self._check_request(cancel_event,deadline)
            item=entry['pending'];entry['pending']=None
            if item is None:
                try:item=next(entry['iterator'])
                except StopIteration:entry['eof']=True;break
            size=len(json.dumps(item,ensure_ascii=False).encode())+2
            if size>budget:
                if not rows:raise ValueError('cell_payload_limit')
                entry['pending']=item
                break
            rows.append(item)
            budget-=size
        return rows

    def _tabular(self, payload, principal, cancel_event, deadline):
        action=payload['action'];self._check_request(cancel_event,deadline)
        allowed={'action','source_ref','expected_source_sha256','expected_version','sheet','range','mode','header_rows','projection'} if action=='tabular.open' else {'action','reader_ref','page_index'}
        if set(payload)-allowed:raise ValueError('invalid_source_request')
        if action=='tabular.open' and payload.get('projection') not in (
                None,self.PROJECTION_CELL_ROWS,self.PROJECTION_CELL_COLUMNS,self.PROJECTION_CSV_ROWS):
            # Unknown projection versions are refused up front, before any bytes move.
            raise ValueError('invalid_source_request')
        with self._reader_lock:
            for ref,entry in list(self._readers.items()):
                if entry['expires']<time.monotonic():self._close_reader(ref)
            if action=='tabular.open':
                if sum(e['owner']==(principal.tenant_id,principal.account_id) for e in self._readers.values())>=2 or len(self._readers)>=16:raise ValueError('tabular_reader_limit')
                stream,info,identity,path=self._verified_stream(payload.get('source_ref'),principal,cancel_event=cancel_event,deadline=deadline)
                if payload.get('expected_source_sha256',info['source_sha256'])!=info['source_sha256'] or payload.get('expected_version',info['version'])!=info['version']:
                    stream.close();raise ValueError('source_changed')
                from dsh_plugin_runtime.tabular import TabularStream
                try:
                    projection=payload.get('projection')
                    options={**{k:payload[k] for k in ('sheet','range','mode','header_rows') if k in payload},'cancel_check':lambda:self._check_request(cancel_event,deadline) or False}
                    if info['name'].endswith('.dshrows.jsonl.gz'):
                        from .preprocessing import ManagedRowsStream
                        managed=self._managed_part(info,principal,cancel_event=cancel_event,deadline=deadline)
                        options['header_cells']=self._managed_headers(managed,options.get('header_rows',[]),principal,cancel_event,deadline)
                        reader=ManagedRowsStream(stream,managed,options)
                    else:reader=TabularStream(info['name'],stream,options)
                    if projection==self.PROJECTION_CSV_ROWS and not getattr(reader,'compact_csv',False):
                        projection=self.PROJECTION_CELL_COLUMNS
                    iterator=reader.csv_rows() if projection==self.PROJECTION_CSV_ROWS else reader.cells()
                except BaseException:
                    stream.close()
                    raise
                ref=uuid.uuid4().hex
                self._readers[ref]={'owner':(principal.tenant_id,principal.account_id),'stream':stream,'info':info,'identity':identity,'path':path,'reader':reader,'iterator':iterator,'expires':time.monotonic()+120,'next':0,'last':None,'pending':None,'eof':False,'queue':[],
                    'projection':projection}
                timer=threading.Timer(120,self._expire_reader,args=(ref,));timer.daemon=True
                self._readers[ref]['timer']=timer;timer.start()
                return {**info,'reader_ref':ref,'metadata':dict(reader.metadata)}
            ref=payload.get('reader_ref');entry=self._readers.get(ref)
            if entry is None:
                if action=='tabular.close':return {'closed':True}
                raise ValueError('tabular_reader_expired')
            if entry['owner']!=(principal.tenant_id,principal.account_id):raise ValueError('source_not_found')
            if action=='tabular.close':self._close_reader(ref);return {'closed':True}
            try:
                entry['reader'].options['cancel_check']=lambda:self._check_request(cancel_event,deadline) or False
                entry['reader'].deadline=time.monotonic()+30
                fresh=self._record(entry['info']['source_ref'],principal)
                if fresh['name']!=entry['info']['name'] or fresh['version']!=entry['info']['version'] or self._file_identity(os.fstat(entry['stream'].fileno()))!=entry['identity'] or self._file_identity(os.stat(entry['path'],follow_symlinks=False))!=entry['identity']:
                    raise ValueError('source_changed')
                index=payload.get('page_index')
                if type(index) is not int or index<0:raise ValueError('invalid_source_range')
                if index==entry['next']-1 and entry['last'] is not None:
                    self._check_request(cancel_event,deadline)
                    return entry['last']
                if index!=entry['next'] or entry['eof']:raise ValueError('invalid_page_index')
                projection=entry.get('projection')
                rows=self._csv_page_rows(entry,cancel_event,deadline) if projection==self.PROJECTION_CSV_ROWS else None
                cells=[]
                # Size-bounding used to serialize every cell twice (once alone for the
                # budget, once again inside the page). Collect up to the cell cap first
                # and bound the page once at the end. Cells pulled from the iterator but
                # not returned MUST stay queued: they are the next page, never dropped.
                while rows is None and len(cells)<self.PAGE_CELLS:
                    self._check_request(cancel_event,deadline)
                    queue=entry.get('queue') or []
                    if queue:
                        cells.append(queue.pop(0))
                        continue
                    cell=entry['pending'];entry['pending']=None
                    if cell is None:
                        try:cell=next(entry['iterator'])
                        except StopIteration:entry['eof']=True;break
                    cells.append(cell)
                # Whatever was pulled but does not fit is retained as an ordered queue,
                # and the page is not reported as complete while that queue is non-empty.

                # Recheck after reading; no late revoked/changed page is returned.
                again=self._record(entry['info']['source_ref'],principal)
                if again['version']!=fresh['version'] or self._file_identity(os.fstat(entry['stream'].fileno()))!=entry['identity'] or self._file_identity(os.stat(entry['path'],follow_symlinks=False))!=entry['identity']:raise ValueError('source_changed')
                base={**entry['info'],'reader_ref':ref,'page_index':index,
                      'eof':entry['eof'],'metadata':dict(entry['reader'].metadata)}
                if rows is not None:
                    result={**base,'projection':projection,'rows':rows}
                    self._check_request(cancel_event,deadline)
                    entry.update(next=index+1,last=result)
                    return result
                # Build and measure the page once. Only a page that actually exceeds
                # the budget pays for trimming, and the trim reuses the *first*
                # measurement to pick a starting scale instead of re-serialising a
                # dozen candidate prefixes (that was ~2s on a 31k-cell part).
                result=self._project({**base,'cells':cells},projection)
                size=len(json.dumps(result,ensure_ascii=False).encode())
                if size>self.PAGE_PAYLOAD_BYTES:
                    chosen=self._fitted_prefix(cells,base,projection,size)
                    if chosen<1:
                        # A single cell already exceeds the page budget: refuse clearly
                        # instead of truncating the value or silently dropping the cell.
                        raise ValueError('cell_payload_limit')
                    entry['queue']=cells[chosen:]
                    result=self._project({**base,'cells':cells[:chosen],'eof':False},projection)
                entry['eof']=bool(entry['eof'] and not entry.get('queue'))
                self._check_request(cancel_event,deadline)
                entry.update(next=index+1,last=result)
                return result
            except BaseException:self._close_reader(ref);raise

    def describe_many(self, members, principal, *, cancel_event=None, deadline=None):
        require_principal(principal)
        self._check_request(cancel_event, deadline)
        if not isinstance(members, list) or not 1 <= len(members) <= 64:
            raise ValueError('invalid_source_request')
        for member in members:
            if (not isinstance(member, dict) or 'source_ref' not in member
                    or set(member) - {'source_ref', 'expected_source_sha256', 'expected_version'}
                    or ('expected_version' in member and type(member['expected_version']) not in (int, str))):
                raise ValueError('invalid_source_request')
        with ExitStack() as stack:
            token = self._description_connections.set((stack, {}))
            try:
                items = []
                for member in members:
                    info = self.invoke({'action': 'describe', **member}, principal,
                                       cancel_event=cancel_event, deadline=deadline)
                    items.append({key: info[key] for key in ('source_sha256', 'version', 'tabular_format')})
                self._check_request(cancel_event, deadline)
                return items
            finally:
                self._description_connections.reset(token)

    def _csv_part(self, payload, principal, cancel_event, deadline):
        allowed={'action','source_ref','expected_source_sha256','expected_version','sheet','range','header_rows','compression'}
        if set(payload)-allowed or ('compression' in payload and payload['compression']!='gzip-json/1'):
            raise ValueError('invalid_source_request')
        request={key:value for key,value in payload.items() if key!='compression'}
        opened=self._tabular({**request,'action':'tabular.open','mode':'scan',
                              'projection':self.PROJECTION_CSV_ROWS},principal,cancel_event,deadline)
        ref=opened['reader_ref']
        try:
            page=self._tabular({'action':'tabular.page','reader_ref':ref,'page_index':0},principal,cancel_event,deadline)
            if page.get('projection')!=self.PROJECTION_CSV_ROWS or page.get('eof') is not True:
                return {'pagination_required':True}
            if payload.get('compression'):
                raw=json.dumps(page['rows'],ensure_ascii=False,separators=(',',':')).encode()
                packed=base64.b64encode(gzip.compress(raw,compresslevel=1,mtime=0))
                self._check_request(cancel_event,deadline)
                if len(packed)<len(raw):
                    page={key:value for key,value in page.items() if key!='rows'}
                    page['rows_gzip_base64']=packed.decode('ascii')
            return {key:value for key,value in page.items() if key!='reader_ref'}
        finally:
            with self._reader_lock:
                self._close_reader(ref)

    def invoke(self, payload, principal, *, cancel_event=None, deadline=None):
        if deadline is not None and time.monotonic()>=deadline:
            raise ValueError('request_timeout')
        require_principal(principal)
        if isinstance(payload, dict) and payload.get('action') == 'tabular.csv_part':
            return self._csv_part(payload,principal,cancel_event,deadline)
        if isinstance(payload, dict) and payload.get('action') == 'describe_many':
            if set(payload) != {'action', 'sources'}:
                raise ValueError('invalid_source_request')
            return {'items': self.describe_many(payload['sources'], principal, cancel_event=cancel_event, deadline=deadline)}
        if isinstance(payload,dict) and payload.get('action') in ('tabular.open','tabular.page','tabular.close'):
            return self._tabular(payload,principal,cancel_event,deadline)
        if isinstance(payload,dict) and payload.get('action') in ('describe','tabular.validate'):
            if set(payload)-{'action','source_ref','expected_source_sha256','expected_version'}:raise ValueError('invalid_source_request')
            if payload['action']=='describe':
                ref=payload.get('source_ref')
                record=self._record(ref,principal)
                try:
                    info=self._describe_snapshot(ref,record,reload_record=lambda:self._record(ref,principal),
                                                 cancel_event=cancel_event,deadline=deadline)
                except ValueError as exc:
                    if str(exc)!='source_too_large':raise
                    stream,info,_,_=self._verified_stream(ref,principal,cancel_event=cancel_event,deadline=deadline)
                    stream.close()
            else:
                stream,info,_,_=self._verified_stream(payload.get('source_ref'),principal,cancel_event=cancel_event,deadline=deadline)
                stream.close()
            self._check_request(cancel_event,deadline)
            if payload.get('expected_source_sha256',info['source_sha256'])!=info['source_sha256'] or payload.get('expected_version',info['version'])!=info['version']:raise ValueError('source_changed')
            if info['name'].endswith('.dshrows.jsonl.gz'):
                managed=self._managed_part(info,principal,cancel_event=cancel_event,deadline=deadline)
                info['tabular_format']=Path(json.loads(managed['source'])['name']).suffix.lower().lstrip('.')
                if json.loads(managed['inspection']).get('part_format')=='dshrows/2':
                    info['compact_csv_projection']=3
            else:info['tabular_format']=Path(info['name']).suffix.lower().lstrip('.')
            return {**info, 'source_set_validation': 1} if payload['action'] == 'describe' else info
        if not isinstance(payload,dict) or set(payload) - {
            'action','source_ref','offset','max_bytes','expected_source_sha256','expected_version'}:
            raise ValueError('invalid_source_request')
        if payload.get('action') not in ('describe','read'):
            raise ValueError('unsupported_source_action')
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError('request_cancelled')
        if payload['action'] == 'read':
            offset = payload.get('offset',0)
            maximum = payload.get('max_bytes',256*1024)
            if type(offset) is not int or offset < 0 or type(maximum) is not int or not 1 <= maximum <= MAX_CHUNK_BYTES:
                raise ValueError('invalid_source_range')
            if not isinstance(payload.get('expected_source_sha256'),str) or len(payload['expected_source_sha256']) != 64:
                raise ValueError('source_version_required')
        raw, info = self._snapshot(payload.get('source_ref'),principal,cancel_event=cancel_event,deadline=deadline)
        if deadline is not None and time.monotonic()>=deadline:
            raise ValueError('request_timeout')
        if payload.get('expected_source_sha256',info['source_sha256']) != info['source_sha256']:
            raise ValueError('source_changed')
        if payload.get('expected_version',info['version']) != info['version']:
            raise ValueError('source_changed')
        if cancel_event is not None and cancel_event.is_set():
            raise ValueError('request_cancelled')
        if payload['action'] == 'describe':
            return info
        chunk = raw[offset:offset+maximum]
        return {**info,'offset':offset,'next_offset':offset+len(chunk),'eof':offset+len(chunk)>=len(raw),
                'content_base64':base64.b64encode(chunk).decode('ascii')}
