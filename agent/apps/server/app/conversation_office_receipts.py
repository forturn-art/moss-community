"""Authorized office history and actual file-update outcomes."""
import json
import re
from .conversation_receipts import receipt_text, pending_office_updates


class OfficeHistory:
    """One account/conversation's receipts; file IDs never confer authority."""
    def __init__(self, journal, conversation_id, account, store, *, legacy_store=None):
        self.journal, self.cid, self.account = journal, conversation_id, account
        self.store, self.legacy = store, legacy_store
        self.files, self.updates, self.inputs, self.continuations = [], [], [], []
        self.loaded = set()
        self._file_rows, self._update_rows = {}, {}
        self.unavailable = False
        self._visible_names = {}

    def _pages(self, kind, fid=None):
        cursor = 0
        while True:
            page = self.journal.receipt_page(self.cid, self.account, kind, file_id=fid, cursor=cursor)
            yield from page
            if fid is None or len(page) < 50: break
            cursor += len(page)

    def _visible(self, item, cache, *, pending_creation=False):
        fid = item.get('file_id') or item.get('parent_file_id')
        if not fid:
            # Only caller-scoped journal updates can use this exception. No
            # file exists, and this receipt cannot be used to authorize one.
            return bool(pending_creation and item.get('state') == 'failed'
                        and item.get('name') and item.get('format') in ('docx', 'xlsx'))
        if fid not in cache:
            try: cache[fid] = self.store.get(fid)
            except (ValueError, PermissionError, OSError, RuntimeError):
                # Historical hints are optional; actual file consumption still
                # uses OfficeSession's current authorization and failure result.
                self.unavailable = True
                cache[fid] = None
        record = cache[fid]
        if not (record and record.get('tenant') == self.account.get('tenant_id')
                and (record.get('owner_account_id') == self.account.get('account_id') or record.get('shared'))):
            return False
        item['name'] = record['name']
        return True

    def _read(self, fid=None):
        for kind, target in (('files', self._file_rows), ('office_updates', self._update_rows)):
            for row in self._pages(kind, fid):
                value = dict(row['value'])
                if kind == 'files': value['file_id'] = value.pop('id', None)
                target[('receipt', row['run_id'], row['ordinal'])] = {**row, 'value': value}
        if self.legacy and hasattr(self.legacy, 'receipt_files'):
            cursor = 0
            while True:
                page = self.legacy.receipt_files(self.cid, self.account, file_id=fid, cursor=cursor)
                for item in page:
                    if item.get('id'):
                        value = {k:v for k,v in item.items() if k != 'id'}
                        value['file_id'] = item['id']
                        self._file_rows[('legacy', item['id'])] = {'started':0.0, 'ordinal':0, 'value':value}
                if fid is None or len(page) < 50: break
                cursor += len(page)
        if fid is not None:
            cursor = 0
            while True:
                page = self.journal.office_receipt_events(self.cid, self.account, fid, cursor=cursor)
                for index, old in enumerate(page):
                    artifacts = [dict(r['value'], id=r['value']['file_id']) for r in self._file_rows.values()]
                    for update in office_updates([old['event']], self.store, artifacts, self.account):
                        key = ('event', fid, cursor + index)
                        self._update_rows[key] = {'started':old['started'], 'ordinal':cursor+index, 'value':update}
                if len(page) < 100: break
                cursor += len(page)

    def _refresh(self, requested=None):
        ordered = lambda rows: sorted(rows.values(), key=lambda r:(r['started'], r.get('ordinal',0)))
        if requested is not None:
            parents = frozenset(requested)
            # An exact parent lookup also returns its successful new artifact.
            # Reauthorize that artifact; a relationship never grants access.
            requested = set(parents)
            for row in (*self._file_rows.values(), *self._update_rows.values()):
                item = row['value']
                if (item.get('parent_file_id') or item.get('parent_id')) in parents and item.get('file_id'):
                    requested.add(item['file_id'])
        cache = {}
        def visible(item, pending_creation=False):
            fid = item.get('file_id') or item.get('parent_file_id')
            if requested is not None and fid and fid not in requested:
                if fid not in self._visible_names: return False
                item['name'] = self._visible_names[fid]
                return True
            valid = self._visible(item, cache, pending_creation=pending_creation)
            if fid:
                if valid: self._visible_names[fid] = item['name']
                else: self._visible_names.pop(fid, None)
            return valid
        files = {}
        for row in ordered(self._file_rows):
            item = dict(row['value'])
            if visible(item): files[item['file_id']] = item
        self.files[:] = files.values()
        self.updates[:] = [item for row in ordered(self._update_rows)
                          if visible(item := dict(row['value']), pending_creation=True)]

    def load(self, message):
        if not self.journal or not self.cid: return
        self.inputs[:] = self.journal.input_files(self.cid, self.account)
        self._read()
        targets = set(re.findall(r'\b[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\b', message))
        continuations = {(r['run_id'], r['ordinal']):r for r in self._pages('tool_continuations')}
        for fid in targets:
            self._read(fid)
            self.inputs.extend(self.journal.input_files(self.cid, self.account, file_id=fid))
            continuations.update({(r['run_id'],r['ordinal']):r for r in self._pages('tool_continuations', fid)})
        self.loaded.update(targets)
        self.continuations[:] = [r['value'] for r in sorted(continuations.values(), key=lambda r:(r['started'],r['ordinal']))][-8:]
        self._refresh()

    def ensure_files(self, file_ids, account, source_info):
        self.account = account
        if not self.journal or not self.cid: return
        requested = {fid for fid in file_ids if isinstance(fid, str) and fid}
        if not requested: return
        for fid in requested:
            if fid in self.loaded: continue
            try: source_info(fid)
            except (ValueError, OSError): continue
            self._read(fid)
            self.loaded.add(fid)
        # Reauthorize actual references, including cached ones, not unrelated
        # history before every calculation/search/question tool call.
        self._refresh(requested)


def office_protocol_reply(result, office, gaps):
    """A protocol failure can report actual files, never replay encoded calls."""
    if (getattr(result, 'error', '') != 'model_tool_protocol_invalid'
            or getattr(result, 'status', '') != 'partial' or not office.artifacts):
        return result.output
    replaced = {a.get('parent_id') for a in office.artifacts}
    latest = [a for a in office.artifacts if a['id'] not in replaced]
    names = list(dict.fromkeys(a['name'] for a in latest))
    lines = ['本轮回复格式异常，未执行其中的工具指令。已实际生成并保留以下文件，整项交付尚未完成：', '']
    lines.extend('- 文件：' + receipt_text(name) for name in names)
    lines.extend(['', '仍需核对：'])
    lines.extend('- 核对项：' + receipt_text(gap) for gap in dict.fromkeys(gaps or ['成品内容与原要求尚未完成最终核对']))
    return '\n'.join(lines)


def office_updates(events, store, artifacts, account):
    """Actual write outcomes, including calls blocked before OfficeSession ran."""
    completed = {a['id']: a for a in artifacts}
    updates = []
    for event in events:
        if event.get('name') not in ('create_office', 'edit_office') or event.get('state') == 'running':
            continue
        args = event.get('args') or {}
        parent = args.get('parent_file_id') or args.get('file_id')
        source = store.get(parent) if parent else None
        if parent and (not source or source.get('tenant') != account.get('tenant_id') or
                       not (source.get('owner_account_id') == account.get('account_id') or source.get('shared'))):
            continue
        fmt = args.get('format') or (source['name'].rsplit('.', 1)[-1] if source else '')
        title = args.get('title')
        name = str(title) + '.' + fmt if title and fmt in ('docx', 'xlsx') else (source or {}).get('name', '')
        if fmt not in ('docx', 'xlsx') or not name or len(name) > 110 or any(c in name for c in '/\\\x00'):
            continue
        update = {'name': name, 'format': fmt, 'parent_file_id': parent,
                  'change': str(args.get('purpose') or '')[:300], 'state': 'failed'}
        try:
            result = json.loads(event.get('full') or '{}')
        except (ValueError, TypeError):
            result = {}
        artifact = completed.get((result.get('artifact') or {}).get('id')) if isinstance(result, dict) else None
        if event.get('state') == 'done' and artifact:
            update.update(state='done', file_id=artifact['id'], content_hash=artifact['content_hash'], name=artifact['name'])
        updates.append(update)
    return updates




def check_office_versions(result, prior_updates, events, prior_files, office):
    """Do not turn an old artifact into proof that a blocked update succeeded.

    Only current writes or explicit use of the affected artifact activates the
    guard. A meeting or another unrelated topic keeps its normal response.
    """
    current = office_updates(events, office.store, office.artifacts, office.account)
    pending = pending_office_updates(prior_updates + current, limit=None)
    used = {e.get('args', {}).get('file_id') for e in events
            if e.get('state') == 'done' and e.get('name') in ('read_office', 'search_file', 'analyze_sheet', 'review_office')}
    # Exact authorized file identities are also evidence of use in the reply.
    # The wording of a completion claim cannot override actual write outcomes.
    used.update(f['file_id'] for f in prior_files if f['file_id'] in (result.output or ''))
    available = {f['file_id']: f for f in prior_files}
    available.update({a['id']: {**a, 'file_id': a['id']} for a in office.artifacts})
    latest = {f['name']: f for f in available.values()}
    names = {name: {fid for fid, f in available.items() if f['name'] == name} for name in latest}
    current_failures = {(('file', u['parent_file_id']) if u.get('parent_file_id') else ('name', u['name'])) for u in current if u['state'] == 'failed'}
    affected = [u for u in pending
                if (('file', u['parent_file_id']) if u.get('parent_file_id') else ('name', u['name'])) in current_failures
                or u.get('parent_file_id') in used
                or (not u.get('parent_file_id') and latest.get(u['name'], {}).get('file_id') in used)]
    office.pending_updates = affected
    # Reading an older file for comparison/summary is legitimate. Intercept a
    # claimed completion/latest-version report, not every use of old material.
    parts = re.split(r'([，,；;。！？!?\n])', result.output or '')
    false_parts = set()
    sentences = list(re.finditer(r'[^。！？!?\n；;]+', result.output or ''))
    offset = 0
    for index in range(0, len(parts), 2):
        clause = parts[index]
        sentence = next((m.group() for m in sentences if m.start() <= offset < m.end()), clause)
        offset += len(clause) + (len(parts[index + 1]) if index + 1 < len(parts) else 0)
        sentence_ids = {fid for fid in available if fid in sentence}
        clause_ids = {fid for fid in available if fid in clause}
        if re.search(r'尚未|还未|并未|未完成|未更新|没有|还没|不能', clause):
            continue
        if not re.search(r'已(?:经)?[^。！？\n]{0,18}(?:更新|落实|同步|完成)|(?:均|都|两份|全部)[^。！？\n]{0,12}(?:完成|更新|落实)|最新(?:版|成果|文件)', clause):
            continue
        all_files = re.search(r'(?:两份|全部|所有)(?:文件|文档|成果)|Word和Excel|Word与Excel', clause)
        generic_revision = re.fullmatch(r'\s*已(?:经)?[^，,；;。！？!?\n]{0,18}(?:更新|落实|同步|完成)(?:了)?\s*', clause)
        for update in affected:
            label = 'Word' if update['format'] == 'docx' else 'Excel'
            targets = {update['parent_file_id']} if update.get('parent_file_id') else names.get(update['name'], set())
            scoped = not sentence_ids or sentence_ids <= targets
            referenced = (all_files or bool(clause_ids & targets)
                          or (scoped and ((update['name'] in clause and names.get(update['name'], set()) <= targets)
                                          or (label in clause and used <= targets)
                                          or (generic_revision and used <= targets))))
            if referenced:
                false_parts.add(index)
    if affected and result.ok and result.status not in ('cancelled', 'needs_input'):
        lines = ['成果核对：']
        for artifact in available.values():
            if not any((u.get('parent_file_id') == artifact['file_id']) if u.get('parent_file_id')
                       else u['name'] == artifact['name'] for u in affected):
                identity = '（' + receipt_text(artifact['file_id']) + '）' if len(names.get(artifact['name'], ())) > 1 else ''
                lines.append('- 已保留：' + receipt_text(artifact['name']) + identity + '。')
        for update in affected:
            label = 'Word' if update['format'] == 'docx' else 'Excel'
            old = available.get(update['parent_file_id']) if update.get('parent_file_id') else latest.get(update['name'])
            identity = '（' + receipt_text(old['file_id']) + '）' if old and len(names.get(update['name'], ())) > 1 else ''
            lines.append('- ' + label + '更新未完成：' + receipt_text(update['name']) + identity + '。'
                         + ('现有文件仍为旧版，不能视为本次修改后的成果。' if old else '没有本次修改后的文件。'))
        # Correct the unsupported claim without erasing unrelated information.
        # "Only remaining gap" is also false when a revision is still missing.
        retained = ''.join(parts[i] + (parts[i + 1] if i + 1 < len(parts) else '')
                           for i in range(0, len(parts), 2)
                           if i not in false_parts and not (false_parts and '唯一缺口' in parts[i]))
        retained = retained.strip('，,；;。！？!?\n ')
        result.output = '\n'.join(lines) + ('\n\n以下为已读取材料的说明，不能作为上述修改已完成的证明：\n' + retained if retained else '')
        result.terminal_complete = False
        result.status = 'partial'
        result.error = 'office_update_pending'
    # Persist the actual sequence: success followed by a failed revision must
    # remain pending when this journal is consumed in the next turn.
    return pending_office_updates(prior_updates) + current
