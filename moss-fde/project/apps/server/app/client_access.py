"""Platform-owned opt-in plugin client grants; never platform login sessions."""
from contextlib import contextmanager, closing
from contextvars import ContextVar
import hashlib
import json
import re
import secrets
import sqlite3
import time
from pathlib import Path
from fastapi import Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from dsh_plugin_runtime.host import HostError


_delegated_call_authorizer = ContextVar('delegated_client_call_authorizer', default=None)
PLATFORM_ACCESS_SCOPE = 'fde-platform'
_LEGACY_FDE_SCOPE = 'fde-task-management'


class ClientAccessStore:
    def __init__(self,path, *, account_lookup=None):
        self.path=Path(path)
        self.account_lookup=account_lookup
    def _current(self,account,*,admin=False,lookup=None):
        resolver=self.account_lookup or lookup
        current=resolver(account['account_id']) if resolver else account
        if (not current or current.get('disabled') or current.get('status')=='disabled' or
                (current.get('account_id'),current.get('tenant_id')) !=
                (account.get('account_id'),account.get('tenant_id')) or
                (admin and 'platform:admin' not in current.get('permissions',[]))):
            raise PermissionError('当前账号或权限已失效')
        return current

    @staticmethod
    def _row(db,identifier):
        return db.execute('SELECT * FROM grants WHERE id=?',(identifier,)).fetchone()

    def locate_plugin_hash(self,digest):
        """Routing hint only: read the existing shared authority, never initialize it."""
        if not isinstance(digest,str) or not re.fullmatch(r'[a-f0-9]{64}',digest) or not self.path.is_file():
            return None
        try:
            db=sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)
            try:
                row=db.execute("SELECT plugin FROM grants WHERE secret_hash=? AND state IN ('pending','approved') AND expires>?",(digest,time.time())).fetchone()
                return row[0] if row and isinstance(row[0],str) else None
            finally:db.close()
        except sqlite3.Error:
            return None

    @contextmanager
    def transaction(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=10,isolation_level=None)
        db.row_factory=sqlite3.Row
        try:
            db.execute('CREATE TABLE IF NOT EXISTS grants (id TEXT PRIMARY KEY, secret_hash TEXT UNIQUE, code TEXT, plugin TEXT, client TEXT, conversation TEXT, state TEXT, account TEXT, tenant TEXT, created REAL, expires REAL)')
            db.execute('BEGIN IMMEDIATE')
            if 'tool' not in {x[1] for x in db.execute('PRAGMA table_info(grants)')}:
                db.execute("ALTER TABLE grants ADD COLUMN tool TEXT NOT NULL DEFAULT ''")
            columns={x[1] for x in db.execute('PRAGMA table_info(grants)')}
            for name,definition in {'kind':"TEXT NOT NULL DEFAULT 'legacy'",'parent_id':'TEXT','last_used_at':'REAL','idle_timeout_seconds':'REAL','developer':"TEXT NOT NULL DEFAULT ''",'display_name':"TEXT NOT NULL DEFAULT ''"}.items():
                if name not in columns:db.execute(f'ALTER TABLE grants ADD COLUMN {name} {definition}')
            db.execute('CREATE TABLE IF NOT EXISTS client_invitations (hash TEXT PRIMARY KEY, plugin TEXT, tenant TEXT, expires REAL)')
            if 'account' not in {x[1] for x in db.execute('PRAGMA table_info(client_invitations)')}:
                db.execute('ALTER TABLE client_invitations ADD COLUMN account TEXT')
            expired=db.execute("SELECT * FROM grants WHERE (state='pending' AND expires<=?) OR (kind='client' AND state='approved' AND idle_timeout_seconds IS NOT NULL AND last_used_at+idle_timeout_seconds<=?)",(time.time(),time.time())).fetchall()
            for expired_row in expired:
                identifier=expired_row['id']
                db.execute('DELETE FROM grants WHERE id=? OR parent_id=?',(identifier,identifier))
            db.execute('DELETE FROM client_invitations WHERE expires<=?',(time.time(),))
            yield db
            db.commit()
        except Exception:
            db.rollback();raise
        finally:
            db.close()
    @staticmethod
    def public(row):
        out={k:row[k] for k in ('id','plugin','client','conversation','state','created','expires','kind','last_used_at','developer')}
        out.update(display_name=row['display_name'] or row['client'],tool=row['tool'] or row['client'],account_id=row['account'],persistent=row['kind']=='client' and row['idle_timeout_seconds'] is None, idle_days=14 if row['idle_timeout_seconds'] else None)
        if row['kind']=='legacy':out['code']=row['code']
        return out

    @staticmethod
    def validate_secret(secret):
        if not re.fullmatch(r'[A-Za-z0-9_-]{40,100}',secret):raise ValueError('客户端凭据格式不正确')
        return hashlib.sha256(secret.encode()).hexdigest()

    def invitation(self,plugin,account,*,personal=False):
        value=secrets.token_urlsafe(32)
        with self.transaction() as db:
            current=self._current(account,admin=not personal)
            db.execute('INSERT INTO client_invitations(hash,plugin,tenant,expires,account) VALUES(?,?,?,?,?)',(hashlib.sha256(value.encode()).hexdigest(),plugin,current['tenant_id'],time.time()+600,current['account_id'] if personal else None))
        return {'invitation':value,'expires':time.time()+600}

    def begin(self,plugin,client,conversation,secret,tool=None,kind="legacy",developer="",invitation=None):
        if not re.fullmatch(r'[A-Za-z0-9_-]{40,100}',secret):raise ValueError('客户端凭据格式不正确')
        if kind not in {'legacy','client'} or not re.fullmatch(r'[\w.-]{1,100}',plugin) or not client.strip() or len(client)>120 or (kind=='legacy' and not conversation.strip()) or len(conversation)>500 or len(developer)>120:raise ValueError('客户端说明不正确')
        tool = (tool or client).strip()
        if not tool or len(tool)>120:raise ValueError('工具名称不正确')
        with self.transaction() as db:
            now=time.time()
            existing=db.execute('SELECT * FROM grants WHERE secret_hash=?',(hashlib.sha256(secret.encode()).hexdigest(),)).fetchone()
            if existing:
                if (existing['plugin'],existing['client'],existing['tool'],existing['conversation'],existing['kind'],existing['developer'])!=(plugin,client.strip(),tool,conversation.strip(),kind,developer.strip()):raise ValueError('同一凭据不能改变申请内容')
                return self.public(existing)
            tenant=None
            owner=None
            if invitation:
                invite=db.execute('SELECT * FROM client_invitations WHERE hash=? AND plugin=? AND expires>?',(hashlib.sha256(invitation.encode()).hexdigest(),plugin,now)).fetchone()
                if not invite:raise ValueError('接入提示词已过期或已使用，请从页面重新生成')
                tenant=invite['tenant']
                if invite['account']:
                    current=self.account_lookup(invite['account']) if self.account_lookup else None
                    if kind!='client' or not current or current.get('tenant_id')!=tenant or current.get('status')=='disabled' or 'task:manage' not in current.get('permissions',[]):
                        raise ValueError('接入提示词已过期或已使用，请从页面重新生成')
                    owner=invite['account']
                    if db.execute("SELECT 1 FROM grants WHERE kind='client' AND state='approved' AND account=? AND tenant=? AND plugin=? AND lower(tool)=lower(?) AND lower(client)=lower(?)",
                                  (owner,tenant,plugin,tool,client.strip())).fetchone():
                        raise ValueError('这个客户端已接入，请复用原凭据；另一台设备请使用不同客户端名称')
                db.execute('DELETE FROM client_invitations WHERE hash=?',(invite['hash'],))
            if db.execute("SELECT count(*) FROM grants WHERE state='pending' AND expires>? AND tenant IS ?",(now,tenant)).fetchone()[0]>=64:raise ValueError('待确认申请较多，请稍后再试')
            identifier=secrets.token_urlsafe(16);code=secrets.token_hex(4).upper()
            db.execute('INSERT INTO grants (id,secret_hash,code,plugin,client,conversation,state,account,tenant,created,expires,tool) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(identifier,hashlib.sha256(secret.encode()).hexdigest(),code,plugin,client.strip(),conversation.strip(),'pending',None,None,now,now+600,tool))
            db.execute('UPDATE grants SET kind=?,developer=?,tenant=?,expires=? WHERE id=?',(kind,developer.strip(),tenant,now+(14*86400 if kind=='client' else 600),identifier))
            if owner:
                idle=None if tool.casefold()=='codex' else 14*86400
                db.execute("UPDATE grants SET state='approved',account=?,expires=?,last_used_at=?,idle_timeout_seconds=? WHERE id=?",
                           (owner,253402300799,now,idle,identifier))
            return self.public(db.execute('SELECT * FROM grants WHERE id=?',(identifier,)).fetchone())

    def list(self,account,plugin):
        with self.transaction() as db:
            rows=db.execute("SELECT * FROM grants WHERE plugin=? AND expires>? AND kind!='conversation' AND (tenant=? OR (state='pending' AND kind='legacy' AND tenant IS NULL)) ORDER BY created DESC",(plugin,time.time(),account['tenant_id'])).fetchall()
            return [self.public(r) for r in rows]

    def own_grants(self,account,plugin):
        with self.transaction() as db:
            self._current(account)
            rows=db.execute("""SELECT * FROM grants WHERE plugin=? AND tenant=? AND account=?
                AND kind IN ('client','conversation') AND expires>? ORDER BY created DESC,id""",
                (plugin,account['tenant_id'],account['account_id'],time.time())).fetchall()
            return [{**self.public(row),'parent_id':row['parent_id']} for row in rows]

    def active_space_devices(self,account):
        with self.transaction() as db:
            current=self._current(account,admin=True)
            now=time.time()
            rows=db.execute("""SELECT client,display_name,tool,account FROM grants
                WHERE plugin=? AND tenant=? AND kind='client' AND state='approved'
                AND expires>? AND (idle_timeout_seconds IS NULL OR last_used_at+idle_timeout_seconds>?)
                ORDER BY created DESC,id""",(PLATFORM_ACCESS_SCOPE,current['tenant_id'],now,now)).fetchall()
            return [dict(row) for row in rows]

    def approve(self,identifier,code,account,target=None):
        if 'platform:admin' not in account.get('permissions',[]):raise PermissionError('需要平台管理权限')
        target = target or account
        if target.get('tenant_id')!=account['tenant_id']:raise PermissionError('不能给其他租户授权')
        with self.transaction() as db:
            account=self._current(account,admin=True)
            target=self._current(target)
            row=db.execute('SELECT * FROM grants WHERE id=?',(identifier,)).fetchone()
            if not row or row['expires']<=time.time() or row['state']!='pending':raise ValueError('申请已失效，请重新申请')
            if row['tenant'] and row['tenant']!=account['tenant_id']:raise PermissionError('不能确认其他租户申请')
            if row['kind']=='legacy' and not secrets.compare_digest(row['code'],code):raise ValueError('申请已失效或核对码不一致，请重新申请')
            if row['kind']=='client' and db.execute("SELECT id FROM grants WHERE kind='client' AND state='approved' AND account=? AND plugin=? AND lower(tool)=lower(?) AND lower(client)=lower(?)",(target['account_id'],row['plugin'],row['tool'],row['client'])).fetchone():raise ValueError('这个客户端已接入，请复用原凭据；另一台设备请使用不同客户端名称')
            db.execute("UPDATE grants SET state='approved',account=?,tenant=?,expires=? WHERE id=?",(target['account_id'],target['tenant_id'],time.time()+7*86400,identifier))
            if row['kind']=='client':
                idle=None if row['tool'].casefold()=='codex' else 14*86400
                db.execute('UPDATE grants SET last_used_at=?,idle_timeout_seconds=?,expires=? WHERE id=?',(time.time(),idle,253402300799,identifier))
            self._current(target)
            self._current(account,admin=True)
            return self.public(self._row(db,identifier))

    def rename(self,identifier,name,account,plugin,*,personal=False):
        if not personal and 'platform:admin' not in account.get('permissions',[]):raise PermissionError('需要平台管理权限')
        name=name.strip()
        if not name or len(name)>120 or any(ord(c)<32 for c in name):raise ValueError('客户端名称需为1至120个可见字符')
        with self.transaction() as db:
            row=db.execute("SELECT * FROM grants WHERE id=? AND tenant=? AND plugin=? AND kind!='conversation'",(identifier,account['tenant_id'],plugin)).fetchone()
            if not row or personal and (row['account']!=account['account_id'] or row['kind']!='client' or row['state']!='approved'):
                raise LookupError('客户端不存在或无权修改')
            self._current(account,admin=not personal)
            if row['display_name']!=name:
                db.execute('UPDATE grants SET display_name=? WHERE id=?',(name,identifier))
            return self.public(db.execute('SELECT * FROM grants WHERE id=?',(identifier,)).fetchone())

    def revoke(self,identifier,account,*,personal=False,plugin=None):
        with self.transaction() as db:
            row=db.execute('SELECT * FROM grants WHERE id=? AND tenant=?',(identifier,account['tenant_id'])).fetchone()
            if not row or (personal and (row['account']!=account['account_id'] or row['plugin']!=plugin)):
                raise LookupError('授权不存在或无权查看')
            self._current(account,admin=self.account_lookup is not None and not personal)
            rows=db.execute("SELECT * FROM grants WHERE (id=? OR parent_id=?) AND state!='revoked'",(identifier,identifier)).fetchall()
            db.execute("UPDATE grants SET state='revoked' WHERE id=? OR parent_id=?",(identifier,identifier))
            return {'ok':True}

    def delete(self, identifier, account, plugin):
        if 'platform:admin' not in account.get('permissions',[]):raise PermissionError('需要平台管理权限')
        with self.transaction() as db:
            row=db.execute('SELECT * FROM grants WHERE id=? AND tenant=? AND plugin=? AND kind!=?',(identifier,account['tenant_id'],plugin,'conversation')).fetchone()
            if not row:raise LookupError('接入不存在或无权查看')
            rows=db.execute('SELECT * FROM grants WHERE id=? OR parent_id=?',(identifier,identifier)).fetchall()
            self._current(account,admin=True)
            count=db.execute('DELETE FROM grants WHERE id=? OR parent_id=?',(identifier,identifier)).rowcount
            return {'ok':True,'deleted':count,'tasks_preserved':True}

    def cleanup_legacy(self, plugin, account):
        if 'platform:admin' not in account.get('permissions',[]):raise PermissionError('需要平台管理权限')
        with self.transaction() as db:
            account=self._current(account,admin=True)
            migrated=deleted=0;remaining=[]
            rows=db.execute("SELECT * FROM grants WHERE plugin=? AND tenant=? AND kind='legacy'",(plugin,account['tenant_id'])).fetchall()
            for row in rows:
                roots=db.execute("SELECT * FROM grants WHERE plugin=? AND tenant=? AND account=? AND lower(tool)=lower(?) AND kind='client' AND state='approved'",(plugin,row['tenant'],row['account'],row['tool'])).fetchall()
                root=roots[0] if len(roots)==1 else None
                if row['state']=='approved' and root:
                    db.execute("UPDATE grants SET kind='conversation',parent_id=?,code='',expires=? WHERE id=?",(root['id'],253402300799,row['id']));migrated+=1
                    self._current(account,admin=True)
                elif row['state']!='approved':
                    db.execute('DELETE FROM grants WHERE id=?',(row['id'],));deleted+=1
                    self._current(account,admin=True)
                else:remaining.append(self.public(row))
            return {'ok':True,'migrated':migrated,'deleted':deleted,'remaining':remaining,'tasks_preserved':True}

    def live(self,db,secret,plugin,lookup):
        row=db.execute("SELECT * FROM grants WHERE secret_hash=? AND plugin=? AND state='approved' AND expires>?",(hashlib.sha256(secret.encode()).hexdigest(),plugin,time.time())).fetchone()
        if row is None:return None,None,None
        root=row
        if row['kind']=='conversation':
            root=db.execute("SELECT * FROM grants WHERE id=? AND kind='client' AND state='approved'",(row['parent_id'],)).fetchone()
            root_expires=root['expires'] if root is not None else None
            if (root is None or isinstance(root_expires,bool) or not isinstance(root_expires,(int,float))
                    or root_expires<=time.time()
                    or (row['account'],row['tenant'],row['plugin'],row['tool'])!=(root['account'],root['tenant'],root['plugin'],root['tool'])):return None,None,None
        account=lookup(row['account'])
        if (not account or account.get('tenant_id')!=row['tenant']
                or account.get('account_id')!=row['account']
                or account.get('status')=='disabled' or account.get('disabled')):return None,None,None
        return row,root,account

    def resolve(self,secret,plugin,lookup,required_permissions=None):
        with self.transaction() as db:
            row,root,account=self.live(db,secret,plugin,lookup)
            if row is None or row['kind']=='client':return None
            required={'platform:admin'} if required_permissions is None else set(required_permissions)
            if not required.issubset(account.get('permissions',[])):return None
            client={'name':row['client'],'tool':row['tool'] or row['client'],'conversation':row['conversation'],'grant_id':row['id'],'client_id':root['id'],'client_name':root['display_name'] or root['client'],'user':account.get('name') or account.get('username') or account['account_id']}
            return {**account,'_client_access':client}

    def touch(self,identifier):
        with self.transaction() as db:
            row=db.execute("SELECT * FROM grants WHERE id=? AND state='approved'",(identifier,)).fetchone()
            if row:
                root_id=row['parent_id'] or row['id']
                db.execute("UPDATE grants SET last_used_at=? WHERE id=? AND kind='client' AND state='approved'",(time.time(),root_id))

    def register(self,secret,plugin,conversation,client,child_secret,lookup,*,recover=False):
        digest=self.validate_secret(child_secret)
        if not conversation.strip() or len(conversation)>500 or not client.strip() or len(client)>120:raise ValueError('请提供真实对话标识和名称')
        with self.transaction() as db:
            root,_,account=self.live(db,secret,plugin,lookup)
            if root is None or root['kind']!='client':raise PermissionError('客户端尚未接入或已经失效')
            if type(recover) is not bool:raise ValueError('恢复标记须为布尔值')
            if recover:
                target=db.execute("SELECT * FROM grants WHERE parent_id=? AND conversation=? AND kind='conversation'",(root['id'],conversation.strip())).fetchone()
                if target is None or target['state']!='approved' or target['expires']<=time.time():raise ValueError('只能恢复本客户端仍有效的原对话')
                if (target['account'],target['tenant'],target['plugin'],target['tool'])!=(root['account'],root['tenant'],root['plugin'],root['tool']):raise PermissionError('原对话归属不匹配')
                if target['secret_hash']==digest:return self.public(target)
                if db.execute('SELECT id FROM grants WHERE secret_hash=?',(digest,)).fetchone():raise ValueError('不能复用其他授权凭据')
                db.execute('CREATE TABLE IF NOT EXISTS client_credential_recoveries (grant_id TEXT, client_id TEXT, account TEXT, tenant TEXT, at REAL)')
                db.execute('UPDATE grants SET secret_hash=? WHERE id=?',(digest,target['id']))
                db.execute('INSERT INTO client_credential_recoveries VALUES(?,?,?,?,?)',(target['id'],root['id'],root['account'],root['tenant'],time.time()))
                self._current(account,lookup=lookup)
                return self.public(self._row(db,target['id']))
            old=db.execute('SELECT * FROM grants WHERE secret_hash=? OR (parent_id=? AND conversation=?)',(digest,root['id'],conversation.strip())).fetchone()
            if old:
                if old['secret_hash']!=digest or old['parent_id']!=root['id'] or old['conversation']!=conversation.strip() or old['state']!='approved':raise ValueError('该对话已有凭据，请复用或撤销后重建')
                return self.public(old)
            identifier=secrets.token_urlsafe(16)
            db.execute("INSERT INTO grants(id,secret_hash,code,plugin,client,conversation,state,account,tenant,created,expires,tool,kind,parent_id,last_used_at) VALUES(?,?,?,?,?,?,'approved',?,?,?,?,?,'conversation',?,?)",(identifier,digest,'',plugin,client.strip(),conversation.strip(),root['account'],root['tenant'],time.time(),253402300799,root['tool'],root['id'],time.time()))
            db.execute('UPDATE grants SET last_used_at=? WHERE id=?',(time.time(),root['id']))
            self._current(account,lookup=lookup)
            return self.public(self._row(db,identifier))

    def upgrade(self,secret,plugin,root_secret,lookup):
        digest=self.validate_secret(root_secret)
        with self.transaction() as db:
            old,root,account=self.live(db,secret,plugin,lookup)
            if old is None or 'platform:admin' not in account.get('permissions',[]):raise PermissionError('旧批准授权已失效或不允许升级')
            if old['kind']=='conversation':
                if root['secret_hash']==digest:return self.public(root)
                raise ValueError('客户端已经升级，请复用已保存凭据')
            if old['kind']!='legacy':raise ValueError('请使用原对话授权升级')
            existing=db.execute("SELECT * FROM grants WHERE kind='client' AND state='approved' AND account=? AND plugin=? AND lower(tool)=lower(?) AND secret_hash=?",(old['account'],plugin,old['tool'],digest)).fetchone()
            if existing:
                if existing['secret_hash']!=digest or existing['tenant']!=old['tenant']:raise ValueError('客户端已存在，请使用本人的客户端凭据')
                db.execute("UPDATE grants SET kind='conversation',parent_id=?,code='',expires=? WHERE id=?",(existing['id'],253402300799,old['id']))
                db.execute('UPDATE grants SET last_used_at=? WHERE id=?',(time.time(),existing['id']))
                self._current(account,lookup=lookup,admin=True)
                return self.public(self._row(db,existing['id']))
            if db.execute("SELECT id FROM grants WHERE kind='client' AND state='approved' AND account=? AND plugin=? AND lower(tool)=lower(?)",(old['account'],plugin,old['tool'])).fetchone():raise ValueError('客户端已存在，请使用本人的客户端凭据')
            if db.execute('SELECT id FROM grants WHERE secret_hash=?',(digest,)).fetchone():raise ValueError('不能复用其他客户端的凭据')
            identifier=secrets.token_urlsafe(16);idle=None if old['tool'].casefold()=='codex' else 14*86400
            db.execute("INSERT INTO grants(id,secret_hash,code,plugin,client,conversation,state,account,tenant,created,expires,tool,kind,last_used_at,idle_timeout_seconds) VALUES(?,?,?,?,?,?,'approved',?,?,?,?,?,'client',?,?)",(identifier,digest,'',plugin,old['tool'],'',old['account'],old['tenant'],time.time(),253402300799,old['tool'],time.time(),idle))
            db.execute("UPDATE grants SET kind='conversation',parent_id=?,code='',expires=? WHERE id=?",(identifier,253402300799,old['id']))
            self._current(account,lookup=lookup,admin=True)
            self._current(account,lookup=lookup,admin=True)
            return self.public(self._row(db,identifier))

    def profile(self,secret,plugin,tool,lookup):
        raise PermissionError('工具身份在接入确认后固定，请撤销后重新申请')

    def poll(self,secret):
        with self.transaction() as db:
            row=db.execute('SELECT state,expires FROM grants WHERE secret_hash=?',(hashlib.sha256(secret.encode()).hexdigest(),)).fetchone()
            return {'state':row['state'] if row and row['expires']>time.time() else 'expired'}


class Begin(BaseModel):
    model_config=ConfigDict(extra='forbid')
    plugin: str=Field(max_length=100)
    client: str=Field(max_length=120)
    conversation: str=Field(default='',max_length=500)
    kind: str=Field(default='legacy',max_length=20)
    developer: str=Field(default='',max_length=120)
    invitation: str|None=Field(default=None,max_length=100)
    secret: str=Field(min_length=40,max_length=100)
    tool: str|None=Field(default=None,max_length=120)

class Approve(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id: str=Field(max_length=100)
    code: str=Field(default="",max_length=20)
    account_id: str|None=Field(default=None,max_length=200)


class Rename(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id: str=Field(min_length=1,max_length=100)
    name: str=Field(min_length=1,max_length=120)

class RevokeOwn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    id: str=Field(min_length=1,max_length=100)


class Upgrade(BaseModel):
    model_config=ConfigDict(extra='forbid')
    plugin: str=Field(max_length=100)
    secret: str=Field(min_length=40,max_length=100)

class Register(Upgrade):
    recover: StrictBool = False
    conversation: str=Field(min_length=1,max_length=500)
    client: str=Field(min_length=1,max_length=120)

class Profile(BaseModel):
    model_config=ConfigDict(extra='forbid')
    plugin: str=Field(max_length=100)
    tool: str=Field(max_length=120)


def mount_client_access(app,path,normal_auth,account_lookup,host_provider,account_directory=None, *, business_authorizer=None, source_readiness=None, personal_enrollment=False, platform_origin=None):
    store=ClientAccessStore(path,account_lookup=account_lookup)
    if personal_enrollment and (not isinstance(platform_origin,str) or
            not re.fullmatch(r'https://[a-z0-9.-]+(?::[0-9]{1,5})?',platform_origin)):
        raise ValueError('platform_access_origin_required')

    def wire_scope(plugin):
        return PLATFORM_ACCESS_SCOPE if personal_enrollment and plugin==_LEGACY_FDE_SCOPE else plugin

    def protocol_grant(result, requested):
        # Existing same-version task tools compare the register response to the
        # wire label they sent. The stored source and authority are still platform-wide.
        if personal_enrollment and requested==_LEGACY_FDE_SCOPE and result['plugin']==PLATFORM_ACCESS_SCOPE:
            return {**result,'plugin':requested}
        return result

    def developer_lookup(identifier):
        account=account_lookup(identifier)
        return account if account and 'task:manage' in account.get('permissions',[]) else None

    def current_developer(account):
        if not developer_lookup(account['account_id']):
            raise HTTPException(403,'当前账号没有平台开发者权限')
        return account
    def committed(result):
        return {**result,'committed':True}

    @app.middleware('http')
    async def record_client_activity(request,call_next):
        response=await call_next(request)
        if getattr(request.state,'client_grant_id',None) and response.status_code==200:
            parts=[]
            async for part in response.body_iterator:parts.append(part)
            raw=b''.join(parts)
            try:
                if json.loads(raw).get('ok') is True:store.touch(request.state.client_grant_id)
            except (ValueError,TypeError):pass
            except sqlite3.Error:
                import logging
                logging.getLogger(__name__).warning('客户端活动时间保存失败，未输出凭据')
            from starlette.responses import Response
            return Response(raw,status_code=response.status_code,headers=dict(response.headers),media_type=response.media_type,background=response.background)
        return response
    def eligible(plugin):
        if personal_enrollment and plugin==PLATFORM_ACCESS_SCOPE:return True
        manifest=host_provider().manifests.get(plugin)
        return manifest is not None and manifest.metadata.get('client_access',{}).get('enabled') is True

    def registration_source(plugin):
        manifest=host_provider().manifests.get(plugin)
        settings=manifest.metadata.get('client_access',{}) if manifest is not None else {}
        if not isinstance(settings,dict) or 'registration_source' not in settings:
            return None
        source=settings.get('registration_source')
        sources=settings.get('trusted_sources')
        valid_sources=(isinstance(sources,list) and 0<len(sources)<=8
                       and all(isinstance(item,str) and re.fullmatch(r'[\w.-]{1,100}',item) for item in sources))
        if (not isinstance(source,str) or not re.fullmatch(r'[\w.-]{1,100}',source)
                or not valid_sources or source not in sources):
            raise HTTPException(503,'客户端接入来源声明无效')
        if not eligible(source):
            raise HTTPException(503,'客户端接入来源未启用')
        return source

    def reject_target_registration(plugin):
        source=registration_source(plugin)
        if source:
            raise HTTPException(409,f'该插件客户端由 {source} 统一接入，请从该来源申请')

    def with_source_plugin(account,source_plugin):
        access=account.get('_client_access') if isinstance(account,dict) else None
        if not isinstance(access,dict):
            return account
        return {**account,'_client_access':{**access,'source_plugin':source_plugin}}

    def source_is_ready(source_plugin):
        if personal_enrollment and source_plugin==PLATFORM_ACCESS_SCOPE:return True
        if not callable(source_readiness):
            return False
        try:
            return source_readiness(source_plugin) is True
        except Exception:
            return False
    @app.post('/api/v1/client-access/begin')
    def begin(body:Begin):
        scope=wire_scope(body.plugin)
        if not eligible(scope):raise HTTPException(404,'该插件未提供客户端接入')
        reject_target_registration(scope)
        client_only=scope==PLATFORM_ACCESS_SCOPE or host_provider().manifests[scope].metadata.get('client_access',{}).get('client_only')
        if body.kind!='client' and client_only:raise HTTPException(400,'请按开发者客户端首次接入；不再逐任务或逐对话申请')
        if body.kind=='client' and not body.invitation:raise HTTPException(400,'请先生成一次性接入提示词')
        try:return committed(protocol_grant(store.begin(scope,body.client,body.conversation,
            body.secret,body.tool,body.kind,body.developer,body.invitation),body.plugin))
        except ValueError as exc:
            safe_errors={'客户端凭据格式不正确','客户端说明不正确','工具名称不正确','同一凭据不能改变申请内容','接入提示词已过期或已使用，请从页面重新生成','待确认申请较多，请稍后再试','这个客户端已接入，请复用原凭据；另一台设备请使用不同客户端名称'}
            detail=str(exc) if str(exc) in safe_errors else '申请未保存，请核对或稍后重试'
            raise HTTPException(400,detail) from None
        except sqlite3.IntegrityError:raise HTTPException(400,'申请未保存，请复用原凭据并核对已有接入') from None

    @app.get('/api/v1/client-access/{plugin}/guide')
    def guide(plugin:str):
        if personal_enrollment and wire_scope(plugin)==PLATFORM_ACCESS_SCOPE:return platform_guide()
        if not eligible(plugin):raise HTTPException(404,'该插件未提供客户端接入')
        source=registration_source(plugin)
        if source:
            return {'registration_source':source,
                    'registration_guide':'/api/v1/platform-access/guide' if source==PLATFORM_ACCESS_SCOPE else '/api/v1/client-access/'+source+'/guide',
                    'task_entry':'/api/v1/hosted-plugins/'+plugin+'/invoke',
                    'credential':'客户端和对话各用独立40至100字符随机secret；凭据文件0600，不进提示词、代码、任务或日志。'}
        return {'plugin':plugin,'workflow':'客户端安全保存凭据后申请，管理员按注册用户确认一次；之后后台登记各对话。记忆只保存约定和凭据路径。',
                'transport':'使用本实例部署的 HTTPS 地址。不复制网页登录令牌。',
                'begin':{'path':'/api/v1/client-access/begin','fields':['plugin','kind=client','client','tool','developer','invitation','secret']},
                'poll':{'path':'/api/v1/client-access/poll','auth':'客户端凭据'},
                'register':{'path':'/api/v1/client-access/register','auth':'已批准客户端凭据','fields':['plugin','conversation','client','secret']},
                'credential':'客户端和对话各用独立40至100字符随机secret；凭据文件0600，不进提示词、代码、任务或日志。响应丢失复用同一secret和内容重试。',
                'task_entry':'/api/v1/hosted-plugins/'+plugin+'/invoke','contract':'接入后调用action=contract读取现行约定，未成功领取不得开始开发。'}

    @app.post('/api/v1/client-access/{plugin}/invitation')
    def invitation(plugin:str,account=Depends(normal_auth)):
        if personal_enrollment and wire_scope(plugin)==PLATFORM_ACCESS_SCOPE:
            raise HTTPException(410,{'message':'请在平台接入生成邀请','page':'/workspace/access','endpoint':'/api/v1/platform-access/invitation'})
        if 'platform:admin' not in account.get('permissions',[]):raise HTTPException(403,'需要任务管理权限')
        if not eligible(plugin):raise HTTPException(404,'该插件未提供客户端接入')
        reject_target_registration(plugin)
        return committed(store.invitation(plugin,account))

    @app.post('/api/v1/client-access/upgrade')
    def upgrade(body:Upgrade,authorization:str|None=Header(default=None)):
        if personal_enrollment and wire_scope(body.plugin)==PLATFORM_ACCESS_SCOPE:
            raise HTTPException(410,'独立平台需用新邀请接入，不能升级旧授权')
        if not eligible(body.plugin):raise HTTPException(404,'该插件未提供客户端接入')
        reject_target_registration(body.plugin)
        if not authorization or not authorization.startswith('Bearer '):raise HTTPException(401,'缺少原批准授权')
        try:return committed(store.upgrade(authorization[7:],body.plugin,body.secret,account_lookup))
        except PermissionError as exc:raise HTTPException(401,str(exc)) from None
        except (ValueError,sqlite3.IntegrityError):raise HTTPException(400,'升级未完成，请复用已有凭据或核对原接入') from None

    @app.post('/api/v1/client-access/register')
    def register(body:Register,authorization:str|None=Header(default=None)):
        scope=wire_scope(body.plugin)
        if not eligible(scope):raise HTTPException(404,'该插件未提供客户端接入')
        reject_target_registration(scope)
        if not authorization or not authorization.startswith('Bearer '):raise HTTPException(401,'缺少客户端授权')
        try:return committed(protocol_grant(store.register(authorization[7:],scope,body.conversation,body.client,
            body.secret,developer_lookup if scope==PLATFORM_ACCESS_SCOPE else account_lookup,recover=body.recover),body.plugin))
        except PermissionError as exc:raise HTTPException(401,str(exc)) from None
        except (ValueError,sqlite3.IntegrityError):raise HTTPException(400,'登记未完成，请核对或复用本对话凭据') from None

    @app.post('/api/v1/client-access/profile')
    def profile(body:Profile,authorization:str|None=Header(default=None)):
        scope=wire_scope(body.plugin)
        if not eligible(scope):raise HTTPException(404,'该插件未提供客户端接入')
        if not authorization or not authorization.startswith('Bearer '):raise HTTPException(401,'缺少任务授权')
        try:return store.profile(authorization[7:],scope,body.tool,account_lookup)
        except PermissionError:raise HTTPException(401,'任务授权已失效') from None
        except ValueError as exc:raise HTTPException(400,str(exc)) from None

    @app.get('/api/v1/client-access/poll')
    def poll(authorization:str|None=Header(default=None)):
        if not authorization or not authorization.startswith('Bearer '):raise HTTPException(401,'缺少申请凭据')
        return store.poll(authorization[7:])

    @app.get('/api/v1/client-access/{plugin}')
    def listing(plugin:str,account=Depends(normal_auth)):
        if 'platform:admin' not in account.get('permissions',[]):raise HTTPException(403,'需要平台管理权限')
        plugin=wire_scope(plugin)
        if not eligible(plugin):raise HTTPException(404,'该插件未提供客户端接入')
        items=store.list(account,plugin)
        for item in items:
            owner=account_lookup(item.get('account_id')) if item.get('account_id') else None
            item['user']=(owner.get('name') or owner.get('username') or owner['account_id']) if owner else ''
        current={'account_id':account['account_id'],'name':account.get('name') or account.get('username') or '本人'}
        users={current['account_id']:current}
        if account_directory:
            for person in account_directory(account['tenant_id']):
                identifier=person.get('account_id') or person.get('id')
                if person.get('tenant_id')==account['tenant_id'] and person.get('status')=='active' and identifier:
                    users[identifier]={'account_id':identifier,'name':person.get('name') or person.get('username') or '注册用户'}
        return {'items':items, 'current_user':current, 'users':list(users.values())}

    @app.post('/api/v1/client-access/{plugin}/approve')
    def approve(plugin:str,body:Approve,account=Depends(normal_auth)):
        if not eligible(plugin):raise HTTPException(404,'该插件未提供客户端接入')
        reject_target_registration(plugin)
        if not any(x['id']==body.id for x in store.list(account,plugin)):raise HTTPException(404,'申请不存在')
        target = account_lookup(body.account_id) if body.account_id else account
        if not target:raise HTTPException(404,'用户未注册或已停用')
        try:return committed(store.approve(body.id,body.code,account,target))
        except PermissionError:raise HTTPException(403,'需要平台管理权限') from None
        except ValueError as exc:raise HTTPException(400,str(exc)) from None

    @app.post('/api/v1/client-access/{plugin}/rename')
    def rename(plugin:str,body:Rename,account=Depends(normal_auth)):
        if not eligible(plugin):raise HTTPException(404,'该插件未提供客户端接入')
        try:return committed(store.rename(body.id,body.name,account,plugin))
        except PermissionError:raise HTTPException(403,'需要平台管理权限') from None
        except LookupError:raise HTTPException(404,'客户端不存在或无权修改') from None
        except ValueError as exc:raise HTTPException(400,str(exc)) from None

    if personal_enrollment:
        @app.get('/api/v1/platform-access/guide')
        def platform_guide():
            return {'scope':PLATFORM_ACCESS_SCOPE,'origin':platform_origin,'page':'/workspace/access',
                    'invite':'/api/v1/platform-access/invitation','expires_in_seconds':600,
                    'begin':{'path':'/api/v1/client-access/begin','fields':['plugin','kind=client','client','tool','developer','invitation','secret']},
                    'poll':{'path':'/api/v1/client-access/poll','auth':'客户端凭据'},
                    'register':{'path':'/api/v1/client-access/register','auth':'客户端凭据','fields':['plugin','conversation','client','secret']},
                    'bot_draft':{'path':'/api/v1/bot/draft','method':'GET','auth':'已登记的对话凭据','scope':'只读本人草稿'},
                    'credential':'每个客户端和每条对话各用独立随机凭据；客户端与对话分别保存为本机 0600 文件。超时用同一凭据查询，不沿用原平台授权。',
                    'tools':{name:'/api/v1/hosted-plugins/'+name+'/invoke'
                             for name in (_LEGACY_FDE_SCOPE,'fde-testing','diagnostics','development-assets') if eligible(name)}}

        @app.post('/api/v1/platform-access/invitation')
        def own_invitation(response:Response,account=Depends(normal_auth)):
            response.headers['Cache-Control']='no-store'
            return committed(store.invitation(PLATFORM_ACCESS_SCOPE,current_developer(account),personal=True))

        @app.get('/api/v1/platform-access')
        def own_access(response:Response,account=Depends(normal_auth)):
            response.headers['Cache-Control']='no-store'
            account=current_developer(account)
            return {'items':store.own_grants(account,PLATFORM_ACCESS_SCOPE),
                    'username':account.get('username'),
                    'can_view_space_devices':'platform:admin' in account.get('permissions',[])}

        @app.get('/api/v1/platform-access/space-devices')
        def space_devices(response:Response,account=Depends(normal_auth)):
            response.headers['Cache-Control']='no-store'
            account=current_developer(account)
            try:rows=store.active_space_devices(account)
            except PermissionError:raise HTTPException(403,'需要平台管理权限') from None
            owners={}
            items=[]
            for row in rows:
                key=row['account']
                if key not in owners:
                    person=account_lookup(key) if key else None
                    owners[key]=(person.get('username') or person.get('name')
                                 if person and person.get('tenant_id')==account['tenant_id'] else None)
                items.append({'display_name':row['display_name'] or row['client'],
                              'tool':row['tool'] or row['client'],'state':'approved','owner':owners[key]})
            return {'items':items}

        @app.post('/api/v1/platform-access/rename')
        def own_rename(body:Rename,account=Depends(normal_auth)):
            try:return committed(store.rename(body.id,body.name,current_developer(account),PLATFORM_ACCESS_SCOPE,personal=True))
            except LookupError:raise HTTPException(404,'客户端不存在或无权修改') from None
            except ValueError:raise HTTPException(400,'客户端名称无效') from None
            except PermissionError:raise HTTPException(403,'当前账号已失效') from None

        @app.post('/api/v1/platform-access/revoke')
        def own_revoke(body:RevokeOwn,account=Depends(normal_auth)):
            try:
                return committed(store.revoke(body.id,current_developer(account),personal=True,plugin=PLATFORM_ACCESS_SCOPE))
            except LookupError:
                raise HTTPException(404,'授权不存在或无权查看') from None
            except PermissionError:
                raise HTTPException(403,'当前账号已失效') from None

    @app.post('/api/v1/client-access/{plugin}/revoke')
    def revoke(plugin:str,body:Approve,account=Depends(normal_auth)):
        if 'platform:admin' not in account.get('permissions',[]):raise HTTPException(403,'需要平台管理权限')
        if not any(x['id']==body.id for x in store.list(account,plugin)):raise HTTPException(404,'授权不存在')
        try:return committed(store.revoke(body.id,account))
        except LookupError:raise HTTPException(404,'授权不存在或无权查看') from None

    @app.post('/api/v1/client-access/{plugin}/delete')
    def delete(plugin:str,body:Approve,account=Depends(normal_auth)):
        if not eligible(plugin):raise HTTPException(404,'该插件未提供客户端接入')
        try:return committed(store.delete(body.id,account,plugin))
        except PermissionError:raise HTTPException(403,'需要平台管理权限') from None
        except LookupError:raise HTTPException(404,'接入不存在或无权查看') from None

    @app.post('/api/v1/client-access/{plugin}/cleanup')
    def cleanup(plugin:str,account=Depends(normal_auth)):
        if not eligible(plugin):raise HTTPException(404,'该插件未提供客户端接入')
        try:return committed(store.cleanup_legacy(plugin,account))
        except PermissionError:raise HTTPException(403,'需要平台管理权限') from None

    async def scoped_account(request:Request,authorization:str|None=Header(default=None)):
        # Grants are never login sessions. Bot exposes only this one read route.
        if personal_enrollment and request.method=='GET' and request.url.path=='/api/v1/bot/draft':
            if authorization and authorization.startswith('Bearer '):
                reader=store.resolve(authorization[7:],PLATFORM_ACCESS_SCOPE,developer_lookup,
                                     required_permissions=['task:manage'])
                grant=(reader or {}).get('_client_access',{})
                if grant.get('conversation') and grant.get('grant_id')!=grant.get('client_id'):
                    yield reader
                    return
            yield current_developer(normal_auth(authorization))
            return
        match=re.fullmatch(r'/api/v1/hosted-plugins/([\w.-]+)/invoke',request.url.path)
        selected = re.fullmatch(r'/api/v1/hosted-plugins/([\w.-]+)(?:/.*)?',request.url.path)
        selected_manifest=host_provider().manifests.get(selected[1]) if selected else None
        settings=selected_manifest.metadata.get('client_access',{}) if selected_manifest and eligible(selected[1]) else {}
        granted = None
        if authorization and authorization.startswith('Bearer ') and match and request.method=='POST' and settings:
            def resolve(source):
                return store.resolve(authorization[7:],source,
                    developer_lookup if source==PLATFORM_ACCESS_SCOPE else account_lookup,
                    required_permissions=[] if settings.get('delegated') or source==PLATFORM_ACCESS_SCOPE else None)

            primary=wire_scope(match[1])
            granted=resolve(primary)
            if granted:
                granted=with_source_plugin(granted,primary)
            # Explicit target opt-in reuses an approved conversation's live identity.
            # No role is delegated and this never authenticates any other route.
            sources=settings.get('trusted_sources',[])
            if (not granted and isinstance(sources,list)
                    and 0<len(sources)<=8 and all(isinstance(x,str) and re.fullmatch(r'[\w.-]{1,100}',x) for x in sources)):
                for source in sources:
                    if not eligible(source):continue
                    candidate=resolve(source)
                    client=(candidate or {}).get('_client_access',{})
                    if (candidate and candidate.get('status')!='disabled'
                            and client.get('client_id') and client.get('grant_id')!=client['client_id']):
                        granted=with_source_plugin(candidate,source)
                        break
        if granted and settings.get('require_conversation') is True:
            access=granted.get('_client_access')
            conversation=access.get('conversation') if isinstance(access,dict) else None
            source_plugin=access.get('source_plugin') if isinstance(access,dict) else None
            grant_id=access.get('grant_id') if isinstance(access,dict) else None
            client_id=access.get('client_id') if isinstance(access,dict) else None
            if (not isinstance(source_plugin,str) or not source_plugin.strip()
                    or not source_is_ready(source_plugin)):
                raise HTTPException(403,'客户端授权来源当前不可用')
            if (not isinstance(conversation,str) or not conversation.strip()
                    or not isinstance(grant_id,str) or not grant_id
                    or not isinstance(client_id,str) or not client_id
                    or grant_id==client_id):
                raise HTTPException(403,'需要已登记的真实对话授权')
        account = granted or normal_auth(authorization)
        if granted and 'allowed_actions' in settings:
            allowed=settings['allowed_actions']
            if not isinstance(allowed,list) or not allowed or not all(isinstance(x,str) for x in allowed):
                raise HTTPException(403,'客户端操作范围未就绪')
            chunks=[];size=0
            async for chunk in request.stream():
                size+=len(chunk)
                if size>1048576:raise HTTPException(413,'request_too_large')
                chunks.append(chunk)
            raw=b''.join(chunks)
            def unique_pairs(items):
                result={}
                for key,value in items:
                    if key in result:raise ValueError('duplicate_key')
                    result[key]=value
                return result
            try:
                body=json.loads(raw,object_pairs_hook=unique_pairs)
                if not isinstance(body,dict):raise ValueError('invalid_json')
            except (ValueError,TypeError,RecursionError):raise HTTPException(400,'invalid_json') from None
            if not isinstance(body.get('action'),str) or body['action'] not in allowed:
                raise HTTPException(403,'该客户端未获此操作授权')
            request._body=raw
        if selected:
            # 治理概览技术元数据（GET governance / governance/usage）不套业务组织授权，
            # 由 SDK administrator 按 platform:admin/tenant:admin 独立鉴权；其余 invoke/query/
            # 专业 context/UI/运行检查及数据路线仍沿业务授权。
            manifest = host_provider().manifests.get(selected[1])
            metadata = getattr(manifest, "metadata", {}) or {}
            hosting = metadata.get('hosting', {}) or {}
            config_policy = (hosting.get('governance', {}) or {}).get('config_policy', {}) or {}
            readonly_actions = set()
            valid_declaration = True
            for cfg in config_policy.values():
                if not isinstance(cfg, dict):
                    continue
                declared = cfg.get('readonly_actions')
                if declared is None:
                    continue
                if not isinstance(declared, list) or not all(isinstance(a, str) and a for a in declared):
                    valid_declaration = False
                    break
                readonly_actions.update(declared)
            if not valid_declaration:
                readonly_actions = set()
            governance_meta = request.method == 'GET' and bool(
                re.fullmatch(r'/api/v1/hosted-plugins/[\w.-]+/governance', request.url.path) or
                re.fullmatch(r'/api/v1/hosted-plugins/[\w.-]+/governance/usage', request.url.path))
            skip_grant = False
            # 配置只读豁免仅限实际声明动作所在的 invoke 路由，不让 query 等其它 POST 路径借道同名 action。
            if not governance_meta and match and request.method == 'POST' and readonly_actions:
                # 配置只读动作：沿插件公开声明的 config_policy.readonly_actions 跳过业务组织 grant；
                # 保存仍 platform admin，任意业务 action/伪造 scope/未声明动作继续拒绝。
                try:
                    if not hasattr(request, '_body'):
                        chunks = []; size = 0
                        async for chunk in request.stream():
                            size += len(chunk)
                            if size > 1048576:
                                raise HTTPException(413, 'request_too_large')
                            chunks.append(chunk)
                        request._body = b''.join(chunks)
                    body = json.loads(request._body)
                    action = body.get('action') if isinstance(body, dict) else None
                    skip_grant = action in readonly_actions
                except (ValueError, TypeError):
                    skip_grant = False
            if not governance_meta and not skip_grant:
                if not callable(business_authorizer):
                    raise HTTPException(503, 'business_authorization_unavailable')
                business_authorizer(account, selected[1], metadata)
        if match and request.method=='POST' and settings.get('delegated'):
            # Bound the body before parsing; preserve duplicate/identity rejection at the host.
            declared_limit=settings.get('max_request_bytes',1048576)
            request_limit=declared_limit if type(declared_limit) is int and 1048576<=declared_limit<=16*1024*1024 else 1048576
            chunks=[];size=0
            async for chunk in request.stream():
                size+=len(chunk)
                if size>request_limit:raise HTTPException(413,'request_too_large')
                chunks.append(chunk)
            raw=b''.join(chunks)
            def pairs(items):
                result={}
                for key,value in items:
                    if key in result:raise ValueError('duplicate_key')
                    result[key]=value
                return result
            try:
                body=json.loads(raw,object_pairs_hook=pairs)
                if not isinstance(body,dict):raise ValueError('invalid_json')
            except (ValueError,TypeError,RecursionError):raise HTTPException(400,'invalid_json') from None
            action=body.get('action')
            payload=body.get('payload')
            if '_github_snapshot' in body or isinstance(payload,dict) and '_github_snapshot' in payload:
                raise HTTPException(403,'GitHub事实只由平台只读服务提供')
            if action in settings.get('required_actions',[]) and not granted:
                raise HTTPException(403,'请使用已注册的任务专用工具对话授权')
            if action in settings.get('admin_actions',[]) and 'platform:admin' not in account.get('permissions',[]):
                raise HTTPException(403,'此操作需要任务管理员')
            github=settings.get('github_read')
            if isinstance(github,dict) and isinstance(github.get('action'),str) and action==github['action']:
                if 'platform:admin' not in account.get('permissions',[]):
                    raise HTTPException(403,'GitHub只读同步需要平台管理员')
                from app.github_read import canonical_pr, read_pr
                git_payload=body if 'pr_url' in body else payload
                if not isinstance(git_payload,dict):raise HTTPException(400,'请提供GitHub PR链接')
                try:canonical_pr(git_payload.get('pr_url'),github.get('allowed_repositories'))
                except ValueError:raise HTTPException(400,'只允许读取已批准仓库的GitHub PR链接') from None
                import asyncio
                git_payload['_github_snapshot']=await asyncio.to_thread(read_pr,git_payload['pr_url'],github['allowed_repositories'])
            if granted:
                trusted=granted['_client_access']
                supplied=body.get('client')
                if supplied is not None and (not isinstance(supplied,dict) or any(k not in trusted or v!=trusted[k] for k,v in supplied.items())):
                    raise HTTPException(403,'工具与对话不符合本次注册授权')
                body['client']={key:value for key,value in trusted.items() if key!='source_plugin'}
            elif 'client' in body:
                raise HTTPException(403,'客户端身份只由注册授权提供')
            attributed=settings.get('attributed_actions',[])
            if not isinstance(attributed,list) or not all(isinstance(item,str) for item in attributed):attributed=[]
            if not granted and action in {'save','rename','add_request',*attributed}:
                body['client']={'name':'任务管理页面','tool':'网页','conversation':'页面','user':account.get('name') or account.get('username') or account['account_id']}
            request._body=json.dumps(body,ensure_ascii=False).encode()
            if granted:
                permissions=list(settings.get('permissions',[]))
                if 'platform:admin' in account.get('permissions',[]):permissions.append('platform:admin')
                account={**account,'permissions':permissions}
            # A normal login keeps its live rights, including explicit exclusions.
            # Client declarations grant nothing merely by visiting this route.
        if granted:request.state.client_grant_id=granted['_client_access']['grant_id']
        delegation = None
        request_active = True
        if granted and settings.get('delegated') and match and request.method == 'POST':
            # Authority stays inside this authenticated request, never in the
            # serializable Principal/context or the account's permanent roles.
            target, source = match[1], granted['_client_access']['source_plugin']
            expected_client = dict(granted['_client_access'])
            expected_permissions = frozenset(account['permissions'])

            def revalidate(principal, plugin_id, operation):
                from dsh_plugin_sdk.identity import get_client_context
                if (not request_active or plugin_id != target or operation != 'invoke'
                        or principal.permissions != expected_permissions
                        or not eligible(target) or not eligible(source)
                        or not source_is_ready(source)):
                    return False
                current_settings = host_provider().manifests[target].metadata.get('client_access', {})
                if (not current_settings.get('delegated')
                        or (source != wire_scope(target) and source not in current_settings.get('trusted_sources', []))
                        or ('allowed_actions' in current_settings
                            and action not in current_settings['allowed_actions'])):
                    return False
                live=store.resolve(authorization[7:],source,
                    developer_lookup if source==PLATFORM_ACCESS_SCOPE else account_lookup,required_permissions=[])
                context = get_client_context(principal)
                if (not live or context is None
                        or (principal.tenant_id, principal.account_id) != (live['tenant_id'], live['account_id'])
                        or context.source_plugin != source
                        or any(getattr(context, key) != expected_client[key]
                               for key in ('conversation', 'grant_id', 'client_id'))
                        or live['_client_access'] != {k: v for k, v in expected_client.items() if k != 'source_plugin'}):
                    return False
                rights = set(current_settings.get('permissions', []))
                if 'platform:admin' in live.get('permissions', []):rights.add('platform:admin')
                return (principal.permissions == rights
                        and (action not in current_settings.get('admin_actions', [])
                             or 'platform:admin' in live.get('permissions', [])))

            delegation = revalidate
        token = _delegated_call_authorizer.set(delegation)
        try:
            yield account
        finally:
            request_active = False
            _delegated_call_authorizer.reset(token)
    return scoped_account


def current_plugin_authorizer(manifests, account_for, access):
    """Recheck live account, delegated rights and mount configuration at each call."""
    manifest_for = manifests if callable(manifests) else manifests.get
    def authorize(principal, plugin_id, operation):
        from dsh_plugin_runtime.host import require_principal, Principal
        manifest = manifest_for(plugin_id)
        current = account_for(principal.account_id)
        delegation = _delegated_call_authorizer.get()
        if (manifest is None or not current or current.get('tenant_id') != principal.tenant_id
                or current.get('status') == 'disabled' or current.get('disabled')
                or (not delegation(principal, plugin_id, operation) if delegation is not None
                    else not set(principal.permissions).issubset(current.get('permissions') or []))):
            raise PermissionError('native_plugin_not_found')
        require_principal(principal, manifest.required_permissions)
        live = Principal(principal.tenant_id, principal.account_id,
                         frozenset(current.get('permissions') or []))
        if not access.check(plugin_id, live):
            raise PermissionError('native_plugin_not_found')
    return authorize


def plugin_enabled(plugin_id: str, db_path: Path | None = None) -> bool:
    """读 dialogue_plugin_config 判断插件是否启用（只读）。

    注意：sqlite3.Connection 的 with 块只 commit/rollback、不 close 连接——
    这里每 2 秒对每个插件各查一次，若用 with 会持续泄漏只读连接 fd（Errno 24 拖垮后端）。
    必须显式 close（try/finally）。
    """
    if db_path is None:
        from app.store import DB_PATH
        db_path = DB_PATH
    if not db_path.exists():
        return True
    connection = sqlite3.connect(db_path.as_uri()+'?mode=ro', uri=True)
    try:
        table = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dialogue_plugin_config'").fetchone()
        if not table:
            return True
        row = connection.execute('SELECT config FROM dialogue_plugin_config WHERE plugin_type=?', (plugin_id,)).fetchone()
        return True if not row else json.loads(row[0]).get('enabled', True) is True
    finally:
        connection.close()
