"""Lifecycle for new office artifacts; existing files are permanent by default.

Own connections serialize save/restore/access/cleanup with BEGIN IMMEDIATE.
Cleanup never infers temporariness from names or source labels.
"""
from contextlib import contextmanager, closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3


def utc(value=None):
    value = value or datetime.now(timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def intake_deadline(life):
    if not life or life.get('policy')!='excel-intake' or life.get('lifecycle')=='saved':return None
    try:
        value=datetime.fromisoformat(life.get('expires_at') or '')
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    except (ValueError,TypeError):return None


def intake_expired(life, now=None):
    if not life or life.get('policy')!='excel-intake' or life.get('lifecycle')=='saved':return False
    end=intake_deadline(life)
    return end is None or end <= (now or datetime.now(timezone.utc))


def intake_reserved_bytes(db_path, tenant, owner):
    """Actual new-intake original bytes stay charged until deletion succeeds."""
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri()+'?mode=ro',uri=True)) as db:
        columns={r[1] for r in db.execute('PRAGMA table_info(file_lifecycle)')}
        if 'policy' not in columns:return 0
        return int(db.execute("SELECT COALESCE(SUM(f.size_bytes),0) FROM file f JOIN file_lifecycle l ON l.file_id=f.id WHERE f.tenant=? AND f.owner_account_id=? AND l.policy='excel-intake' AND l.lifecycle!='saved'",(tenant,owner)).fetchone()[0])


class FileLifecycle:
    @contextmanager
    def _lifecycle_db(self):
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _init_lifecycle(self):
        with self._lifecycle_db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS file_lifecycle (
                file_id TEXT PRIMARY KEY, lifecycle TEXT NOT NULL DEFAULT 'temporary',
                artifact_id TEXT NOT NULL, conversation_id TEXT NOT NULL, version INTEGER NOT NULL,
                parent_id TEXT, trashed_at TEXT, used_at TEXT NOT NULL,
                lease_until TEXT, protected INTEGER NOT NULL DEFAULT 0)''')
            db.execute('CREATE INDEX IF NOT EXISTS file_lifecycle_group ON file_lifecycle(artifact_id,lifecycle,version)')
            columns={r[1] for r in db.execute('PRAGMA table_info(file_lifecycle)')}
            for name in ('policy','expires_at'):
                if name not in columns:db.execute('ALTER TABLE file_lifecycle ADD COLUMN '+name+' TEXT')

    @contextmanager
    def _lifecycle_read_db(self):
        """Open a read-only connection and keep one SQLite snapshot for the read."""
        database_uri = Path(self.db_path).resolve().as_uri() + '?mode=ro'
        db = sqlite3.connect(database_uri, timeout=30, uri=True)
        db.row_factory = sqlite3.Row
        try:
            db.execute('BEGIN')
            yield db
        finally:
            if db.in_transaction:
                db.rollback()
            db.close()

    def _lifecycle_in_snapshot(self, db, fid, now):
        row = db.execute('SELECT * FROM file_lifecycle WHERE file_id=?', (fid,)).fetchone()
        life = dict(row) if row else {'lifecycle': 'saved', 'version': 1, 'artifact_id': fid}
        if intake_expired(life, now):
            life['lifecycle'] = 'expired'
        return life

    def _file_status_in_snapshot(self, db, fid, now):
        row = db.execute('SELECT * FROM file WHERE id=?', (fid,)).fetchone()
        if row is None:
            return None
        return {**self._row(row), **self._lifecycle_in_snapshot(db, fid, now)}

    def lifecycle(self, fid):
        now = datetime.now(timezone.utc)
        with self._lifecycle_read_db() as db:
            return self._lifecycle_in_snapshot(db, fid, now)

    def file_status(self, fid):
        now = datetime.now(timezone.utc)
        with self._lifecycle_read_db() as db:
            return self._file_status_in_snapshot(db, fid, now)

    def mark_temporary(self, fid, conversation_id, parent_id=None):
        with self._lifecycle_db() as db:
            record = db.execute('SELECT * FROM file WHERE id=?', (fid,)).fetchone()
            if not record:
                raise ValueError('file_not_found')
            parent = db.execute('SELECT * FROM file WHERE id=? AND tenant=? AND owner_account_id=?',
                                (parent_id, record['tenant'], record['owner_account_id'])).fetchone()
            prior = db.execute('SELECT * FROM file_lifecycle WHERE file_id=?', (parent_id,)).fetchone() if parent else None
            group = prior['artifact_id'] if prior else fid
            version = db.execute('SELECT COALESCE(MAX(version),0)+1 FROM file_lifecycle WHERE artifact_id=?', (group,)).fetchone()[0]
            db.execute('INSERT INTO file_lifecycle (file_id,artifact_id,conversation_id,version,parent_id,used_at) VALUES (?,?,?,?,?,?)',
                       (fid, group, conversation_id or "", version, parent_id if parent else None, utc()))
        return self.file_status(fid)

    def mark_intake_temporary(self, fid, days):
        if type(days) is not int or not 1<=days<=3650:raise ValueError('configuration_required')
        with self._lifecycle_db() as db:
            record=db.execute('SELECT * FROM file WHERE id=?',(fid,)).fetchone()
            if not record:raise ValueError('file_not_found')
            if db.execute('SELECT 1 FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone():raise ValueError('file_already_managed')
            created=datetime.fromisoformat(record['created_at'])
            if created.tzinfo is None:created=created.replace(tzinfo=timezone.utc)
            db.execute('INSERT INTO file_lifecycle(file_id,artifact_id,conversation_id,version,used_at,policy,expires_at) VALUES(?,?,?,?,?,?,?)',
                       (fid,fid,'',1,utc(),'excel-intake',utc(created+timedelta(days=days))))
        return self.file_status(fid)

    def publish_excel_temporary(self, fid, days, expected_version, expires_at):
        """Set the fixed Excel-intake lifetime at successful publication time."""
        if (type(days) is not int or not 1<=days<=3650
                or type(expected_version) is not int or expected_version<1
                or not isinstance(expires_at,str)):
            raise ValueError('configuration_required')
        try:
            expiry=datetime.fromisoformat(expires_at)
            if expiry.tzinfo is None:expiry=expiry.replace(tzinfo=timezone.utc)
        except (TypeError,ValueError):
            raise ValueError('configuration_required') from None
        now=datetime.now(timezone.utc)
        if expiry<=now or expiry>now+timedelta(days=days+1):
            raise ValueError('configuration_required')
        with self._lifecycle_db() as db:
            file=db.execute('SELECT * FROM file WHERE id=?',(fid,)).fetchone()
            if file is None or file['size']=='…' or type(file['size_bytes']) is not int or file['size_bytes']<0:
                raise ValueError('file_not_available')
            life=db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
            if life is None:
                if expected_version!=1:
                    raise ValueError('file_version_changed')
                db.execute('''INSERT INTO file_lifecycle(file_id,lifecycle,artifact_id,conversation_id,
                    version,used_at,policy,expires_at) VALUES(?,'temporary',?,'',?,?,?,?)''',
                    (fid,fid,expected_version,utc(now),'excel-intake',expiry.astimezone(timezone.utc).isoformat()))
            else:
                current=dict(life)
                if life['version']!=expected_version:
                    raise ValueError('file_version_changed')
                if (life['lifecycle']=='temporary' and life['policy']=='excel-intake'
                        and life['expires_at']==expiry.astimezone(timezone.utc).isoformat()):
                    return self.file_status(fid)
                if (life['lifecycle']!='temporary' or life['policy'] not in (None,'')
                        or intake_expired(current,now)):
                    raise ValueError('file_not_available')
                db.execute('''UPDATE file_lifecycle SET lifecycle='temporary',policy='excel-intake',
                    expires_at=?,lease_until=NULL,trashed_at=NULL,used_at=? WHERE file_id=?''',
                    (expiry.astimezone(timezone.utc).isoformat(),utc(now),fid))
        return self.file_status(fid)

    def set_published_lifecycle(self, fid, expected_version, lifecycle, *, expires_at=None):
        """CAS a published upload lifecycle without exposing raw metadata mutation."""
        if (type(expected_version) is not int or expected_version<1
                or lifecycle not in ('saved','temporary')):
            raise ValueError('file_version_changed')
        now=datetime.now(timezone.utc)
        if lifecycle=='temporary':
            if not isinstance(expires_at,str):raise ValueError('configuration_required')
            try:
                expiry=datetime.fromisoformat(expires_at)
                if expiry.tzinfo is None:expiry=expiry.replace(tzinfo=timezone.utc)
            except (TypeError,ValueError):
                raise ValueError('configuration_required') from None
            if expiry<=now:raise ValueError('file_not_available')
            normalized=expiry.astimezone(timezone.utc).isoformat()
        else:
            normalized=None
        with self._lifecycle_db() as db:
            file=db.execute('SELECT * FROM file WHERE id=?',(fid,)).fetchone()
            if file is None or file['size']=='…' or type(file['size_bytes']) is not int or file['size_bytes']<0:
                raise ValueError('file_not_available')
            life=db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
            if life is None:
                if expected_version!=1 or lifecycle!='saved':
                    raise ValueError('file_version_changed')
                db.execute('''INSERT INTO file_lifecycle(file_id,lifecycle,artifact_id,conversation_id,
                    version,used_at) VALUES(?,'saved',?,'',?,?)''',(fid,fid,expected_version,utc(now)))
                return self.file_status(fid)
            if life['version']!=expected_version:
                raise ValueError('file_version_changed')
            current=dict(life)
            if life['lifecycle']==lifecycle:
                if lifecycle=='saved' and not life['expires_at']:
                    return self.file_status(fid)
                if lifecycle=='temporary' and life['policy']=='excel-intake' and life['expires_at']==normalized:
                    return self.file_status(fid)
            if life['lifecycle'] not in ('temporary','saved') or intake_expired(current,now):
                raise ValueError('file_not_available')
            if lifecycle=='temporary' and life['lifecycle']!='temporary':
                raise ValueError('file_not_available')
            if lifecycle=='temporary':
                db.execute('''UPDATE file_lifecycle SET lifecycle='temporary',policy='excel-intake',
                    expires_at=?,lease_until=NULL,trashed_at=NULL,used_at=? WHERE file_id=?''',
                    (normalized,utc(now),fid))
            else:
                db.execute('''UPDATE file_lifecycle SET lifecycle='saved',policy=NULL,expires_at=NULL,
                    lease_until=NULL,trashed_at=NULL,used_at=? WHERE file_id=?''',(utc(now),fid))
        return self.file_status(fid)

    def save_file(self, fid, *, _before_save=None):
        with self._lifecycle_db() as db:
            record=db.execute('SELECT size FROM file WHERE id=?',(fid,)).fetchone()
            if record and record['size']=='…':return None
            state = db.execute('SELECT * FROM file_lifecycle WHERE file_id=?', (fid,)).fetchone()
            if state and (state['lifecycle'] == 'expired' or intake_expired(dict(state))):
                return None
            if _before_save is not None:_before_save(db)
            db.execute("UPDATE file_lifecycle SET lifecycle='saved',trashed_at=NULL,expires_at=NULL,used_at=? WHERE file_id=?", (utc(),fid))
        return self.file_status(fid)

    def restore_file(self, fid, expected_version=None):
        with self._lifecycle_db() as db:
            state=db.execute('SELECT * FROM file_lifecycle WHERE file_id=?',(fid,)).fetchone()
            if expected_version is not None and (type(expected_version) is not int or not state
                                                  or state['version']!=expected_version):
                raise ValueError('file_version_changed')
            if state and (state['lifecycle']=='expired' or intake_expired(dict(state))):return None
            db.execute("UPDATE file_lifecycle SET lifecycle='temporary',trashed_at=NULL,used_at=?,lease_until=? WHERE file_id=? AND lifecycle='trashed'", (utc(),utc(datetime.now(timezone.utc)+timedelta(minutes=30)),fid))
        return self.file_status(fid)

    def protect_file(self, fid):
        with self._lifecycle_db() as db:
            db.execute('UPDATE file_lifecycle SET protected=1 WHERE file_id=?', (fid,))

    def access_file(self, fid):
        with self._lifecycle_db() as db:
            record=db.execute('SELECT size FROM file WHERE id=?',(fid,)).fetchone()
            if record and record['size']=='…':return False
            row = db.execute('SELECT * FROM file_lifecycle WHERE file_id=?', (fid,)).fetchone()
            if row and (row['lifecycle'] in ('trashed','expired') or intake_expired(dict(row))):
                return False
            now = datetime.now(timezone.utc)
            db.execute('UPDATE file_lifecycle SET used_at=?,lease_until=? WHERE file_id=?',
                       (utc(now),utc(now+timedelta(minutes=30)),fid))
        return True

    def file_versions(self, fid):
        now = datetime.now(timezone.utc)
        with self._lifecycle_read_db() as db:
            file = self._file_status_in_snapshot(db, fid, now)
            if not file:
                return []
            if file.get('policy') == 'office' and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='office_lineage'"
            ).fetchone():
                versions = db.execute('''SELECT member.file_ref, member.artifact_version
                    FROM office_lineage anchor
                    JOIN office_lineage member ON member.artifact_ref=anchor.artifact_ref
                        AND member.tenant=anchor.tenant AND member.owner=anchor.owner
                    JOIN office_operation publication ON publication.id=member.office_ref
                        AND publication.tenant=member.tenant AND publication.owner=member.owner
                    JOIN file f ON f.id=member.file_ref
                        AND f.tenant=member.tenant AND f.owner_account_id=member.owner
                    WHERE anchor.file_ref=? AND anchor.tenant=? AND anchor.owner=?
                        AND publication.state='complete' AND member.artifact_version IS NOT NULL
                    ORDER BY member.artifact_version DESC''',
                    (fid,file['tenant'],file['owner_account_id'])).fetchall()
                if versions:
                    return [
                        {**self._file_status_in_snapshot(db, row['file_ref'], now),
                         'version': row['artifact_version']}
                        for row in versions
                    ]
            ids = db.execute('''SELECT f.id FROM file f JOIN file_lifecycle l ON l.file_id=f.id
                WHERE l.artifact_id=? AND f.tenant=? AND f.owner_account_id=? ORDER BY l.version DESC''',
                (file['artifact_id'],file['tenant'],file['owner_account_id'])).fetchall()
            return [self._file_status_in_snapshot(db, row[0], now) for row in ids] or [file]

    def cleanup_files(self, files_dir, now=None, group_file_id=None):
        now = now or datetime.now(timezone.utc)
        root = Path(files_dir).resolve()
        result = {'trashed':0,'expired':0,'errors':[]}
        with self._lifecycle_db() as db:
            query = "SELECT l.file_id FROM file_lifecycle l JOIN file f ON f.id=l.file_id WHERE l.lifecycle IN ('temporary','trashed')"
            args = ()
            if group_file_id is not None:
                group = db.execute('SELECT f.tenant,f.owner_account_id,l.artifact_id FROM file f JOIN file_lifecycle l ON l.file_id=f.id WHERE f.id=?', (group_file_id,)).fetchone()
                if not group:
                    return result
                query += ' AND f.tenant=? AND f.owner_account_id=? AND l.artifact_id=?'
                args = tuple(group)
            ids = [r[0] for r in db.execute(query + ' ORDER BY l.version DESC', args)]
        for fid in ids:
            try:
                # Each file commits independently: a later disk failure must not
                # roll back metadata for bytes already deleted successfully.
                with self._lifecycle_db() as db:
                    r = db.execute('SELECT f.*,l.* FROM file f JOIN file_lifecycle l ON l.file_id=f.id WHERE f.id=?',(fid,)).fetchone()
                    if not r or r['lifecycle'] not in ('temporary','trashed'):
                        continue
                    from .source_protection import SourceProtection
                    if not SourceProtection(db).view('file',fid,r['tenant'],r['owner_account_id'])['can_delete']:
                        continue
                    # Managed uploads are charged through the platform ledger;
                    # only UploadService's fixed maintenance path may unlink them.
                    if r['source']=='public_service:library_uploads':
                        continue
                    if r['policy']=='excel-intake':
                        end=intake_deadline(dict(r))
                        if end is None:raise OSError('invalid_managed_expiry')
                        if end>now:continue
                        path=root/f"{fid}_{r['name']}"
                        if path.resolve().parent!=root:raise OSError('invalid_managed_path')
                        path.unlink(missing_ok=True)
                        db.execute("UPDATE file_lifecycle SET lifecycle='expired' WHERE file_id=?",(fid,))
                        db.execute("UPDATE file SET size='0 B',size_bytes=0,content_hash=NULL WHERE id=?",(fid,))
                        result['expired']+=1
                        continue
                    if r['protected'] or r['shared'] or r['favorite'] or r['folder_id'] or (r['lease_until'] and r['lease_until']>utc(now)):
                        continue
                    newer = db.execute("""SELECT COUNT(*) FROM file_lifecycle l JOIN file f ON f.id=l.file_id
                        WHERE l.artifact_id=? AND f.tenant=? AND f.owner_account_id=?
                        AND l.lifecycle IN ('temporary','trashed') AND l.version>?""",
                        (r['artifact_id'],r['tenant'],r['owner_account_id'],r['version'])).fetchone()[0]
                    over_limit = newer >= 3
                    if over_limit or (r['lifecycle'] == 'trashed' and r['trashed_at'] and r['trashed_at']<=utc(now-timedelta(days=7))):
                        path = root/f"{fid}_{r['name']}"
                        if path.resolve().parent != root:
                            raise OSError('invalid_managed_path')
                        path.unlink(missing_ok=True)
                        db.execute("UPDATE file_lifecycle SET lifecycle='expired' WHERE file_id=?",(fid,))
                        db.execute("UPDATE file SET size='0 B',size_bytes=0,content_hash=NULL WHERE id=?",(fid,))
                        action = 'expired'
                    elif r['lifecycle'] == 'temporary' and r['used_at']<=utc(now-timedelta(days=15)):
                        db.execute("UPDATE file_lifecycle SET lifecycle='trashed',trashed_at=? WHERE file_id=?",(utc(now),fid))
                        action = 'trashed'
                    else:
                        continue
                result[action] += 1
            except OSError:
                result['errors'].append(fid)
        return result
