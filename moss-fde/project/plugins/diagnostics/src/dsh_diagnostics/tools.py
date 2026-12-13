"""Readonly tool surface for diagnostics AgentLoop. No writes to apps/business DB."""
from __future__ import annotations

from .knowledge import load_knowledge_index


class ToolExecutor:
    def __init__(self, *, store, knowledge_dir, tenant_id, account_id=None):
        self.store = store
        self.knowledge_dir = knowledge_dir
        self.tenant_id = tenant_id
        self.account_id = account_id
        self.index = load_knowledge_index(knowledge_dir)

    def catalog(self):
        return [
            {'name': 'evidence.get', 'desc': '按 id 读取已导入证据包'},
            {'name': 'evidence.list', 'desc': '列出本租户已导入证据摘要'},
            {'name': 'knowledge.list_patterns', 'desc': '列出 pattern（含 reviewed）'},
            {'name': 'knowledge.get_pattern', 'desc': '读取单个 pattern 全文元数据'},
            {'name': 'knowledge.get_playbook', 'desc': '读取 playbook 步骤提示（可未审）'},
            {'name': 'knowledge.search', 'desc': '按关键词搜 pattern 标题/症状'},
        ]

    def run(self, name, args=None):
        args = args or {}
        if name == 'evidence.get':
            eid = args.get('evidence_id') or args.get('id')
            row = self.store.get_evidence(tenant_id=self.tenant_id, evidence_id=eid) if eid else None
            if row and self.account_id and row.get('imported_by')!=self.account_id:row=None
            return {'ok': bool(row), 'result': row}
        if name == 'evidence.list':
            return {'ok': True, 'result': self.store.list_evidence(tenant_id=self.tenant_id,account_id=self.account_id)}
        if name == 'knowledge.list_patterns':
            rows = [{
                'id': p['id'], 'reviewed': p['reviewed'], 'title': p.get('title'),
            } for p in self.index['patterns'].values()]
            return {'ok': True, 'result': rows}
        if name == 'knowledge.get_pattern':
            return self._pattern_detail(args.get('pattern_id') or args.get('id'))
        if name == 'knowledge.get_playbook':
            return self._playbook_detail(args.get('playbook_id') or args.get('id'))
        if name == 'knowledge.search':
            return self._search(args.get('q') or args.get('query') or '')
        return {'ok': False, 'error': {'code': 'unknown_tool', 'message': name}}

    def _pattern_detail(self, pid):
        if not pid or pid not in self.index['patterns']:
            return {'ok': False, 'error': {'code': 'not_found', 'message': 'pattern 不存在'}}
        # re-load yaml content fields via knowledge dir
        from pathlib import Path
        import yaml
        path = self.knowledge_dir / 'patterns' / f'{pid}.yaml'
        if not path.is_file():
            path = self.knowledge_dir / 'patterns' / f'{pid}.yml'
        data = yaml.safe_load(path.read_text(encoding='utf-8')) if path.is_file() else {}
        meta = self.index['patterns'][pid]
        return {'ok': True, 'result': {
            'id': pid,
            'reviewed': meta['reviewed'],
            'title': data.get('title') or meta.get('title'),
            'symptom': data.get('symptom'),
            'probe': data.get('probe'),
            'root_cause_class': data.get('root_cause_class'),
            'playbook_steps': data.get('playbook_steps'),
            'capability_id': data.get('capability_id'),
        }}

    def _playbook_detail(self, pid):
        from pathlib import Path
        import yaml
        path = self.knowledge_dir / 'playbooks' / f'{pid}.yaml'
        if not path.is_file():
            path = self.knowledge_dir / 'playbooks' / f'{pid}.yml'
        if not path.is_file():
            return {'ok': False, 'error': {'code': 'not_found', 'message': 'playbook 不存在'}}
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        steps = []
        for step in data.get('steps') or []:
            if isinstance(step, dict):
                steps.append({
                    'id': step.get('id'), 'title': step.get('title'),
                    'intent': step.get('intent'), 'tools_hint': step.get('tools_hint'),
                })
        meta = self.index['playbooks'].get(pid) or {}
        return {'ok': True, 'result': {
            'id': data.get('id') or pid,
            'reviewed': bool(meta.get('reviewed')),
            'title': data.get('title'),
            'capability_id': data.get('capability_id'),
            'steps': steps,
            'note': 'playbook 可作步骤提示；verified 仍须 reviewed=true 的 pattern/step 锚',
        }}

    def _search(self, q):
        raw = (q or '').strip().lower()
        hits = []
        from pathlib import Path
        import re
        import yaml

        def pieces(text):
            text = (text or '').lower()
            parts = re.split(r'[\s,，。、/|；;：:（）()【】\[\]]+', text)
            out = [p for p in parts if len(p) >= 2]
            # also sliding bigrams/trigrams for CJK without spaces
            compact = re.sub(r'\s+', '', text)
            for n in (2, 3, 4):
                for i in range(max(0, len(compact) - n + 1)):
                    gram = compact[i:i+n]
                    if len(gram) >= 2:
                        out.append(gram)
            return out

        q_parts = set(pieces(raw)) if raw else set()
        for pid, meta in self.index['patterns'].items():
            path = self.knowledge_dir / 'patterns' / f'{pid}.yaml'
            if not path.is_file():
                path = self.knowledge_dir / 'patterns' / f'{pid}.yml'
            data = {}
            if path.is_file():
                try:
                    data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
                except Exception:
                    data = {}
            blob_parts = set(pieces(pid)) | set(pieces(meta.get('title') or ''))
            for item in (data.get('symptom') or []):
                blob_parts |= set(pieces(str(item)))
            for item in (data.get('probe') or []):
                blob_parts |= set(pieces(str(item)))
            if not q_parts:
                score = 0
                matched = True
            else:
                overlap = q_parts & blob_parts
                # prefer longer overlaps
                score = sum(len(x) for x in overlap)
                matched = score > 0
            if matched:
                hits.append({
                    'id': pid, 'reviewed': meta['reviewed'], 'title': meta.get('title'),
                    'score': score,
                })
        hits.sort(key=lambda r: (-int(bool(r.get('reviewed'))), -r.get('score', 0), r['id']))
        return {'ok': True, 'result': hits[:20]}
