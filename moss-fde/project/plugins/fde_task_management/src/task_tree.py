"""Two-level task delivery; all reads/writes use the caller's existing transaction."""
from copy import deepcopy
import hashlib
import json


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class TaskTree:
    def __init__(self, plugin, fields, text, client_fields, stamp):
        self.p, self.fields, self.text, self.client_fields, self.stamp = plugin, fields, text, client_fields, stamp

    def rows(self, tenant, parent_id):
        # SQLite filters before JSON deserialization; no histories in the read model.
        return [self.p._enrich(json.loads(row[0])) for row in self.p.db.execute(
            """SELECT json_set(json_remove(data,'$.history','$.rounds','$.milestones','$.runs'),
               '$.deliveries',json(CASE WHEN json_array_length(data,'$.deliveries')>0
               THEN json_array(json_extract(data,'$.deliveries[#-1]')) ELSE '[]' END))
               FROM tasks WHERE tenant=? AND json_extract(data,'$.parent_id')=? ORDER BY rowid""",
            (tenant, parent_id))]

    @staticmethod
    def active(task):
        if task.get('archived') or task.get('frozen') or task.get('split_replaced'):
            raise ValueError('冻结、归档或已拆分替代的任务不能变更交付边界')

    def owns(self, task, principal, payload):
        client = self.client_fields(payload.get('client'))
        if task.get('owner'):
            if task['owner'] != principal.account_id or not self.p._same_client(task.get('owner_client', {}), client):
                raise ValueError('只允许原负责对话维护父子交付范围')
        elif task.get('coordinator_reservation'):
            r = task['coordinator_reservation']
            if r['account_id'] != principal.account_id or not self.p._same_client(r['client'], client):
                raise ValueError('父协调范围已预留给原负责对话')
        elif task.get('created_by') != principal.account_id:
            raise ValueError('未领取父目标仅允许原创建者维护')
        return client

    def parent(self, tenant, identifier):
        parent = self.p._get(tenant, identifier)
        if parent.get('kind', 'work') != 'goal' or parent.get('parent_id'):
            raise ValueError('仅可挂到顶层总目标，不能产生第三层任务')
        self.active(parent)
        if parent['status'] == '已完成':
            raise ValueError('父目标已交付；改变子项前须明确重开父目标')
        return parent

    def prepare_new(self, task, raw, payload, principal, split_parent=None):
        kind = raw.get('kind', 'work')
        if kind not in {'goal', 'work'}:
            raise ValueError('任务类型仅允许goal/work')
        if any(k in raw for k in ('split_source', 'split_replaced', 'obligation_map', 'coordinator_reservation')):
            raise ValueError('拆分来源与映射只能由拆分事务生成')
        if type(raw.get('required', True)) is not bool:
            raise ValueError('子任务必需性须为布尔值')
        task['kind'] = kind
        if kind=='goal' and self.p._category_kind(principal.tenant_id,task['category_id'])=='manual':
            raise ValueError('总目标须沿开发交付，不得用人工完成绕过')
        identifier = raw.get('parent_id', '')
        if not identifier:
            if raw.get('required') is not None:
                raise ValueError('必需性属于父子关系')
            return
        if kind != 'work' or self.p._category_kind(principal.tenant_id,task['category_id']) == 'manual':
            raise ValueError('子项必须为独立开发/测试工作项')
        parent = self.parent(principal.tenant_id, identifier)
        if type(payload.get('expected_parent_revision')) is not int or payload['expected_parent_revision'] != parent['revision']:
            raise ValueError('父目标已更新，请重读后登记子项')
        if split_parent != parent['id']:
            self.owns(parent, principal, payload)
        if not task['requirements'] or not task['approval'] or not any(a['required'] for a in task['acceptance']):
            raise ValueError('子项须先明确范围、确认依据与最低验收')
        task.update(parent_id=parent['id'], required=raw.get('required', True))

    def touch_parent(self, child, principal, rules, action):
        if not child.get('parent_id'):
            return
        parent = self.p._get(principal.tenant_id, child['parent_id'])
        parent['revision'] += 1
        parent['updated_at'] = self.stamp()
        parent['history'].append({'action': action, 'child_id': child['id'], 'author': principal.account_id,
                                  'at': parent['updated_at'], 'revision': parent['revision'], 'rules_revision': rules['revision']})
        self.p._put(principal.tenant_id, parent)

    def before(self, task, action, payload, principal):
        boundary = {'save', 'split', 'cancel', 'reopen', 'set_state', 'task_category', 'history_update'}
        if task.get('split_replaced') and action in boundary | {'claim', 'progress', 'round_sync', 'submit', 'handover', 'review', 'run_record'}:
            raise ValueError('原工作项已拆分替代，仅保留来源；请使用替代子项')
        if task.get('parent_id') and action in boundary:
            self.parent(principal.tenant_id, task['parent_id'])
        if action == 'claim' and task.get('coordinator_reservation'):
            self.owns(task, principal, payload)
        if (task.get('kind') == 'goal' or task.get('parent_id')) and action == 'task_category':
            if self.p._category_kind(principal.tenant_id, payload.get('category_id')) == 'manual':
                raise ValueError('总目标不能改成人工任务绕过组合交付')
        if action == 'set_state' and payload.get('state') in {'已完成', '待领取', '进行中'} and (task.get('kind') == 'goal' or task.get('parent_id')):
            raise ValueError('父子任务执行状态由真实领取、交付或重开更新；手工状态不能替代正式交付')
        if action == 'save':
            raw = payload.get('task', {})
            for key, default in (('kind', 'work'), ('parent_id', ''), ('required', True)):
                if key in raw and raw[key] != task.get(key, default):
                    raise ValueError('普通保存不能改父子关系或类型；拆分须使用原子拆分接口')
            for key in ('split_source', 'split_replaced', 'obligation_map', 'coordinator_reservation'):
                if key in raw and raw[key] != task.get(key):
                    raise ValueError('普通保存不能改拆分来源或验收映射')
            if task.get('kind') == 'goal' or task.get('parent_id'):
                self.owns(task, principal, payload)
                if raw.get('category_id') and self.p._category_kind(principal.tenant_id, raw['category_id']) == 'manual':
                    raise ValueError('父子任务不能改成人工任务绕过正式交付')
                # Mapped check meaning is pinned; ordinary edits cannot silently erase a promise.
                parent = self.p._get(principal.tenant_id, task['parent_id']) if task.get('parent_id') else task
                after = self.fields(raw)
                if task.get('kind')=='goal' and task.get('split_source'):
                    if any(check not in after['acceptance'] for check in task['split_source']['acceptance']):
                        raise ValueError('拆分前承诺（含组合验收）不能在普通保存中删改')
                for m in parent.get('obligation_map', []):
                    source = {'check': m['source']} if task['id'] == parent['id'] else None
                    targets = [t for t in m['targets'] if t['id'] == task['id']]
                    for ref in ([source] if source else []) + targets:
                        check = next((a for a in after['acceptance'] if a['id'] == ref['check']['id']), None)
                        if check != ref['check']:
                            raise ValueError('映射验收不能在普通保存中删改；请按原承诺拆分或新增独立子项')

    def valid_delivery(self, task):
        if task['status'] != '已完成' or task.get('frozen') or task.get('archived') or task.get('split_replaced'):
            return None
        if not task.get('deliveries'):
            return None
        d = task['deliveries'][-1]
        if d.get('requirements') != task['requirements'] or d.get('acceptance') != task['acceptance']:
            return None
        checks = {c['id']: c for c in d.get('checks', [])}
        if any(c['required'] and checks.get(c['id'], {}).get('result') != 'passed' for c in task['acceptance']):
            return None
        return d

    def summary(self, task, tenant):
        children = [c for c in self.rows(tenant, task['id']) if not c.get('split_replaced')]
        required = [c for c in children if c.get('required', True)]
        def state(c):
            d = self.valid_delivery(c)
            return {'id': c['id'], 'revision': c['revision'], 'required': c.get('required', True),
                    'status': c['status'], 'frozen': bool(c.get('frozen')), 'archived': bool(c.get('archived')),
                    'scope': fingerprint([c['requirements'], c['acceptance']]),
                    'delivery': fingerprint(d) if d else None}
        snapshot = {'parent': task['id'], 'acceptance': task['acceptance'], 'requirements': task['requirements'],
                    'mapping': task.get('obligation_map', []), 'children': [state(c) for c in children]}
        return {'total': len(children), 'required': len(required),
                'delivered': sum(self.valid_delivery(c) is not None for c in children),
                'required_delivered': sum(self.valid_delivery(c) is not None for c in required),
                'blocked': sum(c.get('development_stage') in {'阻塞', '暂停'} or bool(c.get('frozen') or c.get('archived')) for c in children),
                'manual_ready': sum(bool(c.get('human_test')) for c in children),
                'snapshot_hash': fingerprint(snapshot)}

    def page(self, task, tenant, payload):
        if task.get('kind') != 'goal':
            raise ValueError('仅总目标具有子任务清单')
        page, size = payload.get('page', 1), payload.get('page_size', 20)
        if type(page) is not int or page < 1 or type(size) is not int or not 1 <= size <= 100:
            raise ValueError('子项页码不正确，每页1至100项')
        rows = [c for c in self.rows(tenant, task['id']) if not c.get('split_replaced')]
        summary = self.summary(task, tenant)
        if payload.get('expected_snapshot_hash') and payload['expected_snapshot_hash'] != summary['snapshot_hash']:
            raise ValueError('子项快照已变化，请刷新第一页')
        page = min(page, max(1, (len(rows) + size - 1) // size))
        keys = ('id', 'title', 'status', 'display_status', 'development_stage', 'revision', 'required', 'owner_client', 'progress', 'human_test')
        items = [{k: deepcopy(c[k]) for k in keys if k in c} for c in rows[(page-1)*size:page*size]]
        return {'items': items, 'page': page, 'page_size': size, 'total': len(rows), 'summary': summary}

    def delivery(self, task, raw, payload, tenant):
        if task.get('kind') != 'goal':
            return raw
        if not isinstance(raw, dict):
            raise ValueError('请提交实际最终成果')
        summary = self.summary(task, tenant)
        if payload.get('tree_snapshot_hash') != summary['snapshot_hash']:
            raise ValueError('请先读取当前父子交付快照，再提交组合结果')
        children = {c['id']: c for c in self.rows(tenant, task['id']) if not c.get('split_replaced')}
        if any(c.get('required', True) and not self.valid_delivery(c) for c in children.values()):
            raise ValueError('必需子项尚未正式交付或证据已失效，保持进行中')
        if not children:
            raise ValueError('总目标至少需要一个子任务；普通工作项无需改为总目标')
        checks = {c['id']: deepcopy(c) for c in raw.get('checks', [])}
        references = []
        for m in task.get('obligation_map', []):
            if m['source'] not in task['acceptance']:
                raise ValueError('原承诺已变化，映射须先核对')
            parts, refs, missing = [], [], False
            for target in m['targets']:
                c = children.get(target['id'])
                d = self.valid_delivery(c) if c else None
                if not d or target['check'] not in c['acceptance']:
                    missing = True
                    break
                evidence = next((x for x in d['checks'] if x['id'] == target['check']['id']), None)
                if not evidence or evidence['result'] != 'passed':
                    missing = True
                    break
                parts.append(f"{c['id']}@交付修订{d['task_revision']} / {evidence['id']}")
                refs.append({'id': c['id'], 'task_revision': d['task_revision'], 'completed_at': d['completed_at'],
                             'check_id': evidence['id'], 'check_fingerprint': fingerprint(evidence),
                             'version': evidence['version'], 'parent_check': m['source']['id']})
            if missing:
                if m['source']['required']:
                    raise ValueError('原必需承诺对应子项尚无当前有效交付')
                checks[m['source']['id']] = {'id': m['source']['id'], 'result': 'unverified',
                    'evidence': '可选后续尚未形成完整正式子交付，不阻塞总目标', 'version': '未验证'}
                continue
            references.extend(refs)
            checks[m['source']['id']] = {'id': m['source']['id'], 'result': 'passed',
                'evidence': '复用正式子交付：' + '\n'.join(parts),
                'version': '; '.join(dict.fromkeys(r['version'] for r in refs))}
        return {**deepcopy(raw), 'checks': list(checks.values()),
                'task_tree': {'snapshot_hash': summary['snapshot_hash'], 'children': references,
                              'required_children': [{'id': c['id'], 'delivery_revision': self.valid_delivery(c)['task_revision']}
                                                    for c in children.values() if c.get('required', True)]}}

    def split(self, payload, principal, rules):
        tenant = principal.tenant_id
        source = self.p._get(tenant, payload.get('id'))
        self.active(source)
        if source.get('source', {}).get('mode')=='reference':
            raise ValueError('只读历史不能拆分或恢复执行')
        if self.p._category_kind(tenant,source.get('category_id','development'))=='manual':
            raise ValueError('人工事项不使用开发任务拆分')
        if source['revision'] != payload.get('expected_revision') or source['status'] == '已完成' or source.get('kind') == 'goal':
            raise ValueError('仅可拆分当前未完成工作项，请重读修订')
        client = self.owns(source, principal, payload)
        reason = self.text(payload.get('reason'), '拆分依据', 4000)
        raw_children = payload.get('children')
        if not isinstance(raw_children, list) or not 1 <= len(raw_children) <= 30:
            raise ValueError('一次拆分需要1至30个独立结果')
        original = deepcopy(source)
        parent = self.parent(tenant, source['parent_id']) if source.get('parent_id') else None
        if parent and payload.get('expected_parent_revision') != parent['revision']:
            raise ValueError('父目标已更新，请重读后拆分子项')
        integration = payload.get('integration_checks', [])
        known = {c['id']: c for c in source['acceptance']}
        if not isinstance(integration, list) or len(set(integration)) != len(integration) or not set(integration) <= set(known):
            raise ValueError('组合验收编号不正确')
        if parent and integration:
            raise ValueError('子项重拆须将全部承诺转交替代叶子，不能再套第三层')
        destinations = {key: [] for key in known}
        plans = []
        for item in raw_children:
            raw = item.get('task') if isinstance(item, dict) else None
            clean = self.fields(raw)
            if not clean['requirements'] or not clean['approval'] or not any(c['required'] for c in clean['acceptance']):
                raise ValueError('拆分子项须明确范围、确认与最低验收')
            if raw.get('kind', 'work') != 'work' or raw.get('parent_id') or type(item.get('required', True)) is not bool:
                raise ValueError('拆分子项须为本父目标的独立叶子')
            targets = {c['id']: c for c in clean['acceptance']}
            covers = item.get('covers', [])
            if not isinstance(covers, list):
                raise ValueError('须明确每条原验收的去向')
            for cover in covers:
                key, target = cover.get('parent_check'), targets.get(cover.get('child_check'))
                if key not in known or not target or (known[key]['required'] and (not target['required'] or not item.get('required', True))):
                    raise ValueError('必需原承诺须由必需子项的必需标准承接')
                destinations[key].append((len(plans), deepcopy(target)))
            plans.append((raw, covers, item.get('required', True)))
        if any((not destinations[key] and key not in integration) or (destinations[key] and key in integration) for key in known):
            raise ValueError('每条原验收须完整转交子项或保留组合验收，不能遗漏或两头冲突')
        stamp = self.stamp()
        previous = {'id': source['id'], 'revision': source['revision'], 'started_at': source.get('started_at'),
                    'owner': source.get('owner'), 'owner_client': deepcopy(source.get('owner_client', {})),
                    'requirements': source['requirements'], 'acceptance': deepcopy(source['acceptance']), 'at': stamp, 'reason': reason}
        source.update(owner='', owner_client={}, members=[], reserved_for='', status='待领取',
                      split_source=previous, claim_generation=source.get('claim_generation', 0)+1)
        source.pop('handover', None)
        if parent:
            source['split_replaced'] = True
        else:
            source.update(kind='goal', coordinator_reservation={'account_id': principal.account_id, 'client': client})
            parent = source
        source['revision'] += 1
        source['updated_at'] = stamp
        source['history'].append({'action': 'split', 'author': principal.account_id, 'client': client,
                                  'revision': source['revision'], 'at': stamp, 'rules_revision': rules['revision'], 'reason': reason})
        source['progress'] = {'done': '已拆成独立工作项，原承诺保留', 'gap': '', 'next': '各子项真实领取后分别交付'}
        self.p._put(tenant, source)
        created = []
        for raw, covers, required in plans:
            current_parent = self.p._get(tenant, parent['id'])
            child = self.p._write('save', {'task': {**raw, 'parent_id': parent['id'], 'required': required},
                'client': client, 'expected_parent_revision': current_parent['revision'],
                'related_decision': reason + '；本项为同一拆分事务中的独立结果'}, principal, rules, tree_split_parent=parent['id'])
            created.append(child)
        mapping = [{'source': known[key], 'targets': [{'id': created[i]['id'], 'check': target} for i, target in targets]}
                   for key, targets in destinations.items() if targets]
        parent = self.p._get(tenant, parent['id'])
        if original.get('parent_id'):
            replacement = {m['source']['id']: m['targets'] for m in mapping}
            for m in parent.get('obligation_map', []):
                new = []
                for target in m['targets']:
                    new.extend(replacement[target['check']['id']] if target['id'] == original['id'] else [target])
                m['targets'] = new
            source = self.p._get(tenant, source['id'])
            source['split_source']['replacement_ids'] = [c['id'] for c in created]
            source['split_source']['mapping'] = mapping
            self.p._put(tenant, source)
        else:
            parent['obligation_map'] = mapping
            parent['split_source']['replacement_ids'] = [c['id'] for c in created]
        parent['revision'] += 1
        parent['updated_at'] = stamp
        parent['history'].append({'action': 'split_mapping', 'author': principal.account_id, 'at': stamp,
                                  'revision': parent['revision'], 'rules_revision': rules['revision'], 'source_id': original['id']})
        return self.p._put(tenant, self.p._enrich(parent))
