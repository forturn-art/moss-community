"""Load DiagKnowledge anchors; reviewed=true is the only verified-capable mark."""
from __future__ import annotations

from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


def _load_yaml(path: Path):
    text = path.read_text(encoding='utf-8')
    if yaml is None:
        raise RuntimeError('yaml_unavailable')
    return yaml.safe_load(text)


def load_knowledge_index(directory: Path | None):
    """Return index used by claim gate + status.

    patterns: {id: {reviewed, path, title}}
    playbooks: {id: {reviewed, path, title, step_ids:set}}
    step_to_playbook: {step_id: playbook_id}
    """
    empty = {
        'version': 'unknown',
        'patterns': {},
        'playbooks': {},
        'step_to_playbook': {},
        'has_playbook': False,
        'reviewed_pattern_count': 0,
        'reviewed_playbook_count': 0,
        'verified_allowed': False,
    }
    if directory is None or not directory.is_dir():
        return empty

    version = 'unknown'
    version_path = directory / 'version.json'
    if version_path.is_file():
        try:
            import json
            meta = json.loads(version_path.read_text(encoding='utf-8'))
            version = meta.get('version') or version
        except Exception:
            version = 'unreadable'

    patterns = {}
    pt_dir = directory / 'patterns'
    if pt_dir.is_dir():
        for path in list(pt_dir.glob('*.yaml')) + list(pt_dir.glob('*.yml')):
            try:
                data = _load_yaml(path) or {}
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            pid = data.get('id') or path.stem
            if not isinstance(pid, str) or not pid:
                continue
            patterns[pid] = {
                'id': pid,
                'reviewed': bool(data.get('reviewed') is True),
                'title': data.get('title'),
                'path': path.name,
            }

    playbooks = {}
    step_to_playbook = {}
    pb_dir = directory / 'playbooks'
    if pb_dir.is_dir():
        for path in list(pb_dir.glob('*.yaml')) + list(pb_dir.glob('*.yml')):
            try:
                data = _load_yaml(path) or {}
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            pid = data.get('id') or path.stem
            if not isinstance(pid, str) or not pid:
                continue
            step_ids = set()
            steps = data.get('steps') if isinstance(data.get('steps'), list) else []
            for step in steps:
                if isinstance(step, dict) and isinstance(step.get('id'), str) and step['id']:
                    step_ids.add(step['id'])
                    step_to_playbook[step['id']] = pid
            playbooks[pid] = {
                'id': pid,
                'reviewed': bool(data.get('reviewed') is True),
                'title': data.get('title'),
                'path': path.name,
                'step_ids': step_ids,
            }

    reviewed_pattern_count = sum(1 for p in patterns.values() if p['reviewed'])
    reviewed_playbook_count = sum(1 for p in playbooks.values() if p['reviewed'])
    return {
        'version': version,
        'patterns': patterns,
        'playbooks': playbooks,
        'step_to_playbook': step_to_playbook,
        'has_playbook': bool(playbooks),
        'playbook_count': len(playbooks),
        'pattern_count': len(patterns),
        'reviewed_pattern_count': reviewed_pattern_count,
        'reviewed_playbook_count': reviewed_playbook_count,
        'verified_allowed': reviewed_pattern_count > 0 or reviewed_playbook_count > 0,
        'playbooks_list': sorted(playbooks),
        'patterns_list': sorted(patterns),
    }


def resolve_reviewed_anchor(index, *, playbook_step_id=None, pattern_id=None):
    """Return (ok, code, message, detail). ok means at least one attached anchor is reviewed."""
    attached = []
    if pattern_id is not None:
        if not isinstance(pattern_id, str) or not pattern_id:
            return False, 'claim_gate_rejected', 'pattern_id 无效', None
        attached.append(('pattern', pattern_id))
    if playbook_step_id is not None:
        if not isinstance(playbook_step_id, str) or not playbook_step_id:
            return False, 'claim_gate_rejected', 'playbook_step_id 无效', None
        attached.append(('step', playbook_step_id))
    if not attached:
        return False, 'claim_gate_rejected', '结论闸：verified 须附 playbook_step_id 或 pattern_id', None

    reviewed_hits = []
    for kind, value in attached:
        if kind == 'pattern':
            row = index['patterns'].get(value)
            if row is None:
                return False, 'needs_reviewed_anchor', f'pattern_id 不在 knowledge：{value}', None
            if not row['reviewed']:
                return False, 'needs_reviewed_anchor', f'pattern 未审（reviewed≠true）：{value}', None
            reviewed_hits.append({'kind': 'pattern', 'id': value})
        else:
            pb_id = index['step_to_playbook'].get(value)
            if pb_id is None:
                return False, 'needs_reviewed_anchor', f'playbook_step_id 不在 knowledge：{value}', None
            pb = index['playbooks'][pb_id]
            if not pb['reviewed']:
                return False, 'needs_reviewed_anchor', (
                    f'playbook 未审（reviewed≠true）：{pb_id}（step={value}）'
                ), None
            reviewed_hits.append({'kind': 'playbook_step', 'id': value, 'playbook_id': pb_id})
    return True, None, None, reviewed_hits
