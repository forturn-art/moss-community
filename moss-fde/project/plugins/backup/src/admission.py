"""Backup-owned authorization projection; progress never changes its meaning."""
import hashlib,json

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def projection(service,principal,policy_id):
    policy=service.catalog.get('policy',policy_id,principal)
    destination=service.destination(principal,policy['destination_id'])
    config={k:v for k,v in policy.items() if k!='next_run'}
    if isinstance(config.get('schedule'),dict):config['schedule']={k:v for k,v in config['schedule'].items() if not k.startswith('next_')}
    return {'policy_id':policy_id,'policy_revision':policy['revision'],'policy_scope_digest':digest(config),
        'destination_id':destination['id'],'destination_revision':destination['revision'],'destination_digest':digest(destination),
        'data_scope':policy.get('data_scope','account'),'provider_ids':policy.get('target_ids',[policy['target_id']]),
        'limits':{'seconds':policy['timeout_seconds'],'max_bytes':policy['max_bytes']},'enabled':policy['enabled']}
