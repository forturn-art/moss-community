"""Public management projection over provider-owned OCR/ASR records."""
from fastapi import Body, Depends, HTTPException
from ..central_model_config import CentralModelConfigStore
from ..model_catalog_store import ModelCatalogError


def create_handlers(*, get_credential_store, get_current_account, require_config_write_tenant, get_legacy_asr_config, get_template_snapshot=None):
    def domain(acct,tenant_id):return require_config_write_tenant(acct,tenant_id)
    def central():
        c=get_credential_store()
        return CentralModelConfigStore(c.db_path,decrypt=c._decrypt,encrypt=c._encrypt,template_snapshot=get_template_snapshot)
    def run(call):
        try:return call()
        except ModelCatalogError as e:
            raise HTTPException({'revision_conflict':409,'configuration_unreadable':503,'model_templates_unavailable':503,'special_record_not_found':404,'plugin_retired':410}.get(e.code,422),e.code) from None
    def get_records(tenant_id:str|None=None,acct:dict=Depends(get_current_account)):
        tenant=domain(acct,tenant_id)
        return run(lambda:central().special_records(tenant,fallback_asr=lambda:get_legacy_asr_config(tenant)))
    def put_record(record_id:str,body:object=Body(...),tenant_id:str|None=None,acct:dict=Depends(get_current_account)):
        tenant=domain(acct,tenant_id)
        return run(lambda:central().save_special(tenant,record_id,body,actor=acct.get('name') or acct.get('account_id'),fallback_asr=lambda:get_legacy_asr_config(tenant)))
    def delete_record(record_id:str,body:object=Body(...),tenant_id:str|None=None,acct:dict=Depends(get_current_account)):
        tenant=domain(acct,tenant_id)
        if not tenant_id or not isinstance(body,dict) or set(body)!={'expected_revision'}:
            raise HTTPException(422,'invalid_special_request')
        return run(lambda:central().delete_special(tenant,record_id,body['expected_revision']))
    def test_record(record_id:str,body:object=Body(default={}),tenant_id:str|None=None,acct:dict=Depends(get_current_account)):
        tenant=domain(acct,tenant_id)
        if not isinstance(body,dict) or set(body)-{'expected_revision'}:raise HTTPException(422,'invalid_special_request')
        record=next((r for r in run(lambda:central().special_records(tenant,fallback_asr=lambda:get_legacy_asr_config(tenant)))['items'] if r['id']==record_id),None)
        if record is None:raise HTTPException(404,'special_record_not_found')
        if 'expected_revision' in body and (type(body['expected_revision']) is not int or body['expected_revision']!=record['revision']):raise HTTPException(409,'revision_conflict')
        ok=record['enabled'] and record['configured']
        return {'ok':ok,'status':'配置完整，实际识别请选文件测试' if ok else '记录已停用' if not record['enabled'] else '缺少凭据','checked':'configuration','runtime_confirmed':False,'record_id':record_id,'revision':record['revision']}
    return {'get_special_models':get_records,'delete_special_model':delete_record,'put_special_model':put_record,'test_special_model':test_record}
