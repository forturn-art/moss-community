"""Private immutable originals. Case references carry no paths or raw bytes."""
import base64
import hashlib
import re
import shutil
import uuid
from pathlib import Path
from .uploads import MAX_FILE_BYTES

class MaterialAssets:
    def __init__(self, plugin):
        self.plugin=plugin
        self.root=Path(plugin.context.data_dir)/'materials'
        self.root.mkdir(parents=True,exist_ok=True)
    def save(self, principal, name, path, *, raw_required=None):
        key=uuid.uuid4().hex
        destination=self.root/key
        try:
            with path.open('rb') as source, destination.open('xb') as target:
                destination.chmod(0o600);shutil.copyfileobj(source,target,256*1024)
            digest=hashlib.sha256()
            with destination.open('rb') as source:
                for part in iter(lambda:source.read(256*1024),b''):digest.update(part)
            metadata={'id':key,'name':name,'source_bytes':destination.stat().st_size,'source_sha256':digest.hexdigest()}
            if raw_required is not None:
                metadata['raw_required']=bool(raw_required)
            self.plugin._put('material',principal,metadata)
            return {'asset_id':key,**{k:metadata[k] for k in ('source_bytes','source_sha256')}}
        except Exception:
            destination.unlink(missing_ok=True);raise
    def metadata(self, principal, ref):
        key=ref.get('asset_id')
        if not isinstance(key,str) or not re.fullmatch(r'[0-9a-f]{32}',key):raise ValueError('材料原件引用无效')
        try:return self.plugin._get('material',principal,key)
        except ValueError:
            # A shared case grants only the originals actually linked by that case.
            visible=self.plugin._list('case',principal,True)
            if not any(m.get('asset_id')==key for c in visible for m in c.get('materials',[])):raise ValueError('材料原件不存在') from None
            row=self.plugin.db.execute("SELECT data FROM records WHERE kind='material' AND id=? AND tenant=?",(key,principal.tenant_id)).fetchone()
            if not row:raise ValueError('材料原件不存在')
            import json
            return json.loads(row[0])
    def inputs(self, principal, materials):
        output=[];total=0
        for ref in materials:
            if ref.get('role')=='reference' or not ref.get('asset_id'):continue
            metadata=self.metadata(principal,ref);total+=metadata['source_bytes']
            if total>MAX_FILE_BYTES:raise ValueError('本次原件总量超过120.52MB，请拆分测试案例')
            parts=[];digest=hashlib.sha256();size=0
            with (self.root/metadata['id']).open('rb') as source:
                for part in iter(lambda:source.read(15000),b''):
                    size+=len(part)
                    if size>metadata['source_bytes']:raise ValueError('材料原件已变化，未执行')
                    digest.update(part);parts.append(base64.b64encode(part).decode())
            if size!=metadata['source_bytes'] or digest.hexdigest()!=metadata['source_sha256']:raise ValueError('材料原件已变化，未执行')
            output.append({**metadata,'base64_parts':parts})
        return output
