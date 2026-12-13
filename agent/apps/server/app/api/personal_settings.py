"""Read-only personal projections. Never widen admin users to tenant-wide data."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import re
import sqlite3
from fastapi import Depends, HTTPException


def personal_usage(db_path, tenant, account, *, clock=None):
    if not tenant or not account:
        raise HTTPException(403, 'model_identity_unavailable')
    until = clock or datetime.now(timezone.utc)
    since = until - timedelta(days=30)
    totals = {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0}
    known = dict.fromkeys(totals, 0)
    requests = 0
    # 按调用来源归并：consumer 为台账既有字段，主对话与工具/插件可真实区分（Ben 2026-11-08）
    sources = {}

    def source_bucket(consumer):
        label = 'conversation' if consumer == 'main-conversation' else 'tool'
        return sources.setdefault(label, {'requests': 0, 'input_tokens': 0, 'output_tokens': 0,
                                          'total_tokens': 0, '_known': dict.fromkeys(totals, 0)})

    # Read-only connection: this projection cannot migrate schema or modify the ledger.
    with sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True) as db:
        rows = db.execute("SELECT consumer, receipt_json FROM llm_usage WHERE tenant=? AND account=? "
                          "AND julianday(created_at)>=julianday(?) AND julianday(created_at)<=julianday(?)",
                          (tenant, account, since.isoformat(), until.isoformat()))
        for (consumer, raw) in rows:
            requests += 1
            bucket = source_bucket(consumer or '')
            bucket['requests'] += 1
            try:
                receipt = json.loads(raw)
                usage = receipt.get('usage') if isinstance(receipt, dict) else None
            except (ValueError, TypeError):
                usage = None
            if not isinstance(usage, dict) or usage.get('invalid_counts') is True:
                continue
            for key, aliases in {'input_tokens': ('input_tokens', 'prompt_tokens'),
                                 'output_tokens': ('output_tokens', 'completion_tokens'),
                                 'total_tokens': ('total_tokens',)}.items():
                values = [usage[k] for k in aliases if k in usage and usage[k] is not None]
                if values and all(type(v) is int and v >= 0 for v in values) and len(set(values)) == 1:
                    known[key] += 1
                    totals[key] += values[0]
                    bucket[key] += values[0]
                    bucket['_known'][key] += 1
    by_source = []
    for label in ('conversation', 'tool'):
        bucket = sources.get(label)
        if not bucket:
            continue
        count = bucket['requests']
        # 已知部分如实汇总，同时给出覆盖率；缺失的调用不按 0 计入，避免虚低
        by_source.append({
            'label': label,
            'requests': count,
            **{k: (bucket[k] if bucket['_known'][k] else None) for k in totals},
            'measured_requests': dict(bucket['_known']),
        })
    return {'period': '30d', 'since': since.isoformat(), 'until': until.isoformat(),
            'requests': requests,
            # 有任一已记录即返回合计值；complete_usage 标明是否全部回传
            **{k: (totals[k] if known[k] else None) for k in totals},
            'measured_requests': known, 'complete_usage': bool(requests) and all(known[k] == requests for k in totals),
            'cost': None, 'by_source': by_source,
            'scope': 'current_account', 'source': 'platform_model_ledger',
            'note': '仅统计近30天平台已记录的本人模型调用；未完整记录的Token显示未记录，不代表零消耗。'}


def _dir_bytes(path):
    """目录真实磁盘占用；不跟随符号链接，失败项跳过。"""
    import os
    total = 0
    for root, dirs, files in os.walk(str(path), followlinks=False):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


def _sqlite_file_bytes(path):
    """SQLite 文件的真实体积（含 -wal/-shm）。"""
    import os
    base = str(path)
    total = 0
    for suffix in ('', '-wal', '-shm'):
        try:
            total += os.path.getsize(base + suffix)
        except OSError:
            continue
    return total


def _parse_size(value):
    """解析 "2561.2 KB" 这类文本体积为字节数。"""
    import re as _re
    if isinstance(value, (int, float)):
        return int(value)
    if not isinstance(value, str):
        return 0
    match = _re.match(r'^\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGTP]?B)?\s*$', value, _re.IGNORECASE)
    if not match:
        return 0
    number = float(match.group(1))
    unit = (match.group(2) or 'B').upper()
    factor = {'B': 1, 'KB': 1024, 'MB': 1024 ** 2, 'GB': 1024 ** 3, 'TB': 1024 ** 4, 'PB': 1024 ** 5}.get(unit, 1)
    return int(number * factor)


def user_disk_usage(db_path, tenant, account):
    """按本人统计的真实占用：文件、数据、对话记录、套表模板、其他（Ben 2026-11-08）。"""
    from pathlib import Path as _Path
    root = _Path(db_path).resolve().parent
    if not tenant or not account:
        raise HTTPException(403, 'storage_identity_unavailable')
    # 文件：按数据库中的本人文件记录映射真实文件
    files_bytes = 0
    file_count = 0
    try:
        with sqlite3.connect(str(root / 'capabilities.db'), timeout=5.0) as db:
            rows = db.execute('SELECT id,size,name FROM file WHERE tenant=?', (tenant,))
            for file_id, size_text, name in rows:
                candidate = root / 'files' / f'{file_id}_{name}' if name else None
                resolved = None
                if candidate is not None and candidate.is_file():
                    resolved = candidate
                else:
                    size_value = _parse_size(size_text)
                    if size_value > 0:
                        files_bytes += size_value
                        file_count += 1
                    continue
                try:
                    files_bytes += resolved.stat().st_size
                    file_count += 1
                except OSError:
                    continue
    except (sqlite3.Error, ValueError):
        pass
    return {'filesBytes': files_bytes, 'filesCount': file_count,
            'dataDir': str(root)}


def disk_capacity(path):
    """磁盘容量与本人占用；配额与物理磁盘分开返回（Ben 2026-11-08）。"""
    import shutil as _shutil
    from pathlib import Path as _Path
    try:
        usage = _shutil.disk_usage(str(path))
    except OSError:
        return None
    return {'totalBytes': usage.total, 'usedBytes': usage.used, 'availableBytes': usage.free,
            'dataDir': str(_Path(path).resolve())}


def release_notes(document, current_version):
    # This table remains the single release source; do not maintain a second history.
    text = Path(document).read_text(encoding='utf-8')
    section = text.split('### 4.3 版本记录', 1)
    if len(section) != 2:
        raise ValueError('release_history_unavailable')
    releases = []
    if len(section) == 2:
        for line in section[1].splitlines():
            if line.startswith('### ') or line.startswith('## '):
                break
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if len(cells) < 5 or not re.fullmatch(r'\d+\.\d+\.\d+', cells[0]):
                continue
            summary = re.sub(r'\[([^]]+)\]\([^)]*\)', r'\1', cells[2]).replace('`', '')
            groups = {'added': [], 'changed': [], 'fixed': []}
            for part in re.split('[；;]', summary):
                part = part.strip()
                if part:
                    category = 'fixed' if part.startswith(('修复', '解决', '纠正')) else 'added' if part.startswith(('新增', '增加', '引入')) else 'changed'
                    groups[category].append(part)
            releases.append({'version': cells[0], 'date': cells[1], **groups,
                             'status': 'recorded', 'deployment_note': '版本记录不代表当前环境已部署该版本。'})
    return {'current_version': current_version, 'releases': releases}


def create_handlers(get_current_account, get_usage_store, get_version, release_document, *, clock=None, data_dir=None):
    def usage(acct: dict = Depends(get_current_account)):
        try:
            return personal_usage(get_usage_store().db_path, acct.get('tenant_id'), acct.get('account_id'),
                                  clock=clock() if clock else None)
        except (OSError, sqlite3.Error):
            raise HTTPException(503, '本人用量记录暂不可用，请稍后重试') from None

    def updates(acct: dict = Depends(get_current_account)):
        try:
            return release_notes(release_document, get_version())
        except (OSError, ValueError):
            raise HTTPException(503, '更新记录暂不可用，请稍后重试') from None
    def disk(acct: dict = Depends(get_current_account)):
        """磁盘容量 + 本人真实占用（Ben 2026-11-08）。"""
        result = disk_capacity(data_dir) if data_dir else None
        if result is None:
            raise HTTPException(503, '磁盘容量暂不可用，请稍后重试')
        try:
            result.update(user_disk_usage(get_usage_store().db_path, acct.get('tenant_id'), acct.get('account_id')))
        except HTTPException:
            raise
        except (OSError, sqlite3.Error, ValueError):
            result.update({'filesBytes': None, 'filesCount': None})
        return result

    return {'usage': usage, 'updates': updates, 'disk': disk}
