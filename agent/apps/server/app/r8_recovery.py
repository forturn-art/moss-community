"""Root transaction proof and cleanup orchestration; no quota ledger or replay."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import sqlite3
from dsh_plugin_runtime.governance_usage import active_plugin


def root_only():
    if active_plugin.get() is not None:raise PermissionError('r8_root_entry_required')


def resource_id(value):
    if not isinstance(value,str) or re.fullmatch(r'snapshot:[0-9a-f]{32}',value) is None:
        raise ValueError('invalid_job_resource')
    return value


class R8Journal:
    """Only original actor/begin proof; no bytes, session token, script or budget."""
    def __init__(self,path):
        root_only();self.path=Path(path)
        if self.path.is_symlink() or self.path.parent.is_symlink():raise ValueError('invalid_r8_journal')
        self.path.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS r8_run(resource TEXT PRIMARY KEY,tenant TEXT NOT NULL,account TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS r8_asset(transaction_ref TEXT PRIMARY KEY,resource TEXT NOT NULL,tenant_id TEXT NOT NULL,account_id TEXT NOT NULL,asset_ref TEXT,begin_key TEXT NOT NULL,settled INTEGER NOT NULL DEFAULT 0)')
        self.path.chmod(0o600)

    @contextmanager
    def db(self):
        root_only()
        if self.path.is_symlink():raise ValueError('invalid_r8_journal')
        db=sqlite3.connect(self.path,timeout=5)
        db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()

    def run(self,resource,tenant,account):
        resource_id(resource)
        with self.db() as db:
            old=db.execute('SELECT tenant,account FROM r8_run WHERE resource=?',(resource,)).fetchone()
            if old is not None and tuple(old)!=(tenant,account):raise PermissionError('r8_transaction_changed')
            db.execute('INSERT OR IGNORE INTO r8_run VALUES(?,?,?)',(resource,tenant,account))

    def prepare(self,resource,index):
        resource_id(resource)
        if type(index) is not int or not 0<=index<16:raise ValueError('invalid_r8_output')
        transaction='r8-'+resource[9:]+'-'+str(index)
        with self.db() as db:
            run=db.execute('SELECT * FROM r8_run WHERE resource=?',(resource,)).fetchone()
            if run is None:raise ValueError('r8_transaction_missing')
            db.execute('INSERT OR IGNORE INTO r8_asset(transaction_ref,resource,tenant_id,account_id,begin_key) VALUES(?,?,?,?,?)',
                       (transaction,resource,run['tenant'],run['account'],transaction))
        return {'transaction_ref':transaction,'begin_key':transaction}

    def begun(self,transaction,asset):
        if not isinstance(asset,str) or re.fullmatch(r'[0-9a-f]{32}',asset) is None:raise ValueError('invalid_asset_ref')
        with self.db() as db:
            row=db.execute('SELECT asset_ref FROM r8_asset WHERE transaction_ref=?',(transaction,)).fetchone()
            if row is None or row['asset_ref'] not in (None,asset):raise ValueError('r8_transaction_changed')
            db.execute('UPDATE r8_asset SET asset_ref=? WHERE transaction_ref=?',(asset,transaction))

    def references(self,resource,*,include_unknown=False):
        with self.db() as db:
            rows=db.execute('SELECT transaction_ref,tenant_id,account_id,asset_ref,begin_key FROM r8_asset WHERE resource=? AND (? OR asset_ref IS NOT NULL) AND settled=0 ORDER BY transaction_ref',
                            (resource,include_unknown)).fetchall()
        return [dict(row) for row in rows]

    def verify(self,reference):
        root_only()
        keys={'transaction_ref','tenant_id','account_id','asset_ref','begin_key'}
        if set(reference)!=keys:return False
        with self.db() as db:
            row=db.execute('SELECT transaction_ref,tenant_id,account_id,asset_ref,begin_key FROM r8_asset WHERE transaction_ref=? AND settled=0',(reference['transaction_ref'],)).fetchone()
        return row is not None and dict(row)==dict(reference)

    def saved(self,transaction):self.settled(transaction,committed=True)

    def settled(self,transaction,*,committed=False):
        with self.db() as db:
            db.execute('UPDATE r8_asset SET settled=? WHERE transaction_ref=?',(1 if committed else 2,transaction))

    def has_unknown(self,resource):
        with self.db() as db:
            return db.execute('SELECT 1 FROM r8_asset WHERE resource=? AND asset_ref IS NULL AND settled=0 LIMIT 1',(resource,)).fetchone() is not None

    def contains(self,resource):
        with self.db() as db:return db.execute('SELECT 1 FROM r8_run WHERE resource=?',(resource,)).fetchone() is not None

    def forget(self,resource):
        with self.db() as db:
            db.execute('DELETE FROM r8_asset WHERE resource=?',(resource,))
            db.execute('DELETE FROM r8_run WHERE resource=?',(resource,))


class R8Recovery:
    def __init__(self,journal,runner,assets,snapshots=None):
        self.journal,self.runner,self.assets,self.snapshots=journal,runner,assets,snapshots
        self._verified=set()

    def verify_external(self,resource):
        root_only();return resource in self._verified

    @staticmethod
    def cleanup_reply(result,reference):
        if (not isinstance(result,dict) or not isinstance(result.get('asset_ref'),str)
                or re.fullmatch(r'[0-9a-f]{32}',result['asset_ref']) is None
                or (reference['asset_ref'] is not None and result['asset_ref']!=reference['asset_ref'])
                or result.get('state') not in ('cancelled','expired') or result.get('budget_released') is not True):
            raise ValueError('r8_asset_cleanup_pending')
        return result

    def cleanup_asset(self,reference):
        root_only()
        result=self.cleanup_reply(self.assets.cleanup(reference),reference)
        if reference['asset_ref'] is None:
            self.journal.begun(reference['transaction_ref'],result['asset_ref'])
        self.journal.settled(reference['transaction_ref'])
        return result

    def run(self,*,limit=20):
        root_only();result=[];cursor=None
        if type(limit) is not int or not 1<=limit<=100:raise ValueError('invalid_recovery_limit')
        while len(result)<limit:
            page=self.snapshots.list(limit=limit-len(result),cursor=cursor)
            for row in page['items']:
                resource=row['resource_id']
                if not self.journal.contains(resource):
                    result.append({'resource_id':resource,'ok':False,'error':'not_r8_transaction'});continue
                if row['journal_state']=='active':
                    try:os.kill(row['pid'],0)
                    except ProcessLookupError:pass
                    except (PermissionError,OSError):
                        result.append({'resource_id':resource,'ok':False,'error':'owner_active'});continue
                    else:
                        result.append({'resource_id':resource,'ok':False,'error':'owner_active'});continue
                try:
                    for reference in self.journal.references(resource,include_unknown=True):
                        self.cleanup_asset(reference)
                    if self.runner.recover_resource(resource) is not True:raise ValueError('r8_guest_cleanup_pending')
                    self._verified.add(resource)
                    recovered=self.snapshots.recover(resource)
                    if recovered.get('ok') is True:self.journal.forget(resource)
                    result.append({'resource_id':resource,**recovered})
                except (ValueError,PermissionError,RuntimeError,OSError):
                    result.append({'resource_id':resource,'ok':False,'error':'r8_recovery_pending'})
                finally:self._verified.discard(resource)
            cursor=page.get('next_cursor')
            if not cursor:break
        return result
