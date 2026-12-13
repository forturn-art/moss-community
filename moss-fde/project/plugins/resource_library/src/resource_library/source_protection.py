"""Private catalog deletion policy, not a caller-identity issuer or public API.

The gateway supplies an SDK-verified origin. Every guard/mutation uses the same
caller-owned SQLite write transaction as the protected resource operation.
"""
from uuid import uuid4


class SourceProtection:
    def __init__(self, db):
        self.db = db
        db.execute('''CREATE TABLE IF NOT EXISTS source_protection(
            kind TEXT NOT NULL, object_id TEXT NOT NULL, tenant TEXT NOT NULL,
            owner TEXT NOT NULL, registration_id TEXT NOT NULL,
            installation_scope TEXT NOT NULL, source_label TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY(kind,object_id,tenant,owner))''')

    def _transaction(self):
        if not self.db.in_transaction:
            raise RuntimeError('protection_transaction_required')

    @staticmethod
    def _origin(origin):
        if origin is None:
            return None
        values = tuple(origin.get(k) for k in ('registration_id', 'installation_scope'))
        if any(not isinstance(v, str) or not v or len(v)>256 for v in values):
            raise PermissionError('trusted_source_required')
        return values

    def _owned(self, kind, key, tenant, owner):
        if kind not in ('file','folder'):
            raise ValueError('invalid_protection_kind')
        row = self.db.execute(f'SELECT * FROM {kind} WHERE id=? AND tenant=? AND owner_account_id=?',
                              (key,tenant,owner)).fetchone()
        if row is None:
            raise PermissionError('resource_not_found')
        return row

    def _policy(self, kind, key, tenant, owner):
        return self.db.execute('SELECT * FROM source_protection WHERE kind=? AND object_id=? AND tenant=? AND owner=?',
                               (kind,key,tenant,owner)).fetchone()

    def _tree(self, kind, key, tenant, owner):
        self._owned(kind,key,tenant,owner)
        result=[(kind,key)]
        if kind=='file':
            return result
        pending=[key];seen={key}
        while pending:
            parent=pending.pop()
            for row in self.db.execute('SELECT id FROM folder WHERE parent_id=? AND tenant=? AND owner_account_id=?',
                                       (parent,tenant,owner)):
                if row['id'] in seen:
                    raise ValueError('folder_cycle')
                seen.add(row['id']);pending.append(row['id']);result.append(('folder',row['id']))
            result.extend(('file',r['id']) for r in self.db.execute(
                'SELECT id FROM file WHERE folder_id=? AND tenant=? AND owner_account_id=?', (parent,tenant,owner)))
        return result

    def bind_tree(self, kind, key, tenant, owner, origin):
        self._transaction()
        binding=self._origin(origin)
        if binding is None:
            raise PermissionError('trusted_source_required')
        label=origin.get('label') or binding[0]
        if not isinstance(label,str) or len(label)>256:
            raise ValueError('invalid_source_label')
        objects=self._tree(kind,key,tenant,owner)
        # Preflight before any write. An irreversible operation that won the
        # transaction race cannot be relabelled as newly source-protected.
        has_barriers=self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_access_barrier'").fetchone()
        for k,ident in objects:
            if k=='file' and has_barriers and self.db.execute('''SELECT 1
                FROM file_access_barrier b JOIN file_access_operation o
                ON o.operation_id=b.operation_id WHERE b.file_id=? AND b.tenant=?
                AND b.owner_account_id=? AND o.state IN ('pending','deleted')''',
                (ident,tenant,owner)).fetchone():
                raise ValueError('file_operation_pending')
            policy=self._policy(k,ident,tenant,owner)
            if policy and (policy['registration_id'],policy['installation_scope'])!=binding:
                raise PermissionError('source_origin_conflict')
        savepoint='protection_'+uuid4().hex
        self.db.execute('SAVEPOINT '+savepoint)
        try:
            self.db.executemany('''INSERT OR IGNORE INTO source_protection
                (kind,object_id,tenant,owner,registration_id,installation_scope,source_label)
                VALUES(?,?,?,?,?,?,?)''',[(k,ident,tenant,owner,*binding,label) for k,ident in objects])
            self.db.execute('RELEASE '+savepoint)
        except BaseException:
            self.db.execute('ROLLBACK TO '+savepoint)
            self.db.execute('RELEASE '+savepoint)
            raise

    def inherit(self, kind, key, destination, tenant, owner):
        self._transaction()
        self._owned(kind,key,tenant,owner)
        if destination is None:
            return  # Moving out never removes a persisted source binding.
        self._owned('folder',destination,tenant,owner)
        policy=self._policy('folder',destination,tenant,owner)
        if policy:
            self.bind_tree(kind,key,tenant,owner,{'registration_id':policy['registration_id'],
                'installation_scope':policy['installation_scope'],'label':policy['source_label']})

    def authorize_delete(self, kind, key, tenant, owner, origin=None, *, expected_revision=None):
        self._transaction()
        binding=self._origin(origin)
        for k,ident in self._tree(kind,key,tenant,owner):
            policy=self._policy(k,ident,tenant,owner)
            if not policy:
                if (k,ident)==(kind,key) and expected_revision not in (None,0):
                    raise ValueError('protection_revision_changed')
                continue
            if (k,ident)==(kind,key) and expected_revision is not None and expected_revision!=policy['revision']:
                raise ValueError('protection_revision_changed')
            if binding!=(policy['registration_id'],policy['installation_scope']):
                raise PermissionError('source_delete_required')

    def view(self, kind, key, tenant, owner, origin=None):
        objects=self._tree(kind,key,tenant,owner)
        policy=self._policy(kind,key,tenant,owner)
        binding=self._origin(origin)
        allowed=all(not p or binding==(p['registration_id'],p['installation_scope'])
                    for p in (self._policy(k,ident,tenant,owner) for k,ident in objects))
        return {'delete_control':'source' if policy else 'owner',
                'source_label':policy['source_label'] if policy else None,
                'can_delete':allowed,
                'delete_denied_reason':None if allowed else 'source_delete_required',
                'protection_revision':policy['revision'] if policy else 0}
