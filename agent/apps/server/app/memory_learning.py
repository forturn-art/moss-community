"""Public manual-learning adapter; algorithms and documents stay in the plugin.

The former private capture implementation is intentionally inactive. Native
foreground intake/background learning keep their existing separate lifecycle.
"""
from pathlib import Path
import json

_RULE_KEYS=frozenset('memory_rule_'+key for key in ('common','priority','auto','style','project','custom','guide'))
_binding=None


def read_rule_defaults(manifest_path,*,catalog_path=None,catalog_sha256=None):
    """Read only the explicit nonsecret static declaration before host startup."""
    if (catalog_path is None)!=(catalog_sha256 is None):
        raise ValueError('approved_manifest_catalog_invalid')
    if catalog_path is not None:
        from dsh_plugin_runtime.manifest_catalog import read_manifest_catalog_member
        metadata=read_manifest_catalog_member(catalog_path,catalog_sha256,plugin_id='memory',plugin_dir=Path(manifest_path).parent).metadata
    else:
        metadata=json.loads(Path(manifest_path).read_text(encoding='utf-8'))
    value=metadata.get('personal_learning_defaults')
    if (not isinstance(value,dict) or set(value)!={'schema_version','rules'}
            or type(value['schema_version']) is not int or value['schema_version']!=1
            or not isinstance(value['rules'],dict) or set(value['rules'])!=_RULE_KEYS
            or any(not isinstance(v,str) or not v.strip() for v in value['rules'].values())):
        raise ValueError('invalid_memory_learning_defaults')
    return dict(value['rules'])


def bind_documents(documents=None,account_for=None,config_for=None):
    """Bind the existing root-only issuer; all-None releases it on shutdown."""
    global _binding
    if documents is None and account_for is None and config_for is None:
        _binding=None
        return
    if not all(callable(value) for value in (documents,account_for,config_for)):
        raise ValueError('memory_documents_binding_required')
    _binding=(documents,account_for,config_for)


def capture_memory(**kwargs):
    """Never restart the retired private capture path or accept its live objects."""
    return {'updated':[],'proposed':False,'reason':'native_capture_required','source':kwargs.get('source','chat')}


def compress_memory(*,account_id,tenant,config,layer='auto',project_id=None,config_provider=None,store=None,runtime=None):
    result={'before_chars':0,'after_chars':0,'compressed':False,'reason':'memory_unavailable'}
    if _binding is None:return result
    documents,account_for,config_for=_binding
    def current():
        actor=account_for(account_id)
        if (not isinstance(actor,dict) or actor.get('account_id')!=account_id or actor.get('tenant_id')!=tenant):
            raise PermissionError('memory_identity_unavailable')
        supplied=config_provider() if config_provider is not None else config
        trusted=config_for(actor)
        if not isinstance(trusted,dict) or supplied!=trusted:
            raise PermissionError('memory_configuration_changed')
        return actor,json.loads(json.dumps(trusted,allow_nan=False))
    actor,initial=current()
    draft=documents('propose_document_compression',{'layer':layer,'project_id':project_id,'config':initial},actor,write=True)
    if not isinstance(draft,dict) or draft.get('state') not in ('proposed','resolved'):
        raise RuntimeError('memory_compression_receipt_invalid')
    if draft['state']=='resolved':return draft['result']
    actor,latest=current()
    if latest!=initial:
        return {**draft.get('result',result),'compressed':False,'reason':'conflict'}
    return documents('commit_document_compression',{'attempt_id':draft['attempt_id'],'project_id':project_id,'config':latest},actor,write=True)


__all__=['read_rule_defaults','bind_documents','capture_memory','compress_memory']
