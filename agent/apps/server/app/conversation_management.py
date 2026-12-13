"""Bounded personal management over the canonical conversation store; no ledger.

Bytes are UTF-8 payload fields, not SQLite allocation or attachments. Immutable
shares/audit and personal-space files survive a conversation purge.
"""
from contextlib import closing
import sqlite3

_PAYLOADS = {
    'conversation': ('name', 'summary', 'model', 'instruction', 'goal', 'professional_profile'),
    'message': ('content', 'meta'),
    'chat_log': ('message', 'intent_raw', 'answer', 'detail', 'reason', 'trajectory', 'reasoning'),
    'goal': ('objective', 'progress', 'next_step', 'blocker'),
    'conversation_feedback': ('comment',),
    'conversation_run': ('output',),
    'conversation_run_event': ('event',),
}
_ACTIVE = ('running', 'queued', 'stopping', 'waiting', 'waiting_for_input')


def _identity(account):
    values = (account.get('tenant_id'), account.get('account_id'))
    if any(not isinstance(v, str) or not v.strip() for v in values):
        raise ValueError('invalid_account')
    return values


def _columns(db):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return {table: {r[1] for r in db.execute('PRAGMA table_info("'+table+'")')}
            for table in (*_PAYLOADS, 'conversation_share', 'conversation_turn', 'composer_prediction') if table in tables}


def _usage(db, account, columns, *, conversation_id=None):
    tenant, owner = _identity(account)
    owned = "SELECT id FROM conversation WHERE tenant=? AND owner_account_id=? AND owner_account_id<>''"
    args = [tenant, owner]
    if conversation_id is not None:
        owned += ' AND id=?'
        args.append(conversation_id)
    # Table/column identifiers come solely from this module's fixed allowlist.
    pieces=[]
    for table, names in _PAYLOADS.items():
        fields=[name for name in names if name in columns.get(table, set())]
        if not fields:
            continue
        length=' + '.join('LENGTH(CAST(COALESCE(t."'+name+'",\'\') AS BLOB))' for name in fields)
        if table=='conversation':
            source='conversation t JOIN owned o ON o.id=t.id';cid='t.id'
        elif table=='conversation_run_event':
            if 'conversation_run' not in columns:continue
            source='conversation_run_event t JOIN runs r ON r.id=t.run_id';cid='r.conversation_id'
        elif table=='conversation_run':
            source='conversation_run t JOIN runs r ON r.id=t.id';cid='r.conversation_id'
        else:
            source='"'+table+'" t JOIN owned o ON o.id=t.conversation_id';cid='t.conversation_id'
        scope=[]
        if table not in ('conversation', 'conversation_run', 'conversation_run_event'):
            if 'tenant' in columns[table]:scope.append('t.tenant=(SELECT tenant FROM conversation WHERE id='+cid+')')
            if 'account_id' in columns[table]:scope.append('t.account_id=(SELECT owner_account_id FROM conversation WHERE id='+cid+')')
        pieces.append('SELECT '+cid+' AS id, COALESCE(SUM('+length+'),0) AS size_bytes FROM '+source+(' WHERE '+' AND '.join(scope) if scope else '')+' GROUP BY '+cid)
    runs=('SELECT r.id,r.conversation_id FROM conversation_run r JOIN owned o ON o.id=r.conversation_id '
          'WHERE r.tenant=? AND r.account_id=?') if 'conversation_run' in columns else "SELECT '' AS id,'' AS conversation_id WHERE 0"
    if 'conversation_run' in columns:
        args.extend((tenant, owner))
    sql='WITH owned AS ('+owned+'), runs AS ('+runs+'), payload AS ('+' UNION ALL '.join(pieces)+') SELECT id,SUM(size_bytes) AS size_bytes FROM payload GROUP BY id'
    return {row['id']:int(row['size_bytes']) for row in db.execute(sql,args)}


def management_page(store, account, *, category='all', query='', cursor='', limit=20):
    tenant,owner=_identity(account)
    if category not in ('all','recent','archived'):raise ValueError('invalid_category')
    if type(limit) is not int or not 1<=limit<=100:raise ValueError('invalid_limit')
    if not isinstance(query,str) or len(query)>200 or not isinstance(cursor,str) or len(cursor)>4096:
        raise ValueError('invalid_query')
    after=store._page_cursor_decode(cursor) if cursor else None
    with closing(sqlite3.connect(store.db_path)) as db:
        db.row_factory=sqlite3.Row
        db.execute('BEGIN')
        sizes=_usage(db,account,_columns(db))
        where=["tenant=?", "owner_account_id=?", "owner_account_id<>''"]
        args=[tenant,owner]
        if category!='all':where.append('archived=?');args.append(int(category=='archived'))
        if query.strip():where.append('instr(lower(name),lower(?))>0');args.append(query.strip())
        filtered=db.execute('SELECT COUNT(*) FROM conversation WHERE '+' AND '.join(where),args).fetchone()[0]
        if after:
            where.append('(updated_at<? OR (updated_at=? AND id<?))');args.extend([after[0],after[0],after[1]])
        rows=db.execute('SELECT id,name,status,archived,updated_at FROM conversation WHERE '+' AND '.join(where)+' ORDER BY updated_at DESC,id DESC LIMIT ?',(*args,limit+1)).fetchall()
        visible=rows[:limit];items=[]
        counts = {}
        if visible:
            ids = [row['id'] for row in visible]
            slots = ','.join('?' for _ in ids)
            counts = dict(db.execute(
                f'SELECT conversation_id, COUNT(*) FROM message WHERE conversation_id IN ({slots}) GROUP BY conversation_id',
                ids))
        for row in visible:
            item=dict(row);item['archived']=bool(item['archived']);item['size_bytes']=sizes.get(item['id'],0)
            item['message_count']=counts.get(item['id'], 0)
            items.append(item)
        more=len(rows)>limit
        return {'items':items,'has_more':more,'next_cursor':store._page_cursor_encode(visible[-1]['updated_at'],visible[-1]['id']) if more else None,
                'filtered_count':int(filtered),'summary':{'count':len(sizes),'size_bytes':sum(sizes.values())},'usage_basis':'record_payload_utf8_v1'}


def purge_owned_conversation(store, account, cid):
    from .conversation_runs import ConversationBusy, RunJournal
    tenant,owner=_identity(account)
    journal=RunJournal(store.db_path)
    with journal.mutation_guard(cid), closing(sqlite3.connect(store.db_path)) as db:
        db.row_factory=sqlite3.Row
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT tenant,owner_account_id,status FROM conversation WHERE id=?',(cid,)).fetchone()
        if not row or row['tenant']!=tenant or not row['owner_account_id'] or row['owner_account_id']!=owner:
            raise ValueError('conversation_not_found')
        columns=_columns(db)
        if 'conversation_run' in columns:
            runs=db.execute('SELECT id,status FROM conversation_run WHERE conversation_id=? AND tenant=? AND account_id=? AND status IN ('+','.join('?' for _ in _ACTIVE)+')',(cid,tenant,owner,*_ACTIVE)).fetchall()
            for run in runs:
                # RunJournal projects detached persisted running rows as interrupted.
                # Its mutation guard still protects real turns and their live workers.
                if run['status']!='running' or (journal.get(run['id'],account) or {}).get('status')!='interrupted':
                    raise ConversationBusy(cid)
        if 'state' in columns.get('conversation_share',set()) and db.execute("SELECT 1 FROM conversation_share WHERE conversation_id=? AND tenant_id=? AND sender_id=? AND state='pending' LIMIT 1",(cid,tenant,owner)).fetchone():
            raise ValueError('conversation_share_pending')
        released=_usage(db, account, columns, conversation_id=cid).get(cid, 0)
        if 'conversation_run_event' in columns:
            db.execute('DELETE FROM conversation_run_event WHERE run_id IN (SELECT id FROM conversation_run WHERE conversation_id=? AND tenant=? AND account_id=?)',(cid,tenant,owner))
        if 'conversation_run' in columns:
            db.execute('DELETE FROM conversation_run WHERE conversation_id=? AND tenant=? AND account_id=?',(cid,tenant,owner))
        if 'composer_prediction' in columns:
            db.execute('DELETE FROM composer_prediction WHERE conversation=? AND tenant=? AND account=?',(cid,tenant,owner))
        for table in ('message','chat_log','goal','conversation_feedback'):
            if table in columns:
                where=['conversation_id=?'];args=[cid]
                if 'tenant' in columns[table]:where.append('tenant=?');args.append(tenant)
                if 'account_id' in columns[table]:where.append('account_id=?');args.append(owner)
                db.execute('DELETE FROM "'+table+'" WHERE '+' AND '.join(where),args)
        db.execute('DELETE FROM conversation WHERE id=? AND tenant=? AND owner_account_id=?',(cid,tenant,owner))
        db.commit()
        return {'ok':True,'released_bytes':released,'usage_basis':'record_payload_utf8_v1','files_preserved':True,'shared_snapshots_preserved':True}
