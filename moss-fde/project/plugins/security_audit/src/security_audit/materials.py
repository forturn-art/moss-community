"""Seven delivery templates and append-only unverified evidence references."""
import json
import secrets
from .store import _identifier,_now
from .operations import validate_note,actor_ref,validate_page
KINDS={'boundary':'系统与数据边界','access':'身份与权限','audit':'审计与保留','operations':'安全运营','deployment':'部署与配置','incident':'应急处置','evidence':'检查与证据'}

class Materials:
    def __init__(self,store):
        self.store=store
        with store._connect() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS security_audit_materials (id TEXT PRIMARY KEY, tenant TEXT NOT NULL, body TEXT NOT NULL)')

    def read(self,actor,*,page=1,page_size=20):
        validate_page(page,page_size)
        current,_=self.store._actor(actor)
        with self.store._connect() as conn:
            total=conn.execute('SELECT count(*) FROM security_audit_materials WHERE tenant=?',(current['tenant_id'],)).fetchone()[0]
            rows=conn.execute('SELECT body FROM security_audit_materials WHERE tenant=? ORDER BY rowid DESC LIMIT ? OFFSET ?',(current['tenant_id'],page_size,(page-1)*page_size)).fetchall()
        self.store._access(current,'audit.materials_read');self.store._actor(actor)
        return {'templates':[{'kind':k,'label':v,'state':'template'} for k,v in KINDS.items()],
                'items':[json.loads(row[0]) for row in rows],'total':total,'page':page,'page_size':page_size}

    def add(self,actor,*,kind,version,reference,note: str):
        if type(kind) is not str or kind not in KINDS:raise ValueError('invalid_material_kind')
        _identifier(version,empty=False);_identifier(reference,empty=False)
        text=validate_note(note)
        def change(conn,current):
            result={'id':secrets.token_hex(16),'kind':kind,'version':version,'reference':reference,'note':text,
                    'state':'unverified','actor':actor_ref(current),'created_at':_now()}
            conn.execute('INSERT INTO security_audit_materials VALUES(?,?,?)',(result['id'],current['tenant_id'],json.dumps(result)))
            return result
        return self.store.mutation(actor,'audit:manage','audit.material_added',kind,change)
