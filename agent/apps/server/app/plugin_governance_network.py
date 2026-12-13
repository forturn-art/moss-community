"""Platform asset projection enriches the SDK registry, without importing plugin code."""
from copy import deepcopy


def project_network(snapshot, assets, consumers):
    result=deepcopy(snapshot)
    nodes={node['id']:node for node in result.get('nodes',[])}
    edges=result.setdefault('edges',[])
    for asset in assets:
        pid=asset.get('hosted_plugin_id') or asset['id']
        if pid in nodes:
            nodes[pid].update(label=asset.get('name') or nodes[pid]['label'],metadata_id=asset['id'],description=asset.get('description',''))
        else:
            nodes[pid]=dict(id=pid,label=asset.get('name') or pid,metadata_id=asset['id'],kind='legacy',
                            state='archived' if asset.get('archived') else asset.get('state','legacy'),description=asset.get('description',''))
        # Directory metadata is part of the public graph, including single-plugin views.
        # An explicitly cleared group/icon must not resurrect old registry values.
        nodes[pid].update({key: asset[key] for key in ('category', 'icon') if key in asset})
    for asset in assets:
        target=asset.get('hosted_plugin_id') or asset['id']
        for consumer in consumers.get(asset.get('plugin') or asset.get('plugin_type'),[]):
            if consumer.get('id'):
                matches=[a for a in assets if consumer['id'] in (a['id'], a.get('hosted_plugin_id'))]
            elif consumer.get('front_key'):
                matches=[a for a in assets if a.get('front_key')==consumer['front_key']]
            else:
                matches=[a for a in assets if a.get('name')==consumer.get('name')]
            if len(matches)!=1: continue
            source=matches[0].get('hosted_plugin_id') or matches[0]['id']
            if not any(e['source']==source and e['target']==target and e['kind'] in ('resource_consumer', 'dependency', 'interface', 'mediated_call') for e in edges):
                edges.append(dict(id=source+':resource:'+target,source=source,target=target,kind='resource_consumer',
                                  evidence='resource_consumer_inventory',status='unverified',business_verified=False,
                                  reason=consumer.get('usage','')))
    result['nodes']=list(nodes.values())
    result['coverage']='registered_host_and_platform_assets'
    return result


def add_observations(network, usage):
    """Account-filtered real calls; separate from declared/bound relationship edges."""
    result=deepcopy(network)
    nodes={n['id']:n for n in result['nodes']}
    pairs={}
    aliases={'professional_ui':('professional-ui','专业界面'), 'main_program':('main-program','平台业务调用'), 'unidentified':('unidentified','未识别调用来源')}
    for index, record in enumerate(usage.get('records', [])):
        caller=record['caller']; target=record['plugin_id']
        source,label=aliases.get(caller,(caller,caller))
        if target not in nodes: continue
        if source not in nodes:
            node={'id':source,'label':label,'kind':'application','state':'observed','loaded_version':None}
            result['nodes'].append(node);nodes[source]=node
        row=pairs.setdefault((source,target),{'count':0,'success':0,'last_time':record['time'],
                                             'tests':0,'retries':0,'business':{}})
        row['count']+=1;row['success']+=int(record['ok'])
        row['last_time']=max(row['last_time'],record['time'])
        category=record.get('category','business')
        row['tests']+=int(category=='test')
        row['retries']+=int(category=='retry')
        if record.get('base_category',category)=='business':
            # Only explicit logical IDs establish a retry relationship. Never
            # infer it from a matching name, payload or timestamps.
            logical=('explicit',record['call_id']) if record.get('call_id') else ('unmarked',index)
            key=(record.get('operation',''),logical)
            previous=row['business'].get(key)
            if previous is None or (record.get('attempt',1),record['time']) > (previous.get('attempt',1),previous['time']):
                row['business'][key]=record
    for (source,target), row in pairs.items():
        result['edges'].append({'id':'observed:'+source+':'+target,'source':source,'target':target,
            'kind':'observed_call','interface':'实际调用样本','evidence':'runtime_observation',
            'status':'observed','sample_count':row['count'],'success_count':row['success'], 'last_time':row['last_time'],
            'business_count':len(row['business']),
            'business_success_count':sum(item['ok'] for item in row['business'].values()),
            'test_count':row['tests'],'retry_count':row['retries']})
    result['call_tracing']='public_host_call_only'
    result['observation_window']={k:usage.get(k) for k in ['started_at','coverage','persistence','truncated','limit']}
    return result


def resource_consumer_inventory(host):
    """Compatibility view of the same live manifest graph, never another registry.

    Declared dependency/interface edges are facts; no business execution is inferred.
    Platform-mediated orchestration remains a platform/runtime observation, not a
    falsely asserted direct plugin dependency. Stopped/registered objects stay visible.
    """
    if host is None:
        return {}
    from dsh_plugin_runtime.governance import wiring_snapshot
    snapshot = wiring_snapshot(host)
    nodes = {node['id']: node for node in snapshot['nodes']}
    pairs = {}
    for edge in snapshot['edges']:
        source, target = edge['source'], edge['target']
        if (edge['kind'] not in ('dependency', 'interface', 'mediated_call')
                or nodes.get(source, {}).get('kind') != 'plugin'
                or nodes.get(target, {}).get('kind') != 'plugin'):
            continue
        row = pairs.setdefault((source, target), {
            'id': source, 'front_key': source, 'name': nodes[source]['label'],
            'interfaces': [], 'business_verified': False, 'evidence': 'host_manifest_projection',
            'state': nodes[source].get('state')})
        interface = edge.get('interface')
        if interface and interface not in row['interfaces']:
            row['interfaces'].append(interface)
    result = {}
    for (_, target), row in sorted(pairs.items()):
        row['interfaces'].sort()
        row['usage'] = '公开接口：' + '、'.join(row['interfaces']) if row['interfaces'] else '声明依赖；尚未登记具体接口'
        result.setdefault(target, []).append(row)
    return result
