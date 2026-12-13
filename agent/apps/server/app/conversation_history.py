"""Bounded read projection of the existing canonical conversation database.

No history writer, index store, migration or SDK replay is created here. The
caller supplies the existing store and a server-authenticated account.
"""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

_FIELDS = {'query', 'message_id', 'offset', 'conversation_id', 'snapshot_rowid',
           'history_version', 'source_version'}
_PAGE_SIZE = 10


def _allowed(row, account):
    return bool(row and row.get('tenant') == account.get('tenant_id') and
                bool(row.get('owner_account_id')) and
                row.get('owner_account_id') == account.get('account_id'))


def _original(role, meta):
    if role not in ('user', 'assistant'):
        return False
    if not meta or meta == '{}':
        return True
    try:
        value = json.loads(meta)
    except (ValueError, TypeError):
        value = None
    return not (isinstance(value, dict) and value.get('kind') == 'summary')


def _position(text, folded_query):
    folded = text.casefold()
    folded_at = folded.find(folded_query)
    if folded_at < 0 or len(folded) == len(text):
        # Case folding can expand a character, but never removes one.
        return folded_at
    # Case folding may expand characters (ß -> ss). Return a raw character
    # position, rather than using folded offsets to cut original Unicode.
    folded_length = 0
    for index, character in enumerate(text):
        folded_length += len(character.casefold())
        if folded_length > folded_at:
            return index
    return len(text)


def _excerpt(text, folded_query):
    at = _position(text, folded_query) if folded_query else 0
    return text[max(0, at - 100):at + 500]


def _digest(text):
    return 'message-v1:' + hashlib.sha256(text.encode('utf-8')).hexdigest()


def _invalid(args):
    if not isinstance(args, dict) or args.keys() - _FIELDS:
        return True
    for key, maximum in [('query', 1024), ('message_id', 200),
                         ('conversation_id', 200), ('history_version', 128),
                         ('source_version', 128)]:
        if key in args and (not isinstance(args[key], str) or len(args[key]) > maximum):
            return True
    return any(key in args and (type(args[key]) is not int or not 0 <= args[key] < 2**63)
               for key in ('offset', 'snapshot_rowid'))


def _read_snapshot(connection, cid, args):
    offset, mid, query = args.get('offset', 0), args.get('message_id'), args.get('query', '')
    if mid:
        row = connection.execute('SELECT id,role,created_at,meta,content FROM message '
            'WHERE conversation_id=? AND id=? AND dsh_original(role,meta)', (cid, mid)).fetchone()
        if not row:
            return {'ok': False, 'error': 'message_not_found'}, []
        message = dict(row)
        content = message.pop('content')
        if not isinstance(content, str):
            return {'ok': False, 'error': 'history_unavailable'}, []
        # Decode the one authorized body once for its version, character count and slice.
        version = _digest(content)
        if args.get('source_version') and args['source_version'] != version:
            return {'ok': False, 'error': 'history_changed'}, []
        message.update(text=content[offset:offset + 8000], source_version=version)
        selected = [message]
        result = {'ok': True, 'conversation_id': cid, 'total_characters': len(content),
                  'source_version': version,
                  'next_offset': offset + 8000 if offset + 8000 < len(content) else None}
    else:
        maximum = connection.execute('SELECT COALESCE(MAX(rowid),0) FROM message WHERE conversation_id=?', (cid,)).fetchone()[0]
        boundary = min(args.get('snapshot_rowid', maximum), maximum)
        # Canonical message content is append-only; deletion/replacement gets
        # a new ID. Stream headers to bind the page without loading bodies.
        folded_query = query.casefold()
        revision = hashlib.sha256(json.dumps([cid, folded_query, boundary], ensure_ascii=False).encode())
        originals = ' FROM message WHERE conversation_id=? AND rowid<=? AND dsh_original(role,meta)'
        order = ' ORDER BY created_at,rowid'
        headers = connection.execute('SELECT rowid,id,role,created_at,length(CAST(content AS BLOB))' +
                                     originals + order, (cid, boundary))
        page_end = offset + _PAGE_SIZE
        page_rowids = []
        total = 0
        for total, header in enumerate(headers, 1):
            revision.update(json.dumps(tuple(header), ensure_ascii=False).encode())
            if not folded_query and offset < total <= page_end:
                page_rowids.append(header[0])
        version = 'history-v1:' + revision.hexdigest()
        if args.get('history_version') and args['history_version'] != version:
            return {'ok': False, 'error': 'history_changed'}, []
        if folded_query:
            # Count and page the same match stream. Only IDs for this page leave the scan.
            matches = connection.execute('SELECT rowid' + originals + ' AND dsh_contains(content,?)' +
                                         order, (cid, boundary, folded_query))
            total = 0
            for total, (rowid,) in enumerate(matches, 1):
                if offset < total <= page_end:
                    page_rowids.append(rowid)
        selected = []
        if page_rowids:
            slots = ','.join('?' for _ in page_rowids)
            selected = [dict(row) for row in connection.execute('SELECT id,role,created_at,meta,'
                'dsh_excerpt(content,?) AS text,dsh_digest(content) AS source_version '
                f'FROM message WHERE conversation_id=? AND rowid IN ({slots})' + order,
                (folded_query, cid, *page_rowids))]
        result = {'ok': True, 'conversation_id': cid, 'total': total, 'snapshot_rowid': boundary,
                  'history_version': version, 'next_offset': page_end if page_end < total else None}
    return result, selected


def _project(selected, log_store, cid, account):
    runs = {}
    for row in selected:
        if row['role'] != 'assistant':
            continue
        try:
            meta = json.loads(row['meta'] or '{}')
        except (ValueError, TypeError):
            continue
        rid = meta.get('run_id') if isinstance(meta, dict) else None
        if isinstance(rid, str) and 0 < len(rid) <= 128:
            runs[row['id']] = rid
    timing_reader = getattr(log_store, 'timings_for_runs', None)
    timings = timing_reader(cid, account['tenant_id'], list(runs.values())) if callable(timing_reader) and runs else {}
    projected = []
    for row in selected:
        value = {'message_id': row['id'], 'role': row['role'], 'text': row['text'],
                 'source_version': row['source_version']}
        if row.get('created_at'):
            value['created_at'] = row['created_at']
        duration = timings.get(runs.get(row['id']))
        if type(duration) is int and duration >= 0:
            value.update(duration_ms=duration, duration_scope='response_processing')
        projected.append(value)
    return projected


def read_conversation_history(store, account, current_conversation_id, args, *, log_store=None):
    """Return at most ten excerpts or one 8,000-character original slice.

    Offset counts messages in search mode and Unicode characters in location
    mode. snapshot_rowid/history_version pin search pages across later appends;
    source_version pins an individual original message across continuation.
    Unknown-owner legacy rows are denied, including the current conversation.
    """
    if not isinstance(account, dict) or any(not isinstance(account.get(key), str) or
                                          not account[key] for key in ('tenant_id', 'account_id')):
        return {'ok': False, 'error': 'conversation_not_found'}
    if _invalid(args):
        return {'ok': False, 'error': 'invalid_history_request'}
    cid = args.get('conversation_id') or current_conversation_id
    if not isinstance(cid, str) or not cid or not _allowed(store.get(cid), account):
        return {'ok': False, 'error': 'conversation_not_found'}
    mid = args.get('message_id')
    connection = None
    try:
        connection = sqlite3.connect(Path(store.db_path).resolve().as_uri() + '?mode=ro', uri=True)
        connection.row_factory = sqlite3.Row
        for name, count, function in [('dsh_original', 2, _original),
                                      ('dsh_contains', 2, lambda text, needle: needle in text.casefold()),
                                      ('dsh_excerpt', 2, _excerpt),
                                      ('dsh_digest', 1, _digest)]:
            connection.create_function(name, count, function, deterministic=True)
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        canonical = connection.execute('SELECT tenant,owner_account_id FROM conversation WHERE id=?', (cid,)).fetchone()
        if not _allowed(dict(canonical) if canonical else None, account):
            return {'ok': False, 'error': 'conversation_not_found'}
        result, selected = _read_snapshot(connection, cid, args)
        if not result['ok']:
            return result
        # Finish the read snapshot before unrelated timing/audit consumers; a
        # live ownership writer must not wait behind this publication path.
        connection.close()
        connection = None
        # Recheck current ownership after the snapshot read, before publishing.
        if not _allowed(store.get(cid), account):
            return {'ok': False, 'error': 'conversation_not_found'}
        projected = _project(selected, log_store, cid, account)
        if mid:
            result.update(projected[0])
        else:
            result['items'] = projected
        if not _allowed(store.get(cid), account):
            return {'ok': False, 'error': 'conversation_not_found'}
        return result
    except (sqlite3.Error, OSError):
        return {'ok': False, 'error': 'history_unavailable'}
    finally:
        if connection is not None:
            connection.close()

def previous_user_exchange(store, account, cid, current_text):
    """Read the immediately preceding original exchange, bound to this stored turn."""
    if not isinstance(account, dict) or not isinstance(cid, str) or not _allowed(store.get(cid), account):
        return None
    try:
        with closing(sqlite3.connect(Path(store.db_path).resolve().as_uri() + '?mode=ro',
                                     uri=True, timeout=.25)) as connection:
            connection.create_function('dsh_original', 2, _original, deterministic=True)
            rows = connection.execute(
                "SELECT m.role, CASE WHEN length(CAST(m.content AS BLOB))<=4096 THEN m.content END FROM message m "
                "JOIN conversation c ON c.id=m.conversation_id "
                "WHERE c.id=? AND c.tenant=? AND c.owner_account_id=? AND dsh_original(m.role,m.meta) "
                "ORDER BY m.created_at DESC,m.rowid DESC LIMIT 3",
                (cid, account['tenant_id'], account['account_id']),
            ).fetchall()
    except sqlite3.Error:
        return None
    if (tuple(role for role, _ in rows) != ('user', 'assistant', 'user')
            or rows[0][1] != current_text or any(not isinstance(text, str) or len(text) > 1024 or "\0" in text for _, text in rows)
            or not _allowed(store.get(cid), account)):
        return None
    return rows[2][1], rows[1][1]
