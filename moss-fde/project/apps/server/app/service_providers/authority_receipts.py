"""Bounded central Ed25519 receipts. Keys stay in the original encrypted store."""
import base64,hashlib,json,sqlite3,time
from pathlib import Path
from dsh_plugin_runtime.host import require_principal
from dsh_plugin_runtime.client_context import get_client_context
from dsh_plugin_runtime.public_services import ServiceDescriptor

RESERVED_PROVIDER='dsh-write-authority'
OWNER_PLUGIN_ID='fde-task-management'
DOMAIN=b'DSH_WRITE_AUTHORITY_V1\0'
DESCRIPTORS=(ServiceDescriptor('platform.authority.receipt.v1','authority_receipts','platform.authority','request'),)
PAYLOAD_FIELDS=frozenset({'schema_version','central_id','project_id','authorization_id','revision','authority_epoch','status','subject','paths','task_binding','approver','delegation_id','delegation_revision','approval_reference','issued_at','expires_at','offline_until','policy_revision','key_id'})

def canonical(value):
    def check(v):
        if v is None or type(v) in (str,int,bool):return
        if type(v) is list:
            for item in v:check(item)
        elif type(v) is dict and all(type(k) is str for k in v):
            for item in v.values():check(item)
        else:raise ValueError('authority_invalid_payload')
    check(value);raw=json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    if len(raw)>131072:raise ValueError('authority_invalid_payload')
    return raw

def _public(private):
    from cryptography.hazmat.primitives import serialization
    raw=private.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
    return {'key_id':hashlib.sha256(raw).hexdigest(),'public_key':base64.b64encode(raw).decode()}

class AuthorityReceiptService:
    owner_plugin_id=OWNER_PLUGIN_ID
    def __init__(self,store,binding,*,resolve_subject):
        self.store=store;self.resolve_subject=resolve_subject
        if type(binding) is not dict or set(binding)!={'central_id','project_id','tenant_id','account_id','approval_reference'} or any(type(v) is not str or not v or len(v)>2000 for v in binding.values()):raise ValueError('authority_binding_required')
        self.binding=dict(binding)
    def root(self,principal):
        if get_client_context(principal) is not None or (principal.tenant_id,principal.account_id)!=(self.binding['tenant_id'],self.binding['account_id']):raise PermissionError('authority_root_required')
    def record(self):return self.store.get_strict(RESERVED_PROVIDER,'')
    def private(self,record,key_id):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        try:return Ed25519PrivateKey.from_private_bytes(base64.b64decode(record['keys'][key_id]['private'],validate=True))
        except Exception:raise ValueError('authority_key_corrupt') from None
    def request(self,payload,principal,*,plugin_id=OWNER_PLUGIN_ID):
        require_principal(principal)
        if plugin_id!=self.owner_plugin_id or type(payload) is not dict:raise PermissionError('authority_owner_required')
        action=payload.get('action')
        if action=='binding':
            if set(payload)!={'action'}:raise ValueError('authority_invalid_payload')
            return dict(self.binding)
        if action=='resolve_subject':
            if set(payload)-{'action','subject','allow_login'}:raise ValueError('authority_invalid_payload')
            result=self.resolve_subject(payload.get('subject'),allow_login=payload.get('allow_login') is True)
            if result['subject']['tenant_id']!=principal.tenant_id:raise PermissionError('authority_subject_invalid')
            return result
        if action not in {'bootstrap','public','sign','rotate'}:raise ValueError('authority_unsupported_action')
        if action=='public' and set(payload)!={'action'}:raise ValueError('authority_invalid_payload')
        record=self.record()
        if action=='bootstrap':
            self.root(principal)
            if set(payload)!={'action'}:raise ValueError('authority_invalid_payload')
            if record is None:
                from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
                from cryptography.hazmat.primitives import serialization
                private=Ed25519PrivateKey.generate();public=_public(private)
                key={'private':base64.b64encode(private.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption())).decode(),**public}
                record={'binding':self.binding,'current':key['key_id'],'keys':{key['key_id']:key},'transitions':[]}
                self.store.set(RESERVED_PROVIDER,record,'')
        if record is None:raise ValueError('authority_not_bootstrapped')
        if record.get('binding')!=self.binding:raise ValueError('authority_binding_changed')
        if action=='rotate':
            self.root(principal)
            if set(payload)!={'action','key_id'}:raise ValueError('authority_key_revision_conflict')
            if payload['key_id']!=record['current']:
                if any(t['payload']['from']==payload['key_id'] and t['payload']['to']['key_id']==record['current'] for t in record['transitions']):
                    key=record['keys'][record['current']]
                    return {'key_id':key['key_id'],'public_key':key['public_key'],'fingerprint':key['key_id'],'transitions':record['transitions']}
                raise ValueError('authority_key_revision_conflict')
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives import serialization
            private=Ed25519PrivateKey.generate();public=_public(private)
            transition={'central_id':self.binding['central_id'],'project_id':self.binding['project_id'],'from':record['current'],'to':public,'at':int(time.time())}
            signature=base64.b64encode(self.private(record,record['current']).sign(DOMAIN+canonical(transition))).decode()
            record['transitions'].append({'payload':transition,'signature':signature})
            record['keys'][public['key_id']]={**public,'private':base64.b64encode(private.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,serialization.NoEncryption())).decode()}
            record['current']=public['key_id'];self.store.set(RESERVED_PROVIDER,record,'')
        if action=='sign':
            if set(payload)!={'action','payload'}:raise ValueError('authority_invalid_payload')
            value=payload['payload']
            if (type(value) is not dict or set(value)!=PAYLOAD_FIELDS or type(value['schema_version']) is not int or value['schema_version']!=1
                    or value['central_id']!=self.binding['central_id'] or value['project_id']!=self.binding['project_id']
                    or value['status'] not in {'active','revoked'} or value['key_id'] not in record['keys']):raise ValueError('authority_invalid_payload')
            raw=canonical(value);key=record['keys'][value['key_id']]
            return {'signature':base64.b64encode(self.private(record,value['key_id']).sign(DOMAIN+raw)).decode(),'public_key':key['public_key']}
        key=record['keys'][record['current']]
        return {'key_id':key['key_id'],'public_key':key['public_key'],'fingerprint':key['key_id'],'transitions':record['transitions']}

def create_authority_receipts(identity_path,client_access_path,binding,lookup,*,client_scope=OWNER_PLUGIN_ID):
    from ..client_access import PLATFORM_ACCESS_SCOPE
    from ..store import CredentialStore
    if client_scope not in (OWNER_PLUGIN_ID,PLATFORM_ACCESS_SCOPE):
        raise ValueError('authority_client_scope_invalid')
    store=CredentialStore(identity_path)
    def resolve(subject,*,allow_login=False):
        fields={'tenant_id','account_id','client_id','conversation'}
        if type(subject) is not dict or set(subject)!=fields or any(type(v) is not str or len(v)>500 for v in subject.values()):raise ValueError('authority_subject_invalid')
        account=lookup(subject['account_id'])
        if (not account or account.get('tenant_id')!=subject['tenant_id'] or account.get('status')=='disabled'
                or client_scope==PLATFORM_ACCESS_SCOPE and 'task:manage' not in account.get('permissions',[])):
            raise ValueError('authority_subject_invalid')
        if allow_login and not subject['client_id'] and not subject['conversation']:
            return {'subject':{**subject,'grant_binding':''},'expires_at':None}
        connection=sqlite3.connect(Path(client_access_path).resolve().as_uri()+'?mode=ro',uri=True)
        connection.row_factory=sqlite3.Row
        try:
            rows=connection.execute("SELECT * FROM grants WHERE tenant=? AND account=? AND conversation=? AND parent_id=? AND plugin=? AND kind='conversation' AND state='approved'",(subject['tenant_id'],subject['account_id'],subject['conversation'],subject['client_id'],client_scope)).fetchall()
            root=connection.execute("SELECT * FROM grants WHERE id=? AND kind='client' AND state='approved'",(subject['client_id'],)).fetchone()
            if len(rows)!=1 or root is None:raise ValueError('authority_subject_invalid')
            row=rows[0];expiry=min(row['expires'],root['expires'])
            if root['idle_timeout_seconds'] is not None:expiry=min(expiry,root['last_used_at']+root['idle_timeout_seconds'])
            if expiry<=time.time() or (root['tenant'],root['account'],root['plugin'],root['tool'])!=(row['tenant'],row['account'],row['plugin'],row['tool']):raise ValueError('authority_subject_invalid')
            return {'subject':{**subject,'grant_binding':row['id']},'expires_at':int(expiry)}
        finally:connection.close()
    return AuthorityReceiptService(store,binding,resolve_subject=resolve)


def create(options):
    """Ordinary host discovery registers metadata only; central binds signer explicitly."""
    return {}
