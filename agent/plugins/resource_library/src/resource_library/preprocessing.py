"""Deterministic intake in the library owner; no models, raw paths or new byte store.

Durable metadata lives beside the existing upload journal. Every actual derived
file goes through that journal's writer, lifecycle and unique quota reservation.
"""
import base64
import gzip
import hashlib
import itertools
import json
from pathlib import Path
import re
import time
import zipfile
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.tabular import MAX_FIELD_CHARS, TabularStream, open_csv_stream
from dsh_plugin_runtime.office_archive import check_zip_index
from .catalog import CatalogError

PART_ROWS = 1000
PART_BYTES = 4 * 1024**2
MAX_PARTS = 10000
DIRECT_SOURCE_BYTES = 8 * 1024**2


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def safe_name(value):
    return re.sub(r'[\\/\x00-\x1f\x7f]', '_', value).strip()[:100] or '文件'


import csv as _csv_module

_csv_error = _csv_module.Error


def _csv_records(handle, check):
    """Count physical lines against the same logical-record budget as TabularStream."""
    def bounded_lines():
        record_chars = 0
        quoted = False
        while line := handle.readline(MAX_FIELD_CHARS + 2):
            check()
            record_chars += len(line)
            if record_chars > MAX_FIELD_CHARS:
                raise ValueError('csv_field_limit')
            quoted ^= bool(line.count('"') % 2)
            yield line
            if not quoted:
                record_chars = 0
    return _csv_module.reader(bounded_lines(), strict=True)


def _csv_cell(coordinate, value):
    return {'cell':coordinate,'value':value,'type':'s','xml_type':'str',
            'raw_value':value,'number_format':'General'}


_CSV_CELL_OVERHEAD = len(encoded(_csv_cell('', '')))


def _csv_row_budget(row, values, compact_bytes):
    """Size both encodings without constructing cells. values has at least one nonempty string."""
    columns = len(values)
    filled = columns - values.count('')
    digits = len(str(row))
    # Strip the compact envelope, the string quotes and the comma between fields.
    escaped_bytes = compact_bytes - len(b'{"row":,"values":[]}\n') - digits - (3 * columns - 1)
    # Column names run from A to XFD, adding one letter at AA and another at AAA.
    letters = filled
    for start in (26, 702):
        if columns > start:
            letters += columns - start - values[start:].count('')
    # Each v1 cell includes its value twice, plus its coordinate. Separate cells by commas.
    expanded = (len(b'{"row":,"cells":[]}\n') + digits + 2 * escaped_bytes + letters
                + filled * (_CSV_CELL_OVERHEAD + digits) + filled - 1)
    return max(compact_bytes, expanded)


class _CompactCsvReader:
    def __init__(self, stream, check):
        self.deadline = time.monotonic() + 30
        self.request_check = check
        self.context = open_csv_stream(stream, check=self.check)
        self.handle = self.context.__enter__()
        self.metadata = {'format':'csv','range':'A1:XFD1048576','sheet':'CSV','sheets':['CSV'],
                         'metadata_complete':False,'full_scan_performed':False,'total_rows':None,
                         'total_columns':None,'merged_ranges':None,'hidden_rows':None,
                         'hidden_columns':None,'calculation_properties':{},'formula_status':'not_recalculated',
                         'scope':'requested_range','encoding':self.handle.encoding}

    def check(self):
        self.request_check()
        if time.monotonic() > self.deadline:
            raise ValueError('tabular_scan_timeout')

    def rows(self, last):
        row_number = width = 0
        try:
            for row_number, values in enumerate(_csv_records(self.handle, self.check), 1):
                if len(values) > 16384:
                    raise ValueError('csv_column_limit')
                width = max(width, len(values))
                # v1 represents nonempty records only. Blank records still advance coordinates.
                if row_number > last and any(values):
                    yield {'row':row_number, 'values':values}
        except _csv_error as exc:
            raise ValueError('invalid_csv:' + str(exc)) from None
        self.metadata.update(total_rows=row_number,total_columns=width,selection_complete=True,
                             metadata_complete=True,full_scan_performed=True)

    def close(self):
        self.context.__exit__(None, None, None)


class PreprocessingService:
    def __init__(self, uploads, sources, files, *, settings=None, settings_required=False):
        self.uploads, self.sources, self.files = uploads, sources, files
        self.settings = settings
        self.settings_required = settings_required
        self._active = {}
        with self.uploads._db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS intake_batch(
              batch_ref TEXT PRIMARY KEY,tenant TEXT NOT NULL,owner TEXT NOT NULL,
              idempotency_key TEXT NOT NULL,binding TEXT NOT NULL,project_id TEXT NOT NULL,
              project_folder TEXT NOT NULL,folder_id TEXT NOT NULL,original_folder TEXT NOT NULL,
              name TEXT NOT NULL,source TEXT,state TEXT NOT NULL,inspection TEXT NOT NULL,
              sheet_index INTEGER NOT NULL DEFAULT 0,source_rows INTEGER NOT NULL DEFAULT 0,
              completed_parts INTEGER NOT NULL DEFAULT 0,
              UNIQUE(tenant,owner,idempotency_key));
            CREATE TABLE IF NOT EXISTS intake_part(
              batch_ref TEXT NOT NULL,part_index INTEGER NOT NULL,file_ref TEXT NOT NULL,
              sheet TEXT NOT NULL,start_row INTEGER NOT NULL,end_row INTEGER NOT NULL,
              row_count INTEGER NOT NULL,sha256 TEXT NOT NULL,name TEXT NOT NULL,
              PRIMARY KEY(batch_ref,part_index));
            CREATE INDEX IF NOT EXISTS intake_part_file_ref ON intake_part(file_ref);
            CREATE INDEX IF NOT EXISTS intake_part_sheet_start ON intake_part(batch_ref,sheet,start_row);
            ''')
            columns={r[1] for r in db.execute('PRAGMA table_info(intake_batch)')}
            for name in ('result_folder_id','derived_expires_at'):
                if name not in columns:db.execute('ALTER TABLE intake_batch ADD COLUMN '+name+' TEXT')
            # Real, server-owned processing activity. Never inferred from the UI clock.
            for name,kind in (('phase','TEXT'),('last_activity_at','TEXT'),('last_activity_kind','TEXT'),
                              ('advance_lease','TEXT'),('advance_lease_at','TEXT')):
                if name not in columns:db.execute('ALTER TABLE intake_batch ADD COLUMN '+name+' '+kind)
            if 'part_rows' not in columns:
                db.execute('ALTER TABLE intake_batch ADD COLUMN part_rows INTEGER NOT NULL DEFAULT 1000')
            for name,kind in (('scope',"TEXT NOT NULL DEFAULT 'project'"),('created_at','TEXT'),('hidden','INTEGER NOT NULL DEFAULT 0')):
                if name not in columns:db.execute('ALTER TABLE intake_batch ADD COLUMN '+name+' '+kind)
            schema=db.execute("SELECT sql FROM sqlite_master WHERE name='intake_part'").fetchone()[0]
            if 'file_ref TEXT UNIQUE NOT NULL' in schema:
                db.executescript('ALTER TABLE intake_part RENAME TO intake_part_draft;'+schema.replace('file_ref TEXT UNIQUE NOT NULL','file_ref TEXT NOT NULL')+';INSERT INTO intake_part SELECT * FROM intake_part_draft;DROP TABLE intake_part_draft;')

    def _get(self, ref, p):
        if not isinstance(ref, str) or not re.fullmatch('[0-9a-f]{32}', ref):
            raise ValueError('preprocess_not_found')
        self.uploads.assets._active_owner(p)
        with self.uploads._db() as db:
            row = db.execute('SELECT * FROM intake_batch WHERE batch_ref=? AND tenant=? AND owner=?',
                             (ref, p.tenant_id, p.account_id)).fetchone()
        if row is None: raise ValueError('preprocess_not_found')
        result = dict(row)
        self.files.get_folder(p, result['project_folder'])
        self.files.get_folder(p, result['folder_id'])
        return result

    def _folder(self, p, name, parent):
        for folder in self.files.catalog.list_folders(p):
            if folder['name'] == name and folder['parent_id'] == parent and folder['can_write']:
                return folder['id']
        return self.files.catalog.create_folder(p, name, parent)['id']

    def _close(self, ref):
        entry = self._active.pop(ref, None)
        if entry:
            try: entry['reader'].close()
            finally: entry['stream'].close()

    def close(self):
        for ref in list(self._active): self._close(ref)

    ADVANCE_LEASE_SECONDS = 900

    def _acquire_advance(self, row, p):
        """One advancing writer per batch; a stale lease from a lost worker may be taken over."""
        ref=row['batch_ref'];stamp_now=datetime.now(timezone.utc)
        with self.uploads._db() as db:
            current=db.execute('SELECT advance_lease,advance_lease_at FROM intake_batch WHERE batch_ref=? AND tenant=? AND owner=?',
                               (ref,p.tenant_id,p.account_id)).fetchone()
            if current is None:raise ValueError('preprocess_not_found')
            if current['advance_lease']:
                try:held=datetime.fromisoformat(current['advance_lease_at'])
                except (TypeError,ValueError):held=None
                if held is not None and (stamp_now-held).total_seconds()<self.ADVANCE_LEASE_SECONDS:
                    raise ValueError('preprocess_advance_in_progress')
            updated=db.execute('UPDATE intake_batch SET advance_lease=?,advance_lease_at=? WHERE batch_ref=? AND (advance_lease IS NULL OR advance_lease=?)',
                               (p.account_id,stamp_now.isoformat(),ref,current['advance_lease'] or '')).rowcount
            if updated!=1:raise ValueError('preprocess_advance_in_progress')

    def _release_advance(self, ref):
        with self.uploads._db() as db:
            db.execute('UPDATE intake_batch SET advance_lease=NULL,advance_lease_at=NULL WHERE batch_ref=?',(ref,))

    def _stamp(self, ref, kind, phase=None):
        """Record the real server-side activity moment for this batch."""
        values={'at':datetime.now(timezone.utc).isoformat(),'kind':kind}
        with self.uploads._db() as db:
            if phase is None:
                db.execute('UPDATE intake_batch SET last_activity_at=?,last_activity_kind=? WHERE batch_ref=?',
                           (values['at'],kind,ref))
            else:
                db.execute('UPDATE intake_batch SET last_activity_at=?,last_activity_kind=?,phase=? WHERE batch_ref=?',
                           (values['at'],kind,phase,ref))

    def _source(self, row, p, cancel_event=None, deadline=None):
        if not row['source']: raise ValueError('preprocess_source_required')
        source = json.loads(row['source'])
        self.sources._validate_bound_source(source,p,cancel_event=cancel_event,deadline=deadline)
        return source

    def _public(self, row, p, cancel_event=None, deadline=None):
        unavailable=None
        try:source = self._source(row, p,cancel_event,deadline) if row['source'] else None
        except ValueError as exc:
            if str(exc) not in ('source_not_found','source_changed','source_not_ready'):raise
            source=json.loads(row['source']);unavailable=str(exc)

        recovery=[];more_recovery=False
        if not row['source']:
            # Same provider, same sole upload journal. Never infer receipt from a file name alone.
            with self.uploads._db() as db:
                candidates=db.execute('''SELECT * FROM upload_transaction
                    WHERE tenant=? AND owner=? AND folder_id=? AND name=? AND purpose='file-intake'
                    ORDER BY rowid DESC LIMIT 4''',
                    (p.tenant_id,p.account_id,row['original_folder'],row['name'])).fetchall()
            more_recovery=len(candidates)>3
            for candidate in candidates[:3]:
                recovery.append(self.uploads._status(candidate,p,include_storage=True))

        inspection=json.loads(row['inspection'])
        phase=row['phase'] or self._derive_phase(row)
        if (unavailable is None and row['state']=='processing' and 'source_total_rows' not in inspection
                and not inspection.get('source_total_rows_unknown')
                and isinstance(inspection.get('sheets'),list) and row.get('source')
                and row['batch_ref'] not in self._active):
            # Older batches sealed before row counting existed: fill the denominator
            # once, lazily, so they also get an exact percentage.
            total=self._lazy_total_rows(row,p,cancel_event,deadline)
            if total:inspection['source_total_rows']=total
            else:inspection['source_total_rows_unknown']=True
        # Real progress denominator: the sealing reader consumes the same stream the
        # source bytes come from, so bytes already read over total bytes is an exact
        # fraction of the work actually done, not an invented estimate.
        progress=self._byte_progress(row)
        return {k: row[k] for k in ('batch_ref','project_id','folder_id','original_folder','name',
                'state','source_rows','completed_parts','result_folder_id','derived_expires_at')} | {
            'scope':row['scope'],'project_id':row['project_id'] if row['scope']=='project' else None,
            'created_at':row['created_at'],
            'creation_key_sha256': hashlib.sha256(row['idempotency_key'].encode('utf-8')).hexdigest(),
            'updated_at':row['last_activity_at'] or row['created_at'],
            'upload_recovery':recovery,'more_upload_recovery':more_recovery,
            'source_available':unavailable is None,'source_error':unavailable,
            'phase':phase,
            'part_rows':row['part_rows'],
            'last_activity_at':row['last_activity_at'] or None,
            'last_activity_kind':row['last_activity_kind'] or None,
            # No denominator is invented: total_parts stays unknown until the source
            # reports sheet structure, so the UI never renders a fake percentage/ETA.
            'total_parts_known':bool(inspection.get('sheets')) and row['state'] in ('processing','ready','archived'),
            'byte_progress':progress,
            'resumable':row['state'] in ('awaiting_file','processing') and bool(row['source']),
            'source': {k:v for k,v in source.items() if k!='file_identity'} if source else None, 'inspection': inspection}

    def _lazy_total_rows(self,row,p,cancel_event=None,deadline=None):
        """Best-effort exact row count for a batch created before counting existed."""
        try:
            source=json.loads(row['source'])
            stream,info,identity,path=self.sources._verified_stream(source['source_ref'],p,cancel_event=cancel_event,deadline=deadline)
            try:
                if any(info[field]!=source[field] for field in ('name','version','size','source_sha256')):
                    raise ValueError('source_changed')
                total=self._count_rows_fast(stream,info['name'],cancel_event,deadline)
            finally:
                stream.close()
            inspection=json.loads(row['inspection'])
            if total:
                inspection['source_total_rows']=total
            else:
                # Remember the failure so every status poll does not re-read the file.
                inspection['source_total_rows_unknown']=True
            with self.uploads._db() as db:
                db.execute('UPDATE intake_batch SET inspection=? WHERE batch_ref=?',
                           (encoded(inspection).decode(),row['batch_ref']))
            return total
        except (OSError,ValueError,KeyError,TypeError) as exc:
            if str(exc) in ('request_cancelled','request_timeout'):raise
            # Record the failure too: a broken source must not make every status
            # poll re-read the whole file.
            try:
                inspection=json.loads(row['inspection'])
                inspection['source_total_rows_unknown']=True
                with self.uploads._db() as db:
                    db.execute('UPDATE intake_batch SET inspection=? WHERE batch_ref=?',
                               (encoded(inspection).decode(),row['batch_ref']))
            except (OSError,ValueError,KeyError,TypeError):
                pass
            return None

    def _byte_progress(self,row):
        """Consumed source bytes over total bytes, from the live sealing reader.

        Returns None whenever the exact fraction is unknowable (no active reader,
        finished batch, or an unseekable stream), so the caller can fall back to a
        coarse phase instead of showing a fabricated percentage.
        """
        try:
            inspection=json.loads(row['inspection']) if row.get('inspection') else {}
            if row['state'] in ('ready','archived'):
                return {'known':True,'consumed_bytes':None,'total_bytes':None,
                        'fraction':1.0,'complete':True,'basis':'complete'}
            source=json.loads(row['source']) if row.get('source') else None
            total=int((source or {}).get('size') or 0)
            # Row basis is preferred: the source row count is exact (counted at attach)
            # and sealed rows are exactly the rows already turned into parts.
            total_rows=inspection.get('source_total_rows')
            if isinstance(total_rows,int) and total_rows>0:
                done_rows=int(row.get('source_rows') or 0)
                done_rows=max(0,min(done_rows,total_rows))
                # 100% is only honest once the batch itself is no longer processing;
                # until then the final part may still be being sealed.
                at_end=done_rows>=total_rows
                return {'known':True,'basis':'rows','done_rows':done_rows,'total_rows':total_rows,
                        'consumed_bytes':None,'total_bytes':total,
                        'fraction':0.999 if at_end else round(done_rows/total_rows,4),
                        'complete':False,'at_end':at_end}
            if total<=0:
                return None
            entry=self._active.get(row['batch_ref'])
            consumed=None
            if entry is not None:
                consumed=int(entry['stream'].tell())
            elif isinstance(inspection.get('bytes_consumed'),int):
                # After a reload there is no live reader; the per-part checkpoint is
                # still an exact count of source bytes already turned into parts.
                consumed=inspection['bytes_consumed']
            if consumed is None:
                return None
            consumed=max(0,min(consumed,total))
            return {'known':True,'basis':'bytes','consumed_bytes':consumed,'total_bytes':total,
                    'fraction':round(consumed/total,4),'complete':False}
        except (OSError,ValueError,KeyError,TypeError):
            return None

    @staticmethod
    def _derive_phase(row):
        """Server-known phase only; unknown stays unknown instead of guessing."""
        if row['state']=='ready' or row['state']=='archived':return 'done'
        if row['state']=='awaiting_file':return 'awaiting_source'
        if row['state']=='processing':
            return 'reading' if row['source'] else 'attaching'
        return 'unknown'

    def _create(self, q, p, cancel_event=None, deadline=None):
        scope=q.get('scope','project')
        if scope not in ('personal','project') or scope=='personal' and any(k in q for k in ('project_id','folder_id')):
            raise ValueError('invalid_preprocess_request')
        if scope=='project':
            if not isinstance(q.get('project_id'),str) or not q['project_id'].strip():
                raise ValueError('project_required')
            folder=self.files.get_folder(p,q.get('folder_id'))
        key = q.get('idempotency_key')
        name = q.get('name')
        if not isinstance(key, str) or not re.fullmatch('[A-Za-z0-9._:-]{8,128}', key):
            raise ValueError('invalid_preprocess_request')
        if not isinstance(name, str) or not name or len(name) > 240:
            raise ValueError('invalid_preprocess_request')
        binding = encoded({'scope':'personal','name':name} if scope=='personal' else
                          {k:q[k] for k in ('project_id','folder_id','name')}).decode()
        with self.uploads._db() as db:
            old = db.execute('SELECT batch_ref,binding FROM intake_batch WHERE tenant=? AND owner=? AND idempotency_key=?',
                             (p.tenant_id, p.account_id, key)).fetchone()
        if old:
            if old['binding'] != binding: raise ValueError('idempotency_conflict')
            return self._public(self._get(old['batch_ref'], p), p,cancel_event,deadline)
        if self.settings is None and self.settings_required:
            raise ValueError('preprocess_configuration_unavailable')
        part_rows = PART_ROWS
        if self.settings is not None:
            snapshot = self.settings.get_state('resource-library', p.tenant_id)
            config = snapshot.get('config') if isinstance(snapshot, dict) else None
            if not isinstance(config, dict):
                raise ValueError('preprocess_configuration_unavailable')
            part_rows = config.get('preprocess_part_rows', PART_ROWS)
        if type(part_rows) is not int or not 1000 <= part_rows <= 5000:
            raise ValueError('invalid_preprocess_part_rows')
        base = self._folder(p, '数据整理', None if scope=='personal' else folder['id'])
        title = datetime.now().strftime('%Y-%m-%d ') + safe_name(Path(name).stem)
        existing = {f['name'] for f in self.files.catalog.list_folders(p) if f['parent_id'] == base}
        candidate = title; counter = 2
        while candidate in existing:
            candidate = f'{title}（{counter}）'; counter += 1
        target = self.files.catalog.create_folder(p, candidate, base)['id']
        original = self._folder(p, '原件', target)
        ref = uuid4().hex
        with self.uploads._db() as db:
            db.execute('''INSERT INTO intake_batch(batch_ref,tenant,owner,idempotency_key,binding,
                project_id,project_folder,folder_id,original_folder,name,part_rows,state,inspection)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,'awaiting_file','{}')''',
                (ref,p.tenant_id,p.account_id,key,binding,q.get('project_id',''),
                 base if scope=='personal' else folder['id'],target,original,name,part_rows))
            db.execute('UPDATE intake_batch SET scope=?,created_at=? WHERE batch_ref=?',
                       (scope,datetime.now(timezone.utc).isoformat(),ref))
            db.execute('UPDATE intake_batch SET derived_expires_at=? WHERE batch_ref=?',((datetime.now(timezone.utc)+timedelta(days=30)).isoformat(),ref))
        return self._public(self._get(ref, p), p,cancel_event,deadline)

    def _attach(self, row, q, p, cancel_event, deadline):
        ref = {'kind':'library_file','fid':q.get('file_ref')}
        stream, info, identity, _ = self.sources._verified_stream(ref, p, cancel_event=cancel_event, deadline=deadline)
        try:
            # Counting record separators over the already-open stream costs ~0.2 s for
            # a 200 MB CSV, which buys an exact row denominator for the whole batch.
            total_rows=self._count_rows_fast(stream,info['name'],cancel_event,deadline)
        finally:
            stream.close()
        info['file_identity']=list(identity)
        if total_rows:
            # Read outside the write transaction: _get() opens its own connection and
            # nesting it inside uploads._db() deadlocked the store.
            current=self._get(row['batch_ref'],p)
            inspection=json.loads(current['inspection']) if current['inspection'] else {}
            if inspection:
                inspection['source_total_rows']=total_rows
                with self.uploads._db() as db:
                    db.execute('UPDATE intake_batch SET inspection=? WHERE batch_ref=?',
                               (encoded(inspection).decode(),row['batch_ref']))
        if row['source']:
            if json.loads(row['source']) != info: raise ValueError('preprocess_source_fixed')
        else:
            with self.uploads._db() as db:
                db.execute("UPDATE intake_batch SET source=?,state='checking',derived_expires_at=? WHERE batch_ref=?",
                           (encoded(info).decode(),min(row['derived_expires_at'] or (datetime.now(timezone.utc)+timedelta(days=30)).isoformat(),info.get('expires_at') or '9999'),row['batch_ref']))
        return self._public(self._get(row['batch_ref'], p), p,cancel_event,deadline)

    def _count_rows(self, stream, name, cancel_event, deadline):
        """Exact logical record count for a CSV source, or None when not countable.

        The number must match what the sealing reader will actually produce, and
        csv.reader counts *logical* records: a quoted field may contain embedded
        newlines (several physical lines, one record), and legacy CR-only files
        delimit records with a bare \r. Counting raw b'\n' bytes therefore
        overcounts embedded newlines and undercounts CR-only files.

        This reuses the same encoder selection and quote-aware line splitting as
        the production reader (open_csv_stream), so the denominator is exact for
        exactly the files the reader accepts. Office containers are left alone
        rather than guessed.
        """
        try:
            if Path(name).suffix.lower() not in ('.csv',):
                return None
            stream.seek(0)
            check=self._poll(cancel_event, deadline)
            count=0
            with open_csv_stream(stream, check=check) as handle:
                for _row in _csv_records(handle, check):
                    # csv.reader merges quoted embedded newlines into one record,
                    # which a plain handle iteration would count as several rows.
                    count+=1
                    if count>MAX_PARTS*PART_ROWS:
                        return None          # absurd size: refuse rather than misreport
            stream.seek(0)
            return count

        except _csv_error:
            # Malformed delimiters are a source property, not a service fault:
            # surface a stable contract code instead of letting csv.Error escape
            # and be masked as a generic failure upstream.
            raise ValueError('invalid_rows_file') from None
        except ValueError as exc:
            if str(exc)=='invalid_rows_file':
                raise            # malformed source is reported, never swallowed
            return None
        except OSError:
            return None

    def _count_rows_fast(self, stream, name, cancel_event, deadline):
        """Same record semantics as _count_rows, in raw bytes.

        csv.reader over the decoded stream is exact but costs ~24s on a 208 MB
        file because it splits every field. This pass counts record terminators
        directly in the bytes with the reader's exact semantics:

        * UTF-16/32 (BOM-detected) fall back to the exact reader: a raw 0x0A can
          sit inside a code unit there. For single-byte families (utf-8-sig,
          gb18030) a 0x0A/0x0D byte can never appear inside a multi-byte
          character, so byte delimiters are character delimiters.
        * A record ends at the first newline that lies OUTSIDE a quoted field.
          A physical line may open a quote and the same or a later line may
          close it; the record ends at the newline of the line where the quote
          parity returns to even. That is: count the newline when the line
          leaves us outside quotes, whether or not we started inside.

        Delimiters == records for a file ending in a terminator; a final
        unterminated record adds one.
        """
        try:
            if Path(name).suffix.lower() not in ('.csv',):
                return None
            stream.seek(0)
            bom=stream.read(4)
            wide = bom.startswith((b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff', b'\xff\xfe', b'\xfe\xff'))
            stream.seek(0)
            if wide:
                return self._count_rows(stream,name,cancel_event,deadline)
            from dsh_plugin_runtime.tabular import MAX_FIELD_CHARS
            check=self._poll(cancel_event, deadline)
            delims=0;unterminated=False;seen_any=False
            inside=False        # quote parity: are we inside a quoted field?
            line_budget=0       # bytes of the current physical line, as lines() tracks
            while True:
                chunk=stream.read(1<<20)
                if not chunk:break
                check()
                seen_any=True
                start=0;length=len(chunk)
                while start<length:
                    nl=chunk.find(b'\n',start)
                    if nl<0:
                        rest=chunk[start:]
                        line_budget+=len(rest)
                        if line_budget>MAX_FIELD_CHARS:
                            return None     # same csv_field_limit the reader enforces
                        # No newline in this chunk tail: a bare \r outside quotes
                        # still terminates a record (legacy Mac files).
                        if not inside:
                            delims+=rest.count(b'\r')
                        inside ^= (rest.count(b'"')%2==1)
                        break
                    line=chunk[start:nl+1]
                    line_budget+=len(line)
                    if line_budget>MAX_FIELD_CHARS:
                        return None         # same csv_field_limit the reader enforces
                    line_budget=0
                    parity=(line.count(b'"')%2==1)
                    if not (inside ^ parity):
                        # This line ends with us OUTSIDE quotes, so its newline
                        # terminates a record. Bare \r inside the line would have
                        # terminated earlier records too; \r\n counts once.
                        delims+=1
                        delims+=line[:-1].count(b'\r')-line.count(b'\r\n')
                    inside ^= parity
                    if inside:
                        # A quoted field continues onto the next physical line.
                        # Byte-level counting can still get the delimiter right, but
                        # it cannot validate quoting legality (e.g. a quote closed
                        # without a delimiter), so such sources go to the exact
                        # reader instead of being counted on trust.
                        stream.seek(0)
                        return self._count_rows(stream,name,cancel_event,deadline)
                    start=nl+1
                last=chunk[-1:]
                # Unterminated only when the final line has no terminator at all.
                unterminated=last not in (b'\n',b'\r')
                if delims>MAX_PARTS*PART_ROWS:
                    return None
            if inside:
                # EOF while still inside a quoted field: the record never closed,
                # which csv.reader(strict=True) reports as "unexpected end of data".
                raise ValueError('invalid_rows_file')
            stream.seek(0)
            if not seen_any:
                return 0
            return delims+(1 if unterminated else 0)
        except _csv_error:
            # Malformed delimiters are a source property, not a service fault:
            # surface a stable contract code instead of letting csv.Error escape.
            raise ValueError('invalid_rows_file') from None
        except ValueError as exc:
            if str(exc)=='invalid_rows_file':
                raise            # malformed source is reported, never swallowed
            return None
        except OSError:
            return None

    @staticmethod
    def _poll(cancel_event, deadline):
        """Cheap cancel/deadline probe reused inside the counting pass."""
        def check():
            if cancel_event is not None and cancel_event.is_set():
                raise ValueError('request_cancelled')
            if deadline is not None and time.monotonic()>=deadline:
                raise ValueError('request_timeout')
        return check

    def _inspect(self, stream, name, check):
        stream.seek(0); magic = stream.read(8); stream.seek(0)
        suffix = Path(name).suffix.lower()
        result = {'format':suffix.lstrip('.'),'integrity':'not_checked',
                  'can_organize':False,'compression':'保留原件；压缩分段按实际需要生成'}
        if suffix == '.csv':
            result.update(format='csv',can_organize=True,integrity='checking_all_records')
        elif suffix in ('.xlsx','.docx','.zip'):
            try:
                check_zip_index(stream)
                with zipfile.ZipFile(stream) as archive:
                    infos=archive.infolist()
                    if len(infos)>10000: raise ValueError('archive_entry_limit')
                    if any(i.filename.startswith(('/', '\\')) or '..' in Path(i.filename).parts for i in infos):
                        raise ValueError('unsafe_archive_path')
                    result['entries']=len(infos)
                    if suffix in ('.xlsx','.docx'):
                        expected='xl/workbook.xml' if suffix=='.xlsx' else 'word/document.xml'
                        if expected not in archive.namelist(): raise ValueError('format_mismatch')
                    result.update(integrity='container_index_checked',can_organize=suffix=='.xlsx')
                    result['note']='不解包、不执行；容器目录通过，正文完整性随有界读取检查'
            except (zipfile.BadZipFile,ValueError) as exc:
                result.update(integrity='invalid',note=str(exc),can_organize=False)
        elif suffix == '.pdf':
            result.update(format='pdf',integrity='header_checked' if magic.startswith(b'%PDF-') else 'invalid',
                          note='已保存原件；当前整理入口需要表格，文字识别能力尚未接通')
        elif suffix in ('.gz','.tar','.7z','.rar'):
            result.update(integrity='not_checked',note='已保存原件；此容器尚未支持完整核验，不自动解包')
        else: result['note']='已保存原件；此格式暂不支持自动整理'
        stream.seek(0);check()
        return result

    def _entry(self, row, p, cancel_event, deadline):
        ref=row['batch_ref']; source=self._source(row,p,cancel_event,deadline)
        entry=self._active.get(ref)
        if entry:
            if entry['identity'] != self.sources._file_identity(__import__('os').stat(entry['path'],follow_symlinks=False)):
                self._close(ref);raise ValueError('source_changed')
            entry['check'][:]=[cancel_event,deadline]
            entry['reader'].deadline=time.monotonic()+90
            return entry
        # Bound descriptors independently of durable batch count.
        if len(self._active)>=4:self._close(next(iter(self._active)))
        stream, info, identity, path=self.sources._verified_stream(source['source_ref'],p,cancel_event=cancel_event,deadline=deadline)
        if (info['source_sha256'],info['version']) != (source['source_sha256'],source['version']):
            stream.close();raise ValueError('source_changed')
        check=[cancel_event,deadline]
        checked=lambda:self.uploads._check(*check)
        inspection=json.loads(row['inspection'])
        if not inspection:
            inspection=self._inspect(stream,info['name'],checked)
            # Persist the format before publishing any part. Old and interrupted batches
            # retain their original encoding and deterministic upload idempotency keys.
            if inspection['format'] == 'csv' and info['size'] > DIRECT_SOURCE_BYTES:
                inspection['part_format'] = 'dshrows/2'
            with self.uploads._db() as db:
                db.execute('UPDATE intake_batch SET inspection=? WHERE batch_ref=?',(encoded(inspection).decode(),ref))
        if not inspection['can_organize']:
            stream.close()
            with self.uploads._db() as db:db.execute("UPDATE intake_batch SET state='archived' WHERE batch_ref=?",(ref,))
            return None
        options={'cancel_check':lambda:checked() or False}
        # Reuse the same typed Office reader. No new parser or unbounded cells list.
        if inspection.get('sheets'): options['sheet']=inspection['sheets'][row['sheet_index']]
        compact_csv = inspection.get('part_format') == 'dshrows/2'
        try:
            reader = (_CompactCsvReader(stream, checked) if compact_csv
                      else TabularStream(info['name'],stream,options,preprocessing=True))
        except BaseException: stream.close();raise
        reader.deadline=time.monotonic()+90
        inspection['sheets']=reader.metadata['sheets']
        with self.uploads._db() as db:
            db.execute('UPDATE intake_batch SET inspection=? WHERE batch_ref=?',(encoded(inspection).decode(),ref))
            last=db.execute('SELECT MAX(end_row) FROM intake_part WHERE batch_ref=? AND sheet=?',
                            (ref,reader.metadata['sheet'])).fetchone()[0] or 0
        def rows():
            from openpyxl.utils.cell import coordinate_to_tuple
            for rn,cells in itertools.groupby(reader.cells(),lambda c:coordinate_to_tuple(c['cell'])[0]):
                values=list(cells)
                if rn>last: yield {'row':rn,'cells':values}
        entry={'stream':stream,'reader':reader,'rows':reader.rows(last) if compact_csv else rows(),'pending':None,'identity':identity,
               'path':path,'check':check,'inspection':inspection}
        self._active[ref]=entry
        return entry

    def _advance(self, row, p, cancel_event, deadline):
        ref=row['batch_ref']
        if row['state']=='ready' and not row['result_folder_id']:
            folder=self._folder(p,'整理结果',row['folder_id'])
            with self.uploads._db() as db:db.execute('UPDATE intake_batch SET result_folder_id=? WHERE batch_ref=?',(folder,ref))
            row=self._get(ref,p)
        if row['state'] in ('ready','archived'): return self._public(row,p,cancel_event,deadline)
        entry=self._entry(row,p,cancel_event,deadline)
        if entry is None:return self._public(self._get(ref,p),p,cancel_event,deadline)
        self._stamp(ref,'reading',phase='reading')
        rows=[]; used=2048; eof=False
        try:
            while len(rows)<row['part_rows']:
                item=entry['pending'];entry['pending']=None
                if item is None:
                    try:item=next(entry['rows'])
                    except StopIteration:eof=True;break
                size=len(encoded(item))+1
                if 'values' in item:
                    size = _csv_row_budget(item['row'], item['values'], size)
                if size>PART_BYTES-2048:raise ValueError('preprocess_record_too_large')
                if used+size>PART_BYTES:
                    entry['pending']=item;break
                used+=size;rows.append(item)
            if len(rows)==row['part_rows'] and entry['pending'] is None:
                try:entry['pending']=next(entry['rows'])
                except StopIteration:eof=True
            if rows:
                index=row['completed_parts']+1
                if index>MAX_PARTS:raise ValueError('preprocess_part_limit')
                source=json.loads(row['source']);sheet=entry['reader'].metadata['sheet']
                len_bytes=int(source.get('size') or 0)
                header={'format':entry['inspection'].get('part_format','dshrows/1'),'batch_ref':ref,'part_index':index,'sheet':sheet,
                        'source_ref':source['source_ref'],'source_sha256':source['source_sha256'],
                        'source_version':source['version'],'start_row':rows[0]['row'],'end_row':rows[-1]['row'],
                        'row_count':len(rows),'structure_status':'see_batch_index'}
                data=gzip.compress(b'\n'.join([encoded(header),*(encoded(r) for r in rows)])+b'\n',compresslevel=3,mtime=0)
                name=f'{safe_name(sheet)} · 第{index:04d}段（原始行{rows[0]["row"]}—{rows[-1]["row"]}）.dshrows.jsonl.gz'
                sha=hashlib.sha256(data).hexdigest()
                if eof and index==1 and len(entry['inspection']['sheets'])==1 and source['size']<=DIRECT_SOURCE_BYTES:
                    receipt={'file_ref':source['source_ref']['fid']};sha=source['source_sha256'];name=source['name']
                else:
                    folder=self._folder(p,'工作表',row['folder_id']);folder=self._folder(p,safe_name(sheet),folder)
                    begun=self.uploads.begin(p,name=name,content_type='application/gzip',size_bytes=len(data),
                        content_sha256=sha,idempotency_key=f'intake-{ref}-{index}',folder_id=folder,purpose='file-intake',
                        cancel_event=cancel_event,deadline=deadline)
                    receipt=begun
                    if not receipt.get('file_ref'):
                        for offset in range(receipt['received_bytes'],len(data),256*1024):
                            receipt=self.uploads.append(p,upload_ref=begun['upload_ref'],offset=offset,
                                content_base64=base64.b64encode(data[offset:offset+256*1024]).decode(),cancel_event=cancel_event,deadline=deadline)
                        receipt=self.uploads.seal(p,upload_ref=begun['upload_ref'],expected_version=receipt['version'],cancel_event=cancel_event,deadline=deadline)
                        with self.uploads._for_preprocessing(row['derived_expires_at']):
                            receipt=self.uploads.publish(p,upload_ref=begun['upload_ref'],expected_version=receipt['version'],
                                idempotency_key=f'intake-publish-{ref}-{index}',cancel_event=cancel_event,deadline=deadline)
                self._source(row,p,cancel_event,deadline)
                with self.uploads._db() as db:
                    db.execute('INSERT INTO intake_part VALUES(?,?,?,?,?,?,?,?,?)',
                        (ref,index,receipt['file_ref'],sheet,rows[0]['row'],rows[-1]['row'],len(rows),sha,name))
                    # Persist how many source bytes this part consumed so a resumed
                    # reader can report the same exact fraction after a reload.
                    try:consumed=max(0,min(int(entry['stream'].tell()),len_bytes))
                    except (OSError,ValueError,TypeError):consumed=None
                    if consumed is not None:
                        entry['inspection']['bytes_consumed']=consumed
                        db.execute('UPDATE intake_batch SET inspection=? WHERE batch_ref=?',
                                   (encoded(entry['inspection']).decode(),ref))
                    db.execute("UPDATE intake_batch SET state='processing',completed_parts=?,source_rows=source_rows+?,"
                               "phase='sealing_part',last_activity_at=?,last_activity_kind='part_sealed' WHERE batch_ref=?",
                               (index,len(rows),datetime.now(timezone.utc).isoformat(),ref))
            if eof:
                inspection=entry['inspection']; inspection.setdefault('structure',{})[entry['reader'].metadata['sheet']]=dict(entry['reader'].metadata)
                next_sheet=row['sheet_index']+1;done=next_sheet>=len(inspection['sheets'])
                if done:inspection['integrity']='all_table_records_checked'
                has_parts=bool(row['completed_parts'] or rows)
                if done and not has_parts:inspection.update(can_organize=False,note='没有可整理的非空行，原件已归档')
                destination=self._folder(p,'整理结果',row['folder_id']) if done and has_parts else None
                with self.uploads._db() as db:
                    db.execute('UPDATE intake_batch SET sheet_index=?,state=?,inspection=?,result_folder_id=?,'
                               "phase=?,last_activity_at=?,last_activity_kind='sheet_done' WHERE batch_ref=?",
                        (next_sheet,('ready' if has_parts else 'archived') if done else 'processing',encoded(inspection).decode(),destination,
                         'done' if done else 'reading',datetime.now(timezone.utc).isoformat(),ref))
                self._close(ref)
            return self._public(self._get(ref,p),p,cancel_event,deadline)
        except BaseException:
            # Only sealed parts are durable. Retry recreates stream and skips those.
            self._close(ref);raise

    def invoke(self,q,principal,*,cancel_event=None,deadline=None):
        p=require_principal(principal);self.uploads.assets._active_owner(p)
        self.uploads._check(cancel_event,deadline)
        action=q.get('action')
        allowed={'create':{'action','scope','project_id','folder_id','name','idempotency_key'},
                 'attach':{'action','batch_ref','file_ref'},'advance':{'action','batch_ref'},
                 'status':{'action','batch_ref'},'hide':{'action','batch_ref'},'pause':{'action','batch_ref'},
                 'parts':{'action','batch_ref','offset'},'list':{'action','scope','project_id','offset','limit'}}
        if action not in allowed or set(q)-allowed[action]:raise ValueError('invalid_preprocess_request')
        if action=='create':return self._create(q,p,cancel_event,deadline)
        if action=='list':
            scope=q.get('scope','project');offset=q.get('offset',0);limit=q.get('limit',30)
            if scope not in ('personal','project') or scope=='personal' and 'project_id' in q or type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100:
                raise ValueError('invalid_preprocess_request')
            where='tenant=? AND owner=? AND scope=? AND hidden=0'
            params=[p.tenant_id,p.account_id,scope]
            if scope=='project':where+=' AND project_id=?';params.append(q.get('project_id'))
            with self.uploads._db() as db:
                total=db.execute('SELECT count(*) FROM intake_batch WHERE '+where,params).fetchone()[0]
                rows=db.execute('SELECT batch_ref FROM intake_batch WHERE '+where+' ORDER BY rowid DESC LIMIT ? OFFSET ?',
                    [*params,limit,offset]).fetchall()
            items=[]
            for r in rows:
                try:items.append(self._public(self._get(r[0],p),p,cancel_event,deadline))
                except CatalogError as exc:
                    if exc.status_code!=404:raise
            return {'items':items,'total':total,'next_offset':offset+len(rows) if offset+len(rows)<total else None}
        row=self._get(q.get('batch_ref'),p)
        if action=='hide':
            with self.uploads._db() as db:
                active=db.execute('SELECT advance_lease FROM intake_batch WHERE batch_ref=? AND tenant=? AND owner=?',
                    (row['batch_ref'],p.tenant_id,p.account_id)).fetchone()
                if active['advance_lease']:raise ValueError('preprocess_advance_in_progress')
                db.execute('UPDATE intake_batch SET hidden=1 WHERE batch_ref=? AND tenant=? AND owner=?',
                    (row['batch_ref'],p.tenant_id,p.account_id))
            return {'batch_ref':row['batch_ref'],'hidden':True}
        if action=='attach':return self._attach(row,q,p,cancel_event,deadline)
        if action=='advance':
            self._acquire_advance(row,p)
            try:
                result=self._advance(row,p,cancel_event,deadline)
            finally:
                self._release_advance(row['batch_ref'])
            return result
        if action=='pause':
            self._close(row['batch_ref'])
            self._stamp(row['batch_ref'],'paused')
        if action=='parts':
            self._source(row,p,cancel_event,deadline);offset=q.get('offset',0)
            if type(offset) is not int or offset<0:raise ValueError('invalid_preprocess_request')
            with self.uploads._db() as db:
                rows=db.execute('SELECT * FROM intake_part WHERE batch_ref=? ORDER BY part_index LIMIT 50 OFFSET ?',
                                (row['batch_ref'],offset)).fetchall()
            return {'items':[dict(r) for r in rows],'total':row['completed_parts'],'next_offset':offset+len(rows)}
        return self._public(row,p,cancel_event,deadline)


class ManagedRowsStream:
    """A registered gzip part, bounded independently of its compressed size."""
    def __init__(self, stream, managed, options):
        from openpyxl.utils.cell import range_boundaries
        self.options=options;self.deadline=time.monotonic()+30;self.managed=managed
        self.handle=gzip.GzipFile(fileobj=stream,mode='rb');self.used=0
        first=self._line()
        if not first or first.get('format') not in ('dshrows/1','dshrows/2'):raise ValueError('invalid_rows_file')
        self.compact_csv = first['format'] == 'dshrows/2'
        self.expanded_bytes = self.used
        for key in ('batch_ref','part_index','sheet','start_row','end_row','row_count'):
            if first.get(key)!=managed[key]:raise ValueError('invalid_rows_file')
        source=json.loads(managed['source'])
        if self.compact_csv and (Path(source['name']).suffix.lower() != '.csv'
                                 or first.get('source_version') != source['version']):
            raise ValueError('invalid_rows_file')
        if first.get('source_sha256')!=source['source_sha256'] or first.get('source_ref')!=source['source_ref']:
            raise ValueError('source_changed')
        structure=json.loads(managed['inspection']).get('structure',{}).get(managed['sheet'],{})
        if options.get('sheet') not in (None,managed['sheet']):raise ValueError('sheet_not_found')
        default=f"A{managed['start_row']}:IV{min(managed['end_row'],managed['start_row']+49)}" if options.get('mode')=='preview' else f"A{managed['start_row']}:IV{managed['end_row']}"
        region=options.get('range') or default
        self.left,self.top,self.right,self.bottom=range_boundaries(region)
        if not all(type(v) is int and v>0 for v in (self.left,self.top,self.right,self.bottom)) or self.right>256 or self.bottom-self.top>100000:
            raise ValueError('import_scope_limit')
        self.metadata={**structure,'format':'dshrows','sheet':managed['sheet'],'sheets':[managed['sheet']],
            'range':region,'total_rows':managed['end_row'],'total_columns':structure.get('total_columns'),
            'metadata_complete':bool(structure.get('metadata_complete')),'full_scan_performed':False,
            'original_format':Path(source['name']).suffix.lower().lstrip('.'),'original_source':source['source_ref'],'original_source_sha256':source['source_sha256'],
            'part_index':managed['part_index'],'start_row':managed['start_row'],'end_row':managed['end_row']}

    def _line(self):
        self.options.get('cancel_check',lambda:False)()
        if time.monotonic()>self.deadline:raise ValueError('tabular_scan_timeout')
        raw=self.handle.readline(PART_BYTES+1);self.used+=len(raw)
        self.line_bytes = len(raw)
        if len(raw)>PART_BYTES or self.used>PART_BYTES:raise ValueError('rows_decoded_limit')
        if not raw:return None
        try:value=json.loads(raw)
        except (ValueError,UnicodeError):raise ValueError('invalid_rows_file') from None
        if not isinstance(value,dict):raise ValueError('invalid_rows_file')
        return value

    def _records(self):
        last=0;count=0
        while (item:=self._line()) is not None:
            rn=item.get('row')
            if type(rn) is not int or rn<=last:raise ValueError('invalid_rows_file')
            if rn<self.managed['start_row'] or rn>self.managed['end_row']:raise ValueError('invalid_rows_file')
            last=rn;count+=1
            if self.compact_csv:
                values = item.get('values')
                if (set(item) != {'row', 'values'} or not isinstance(values,list)
                        or len(values)>16384 or not any(values) or any(not isinstance(v,str) for v in values)
                        or sum(map(len,values)) + len(values) - 1 > MAX_FIELD_CHARS):
                    raise ValueError('invalid_rows_file')
                self.expanded_bytes += _csv_row_budget(rn, values, self.line_bytes)
                if self.expanded_bytes > PART_BYTES:
                    raise ValueError('rows_decoded_limit')
            else:
                values=item.get('cells')
                if not isinstance(values,list):raise ValueError('invalid_rows_file')
            yield rn,values
        if count!=self.managed['row_count']:raise ValueError('invalid_rows_file')
        self.metadata.update(full_scan_performed=True,selection_complete=True)

    def csv_rows(self):
        """Yield row number, absolute first column, and original CSV fields."""
        from openpyxl.utils.cell import coordinate_to_tuple
        headers={}
        for cell in self.options.get('header_cells',[]):
            row,col=coordinate_to_tuple(cell['cell'])
            headers.setdefault(row,{})[col]=cell['value']
        for row,values in headers.items():
            first=min(values)
            yield [row,first,[values.get(col,'') for col in range(first,max(values)+1)]]
        for row,values in self._records():
            if self.top<=row<=self.bottom:
                fields=values[self.left-1:self.right]
                if any(fields):
                    yield [row,self.left,fields]

    def cells(self):
        from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter
        yield from self.options.get('header_cells',[])
        for rn,values in self._records():
            if self.compact_csv:
                if self.top<=rn<=self.bottom:
                    for col in range(self.left,min(self.right,len(values))+1):
                        if value:=values[col-1]:
                            yield _csv_cell(f'{get_column_letter(col)}{rn}',value)
            else:
                for cell in values:
                    cr,cc=coordinate_to_tuple(cell['cell'])
                    if cr!=rn:raise ValueError('invalid_rows_file')
                    if self.top<=rn<=self.bottom and self.left<=cc<=self.right:yield cell

    def close(self):self.handle.close()
