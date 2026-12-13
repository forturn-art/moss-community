"""Case-owned text bytes, registered with the existing private file providers.

Only an isolated evaluation root is accepted by the caller. No source reference,
identity or filesystem location comes from the case's material fields.
"""
from pathlib import Path
from dsh_plugin_runtime import office
from dsh_plugin_runtime.host import require_principal
from .store import FileStore
from .service_providers.source_files import FileSourceService
from .library_datasets import DatasetService
from .library_dataset_scan import LibraryDatasetService


def freeze_material(materials):
    if not isinstance(materials,list) or not 1<=len(materials)<=12:
        raise ValueError('test_csv_material_required')
    inputs=[];total=0
    for item in materials:
        if (not isinstance(item,dict) or set(item)-{'name','content','role'}
                or item.get('role','input') not in ('input','reference')
                or not isinstance(item.get('name'),str) or not 1<=len(item['name'])<=160
                or not isinstance(item.get('content'),str) or not item['content'].strip()
                or len(item['content'])>24000):
            raise ValueError('invalid_test_material')
        total+=len(item['content'])
        if item.get('role','input')=='input':inputs.append(item)
    if total>36000 or len(inputs)!=1:raise ValueError('test_csv_material_required')
    name=inputs[0]['name']
    if ('/' in name or '\\' in name or any(ord(c)<32 for c in name)
            or Path(name).suffix.lower()!='.csv' or not Path(name).stem.strip('.')):
        raise ValueError('invalid_test_csv_name')
    try:
        name_bytes=name.encode('utf-8')
        inputs[0]['content'].encode('utf-8')
    except UnicodeError:raise ValueError('invalid_test_material') from None
    if len(name_bytes)+37>255:raise ValueError('test_csv_name_too_long')
    return {'name':name,'content':inputs[0]['content']}


class EvaluationMaterials:
    def __init__(self,directory,principal,material,*,identity_directory):
        require_principal(principal)
        material=freeze_material([material])
        self.root=Path(directory).resolve()/'materials'
        self.root.mkdir(mode=0o700)
        self.db_path=self.root/'catalog.db'
        self.files_root=self.root/'files';self.files_root.mkdir(mode=0o700)
        raw=material['content'].encode('utf-8')
        store=FileStore(self.db_path)
        try:
            record=store.define(material['name'],'csv',str(len(raw)),'fde-test-material',
                tenant=principal.tenant_id,owner_account_id=principal.account_id,size_bytes=len(raw))
            (self.files_root/(record['id']+'_'+record['name'])).write_bytes(raw)
            store.mark_temporary(record['id'],'fde-evaluation-material')
        finally:store._conn.close()
        self.sources=FileSourceService(self.db_path,self.files_root,directory=identity_directory)
        ref={'kind':'library_file','fid':record['id']}
        info=self.sources.invoke({'action':'describe','source_ref':ref},principal)
        self.reference={'source_ref':ref,'source_sha256':info['source_sha256']}
        self.receipt={k:info[k] for k in ('name','version','source_sha256')}
        self.receipt['scope']='isolated_test_case'
        self.datasets=LibraryDatasetService(DatasetService(self.db_path,self.root/'datasets',self.sources))
        self.office=office

    def close(self):
        self.sources.close()
